"""Only matched, observable and sufficiently reliable PANN changes reach the reviewer."""
import json
from types import SimpleNamespace

import pytest

from backend.fault_agent_evidence import build_evidence
from backend.fault_agent_pann import match_pair
from backend.schemas import Mapping


A = Mapping(time="time", current="i", voltage="v", pwm="gate", time_unit="us")
B = Mapping(time="t", current="current", voltage="vo", pwm="pwm", current_unit="mA")
DIAGNOSIS = {"event_time_s": .00042}
INPUTS = (SimpleNamespace(sha256="b"*64), B, SimpleNamespace(sha256="a"*64), A, DIAGNOSIS)


def job(side, mode="FULL_STAGE", value=85e-6):
    return dict(file_sha256=side*64, mapping=(A if side == "a" else B).model_dump(),
                options=dict(method="pann", pwm_source="measured", mode=mode),
                method="pann", train_end_s=.00056, quality="模型内拟合一致", review_reasons=[],
                diagnostics=dict(pann=dict(stop_reason="complete", completed_epochs=80)),
                metrics=dict(current_nrmse_pct=4.5, voltage_nrmse_pct=.03),
                parameters=dict(L_H=value, C_F=450e-6, Cw_F=44e-12, ESL_H=18e-9, rC_ohm=.2,
                                rL_ohm=.31, Ron_ohm=.05, R_ohm=6),
                parameter_comparison={"ground_truth": {"L_H": .99}})


def snapshot():
    waves = [dict(id=key, filename="", sha256=key*64, signals=list(mapping.model_dump().values()))
             for key, mapping in [("a", A), ("b", B)]]
    runs = [dict(**w, method="pann", mode="FULL_STAGE", pwm_source="measured", train_end_s=.0005,
                 quality="模型内拟合一致", current_nrmse_pct=1, voltage_nrmse_pct=2) for w in waves]
    return dict(workspace=dict(id="", name=""), waves=waves, runs=runs, assessment=dict(reference_healthy=True),
                parameters=[dict(key="C_F", label="private", unit="µF", a=400, b=320,
                                 statusA="estimated", statusB="estimated", baseline=420)])


def test_latest_complete_same_mode_measured_pair_only():
    old_b, a, b = job("b", value=88e-6), job("a"), job("b", value=68e-6)
    controller, wrong_source = job("b"), job("b")
    controller["options"]["pwm_source"] = "controller"
    wrong_source["mapping"]["current_unit"] = "A"
    candidates = [None, 123, {}, controller, wrong_source, job("b", "LC"), b, a, old_b]
    pair, override = match_pair(*INPUTS, results=iter(candidates))
    assert override is None and pair.sources_match()
    packet = build_evidence(DIAGNOSIS, pair)
    assert packet["pann_status"] == "matched_estimates"
    assert "pann.R_ohm" not in packet["metrics"]
    assert packet["metrics"]["pann.L_H"] == dict(A=85e-6, B=68e-6, change_pct=-20)
    # Filtering must not replace a matching but low-quality pair with an older fit.
    b["review_reasons"] = [{"code": "parameter_at_bound"}]
    assert match_pair(*INPUTS, results=candidates) == (None, "review_only")


def test_inactive_components_and_distinct_identification_modes():
    a, b = job("a"), job("b")
    b["options"].update(switch_resistance_ohm=.05, capacitor_esl_h=0)
    a["diagnostics"].update(weak_parameters=["Cw_F"], unobservable_parameters=["rC_ohm"])
    pair, status = match_pair(*INPUTS, results=[a, b])
    assert status is None
    assert {p.key for p in pair.parameters} == {"C_F", "L_H", "rL_ohm"}
    assert match_pair(*INPUTS, results=[a, job("b", "LC")]) == (None, "model_mismatch")
    for mode in ("LC", "LCR", "LC_RL_RC"):
        a, b = job("a", mode), job("b", mode)
        b["options"]["inductor_resistance_ohm"] = .31
        pair, status = match_pair(*INPUTS, results=[a, b])
        assert status is None
        expected = {"L_H", "C_F", "rC_ohm"} if mode == "LC_RL_RC" else {"L_H", "C_F"}
        assert {p.key for p in pair.parameters} == expected


