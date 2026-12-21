"""Paired-record change detection and optional experimentally calibrated fault hypotheses.

Input records must repeat the same experiment from power-up with a healthy prefix.
Time and measured gate are used for synchronization; labels and filenames never
enter this calculation. Similar library entries remain alternative explanations.
"""
import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

import numpy as np

from .data import extract
from .fault_discrimination import discriminate, paired_domain
from .fault_features import BINS, bin_means, deviation_mask, physical_features
from .pann_fault_windows import refine
from .schemas import Mapping, StrictModel


class FaultDiagnosisRequest(StrictModel):
    dataset_id: str
    mapping: Mapping
    reference_dataset_id: str
    reference_mapping: Mapping
    use_agent: bool = False
    agent_language: Literal["zh", "en"] = "zh"


LIBRARY = Path(__file__).parent / "assets" / "buck_fault_signatures.json"


def template_sha256(path=LIBRARY):
    """Hash the tracked JSON as LF text, matching Git's blob on all platforms."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


@lru_cache(maxsize=1)
def _library():
    return json.loads(LIBRARY.read_text(encoding="utf8"))


def _answer(status, reason, evidence=None, time=None):
    return {"status": status, "reason": reason, "event_time_s": time, "candidates": [],
            "physical_features": None,
            "interpretation": {"normal": "baseline_match", "abnormal": "ambiguous",
                               "inconclusive": "insufficient"}[status], "evidence": evidence or {}}


def _features(delta, start, width):
    # Summarize signed relative changes and within-cycle ripple at several
    # time scales. Absolute event time and file-specific sampling density are excluded.
    features = []
    for first, stop in [(0, 1), (1, 4), (4, 12), (12, 20)]:
        segment = delta[start + first*width:start + stop*width]
        if len(segment) < (stop-first)*width:
            return None
        features.extend(np.mean(segment, axis=0))
        features.extend(np.sqrt(np.mean(segment**2, axis=0)))
        if first < 4:
            features.extend(np.percentile(segment[:, :2], 10, axis=0))
            features.extend(np.percentile(segment[:, :2], 90, axis=0))
    return np.arcsinh(10*np.asarray(features))


def compare_waveforms(record, ref):
    rises = ref[1:, 0][np.diff(ref[:, 3]) > .5]
    if len(rises) < 6:
        return _answer("inconclusive", "reference_timing"), None, None
    periods = np.diff(rises)
    period = float(np.median(periods))
    if period <= 0 or np.mean(np.abs(periods/period-1) > .12) > .15:
        return _answer("inconclusive", "reference_timing"), None, None
    start = max(ref[0, 0], record[0, 0])
    end = min(ref[-1, 0], record[-1, 0])
    cycles = int(np.floor((end-start)/period+1e-8))
    ev = {"period_s": period, "baseline_cycles": 5}
    if abs(ref[0, 0]-record[0, 0]) > .1*period or cycles < 12:
        return _answer("inconclusive", "insufficient_cycles", ev), None, None
    if cycles > 3000:
        return _answer("inconclusive", "cycle_limit", ev), None, None
    if abs(record[-1, 0]-ref[-1, 0]) > period:
        return _answer("inconclusive", "insufficient_coverage", ev), None, None
    for a in [record, ref]:
        gaps = np.diff(a[:, 0])
        if np.quantile(gaps, .95) > period/8 or np.max(gaps) > period/2:
            return _answer("inconclusive", "insufficient_coverage", ev), None, None
    bins = int(np.floor((end-start)*BINS/period+1e-8))
    times = np.minimum(end, start+np.arange(bins+1)*period/BINS)
    if end-times[-1] > period*1e-7:
        times = np.r_[times, end]
    observed, healthy = bin_means(record, times), bin_means(ref, times)
    scale = np.r_[np.maximum(np.quantile(np.abs(healthy[:, :2]), .9, axis=0), 1e-8), 1.]
    delta = (observed-healthy)/scale
    n = ev["baseline_cycles"]*BINS
    initial = delta[:n]
    ev.update(peak_current_delta_A=float(np.max(abs(observed[:, 0]-healthy[:, 0]))),
              peak_voltage_delta_V=float(np.max(abs(observed[:, 1]-healthy[:, 1]))))
    # At low duty the pulse may occupy fewer than 15% of the bins. Verify
    # gate activity on the original samples as well as the binned differences.
    def prefix_rises(a):
        left, right = np.searchsorted(a[:, 0], [start, times[n]], side="left")
        return np.count_nonzero(np.diff(a[left:right, 3]) > .5)

    gate_counts = (prefix_rises(record), prefix_rises(ref))
    if (abs(gate_counts[0] - gate_counts[1]) > 1
            or np.any(np.quantile(abs(initial), .85, axis=0) > [.075, .075, .15])):
        return _answer("inconclusive", "baseline_mismatch", ev), None, None
    # Per-channel guards are relative to the healthy signal scale; the quiet
    # shared prefix raises them when measurement noise or time jitter is present.
    center, mask = deviation_mask(delta, initial)
    changes = np.flatnonzero(mask & (np.arange(len(mask)) >= n))
    # Used only as a domain guard for the optional calibration library.
    domain = np.r_[period, scale[:2], np.mean(healthy[:n, :], axis=0)]
    if not len(changes):
        answer = _answer("normal", "quiet", ev)
        answer["physical_features"] = physical_features(record, ref, period)
        return answer, None, domain
    index = int(changes[0])
    # Once a sustained change is confirmed, trace back its first resolvable
    # deviation. Loss of capacitance near regulation may build over many cycles.
    fine_floor = np.maximum([2e-5, 2e-5, .06], 12*np.quantile(abs(initial-center), .99, axis=0))
    fine = np.max(np.abs(delta-center)/fine_floor, axis=1) > 1.
    fine_run = np.convolve(fine.astype(int), np.ones(4,dtype=int), mode="full")[3:len(fine)+3] >= 3
    window = np.arange(max(n,index-12*BINS), index+1)
    earlier = window[fine[window] & fine_run[window]]
    if len(earlier):
        # A weak excursion that returned to baseline for a full switching
        # cycle belongs to an earlier event; do not assign its time to this one.
        connected = np.r_[earlier, index]
        breaks = np.flatnonzero(np.diff(connected) > BINS)
        index = int(connected[breaks[-1] + 1 if len(breaks) else 0])
    ev["time_resolution_s"] = period/BINS
    ev["post_event_cycles"] = (len(mask)-index)/BINS
    answer = _answer("abnormal", "change", ev, float(times[index]))
    answer["physical_features"] = physical_features(record, ref, period, float(times[index]), event_mask=mask[index:])
    signature = _features(delta-center, index, BINS)
    return answer, signature, domain


def _diagnose(dataset, mapping, reference, reference_mapping, *, trace=None):
    if not (mapping.pwm and reference_mapping.pwm):
        raise ValueError("请为两份波形都映射实际 PWM 门极列。")
    signal = extract(dataset, mapping)[0]
    healthy = extract(reference, reference_mapping)[0]
    answer, feature, domain = compare_waveforms(signal, healthy)
    if feature is None:
        if answer["status"] == "abnormal":
            answer["knowledge_scope"] = "insufficient"
        return answer
    library = _library()
    center = np.asarray(library["domain"])
    tolerance = np.maximum(abs(center)*.18, [center[0]*.02, .05, .1, .05, .1, .06])
    if not paired_domain(healthy, domain, center, tolerance):
        answer["knowledge_scope"] = "out_of_domain"
        return answer
    if np.any(abs(domain-center) > tolerance):
        answer["evidence"]["extended_reference_check"] = 1
    items = library["entries"]
    scale = np.asarray(library["feature_scale"])
    # Distances are waveform comparisons, not probabilities.
    distances = {}
    for entry in items:
        dist = float(np.sqrt(np.mean(((feature-entry["feature"])/scale)**2)))
        k = entry["code"]
        distances[k] = min(dist, distances.get(k, float("inf")))
    ranked = sorted(distances, key=distances.get)
    if not ranked:
        return answer
    best = distances[ranked[0]]
    answer["evidence"]["signature_distance"] = best
    if best > library["distance_limit"]:
        answer["knowledge_scope"] = "too_distant"
        return answer
    cutoff = min(library["distance_limit"], max(best*1.7, best+.20))
    if trace is not None:
        trace.update(distances=distances, cutoff=cutoff, limit=library["distance_limit"])
    matches = [k for k in ranked if distances[k] <= cutoff]
    # These two calibration faults both permanently clamp the measured T1
    # gate low. A high sample after one complete settling cycle contradicts
    # both. With a genuinely clamped gate the four channels cannot split them.
    gate_loss = ("gate_drive_loss", "gate_source_damage")
    if any(code in matches for code in gate_loss):
        period = answer["evidence"]["period_s"]
        inspection = answer["event_time_s"] + np.array([1, 20]) * period
        first, last = np.searchsorted(signal[:, 0], inspection)
        if np.any(signal[first:last, 3] > .5):
            matches = [code for code in matches if code not in gate_loss]
        else:
            matches.extend(code for code in gate_loss if code not in matches)
    matches = refine(signal, matches, answer["evidence"], answer["event_time_s"], reference=healthy)
    if not any(code in matches for code in gate_loss):
        # A closed-loop transient can look like a change in shunt current.
        # Recheck inductive signatures anywhere inside the existing library
        # limit, subject to the independent phase, ramp and port checks.
        secondary = {code for code in ("core_damage", "shorted_turns")
                     if distances.get(code, np.inf) <= library["distance_limit"]}
        if distances.get("output_load_step", np.inf) <= library["distance_limit"]*.60:
            secondary.add("output_load_step")
        matches = discriminate(signal, healthy, matches, answer["evidence"], answer["event_time_s"],
                               secondary=secondary, trace=trace)
    answer["candidates"] = matches
    answer["interpretation"] = ("operating_change" if matches == ["output_load_step"] else
                                "fault_candidate" if len(matches) == 1 else "ambiguous")
    return answer


def diagnose(dataset, mapping, reference, reference_mapping, *, include_trace=False, comparison_v2=False):
    from .knowledge_base.faults import enrich_diagnosis
    trace = {} if include_trace else None
    result = enrich_diagnosis(_diagnose(dataset, mapping, reference, reference_mapping, trace=trace))
    if comparison_v2:
        from .fault_v2 import measure
        indicators = {}
        if result.get("candidates"):
            try:
                indicators = measure(extract(dataset, mapping)[0], extract(reference, reference_mapping)[0], result)
            except (ValueError, ArithmeticError, np.linalg.LinAlgError):
                # An unavailable optional measurement cannot erase a waveform decision.
                indicators = {}
        result["_v2_indicators"] = indicators
    if include_trace:
        result["_agent_trace"] = trace
    return result
