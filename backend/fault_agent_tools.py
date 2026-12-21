"""Read-only tools for one paired diagnosis. Only bounded summaries leave the process."""
import csv
import json
import math
from functools import cached_property, lru_cache
from numbers import Real

import numpy as np

from .data import extract
from .fault_discrimination import _in_phase, _plateaus, _port
from .fault_features import BINS, _window, bin_means
from .knowledge_base.faults import CALIBRATION, DOC_IDS, HERE, PROFILES, SCOPE


_PROFILES = {p["fault_id"]: p for p in PROFILES}
_CHECKS = ("port_fit", "switching", "transient")
_LOOKUPS = {
    "lookup_fault": "Read mechanisms, supporting and conflicting evidence, alternatives and verification by fault ID.",
    "lookup_manual": "Read bundled component-family manual notes by fault ID. Coverage: capacitor, inductor, load.",
    "lookup_history": "Read archived simulation and calibration metrics by fault ID. These are not live measurements.",
}
_MAX_CHARS = 5000


def _tool(name, description, parameter, schema):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": {parameter: schema},
                       "required": [parameter], "additionalProperties": False}}}


TOOLS = [
    _tool(name, description, "fault_ids", {
        "type": "array", "minItems": 1, "maxItems": 4, "uniqueItems": True,
        "items": {"type": "string", "enum": list(_PROFILES)}})
    for name, description in _LOOKUPS.items()
] + [_tool("measure_waveform",
          "Recompute from this healthy A / observed B pair. port_fit: early and tail terminal R,C,G fits. "
          "switching: two windows of on/off slopes, curvature and fundamental phase. "
          "transient: mean shifts and ripple in successive post-event windows.",
          "check", {"type": "string", "enum": list(_CHECKS)})]


def _faults(ids):
    keys = ("fault_id", "component", "name", "name_en", "mechanism", "support",
            "contradiction", "alternatives", "verify", "metrics")
    cards = [dict(id=DOC_IDS[_PROFILES[i]["code"]], **{k: _PROFILES[i][k] for k in keys}) for i in ids]
    return dict(status="ok", source_ids=[c["id"] for c in cards], fault_ids=ids, cards=cards, scope=SCOPE)


@lru_cache(maxsize=1)
def _manual_index():
    # The regular knowledge search also includes locally imported/private PDFs.
    # Deliberately read only the bundled public overviews, even with an archive configured.
    with (HERE / "manual_references.csv").open(encoding="utf-8-sig", newline="") as stream:
        return {row["id"]: {k: row[k] for k in ("id", "title", "locator", "content")}
                for row in csv.DictReader(stream) if row["kind"] == "overview"}


def _manuals(ids):
    by_component = {"capacitor": ("manual-01", "manual-04"), "inductor": ("manual-07", "manual-08"),
                    "load": ("manual-12",)}
    index = _manual_index()
    docs, by_fault = {}, {}
    for i in ids:
        keys = by_component.get(_PROFILES[i]["component"], ())
        found = {k: index[k] for k in keys if k in index}
        if found:
            docs.update(found)
            by_fault[i] = list(found)
    return dict(status="ok" if docs else "unavailable", source_ids=list(docs), fault_ids=list(by_fault),
                manual_ids_by_fault=by_fault, missing_fault_ids=[i for i in ids if i not in by_fault],
                manuals=list(docs.values()),
                scope="Family references only. Applicability to installed parts is unknown.")


def _history(ids):
    cases = []
    for i in ids:
        profile = _PROFILES[i]
        code = profile["code"]
        fields = ["injected_us", "detected_us", *profile["metrics"]]

        def metrics(row):
            return {key: row[key] for key in fields if key in row}

        archive = CALIBRATION["history"].get("archive/" + code, [])
        # An initial parameter shift and an abrupt injection have different meanings.
        cases.append(dict(id="history." + i, fault_id=i,
                          calibration=[metrics(r) for r in CALIBRATION["records"][code][:2]],
                          archive=[dict(metrics(r), pre_start=r["injected_us"] is None) for r in archive[:1]]))
    return dict(status="ok", source_ids=[c["id"] for c in cases], fault_ids=ids, cases=cases, scope=SCOPE)


def _port_fit(records, start, end, event, period):
    """Use the same gates and window definitions as the terminal-model discriminator."""
    n = int(np.floor((end-start)*BINS/period+1e-8))
    k = round((event-start)*BINS/period)
    if (k < 12*BINS or n-k < 20*BINS or
            any(np.max(np.diff(a[:, 0])) > period/30 for a in records)):
        return None
    grid = np.minimum(end, start+np.arange(n+1)*period/BINS)
    a, b = (bin_means(record, grid) for record in records)
    base, before = (_port(x[BINS:12*BINS], period) for x in (a, b))
    if not base or not before or not (
        .85 < before.resistance/base.resistance < 1.15 and
        .88 < before.capacitance/base.capacitance < 1.12 and
        .8 < before.conductance/base.conductance < 1.2
    ):
        return None

    def paired(ref, test):
        def values(p):
            return dict(r_ohm=p.resistance, c_uF=p.capacitance, g_S=p.conductance)
        if ref and test:
            return dict(reference=values(ref), observed=values(test),
                        port_r_ratio=test.resistance/ref.resistance,
                        port_c_ratio=test.capacitance/ref.capacitance,
                        port_g_change=test.conductance/ref.conductance-1)

    early = paired(base, _port(b[k+BINS:k+12*BINS], period))
    j = max(k+3*BINS, n-32*BINS)
    tail = paired(_port(a[j:], period), _port(b[j:], period))
    if early or tail:
        return dict(early=early, tail=tail, tail_cycles=(n-j)/BINS,
                    scope="Effective terminal fits. Early B event+1:12 cycles vs A startup 1:12. "
                          "Tail aligned A/B. Windows may overlap. R,C ratios B/A, G change B/A minus 1.")