def test_no_pair_pre_event_and_damaged_history():
    a, b = job("a"), job("b")
    assert match_pair(*INPUTS) == (None, None)
    assert match_pair(*INPUTS, results=[a]) == (None, None)
    b["diagnostics"]["pann"]["training_end_s"] = .0004
    assert match_pair(*INPUTS, results=[a, b]) == (None, "pre_event_only")
    del b["diagnostics"]["pann"]["training_end_s"]
    b["diagnostics"]["pann"]["fault_window"] = {"fit_end_s": .0004}
    assert match_pair(*INPUTS, results=[a, b]) == (None, "pre_event_only")
    assert match_pair(*INPUTS, results=[a, {**b, "diagnostics": "bad"}]) == (None, "review_only")


def test_selected_snapshot_precedes_cached_results_and_uses_correct_units():
    saved = snapshot()
    pair, status = match_pair(*INPUTS, results=[job("a"), job("b")], saved_pair=json.dumps(saved))
    assert status is None
    packet = build_evidence(DIAGNOSIS, pair)
    assert packet["pann_status"] == "partial_estimates"
    assert packet["metrics"]["pann.C_F"] == dict(A=.0004, B=.00032, change_pct=-20)
    assert "private" not in json.dumps(packet) and "baseline" not in json.dumps(packet)
    for bad in ("", "{", "null", "[]", '{"waves":[1]}'):
        assert match_pair(*INPUTS, results=[job("a"), job("b")], saved_pair=bad) == (None, "review_only")


def test_selected_lc_snapshot_cannot_supply_equivalent_series_resistance():
    saved = snapshot()
    for run in saved["runs"]:
        run["mode"] = "LC"
    saved["parameters"].append(dict(key="rC_ohm", label="ESR", unit="Ω", a=.2, b=.5,
                                    statusA="estimated", statusB="estimated"))
    pair, status = match_pair(*INPUTS, saved_pair=json.dumps(saved))
    assert status is None
    assert set(build_evidence(DIAGNOSIS, pair)["metrics"]) == {"event_time_s", "pann.C_F"}


@pytest.mark.parametrize("field,value,status", [
    ("method", "weighted_integral", "not_a_pann_pair"),
    ("mode", "LC_RL_RC", "model_mismatch"),
    ("pwm_source", "controller", "not_a_pann_pair"),
    ("pwm_source", None, "not_a_pann_pair"),
    ("pann_fit_end_s", .00035, "pre_event_only"),
    ("train_end_s", .00042, "pre_event_only"),
    ("train_end_s", None, "review_only"),
    ("current_nrmse_pct", -1, "review_only"),
    ("voltage_nrmse_pct", 6, "review_only"),
    ("quality", "需复核", "review_only"),
    ("pann_completed_epochs", 0, "review_only"),
    ("pann_stop_reason", "time_budget", "review_only"),
])
def test_reject_bad_snapshot_without_resorting_to_cache(field, value, status):
    saved = snapshot()
    saved["runs"][1][field] = value
    assert match_pair(*INPUTS, results=[job("a"), job("b")], saved_pair=json.dumps(saved)) == (None, status)


@pytest.mark.parametrize("side", [0, 1])
def test_bind_both_hashes_and_all_column_names_and_units_to_uploaded_files(side):
    for i in range(7):
        saved = snapshot()
        # Internally consistent, wrong for the uploaded file.
        for group in ["waves", "runs"]:
            saved[group][side]["signals"][i] = "wrong"
        assert match_pair(*INPUTS, saved_pair=json.dumps(saved)) == (None, "file_or_mapping_mismatch")
    saved = snapshot()
    saved["runs"][side]["sha256"] = "f"*64
    assert match_pair(*INPUTS, saved_pair=json.dumps(saved)) == (None, "file_or_mapping_mismatch")
    saved["waves"][side]["sha256"] = "f"*64
    assert match_pair(*INPUTS, saved_pair=json.dumps(saved)) == (None, "file_or_mapping_mismatch")
