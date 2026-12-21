"""Bind an explicitly selected A/B comparison to this session's fitted records.

Browser-side values identify the selection only. The numerical inputs to V2
are always taken from completed server jobs, never from client-supplied fits.
"""

from math import isclose, isfinite

from .comparison import DeviceComparison
from .fault_agent_evidence import PANN_UNITS
from .fault_agent_pann import _wave
from .full_stage import PARTS
from .parameter_comparison import parameter_statuses


_KEYS = tuple(key for key, *_ in PARTS)
# These warnings can coexist with a valid V2 replay. They are not evidence of
# convergence or parameter accuracy. Weak directions cannot vote downstream.
_ADVISORY = {"condition_number", "weak_circuit_parameters", "pann_insufficient_history"}


def _finite(value):
    return type(value) in (float, int) and isfinite(value)


def _nrmse(metrics):
    return {"iL": metrics["current_nrmse_pct"], "vo": metrics["voltage_nrmse_pct"]}


def _matches(result, run, rows, side):
    """Resolve a selected, unrounded display snapshot to a specific job."""
    opts = result["options"]
    if (result.get("method") != "pann" or opts.get("method") != "pann"
            or opts.get("pwm_source") != "measured" or opts.get("mode") != "FULL_STAGE"):
        return False
    diag = result["diagnostics"]
    train = diag["pann"]
    if (run.train_end_s != result["train_end_s"] or run.quality != result["quality"]
            or run.review_reasons != [r["code"] for r in result["review_reasons"]]
            or run.pann_completed_epochs != train["completed_epochs"]
            or run.pann_stop_reason != train["stop_reason"]
            or run.current_nrmse_pct != result["metrics"]["current_nrmse_pct"]
            or run.voltage_nrmse_pct != result["metrics"]["voltage_nrmse_pct"]):
        return False
    statuses = parameter_statuses(opts, diag)
    for key, row in rows.items():
        if key == "R_ohm":
            expected = "fixed"
            units = {"Ω": 1., "ohm": 1.}
        else:
            expected = "estimated" if statuses[key] == "estimate" else statuses[key]
            units = PANN_UNITS[key]
        status, value = (row.statusA, row.a) if side == "A" else (row.statusB, row.b)
        scale = units.get(row.unit.replace("μ", "µ"))
        if (status != expected or value is None or scale is None
                or not isclose(value * scale, result["parameters"][key], rel_tol=1e-12)):
            return False
    return True


def _extract(result, event):
    """Apply the joint seven-parameter fit gates before emitting SI quantities."""
    diag, opts = result["diagnostics"], result["options"]
    train = diag["pann"]
    start, split, end = (result[k] for k in ("train_start_s", "train_end_s", "validation_end_s"))
    actual = train["training_end_s"]
    if not all(_finite(t) for t in (start, split, end, actual)) or not start < split < end:
        return None, "review_only"
    if train.get("fault_window") or (event is not None and min(split, actual) <= event):
        return None, "pre_event_only"
    if not isclose(actual, split, rel_tol=1e-12, abs_tol=1e-14):
        return None, "review_only"
    if (tuple(train["trainable_parameters"]) != _KEYS
            or any(v not in ("estimate", "weak") for v in parameter_statuses(opts, diag).values())
            or any(diag["parameter_status"].get(k) != "estimate" for k in _KEYS)):
        return None, "model_mismatch"
    params = {k: result["parameters"][k] for k in _KEYS}
    weak = diag["weak_parameters"]
    epochs, updates = train["completed_epochs"], train["accepted_updates"]
    training, holdout = _nrmse(result["training_metrics"]), _nrmse(result["metrics"])
    reasons = {r["code"] for r in result["review_reasons"]}
    if (not isinstance(weak, list) or not set(weak).issubset(_KEYS)
            or not all(_finite(v) and v > 0 for v in params.values())
            or type(epochs) is not int or type(updates) is not int or not 0 < updates <= epochs
            or train["stop_reason"] not in ("epoch_budget", "numerical_stationarity")
            or diag["parameter_at_bound"] is not False or train["parameter_at_bound"] is not False
            or not all(_finite(x) and 0 <= x <= 5 for x in (*training.values(), *holdout.values()))
            or not reasons.issubset(_ADVISORY)
            or result["quality"] != ("需复核" if reasons else "模型内拟合一致")):
        return None, "review_only"
    return dict(valid=True, method="pann", mode="FULL_STAGE", parameters=params,
                accepted_updates=updates, completed_epochs=epochs, at_bound=False,
                weak_parameters=list(weak), train_nrmse_pct=training, holdout_nrmse_pct=holdout,
                window_s=[start, split, end]), None


def _comparable(a, b):
    oa, ob = a["options"], b["options"]
    if any(not _finite(oa[k]) or not _finite(ob[k]) or oa[k] <= 0 or oa[k] != ob[k]
           for k in ("vin", "frequency_hz", "resistance_ohm")):
        return False
    if any(oa.get(k) != ob.get(k) for k in ("controller", "train_fraction", "start_s", "end_s")):
        return False
    # Adaptive sampling can place the first sample after the split on slightly
    # different time grids. Allow up to one cycle/30, the detector sampling cap.
    tolerance = 1 / (30 * oa["frequency_hz"])
    return all(abs(a[k]-b[k]) <= tolerance for k in ("train_start_s", "train_end_s", "validation_end_s"))


def match_fits(dataset, mapping, reference, reference_mapping, diagnosis, *, saved_pair=None, results=()):
    """Return (B fit, A fit, None) or (None, None, reason) for safe waveform fallback.

    results must contain only completed jobs from the authenticated session.
    No selection, stale browser-only records or invalid optional data do not
    authorize selecting some other (possibly better fitting) job.
    """
    if saved_pair is None:
        return None, None, "no_pair"
    try:
        pair = DeviceComparison.model_validate_json(saved_pair, strict=True)
        waves = (_wave("A", reference, reference_mapping), _wave("B", dataset, mapping))
        if (not pair.assessment.reference_healthy or not pair.sources_match()
                or any(not w.signals[3] or not w.matches_source(actual) or w.model_reference
                       for w, actual in zip(pair.waves, waves))):
            return None, None, "file_or_mapping_mismatch"
        if any(r.method != "pann" or r.pwm_source != "measured" for r in pair.runs):
            return None, None, "not_a_pann_pair"
        if any(r.mode != "FULL_STAGE" for r in pair.runs):
            return None, None, "model_mismatch"
        if any(r.pann_fit_end_s is not None or "pann_fault_window" in r.review_reasons for r in pair.runs):
            return None, None, "pre_event_only"

        rows = {p.key: p for p in pair.parameters}
        if len(rows) != len(pair.parameters) or set(rows) - {"R_ohm"} != set(_KEYS):
            return None, None, "unverified_pair"
        jobs = list(results)
        selected, fits = [], []
        for side, source, run, event in zip(("A", "B"), (reference_mapping, mapping), pair.runs,
                                            (None, diagnosis.get("event_time_s"))):
            columns = source.model_dump()
            match = next((r for r in jobs if isinstance(r, dict) and r.get("file_sha256") == run.sha256
                          and r.get("mapping") == columns and _matches(r, run, rows, side)), None)
            if match is None:
                return None, None, "unverified_pair"
            fit, reason = _extract(match, event)
            if reason:
                return None, None, reason
            selected.append(match)
            fits.append(fit)
        if not _comparable(*selected):
            return None, None, "condition_mismatch"
        return fits[1], fits[0], None
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError, IndexError):
        return None, None, "review_only"
