"""Attach user-provided references to a validated result for this request only."""
import math
from types import SimpleNamespace

from .convergence import assess_result
from .full_stage import PARTS, unobservable_keys
from .parasitics import estimated_resistances


def parameter_statuses(options, diagnostics):
    """Resolve fitted, fixed and inactive branches consistently for comparisons and PDFs."""
    diagnostics = diagnostics or {}
    if options.get("mode") == "LC_RL_RC":
        recorded = (diagnostics.get("parasitics") or {}).get("estimated") or {}
        defaults = estimated_resistances(SimpleNamespace(**options))
        parts = (("rL_ohm", "inductor_resistance_ohm"), ("rC_ohm", "capacitor_esr_ohm"))
        return {key: "estimate" if recorded.get(key, default) else "ignored" if options.get(field) == 0 else "fixed"
                for (key, field), default in zip(parts, defaults)}
    if options.get("mode") != "FULL_STAGE":
        return {}
    recorded = diagnostics.get("parameter_status") or {}
    unavailable = set(unobservable_keys(options)).union(diagnostics.get("unobservable_parameters") or [])
    weak = diagnostics.get("weak_parameters") or []
    statuses = {}
    for key, field, _, _ in PARTS:
        status, value = recorded.get(key), options.get(field)
        if status == "ignored" or value == 0:
            statuses[key] = "ignored"
        elif status == "fixed" or value is not None:
            statuses[key] = "fixed"
        elif status == "unobservable" or key in unavailable:
            statuses[key] = "unobservable"
        else:
            statuses[key] = "weak" if key in weak else "estimate"
    return statuses


def compare_parameters(parameters, truth, options, diagnostics, load_estimated):
    if truth is None:
        return None
    references = truth.references()
    mode = options.get("mode")
    truth.check_mode(mode, options.get("include_parasitics"))
    eligible = {key for key, status in parameter_statuses(options, diagnostics).items()
                if status in ("estimate", "weak")}
    if mode != "FULL_STAGE":
        eligible.update(("L_H", "C_F"))
        if mode != "LC_RL_RC" and options.get("include_parasitics") and load_estimated:
            eligible.add("R_ohm")
    references = {key: value for key, value in references.items()
                  if key in eligible and parameters.get(key) is not None}
    if not references:
        return None
    errors = {key.split("_")[0]: abs(parameters[key]/value - 1)*100 if value else None
              for key, value in references.items()}
    if any(not math.isfinite(v) for v in errors.values() if v is not None):
        raise ValueError("参数相对误差超出可计算范围，请检查真实值及单位。")
    return {"ground_truth": references, "relative_error_pct": errors, "source": "user_provided"}


def with_ground_truth(result, truth):
    diagnostics = result.get("diagnostics") or {}
    comparison = compare_parameters(result.get("parameters", {}), truth, result.get("options") or {},
                                    diagnostics, result.get("R_estimated", False))
    saved_assessment = result.get("assessment")
    previous = saved_assessment.get("parameter_accuracy") if isinstance(saved_assessment, dict) else None
    if not (comparison or result.get("parameter_comparison") or result.get("parameter_error")
            or (isinstance(previous, dict) and previous.get("status") == "compared")):
        return result
    # Some archived runs omit metrics or contain null NRMSE and PANN diagnostics.
    # Leave missing observations unknown without modifying the stored snapshot.
    metrics = {key: value for key, value in (result.get("metrics") or {}).items() if value is not None}
    assessment = assess_result(metrics, {**diagnostics, "pann": diagnostics.get("pann") or {}}, result.get("method"))
    if comparison is None:
        return {**result, "parameter_comparison": None, "parameter_error": None,
                "parameter_error_note": "尚无适用的参数真值对照。", "assessment": assessment}
    assessment["parameter_accuracy"] = {"status": "compared", **comparison}
    return {**result, "parameter_comparison": comparison, "parameter_error": comparison,
            "parameter_error_note": "已对照用户提供的参数真值。真值未参与训练，真值为零时相对误差无定义。",
            "assessment": assessment}
