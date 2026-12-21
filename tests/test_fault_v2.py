"""Stage invariants at the boundary between the comparison UI, Python and the Agent."""
import asyncio
import json

import pytest
from pydantic import ValidationError

from backend import fault_agent, fault_v2
from backend.comparison import Detection
from backend.knowledge_base.faults import BY_CODE, DOC_IDS, enrich_diagnosis


def fit(**overrides):
    values = dict(L_H=80e-6, rL_ohm=.3, Cw_F=40e-12, C_F=420e-6, rC_ohm=.12, ESL_H=20e-9,
                  Ron_ohm=.062)
    values.update(overrides)
    return dict(valid=True, parameters=values, weak_parameters=[])


def assessment(*slugs, indicators=None, sample=None):
    answer = dict(status="abnormal", interpretation="fault_candidate" if len(slugs)==1 else "ambiguous",
                  reason="change", evidence={}, candidates=list(slugs), event_time_s=.0004)
    return fault_v2.assess(enrich_diagnosis(answer), indicators or {}, sample,
                           fit() if sample else None, None if sample else "no_pair")


ESR = dict(port_r_ratio=2.5, early_r_ratio=2.4, port_c_ratio=1., port_g_change=.01,
           recovered_episodes=0, switch_voltage_ratio=1., slope_contrast_ratio=1., off_slope_normalized=-.5)
LOAD = dict(port_r_ratio=1., port_c_ratio=1., port_g_change=.3, voltage_step_ratio=1.)
RAMP = dict(switch_voltage_ratio=1., slope_contrast_ratio=1.25, off_slope_normalized=-.65,
            on_slope_decay_delta=.02, port_g_change=.02)


def test_canonical_ids_and_restricted_aliases():
    for key, card in BY_CODE.items():
        for value in (key, card["name"], card["name_en"], card["fault_id"]):
            assert fault_v2.canonical(value) == card["fault_id"]
    for invalid in ("V_GS", "M01", "驱动器", "Capacitance Loss", None):
        with pytest.raises(ValueError):
            fault_v2.canonical(invalid)


def test_esr_candidate_requires_both_windows_and_a_contradiction():
    good = assessment("core_damage", indicators=ESR, sample=fit(rC_ohm=.32))
    assert good["v2"]["b"] == ["F07"]
    assert good["v2"]["c"] == ["F07", "C02"]
    assert good["v2"]["d"] == ["C02"]
    assert good["candidates"] == ["capacitor_esr"]
    assert [card["fault_id"] for card in good["knowledge_evidence"]] == ["C02"]
    Detection.model_validate(good)
    for key in ("early_r_ratio", "switch_voltage_ratio", "slope_contrast_ratio", "recovered_episodes"):
        partial = {k:v for k,v in ESR.items() if k!=key}
        result = assessment("core_damage", indicators=partial, sample=fit(rC_ohm=.32))
        assert result["v2"]["c"] == result["v2"]["d"] == ["F07"]


def test_parameter_quality_and_inductive_family():
    a = fit()
    b = fit(L_H=40e-6, rC_ohm=.29)
    a["weak_parameters"] = ["rC_ohm"]
    assert "rC_ohm" not in fault_v2.parameter_evidence(b,a)
    assert fault_v2.parameter_ids(b,a)==["F06","F07"]
    b["valid"]=False
    assert not fault_v2.parameter_ids(b,a)
    for decay,final in ((.02, ["F07"]),(.47, ["F06"]),(.28,["F01","T01","F06","F07"])):
        indicators = dict(RAMP, on_slope_decay_delta=decay, late_slope_contrast_ratio=1.22,
                          late_on_slope_decay_delta=decay)
        r=assessment("capacitor_leakage","output_load_step", indicators=indicators, sample=fit(L_H=40e-6))
        assert r["v2"]["d"]==final


def test_reference_and_out_of_domain():
    for status,scope in (("normal","quiet"),("inconclusive","insufficient"),("abnormal","too_distant"),
                         ("abnormal","out_of_domain")):
        result=fault_v2.assess(dict(status=status, reason="quiet", interpretation="insufficient",
                                    knowledge_scope=scope,candidates=[]),ESR,fit(rC_ohm=.3),fit(),None)
        assert not result["candidates"]
        assert result["v2"]["d"]==(["H00"] if status=="normal" else [])
        Detection.model_validate(result)


def test_recovery_must_be_local_and_observed():
    episodes = dict(recovered_episodes=2)
    assert "F04" not in fault_v2.measured(episodes)[0]
    assert "F04" in fault_v2.measured(dict(episodes, recovery_onset_confirmed=1))[0]
    for code,expected,ind in (("output_load_step","T01",LOAD),
                              ("capacitor_leakage","F01",dict(LOAD,voltage_step_ratio=.15)),
                              ("intermittent_contact","F04",dict(episodes,recovery_onset_confirmed=1))):
        result=assessment(code, indicators=ind, sample=fit(rC_ohm=.5, C_F=200e-6))
        assert result["v2"]["c"]==result["v2"]["d"]==[expected]


