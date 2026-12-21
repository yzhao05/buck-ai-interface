"""Read-only preparation of A/B evidence for a user-requested Harness explanation."""
from math import isfinite

from .knowledge_base.faults import DOC_IDS

# Contrast documents are comparisons, never extra predictions.
CONTRAST = {
    "capacitor_leakage": "output_load_step", "output_load_step": "capacitor_leakage",
    "capacitor_open": "intermittent_contact", "intermittent_contact": "capacitor_open",
    "capacitance_loss": "capacitor_esr", "capacitor_esr": "capacitance_loss",
    "winding_open": "diode_open", "diode_open": "winding_open",
    "shorted_turns": "core_damage", "core_damage": "shorted_turns",
    "mosfet_open": "diode_short", "diode_short": "mosfet_open",
    "capacitor_short": "diode_short", "mosfet_short": "diode_short",
}

PROMPT = """
This comparison includes a paired waveform check. Use the server's fault_review and retrieved case notes.
Explain the observed event, then each candidate's supporting and contradictory evidence and the closest alternative.
Use actual A/B units and separate raw peak-to-peak from 5–95% ripple. A plateau ratio is not an ESR estimate.
When present, slope_contrast_ratio is the B/A ratio of high-minus-low current slopes. on_slope_decay_delta
compares ramp flattening with the healthy record. port_r_ratio and port_c_ratio are B/A terminal fits.
late_on_slope_decay_delta checks a separate window. in_phase_delta measures relative PWM/current
fundamental alignment, not power loss. Compare early_port_c_ratio with the tail before inferring a
capacitance change. open_cycle_fraction checks both plateau and ripple ratios against reference_load_ohm.
port_g_change is a fractional change. voltage_step_ratio compares prompt drop to a matched external shunt.
These are comparative waveform features, not independent PANN estimates or verified component values.
Whole-waveform recovery and local capacitor-path returns are different. Do not infer damage from a load step.
Use PANN parameter changes only when permitted by pann_check. A pre-event fit does not describe the fault.
Review flags, weak parameters and a topology change limit interpretation even if replay error is small.
Calibration examples and related manuals are context, never measurements on this pair or universal limits.
Use the case names in the local notes. F13 (Low MOSFET Vgs) is a possible symptom during intended turn-on.
Binary gate PWM does not measure Vgs. It cannot confirm a gate-source short or identify a failed driver.
Cite the relevant case IDs as [kb:ID]. Look up supporting formulas or manuals by related_ids as needed.
Numerical steady-state formulas cannot validate a switching transient. No hardware operation is authorized.
For a quiet trace state the observed window. When evidence is insufficient, outside calibration, ambiguous or
contradictory, retain uncertainty and suggest a specific one-factor simulation or data check and the expected
discriminating outcome. Do not turn a distance into a probability, infer a label from filenames, diagnose from
an alternative document, claim a proposed check ran or split equivalent gate cases.
"""


def pann_check(pair):
    if len(pair.runs) != 2 or not all(pair.runs):
        return {"status":"no_pair"}
    if not pair.sources_match():
        return {"status":"file_or_mapping_mismatch"}
    if any(r.method != "pann" for r in pair.runs):
        return {"status":"not_a_pann_pair"}
    if pair.runs[0].mode != pair.runs[1].mode:
        return {"status":"model_mismatch"}
    if any(r.pann_fit_end_s is not None for r in pair.runs):
        return {"status":"pre_event_only"}
    changes = {}
    for p in pair.parameters:
        if p.key in ("L_H","C_F","rL_ohm","rC_ohm","Cw_F","ESL_H","Ron_ohm") and (
            p.statusA == p.statusB == "estimated" and p.a is not None and p.a > 0 and p.b is not None and p.b > 0
        ):
            percent = (p.b/p.a-1)*100
            if isfinite(percent):
                changes[p.key]=round(percent, 7)
    review = any(r.quality != "模型内拟合一致" or r.review_reasons or any(
        v is None or v>5 for v in (r.current_nrmse_pct,r.voltage_nrmse_pct)) for r in pair.runs)
    return {"status":"review_only" if review else "matched_estimates",
            "change_pct":changes,"note":"Descriptive A/B changes only. Not proof of a single cause."}


def review_context(pair):
    d = pair.assessment.diagnosis
    allowed = d.status=="abnormal" and d.knowledge_scope in (None,"matched","ambiguous")
    codes = list(dict.fromkeys(c for c in d.candidates if c in DOC_IDS)) if allowed else []
    contrasts = list(dict.fromkeys(CONTRAST[c] for c in codes if c in CONTRAST and CONTRAST[c] not in codes))
    check = pann_check(pair)
    review = {"scope":d.knowledge_scope, "candidate_ids":[DOC_IDS[c] for c in codes],
              "contrast_only_ids":[DOC_IDS[c] for c in contrasts], "pann_check":check}
    if d.v2:
        review["diagnosis_ids"] = d.v2.d
        if d.v2.pann_status != "accepted":
            review["pann_check"] = {"status":d.v2.pann_status, "change_pct":{}}
    return review
