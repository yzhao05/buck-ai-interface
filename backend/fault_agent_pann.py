"""Attach existing measured-PWM fits to the exact A/B records being diagnosed."""
from .comparison import DeviceComparison, Run, Wave
from .fault_agent_evidence import PANN_UNITS
from .fault_review import pann_check
from .parameter_comparison import parameter_statuses


_SIGNALS = ("time", "current", "voltage", "pwm", "time_unit", "current_unit", "voltage_unit")
_MODES = ("LC", "LCR", "LC_RL_RC", "FULL_STAGE")


def _wave(side, dataset, mapping):
    return Wave(id=side, filename="", sha256=dataset.sha256,
                signals=[getattr(mapping, key) for key in _SIGNALS])


def _estimates(result):
    opts, diag = result["options"], result.get("diagnostics") or {}
    statuses = parameter_statuses(opts, diag)
    if opts["mode"] != "FULL_STAGE":
        statuses.update(L_H="estimate", C_F="estimate")
    return {key: result["parameters"][key] for key in PANN_UNITS
            if statuses.get(key) == "estimate" and result["parameters"].get(key) is not None}


def _run(wave, result):
    metrics = result.get("metrics") or {}
    training = (result.get("diagnostics") or {}).get("pann") or {}
    window = training.get("fault_window")
    ends = [end for end in (result.get("train_end_s"), training.get("training_end_s")) if end is not None]
    reasons = ["review"] if result.get("review_reasons") else []
    if window:
        reasons.append("pann_fault_window")
    return Run(id=wave.id, filename="", sha256=wave.sha256, signals=wave.signals, method="pann",
               mode=result["options"]["mode"], pwm_source="measured", quality=result.get("quality"),
               current_nrmse_pct=metrics.get("current_nrmse_pct"), voltage_nrmse_pct=metrics.get("voltage_nrmse_pct"),
               review_reasons=reasons, train_end_s=min(ends, default=None),
               pann_stop_reason=training.get("stop_reason"),
               pann_completed_epochs=training.get("completed_epochs"),
               pann_fit_end_s=window.get("fit_end_s") if window else None)


def _from_jobs(waves, results):
    """First complete same-mode pair in newest-first order. Never select by fit quality."""
    seen = ({}, {})
    mappings = [dict(zip(_SIGNALS, wave.signals)) for wave in waves]
    for result in results:
        if not isinstance(result, dict):
            continue
        opts = result.get("options")
        if (not isinstance(opts, dict) or opts.get("method") != "pann" or opts.get("pwm_source") != "measured"
                or opts.get("mode") not in _MODES or result.get("method", "pann") != "pann"):
            continue
        mode = opts["mode"]
        for side, wave in enumerate(waves):
            if result.get("file_sha256") != wave.sha256 or result.get("mapping") != mappings[side]:
                continue
            seen[side].setdefault(mode, result)
            if mode in seen[1-side]:
                records = [s[mode] for s in seen]
                runs = [_run(w, r) for w, r in zip(waves, records)]
                a, b = map(_estimates, records)
                parameters = [dict(key=k, label=k, unit=k.split("_")[-1], a=a[k], b=b[k],
                                   statusA="estimated", statusB="estimated") for k in a if k in b]
                return DeviceComparison(workspace=dict(id="", name=""), waves=waves, runs=runs,
                                        assessment=dict(reference_healthy=True), parameters=parameters), None
            break
    return None, "model_mismatch" if all(seen) else None


def _validate(pair, waves, event):
    if (not pair.assessment.reference_healthy or not pair.sources_match()
            or any(w.model_reference or not w.matches_source(actual) for w, actual in zip(pair.waves, waves))):
        return "file_or_mapping_mismatch"
    if any(r.method != "pann" or r.pwm_source != "measured" for r in pair.runs):
        return "not_a_pann_pair"
    a, b = pair.runs
    if a.mode not in _MODES or a.mode != b.mode:
        return "model_mismatch"
    if any(r.pann_fit_end_s is not None or "pann_fault_window" in r.review_reasons for r in pair.runs):
        return "pre_event_only"
    if event is not None:
        if b.train_end_s is None:
            return "review_only"
        if b.train_end_s <= event:
            return "pre_event_only"
    if any(r.pann_completed_epochs == 0 or r.pann_stop_reason == "time_budget" or any(
            value is not None and value < 0 for value in (r.current_nrmse_pct, r.voltage_nrmse_pct))
           for r in pair.runs):
        return "review_only"
    status = pann_check(pair)["status"]
    return None if status == "matched_estimates" else status


def match_pair(dataset, mapping, reference, reference_mapping, diagnosis, *, saved_pair=None, results=()):
    """Return an optional DeviceComparison and an exclusion reason for the evidence packet.

    The caller supplies only this session's completed results. A selected local
    pair takes precedence, including when it fails the checks. Its hashes and
    mappings bind it to these waves, but do not authenticate browser-side fits.
    """
    try:
        waves = [_wave("A", reference, reference_mapping), _wave("B", dataset, mapping)]
        if any(not w.sha256 or not w.signals[3] for w in waves):
            return None, "file_or_mapping_mismatch"
        if saved_pair is not None:
            pair = DeviceComparison.model_validate_json(saved_pair, strict=True)
        else:
            pair, status = _from_jobs(waves, results)
            if pair is None:
                return None, status
        status = _validate(pair, waves, diagnosis.get("event_time_s"))
        if status:
            return None, status
        return pair, None
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
        # Malformed optional history must not disable the waveform decision.
        return None, "review_only"