def review(result, candidate, *, metrics=None, sources=None):
    """Mock only the model output. Validate its citations against tool receipts."""
    original=result["v2"]["d"]
    metrics=list(result["v2"]["indicators"]) if metrics is None else metrics
    docs=[DOC_IDS[fault_v2.BY_ID[k]] for k in original]
    data=dict(review_ids=original,v2=result["v2"],metrics=result["v2"]["indicators"],pann_status="no_pair")
    tools=fault_agent._ToolSession(None)
    tools.read_ids.update(original)
    tools.sources.update(docs)
    raw=json.dumps(dict(status="decided" if candidate else "uncertain", fault_id=candidate,
                        summary="Review",support=["Paired measurements"],contradictions=["Evidence against the alternative"],
                        next_check="Repeat", evidence_ids=metrics, source_ids=docs if sources is None else sources))
    return fault_agent._validate(raw,data,original,tools)


def test_narrowing_requires_positive_evidence_and_all_cited_contradictions():
    result=assessment("output_load_step","capacitor_leakage",indicators=LOAD)
    assert review(result,"T01")["candidate"]=="output_load_step"
    assert review(result,"负载突增")["candidate"]=="output_load_step"
    with pytest.raises(ValueError):
        review(result,"T01",metrics=["port_g_change","port_c_ratio"])
    with pytest.raises(ValueError):
        review(result,"T01",sources=["fault-t01"])
    with pytest.raises(ValueError):
        review(result,"F01")
    with pytest.raises(ValueError):
        review(result,"T01",sources=["H00.support"])
    assert result["candidates"]==["output_load_step","capacitor_leakage"]


def test_uncertain_or_outside_proposals_cannot_clear_or_replace_single():
    result=assessment("core_damage", indicators=ESR, sample=fit(rC_ohm=.32))
    for proposal in (None,"F07","F99"):
        with pytest.raises(ValueError):
            review(result,proposal)
    assert review(result,"capacitor_esr")["candidate"]=="capacitor_esr"
    detection = Detection.model_validate(result)
    bad = detection.model_dump()
    bad["agent"] = {"status":"decided","candidate":"core_damage"}
    with pytest.raises(ValidationError):
        Detection.model_validate(bad)
    bad.pop("agent")
    bad["v2"]["d"]=["F07"]
    with pytest.raises(ValidationError):
        Detection.model_validate(bad)


def test_gate_pair_preserved_without_model(monkeypatch):
    result=assessment("gate_drive_loss")
    assert result["v2"]["d"]==["F12","F13"]
    assert result["candidates"]==["gate_drive_loss","gate_source_damage"]
    assert not fault_v2.can_narrow(["F12","F13"],"F13",ESR)
    Detection.model_validate(result)
    result["physical_features"]={"recovery":{}}
    monkeypatch.setenv("DEEPSEEK_API_KEY","test-local")
    async def forbidden(*args):
        pytest.fail("Equivalent gates must not reach the model")
    monkeypatch.setattr(fault_agent,"_turn",forbidden)
    decision=asyncio.run(fault_agent.decide(None,None,None,None,result,{}))
    assert decision["status"]=="fallback" and decision["reason"]=="insufficient"


@pytest.mark.parametrize("changes", [
    {},  # no second window
    {"late_slope_contrast_ratio": 1.0, "late_on_slope_decay_delta": .5},
    {"late_slope_contrast_ratio": 1.2, "late_on_slope_decay_delta": .02},
    {"late_slope_contrast_ratio": 1.2, "late_on_slope_decay_delta": .5, "in_phase_delta": 0.},
])
def test_inductor_narrowing_needs_sustained_slopes(changes):
    observed = dict(RAMP, on_slope_decay_delta=.5, **changes)
    result = assessment("shorted_turns", "core_damage", indicators=observed, sample=fit(L_H=40e-6))
    assert result["v2"]["d"] == ["F06", "F07"]
    with pytest.raises(ValueError):
        review(result, "F06")


def test_inductor_review_needs_both_cited_windows():
    observed = dict(RAMP, late_slope_contrast_ratio=1.2, late_on_slope_decay_delta=.02, in_phase_delta=.01)
    result = assessment("shorted_turns", "core_damage", indicators=observed)
    assert review(result, "F07")["candidate"] == "core_damage"
    with pytest.raises(ValueError):
        review(result, "F07", metrics=list(RAMP))


def test_inclusive_parameter_thresholds_are_stable_after_si_conversion():
    # 0.0875 / 0.07 produces 24.99999999999998% in binary floating point.
    reference = fit(rC_ohm=.07)
    assert fault_v2.parameter_ids(fit(rC_ohm=.0875), reference) == ["C02"]
    assert fault_v2.parameter_ids(fit(rC_ohm=.087499999), reference) == []
    # A shift of exactly 8% is within the H00 tolerance.
    assert fault_v2.parameter_ids(fit(L_H=86.4e-6), fit()) == ["H00"]
    assert fault_v2.parameter_ids(fit(L_H=86.4001e-6), fit()) == []


def test_agent_can_cite_numerical_v2_waveform_measurements():
    result = assessment("core_damage", indicators=dict(ESR, tail_pwm_difference=.02), sample=fit(rC_ohm=.32))
    for key in ("early_r_ratio", "tail_pwm_difference", "switch_voltage_ratio"):
        assert review(result, "C02", metrics=[key])["candidate"] == "capacitor_esr"
    with pytest.raises(ValueError):
        review(result, "C02", metrics=["not_a_metric"])
