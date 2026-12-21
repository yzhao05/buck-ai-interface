"""Compact, citable facts from a server-computed paired Buck diagnosis."""
from collections import Counter
from math import isfinite
from numbers import Real

from .comparison import DeviceComparison, WindowMetrics
from .fault_review import pann_check
from .knowledge_base.faults import BY_CODE


# Only these detector keys are numerical evidence. Never serialize the raw
# diagnosis, CSV metadata, manual assessment, free text or knowledge cards.
DETECTOR_METRICS = (
    "period_s", "baseline_cycles", "post_event_cycles", "time_resolution_s",
    "peak_current_delta_A", "peak_voltage_delta_V", "signature_distance",
    "extended_reference_check", "candidates_before_physics", "secondary_template_check",
    "recovered_episodes", "reference_load_ohm", "open_cycle_fraction", "voltage_ripple_V",
    "current_ripple_A", "off_current_A", "slope_contrast_ratio", "off_slope_normalized",
    "current_activity_ratio", "on_slope_decay_delta", "late_slope_contrast_ratio",
    "late_on_slope_decay_delta", "in_phase_delta", "port_r_ratio", "port_c_ratio",
    "early_port_c_ratio", "port_g_change", "shunt_current_A", "voltage_step_ratio",
)
# Parameter keys are SI. A DeviceComparison may already have been scaled
# for display by comparison-view.js, whereas backend fits are in SI.
PANN_UNITS = {
    "L_H": {"H": 1., "µH": 1e-6}, "C_F": {"F": 1., "µF": 1e-6},
    "Cw_F": {"F": 1., "pF": 1e-12}, "ESL_H": {"H": 1., "nH": 1e-9},
    **{k: {"Ω": 1., "ohm": 1.} for k in ("rL_ohm", "rC_ohm", "Ron_ohm")},
}


def _number(value):
    if not isinstance(value, Real) or isinstance(value, bool) or abs(value) > 1e30 or not isfinite(value):
        return None
    return float(f"{value:.9g}")


def _copy(metrics, source, keys, prefix=""):
    for key in keys:
        value = _number(source.get(key))
        if value is not None:
            metrics[prefix + key] = value


def _windows(metrics, features):
    for name in ("before", "after", "tail"):
        window = features.get(name)
        if not window:
            continue
        _copy(metrics, window, ("start_s", "end_s", "cycles"), name + ".")
        for key in WindowMetrics.model_fields:
            a, b, delta = (_number(window.get(side, {}).get(key))
                           for side in ("reference", "observed", "delta"))
            if a is not None or b is not None:
                metrics[f"{name}.{key}"] = dict(A=a, B=b, delta=delta if None not in (a, b) else None)
    recovery = features.get("recovery") or {}
    _copy(metrics, recovery, ("abnormal_cycles", "recovery_count", "observed_cycles",
                              "first_recovery_s"), "recovery.")
    return _enum(recovery, "status", ("persistent", "recovered", "insufficient_data", "no_event"))


def _pann(metrics, pair):
    if pair is None:
        return "no_pair"
    check = pann_check(pair)
    if check["status"] != "matched_estimates":
        # In particular, withhold even the percentages of review-only fits.
        return check["status"]
    mode = pair.runs[0].mode
    allowed = {"L_H", "C_F"}
    if mode == "LC_RL_RC":
        allowed.update(("rL_ohm", "rC_ohm"))
    elif mode == "FULL_STAGE":
        allowed.update(PANN_UNITS)
    counts = Counter(p.key for p in pair.parameters)
    accepted = 0
    for p in pair.parameters:
        if p.key not in check["change_pct"] or counts[p.key] != 1 or p.key not in allowed:
            continue
        factor = PANN_UNITS[p.key].get(p.unit.replace("μ", "µ"))
        if factor is None:
            continue
        a, b = _number(p.a * factor), _number(p.b * factor)
        if a and b:
            metrics[f"pann.{p.key}"] = dict(A=a, B=b, change_pct=check["change_pct"][p.key])
            accepted += 1
    if not accepted:
        return "no_estimates"
    return "matched_estimates" if accepted == len(PANN_UNITS) else "partial_estimates"


def _enum(source, key, choices):
    value = source.get(key)
    return value if value in choices else None


def build_evidence(diagnosis: dict, pair: DeviceComparison | None = None, *,
                   distances: dict[str, float] | None = None) -> dict:
    """Use a server diagnosis, and optionally validated A/B runs for this same pair.

    Keys in metrics are stable evidence references. Missing observations stay
    absent or null, including slopes when no valid gate plateau was measured.
    """
    status = _enum(diagnosis, "status", ("normal", "abnormal", "inconclusive"))
    reason = _enum(diagnosis, "reason", ("change", "quiet", "reference_timing", "insufficient_cycles",
                                        "cycle_limit", "insufficient_coverage", "baseline_mismatch"))
    interpretation = _enum(diagnosis, "interpretation", ("baseline_match", "ambiguous", "insufficient",
                                                        "fault_candidate", "operating_change"))
    scope = _enum(diagnosis, "knowledge_scope", ("quiet", "insufficient", "matched", "ambiguous",
                                                "out_of_domain", "too_distant"))
    metrics = {}
    _copy(metrics, diagnosis, ("event_time_s",))
    _copy(metrics, diagnosis.get("evidence") or {}, DETECTOR_METRICS)
    recovery = _windows(metrics, diagnosis.get("physical_features") or {})
    candidates = []
    if status == "abnormal" and diagnosis.get("knowledge_scope") in (None, "matched", "ambiguous"):
        codes = dict.fromkeys(c for c in diagnosis.get("candidates", ()) if isinstance(c, str) and c in BY_CODE)
        candidates = [dict(code=c, fault_id=BY_CODE[c]["fault_id"]) for c in codes]
        for code, profile in BY_CODE.items():
            value = _number((distances or {}).get(code))
            if value is not None and value >= 0:
                metrics["distance." + profile["fault_id"]] = value
    pann_status = _pann(metrics, pair)
    return dict(status=status, reason=reason, interpretation=interpretation, knowledge_scope=scope,
                candidates=candidates, recovery_status=recovery, pann_status=pann_status,
                units={
                    "suffix": "_s seconds, _A amperes, _V volts, _A_per_us A/µs, _ohm Ω, _H H, _F F, _pct %",
                    "pair": "A healthy, B test, delta B−A, change_pct 100×(B/A−1). Null or absent means unavailable.",
                    "wave": "pp raw cycle peak-to-peak, ripple 5–95% cycle range. Recovery time relative to event.",
                    "distance": "Dimensionless template distance. Lower is closer. signature_distance is the minimum before physical checks.",
                }, metrics=metrics)