def _switching(records, event, period, end):
    result = {}
    for key, first, last in (("early", 2, 10), ("late", 11, 19)):
        if event+last*period > end:
            continue
        a, b = (_plateaus(r, event+first*period, event+last*period, period) for r in records)
        if not a or not b or not (a[0] > 0 > a[1] and .18 < a[0]-a[1] < .60):
            continue

        def values(x):
            return dict(on_slope_A_per_us=x[0], off_slope_A_per_us=x[1], on_slope_decay=x[2])

        result[key] = dict(reference=values(a), observed=values(b),
                           slope_contrast_ratio=(b[0]-b[1])/(a[0]-a[1]),
                           on_slope_decay_delta=None if None in (a[2], b[2]) else b[2]-a[2])
    if result:
        a, b = (_in_phase(r, event, period) for r in records)
        result["in_phase_delta"] = None if None in (a, b) else b-a
        result["scope"] = ("Event+2:10 and +11:19 cycles. Contrast is (high-low slopes) B/A. "
                           "Decay and fundamental PWM/current phase cosine deltas are B−A, not loss estimates.")
        return result


def _transient(records, event, period, end):
    a, b = records
    keys = ("current_mean_A", "voltage_mean_V", "current_ripple_A", "voltage_ripple_V", "duty_pct")
    windows = []
    for first, last in ((0, 1), (1, 2), (2, 5), (5, 10)):
        if event+last*period > end:
            break
        data = _window(b, a, event+first*period, event+last*period, period)
        if data:
            windows.append(dict(cycles_after_event=[first, last],
                                **{side: {k: data[side][k] for k in keys}
                                   for side in ("reference", "observed", "delta")}))
    if windows:
        return dict(windows=windows, scope="Cycle offsets [start,end). Ripple is 5–95%. Delta is B−A.")


class FaultAgentTools:
    """Request-local data. Extract mapped signals lazily, never expose raw points or headers."""

    def __init__(self, dataset, mapping, reference, reference_mapping, diagnosis):
        self._pair = ((reference, reference_mapping), (dataset, mapping))
        self._diagnosis = diagnosis

    @cached_property
    def _records(self):
        return tuple(extract(data, mapping)[0] for data, mapping in self._pair)

    def _measure(self, check):
        d = self._diagnosis
        if (d.get("status") != "abnormal" or d.get("knowledge_scope") not in (None, "matched", "ambiguous")
                or not all(data is not None and m is not None and m.pwm for data, m in self._pair)):
            return None
        event, period = d.get("event_time_s"), (d.get("evidence") or {}).get("period_s")
        if not all(isinstance(v, Real) and not isinstance(v, bool) and math.isfinite(v) for v in (event, period)):
            return None
        if period <= 0:
            return None
        a, b = self._records
        start, end = max(a[0, 0], b[0, 0]), min(a[-1, 0], b[-1, 0])
        if not (start <= event < end and 0 < (end-start)/period < 3001):
            return None
        if check == "port_fit":
            return _port_fit(self._records, start, end, event, period)
        if check == "switching":
            return _switching(self._records, event, period, end)
        return _transient(self._records, event, period, end)

    def call(self, name, arguments):
        """Allow only the four declared schemas. Avoid echoing free text or exception details."""
        invalid = dict(status="invalid", source_ids=[])
        unavailable = dict(status="unavailable", source_ids=[])
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return invalid
        try:
            if name == "measure_waveform":
                check = arguments.get("check")
                if set(arguments) != {"check"} or check not in _CHECKS:
                    return invalid
                with np.errstate(divide="raise", over="raise", invalid="raise"):
                    data = self._measure(check)
                if not data:
                    return unavailable
                result = dict(status="ok", source_ids=["measure." + check], check=check, **data)
            elif name in _LOOKUPS:
                ids = arguments.get("fault_ids")
                if (set(arguments) != {"fault_ids"} or not isinstance(ids, list) or not 1 <= len(ids) <= 4
                        or any(not isinstance(i, str) or i not in _PROFILES for i in ids)
                        or len(set(ids)) != len(ids)):
                    return invalid
                result = {"lookup_fault": _faults, "lookup_history": _history, "lookup_manual": _manuals}[name](ids)
            else:
                return invalid
            if len(json.dumps(result, ensure_ascii=False, allow_nan=False)) > _MAX_CHARS:
                return unavailable
            return result
        except (ArithmeticError, OSError, ValueError, np.linalg.LinAlgError, csv.Error):
            return unavailable
