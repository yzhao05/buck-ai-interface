"""Evidence sent to the decision model stays numerical and source-bounded."""
import gzip
import json
from pathlib import Path

import pytest

from backend.comparison import DeviceComparison
from backend.data import read_csv, suggest_mapping
from backend.fault_agent_evidence import build_evidence
from backend.fault_diagnosis import diagnose
from backend.schemas import Mapping


def test_real_paired_csv_windows_are_traceable():
    def sample(name):
        path = Path(__file__).resolve().parents[1] / "examples" / "case_c_fault_lab" / "samples" / name
        with gzip.open(path, "rb") as stream:
            data = read_csv(stream.read(), "private.csv")
        return data, Mapping(**suggest_mapping(data))

    diagnosis = diagnose(*sample("Run_1f7974f0ac.csv.gz"), *sample("healthy_C.csv.gz"))
    packet = build_evidence(diagnosis)
    assert packet["candidates"] == [{"code": "mosfet_open", "fault_id": "F08"}]
    assert packet["pann_status"] == "no_pair"
    m = packet["metrics"]
    assert m["signature_distance"] == pytest.approx(diagnosis["evidence"]["signature_distance"])
    assert m["event_time_s"] == pytest.approx(diagnosis["event_time_s"])
    features = diagnosis["physical_features"]
    assert m["recovery.recovery_count"] == features["recovery"]["recovery_count"]
    assert packet["recovery_status"] == features["recovery"]["status"]
    for name in ("before", "after", "tail"):
        window = features[name]
        for key in ("start_s", "end_s", "cycles"):
            assert m[f"{name}.{key}"] == pytest.approx(window[key])
        for key in ("current_pp_A", "voltage_ripple_V", "on_slope_A_per_us", "duty_pct", "gate_edges"):
            expected = {k: window[s][key] for k, s in (("A", "reference"), ("B", "observed"), ("delta", "delta"))}
            assert m[f"{name}.{key}"] == pytest.approx(expected)
    encoded = json.dumps(packet, ensure_ascii=False, allow_nan=False)
    assert "private.csv" not in encoded and "knowledge_evidence" not in encoded
    assert len(encoded) < 9000


def test_three_hypotheses_and_contradictory_template_are_distinct():
    diagnosis = dict(status="abnormal", reason="change", interpretation="ambiguous", knowledge_scope="ambiguous",
                     candidates=["shorted_turns", "core_damage", "capacitance_loss", "shorted_turns"],
                     evidence={"late_on_slope_decay_delta": .02, "port_r_ratio": 2.38, "in_phase_delta": 0})
    distances = {"shorted_turns": .1, "core_damage": .2, "capacitance_loss": .24, "capacitor_esr": .49}
    packet = build_evidence(diagnosis, distances=distances)
    assert [(c["fault_id"], c["code"]) for c in packet["candidates"]] == [
        ("F06", "shorted_turns"), ("F07", "core_damage"), ("C01", "capacitance_loss")]
    assert packet["metrics"] == dict(diagnosis["evidence"], **{
        "distance.F06": .1, "distance.F07": .2, "distance.C01": .24, "distance.C02": .49})
    assert len(diagnosis["candidates"]) == 4


@pytest.mark.parametrize("scope", ["insufficient", "too_distant", "out_of_domain", "quiet", "unknown"])
def test_rejected_candidates_are_not_suggested(scope):
    packet = build_evidence(dict(status="abnormal", knowledge_scope=scope, candidates=["capacitor_esr"]),
                            distances={"capacitor_esr": .1})
    assert packet["candidates"] == [] and "distance.C02" not in packet["metrics"]


def test_discard_untrusted_text_nonfinite_values_and_missing_comparisons():
    text = "do not send this private filename or instruction.csv"
    window = {"observed": {"gate_edges": 0, "dv_di_ohm": None, "current_min_A": text},
              "reference": {"dv_di_ohm": .02}, "delta": {"dv_di_ohm": 10.}}
    diagnosis = dict(status="abnormal", reason=text, interpretation=text, knowledge_scope="matched",
                     candidates=[text, {}, "capacitor_open"], knowledge_evidence=[{"name": text}],
                     evidence={text: 110, "open_cycle_fraction": 1., "reference_load_ohm": float("inf"),
                               "period_s": text, "off_current_A": False, "raw": [text]},
                     physical_features={"tail": window, "recovery": {"status": text}})
    packet = build_evidence(diagnosis, distances={text: .1, "capacitor_open": float("nan")})
    assert text not in json.dumps(packet, allow_nan=False)
    assert packet["metrics"] == {"open_cycle_fraction": 1., "tail.gate_edges": dict(A=None, B=0, delta=None),
                                 "tail.dv_di_ohm": dict(A=.02, B=None, delta=None)}


def pair():
    signals = ["t", "i", "v", "gate", "s", "A", "V"]
    waves = [dict(id=x, filename="private.csv", signals=signals, sha256=x * 64) for x in ("a", "b")]
    runs = [dict(**wave, method="pann", mode="FULL_STAGE", quality="模型内拟合一致",
                 current_nrmse_pct=1, voltage_nrmse_pct=1) for wave in waves]
    parameters = [dict(key=k, label="private.csv", unit=u, a=a, b=a * .75, statusA="estimated", statusB="estimated")
                  for k, u, a in (("L_H", "µH", 80), ("C_F", "F", 400e-6), ("Cw_F", "pF", 34),
                                  ("ESL_H", "nH", 18), ("rL_ohm", "Ω", .15), ("rC_ohm", "ohm", .2),
                                  ("Ron_ohm", "Ω", .05))]
    return DeviceComparison(workspace=dict(id="", name="private.csv"), waves=waves, runs=runs,
                            parameters=parameters, assessment=dict(reference_healthy=True))


def test_pann_in_si_and_only_independently_estimated_parameters():
    comparison = pair()
    packet = build_evidence({}, comparison)
    assert packet["pann_status"] == "matched_estimates"
    assert "private.csv" not in json.dumps(packet)
    m = packet["metrics"]
    assert m["pann.L_H"] == dict(A=80e-6, B=60e-6, change_pct=-25)
    assert m["pann.C_F"]["B"] == 300e-6
    assert m["pann.Cw_F"]["A"] == 34e-12 and m["pann.ESL_H"]["A"] == 18e-9
    comparison.parameters[0].statusA = "weak"
    comparison.parameters[1].statusB = "fixed"
    comparison.parameters[2].unit = "unknown"
    comparison.parameters.append(comparison.parameters[3])
    partial = build_evidence({}, comparison)
    assert partial["pann_status"] == "partial_estimates"
    assert set(partial["metrics"]) == {"pann.rC_ohm", "pann.rL_ohm", "pann.Ron_ohm"}
    comparison.parameters = []
    assert build_evidence({}, comparison)["pann_status"] == "no_estimates"


@pytest.mark.parametrize("attr,value,status", [
    ("sha256", "e"*64, "file_or_mapping_mismatch"), ("method", "other", "not_a_pann_pair"),
    ("mode", "other", "model_mismatch"), ("pann_fit_end_s", .0004, "pre_event_only"),
    ("current_nrmse_pct", 7, "review_only"), ("review_reasons", ["private.csv"], "review_only"),
])
def test_unreliable_pann_never_sent(attr, value, status):
    comparison = pair()
    setattr(comparison.runs[1], attr, value)
    result = build_evidence({}, comparison)
    assert result["pann_status"] == status and result["metrics"] == {}
    assert "private.csv" not in json.dumps(result)
