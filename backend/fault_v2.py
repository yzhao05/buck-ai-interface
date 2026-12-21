"""Evidence-gated V2 for a single healthy A / subject B comparison.

The waveform matcher and UI use legacy slugs. The fusion, knowledge review and
Agent use the catalogue's fault IDs. Neither filenames nor manual labels enter.
"""
import math
import unicodedata

import numpy as np

from .fault_discrimination import CAPACITOR, SWITCHING, _port, discriminate, inductor_choice
from .fault_features import BINS, bin_means
from .knowledge_base.faults import BY_CODE, enrich_diagnosis
from .pann_fault_windows import refine

BY_ID = {profile["fault_id"]: code for code, profile in BY_CODE.items()}
GATE = frozenset(("F12", "F13"))
if len(BY_ID) != len(BY_CODE) or "H00" in BY_ID:
    raise ValueError("Duplicate or reserved fault ID")


def _key(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


# Search synonyms can name a component or a long-term degradation class.
# Only the standard bilingual names, internal codes and IDs identify a fault.
_IDS = {"h00": "H00", "healthy": "H00", "healthy state": "H00", "健康状态": "H00"}
for _id, _slug in BY_ID.items():
    for _label in (_id, _slug, BY_CODE[_slug]["name"], BY_CODE[_slug]["name_en"]):
        if _IDS.setdefault(_key(_label), _id) != _id:
            raise ValueError("Ambiguous diagnosis identifier")


def canonical(value):
    if not isinstance(value, str) or _key(value) not in _IDS:
        raise ValueError("Unknown diagnosis identifier")
    return _IDS[_key(value)]


def measure(signal, healthy, answer):
    """Check both families even when the template shortlist omitted one."""
    event = answer.get("event_time_s")
    period = answer["evidence"].get("period_s")
    if event is None or not period or not answer.get("candidates"):
        return {}
    e = {"period_s": period}
    discriminate(signal, healthy, sorted(CAPACITOR | SWITCHING), e, event)
    windows = refine(signal, ["intermittent_contact", "capacitor_open"], e, event, reference=healthy)
    if e.get("recovered_episodes", 0) >= 2:
        e["recovery_onset_confirmed"] = int(windows == ["intermittent_contact"])
    if "port_r_ratio" in e or "slope_contrast_ratio" in e:
        start = max(signal[0, 0], healthy[0, 0])
        end = min(signal[-1, 0], healthy[-1, 0])
        n = int(np.floor((end-start)*BINS/period+1e-8))
        k = int(round((event-start)*BINS/period))
        grid = np.minimum(end, start+np.arange(n+1)*period/BINS)
        x, base = (bin_means(s, grid) for s in (signal, healthy))
        if "slope_contrast_ratio" in e:
            w = slice(k+2*BINS, k+10*BINS)
            e["switch_voltage_ratio"] = np.mean(x[w, 1])/np.mean(base[w, 1])
        if "port_r_ratio" in e:
            early = _port(x[k+BINS:k+12*BINS], period)
            baseline = _port(base[BINS:12*BINS], period)
            if early and baseline:
                e["early_r_ratio"] = early.resistance/baseline.resistance
            j = max(k+3*BINS, len(x)-32*BINS)
            e["tail_pwm_difference"] = np.mean(abs(x[j:, 2]-base[j:, 2]))
    fields = ("port_r_ratio", "early_r_ratio", "port_c_ratio", "port_g_change", "voltage_step_ratio",
              "recovered_episodes", "recovery_onset_confirmed", "tail_pwm_difference", "slope_contrast_ratio",
              "off_slope_normalized", "on_slope_decay_delta", "switch_voltage_ratio",
              "late_slope_contrast_ratio", "late_on_slope_decay_delta", "in_phase_delta")
    return {k: float(e[k]) for k in fields if k in e and math.isfinite(e[k])}


def measured(e):
    """Return IDs with explicit numerical support, counterevidence, and L-family evidence.

    Missing values are neither evidence for nor evidence against. Also used with
    just the metrics actually cited by the Agent, never uncited measurements.
    """
    def read(*keys):
        return (e.get(key, math.nan) for key in keys)

    yes, no = set(), set()
    r, early, c, g = read("port_r_ratio", "early_r_ratio", "port_c_ratio", "port_g_change")
    jump, episodes, pwm = read("voltage_step_ratio", "recovered_episodes", "tail_pwm_difference")
    if episodes >= 2 and e.get("recovery_onset_confirmed") == 1:
        yes.add("F04")
        no.update(("C02", "C01", "F03"))
    if .8 < r < 1.2:
        no.add("C02")
        if .2 < c < .88 and abs(g) < .09 and pwm <= .10 and episodes == 0:
            yes.add("C01")
        if .12 < g < 1.1 and .70 < c < 1.3:
            if -.2 < jump < .25:
                yes.add("F01")
                no.add("T01")
            if .7 < jump < 1.35:
                yes.add("T01")
                no.add("F01")
    if 1.5 < r < 10 and early > 1.5 and .70 < c < 1.5 and abs(g) < .12 and episodes == 0:
        yes.add("C02")
    if abs(g) < .09:
        no.update(("F01", "T01"))
    if .90 < c < 1.1:
        no.add("C01")
    gain, off, decay, voltage = read("slope_contrast_ratio", "off_slope_normalized",
                                      "on_slope_decay_delta", "switch_voltage_ratio")
    switch_ok = .5 < voltage < 1.3 and off < 0
    inductive = switch_ok and gain > 1.18 and math.isfinite(decay)
    if inductive:
        choice = inductor_choice(decay, e.get("late_slope_contrast_ratio"),
                                 e.get("late_on_slope_decay_delta"), e.get("in_phase_delta"))
        if choice == "shorted_turns":
            yes.add("F06")
            no.add("F07")
        elif choice == "core_damage":
            yes.add("F07")
            no.add("F06")
    elif switch_ok and .85 < gain < 1.18:
        no.update(("F06", "F07"))
    return yes, no, inductive


def parameter_evidence(sample, reference):
    """Use the same validated SI quantities for fusion and for the optional reviewer."""
    if not sample or not reference or not sample.get("valid") or not reference.get("valid"):
        return {}
    weak = set(sample["weak_parameters"]) | set(reference["weak_parameters"])
    metrics = {}
    for key, b in sample["parameters"].items():
        if key not in weak:
            a = reference["parameters"][key]
            change = 100*(b/a-1.)
            if not math.isfinite(change):
                return {}
            metrics[key] = dict(A=a, B=b, change_pct=change)
    return metrics


def parameter_ids(sample, reference):
    # Keep raw percentages in the evidence. Only remove binary round-off at
    # inclusive decision boundaries such as +25% ESR and ±8% inductance.
    changes = {k: round(v["change_pct"], 12) for k, v in parameter_evidence(sample, reference).items()}
    if not changes:
        return []
    labels = []
    if changes.get("C_F", 0) <= -15:
        labels.append("C01")
    if changes.get("rC_ohm", 0) >= 25:
        labels.append("C02")
    if changes.get("L_H", 0) <= -15:
        labels.extend(("F06", "F07"))
    limits = {"L_H": 8, "C_F": 8, "rC_ohm": 12, "rL_ohm": 12, "Cw_F": 25, "ESL_H": 25, "Ron_ohm": 25}
    if (not labels and {"L_H", "C_F", "rC_ohm"} <= changes.keys()
            and all(abs(v) <= limits[k] for k, v in changes.items())):
        labels.append("H00")
    return labels


def fuse(wave, params, supported, contrary, inductive):
    if not wave or wave == ["H00"] or GATE.intersection(wave):
        return wave, [], "preserve_waveform"
    if not params or params == ["H00"]:
        return wave, [], "no_actionable_parameter_shift"
    matched = [k for k in params if k in supported or (inductive and k in ("F06", "F07"))]
    if len(wave) == 1 and wave[0] in supported:
        return wave, matched, "waveform_corroborated"
    if len(wave) == 1 and wave[0] not in contrary:
        return wave, matched, "no_counterevidence_to_waveform"
    if not matched:
        return wave, matched, "no_matching_physical_change"
    if set(wave).intersection(matched):
        return wave, matched, "consistent_with_waveform_family"
    return wave + matched, matched, "corroborated_alternative"


def can_narrow(initial, choice, indicators):
    """Every eliminated hypothesis requires its own test and knowledge card."""
    pool = set(initial)
    if len(pool) < 2 or choice not in pool or "H00" in pool or GATE.intersection(pool):
        return False
    yes, no, _ = measured(indicators)
    others = pool - {choice}
    return (choice in yes and choice not in no and not others.intersection(yes) and others <= no
            and bool(BY_CODE[BY_ID[choice]]["support"])
            and all(BY_CODE[BY_ID[k]]["contradiction"] for k in others))


def stages(wave, params, indicators):
    """Recompute C+ and D+ from the same B+ shortlist and measured indicators."""
    yes, no, inductive = measured(indicators)
    fused, matched, why = fuse(wave, params, yes, no, inductive)
    strong = [k for k in matched if can_narrow(fused, k, indicators)]
    final = strong if len(strong) == 1 else fused
    return fused, final, why


def assess(answer, indicators, sample=None, reference=None, reason="no_pair"):
    """Attach the stage audit and update the UI shortlist and its knowledge cards together."""
    wave = list(dict.fromkeys(map(canonical, answer["candidates"])))
    if answer["status"] == "normal":
        wave = ["H00"]
    elif answer["status"] != "abnormal" or answer.get("knowledge_scope") not in ("matched", "ambiguous"):
        wave = []
    elif GATE.intersection(wave):
        wave += sorted(GATE.difference(wave))
    params = parameter_ids(sample, reference) if not reason else []
    fused, final, why = stages(wave, params, indicators)
    answer["v2"] = dict(version="V2", a=params, b=wave, c=fused, d=final, pann_status=reason or "accepted",
                        fusion_reason=why, decision_reason="numeric_support_and_counterevidence"
                        if final != fused else "retain_fusion", indicators=indicators)
    if final and final != ["H00"]:
        selected = [BY_ID[k] for k in final]
        if selected != answer["candidates"]:
            answer["candidates"] = selected
            answer["knowledge_scope"] = "matched" if len(selected) == 1 else "ambiguous"
            answer["interpretation"] = ("operating_change" if final == ["T01"] else
                                        "fault_candidate" if len(final) == 1 else "ambiguous")
            # Do not attribute B's template narrowing to a later fusion decision.
            for k in ("candidates_before_physics", "secondary_template_check"):
                answer["evidence"].pop(k, None)
            answer["evidence"].update({k: v for k, v in indicators.items() if k in (
                "port_r_ratio", "port_c_ratio", "port_g_change", "slope_contrast_ratio",
                "on_slope_decay_delta", "off_slope_normalized", "voltage_step_ratio",
                "late_slope_contrast_ratio", "late_on_slope_decay_delta", "in_phase_delta")})
            enrich_diagnosis(answer)
    return answer
