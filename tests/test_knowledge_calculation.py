"""Buck textbook calculations at the same tool boundary exposed to the chat model."""
import asyncio
import json
import math

import pytest

from backend import chat, harness_runtime
from backend.agent_tasks import REPLAYABLE_READS
from backend.buck_knowledge_calculations import calculate_buck_knowledge
from backend.schemas import ChatRequest
from test_agent_knowledge import fake_provider, no_execution
from test_knowledge_browsing import call


TOOL = "calculate_buck_knowledge"
SCALING = "buck-dcm-scaling"
CONDUCTION = "buck-conduction-check"
Q08 = {"duty": 0.32, "R_factor": 0.65, "fs_factor": 1.0}


def assert_q08(results):
    # Archived Q08 comparison, at its illustrative scale of 20 V / 100 kHz.
    for key, expected in {
        "K": (0.1105, 0.1700),
        "gain": (0.6050094766738371, 0.5313259063527899),
        "output_V": (12.100189533476742, 10.626518127055798),
        "zero_fraction": (0.47108266508606567, 0.39773311225008035),
        "zero_time_s": (4.710826650860656e-6, 3.977331122500803e-6),
    }.items():
        assert (results["before"][key], results["after"][key]) == pytest.approx(expected)
    for key in ("output_V", "zero_fraction", "zero_time_s"):
        assert results["directions"][key] == "lower"
    assert results["units"]["output_V"] == "V"
    assert results["units"]["zero_time_s"] == "s"


@pytest.mark.parametrize("scoped", [False, True], ids=["ordinary-chat", "current-result"])
def test_model_can_read_recipe_then_receive_executed_values(monkeypatch, scoped):
    args = {"formula_id": SCALING, "parameters": Q08, "illustrative": True}
    # An intentionally mistaken scripted answer exercises the distinction between
    # the values delivered by Python and the prose a provider can send back.
    claim = "All three quantities increase" if scoped else "All three quantities decrease"
    requests = fake_provider(monkeypatch, [
        call("read_knowledge", ids=["buck-dcm"]),
        call(TOOL, **args),
        {"role": "assistant", "content": f"{claim} in the example. [kb:buck-dcm]"},
    ])

    async def get_bound_result(name):
        assert scoped and name == "get_identification_result"
        return {"parameters": {}, "diagnostics": {}}

    request = ChatRequest(
        message="At fixed duty 0.32 in strict DCM, R is multiplied by 0.65, fs is fixed. Check the directions.",
        current_result_analysis=scoped, result_id="test-result" if scoped else None,
    )
    reply = asyncio.run(chat.answer(request, get_bound_result))
    assert reply["mode"] == "deepseek"
    assert [doc["id"] for doc in reply["sources"]] == ["buck-dcm"]
    assert TOOL in {spec["function"]["name"] for spec in requests[0]["tools"]}
    documents = json.loads(requests[1]["messages"][-1]["content"])["documents"]
    recipe = next(item for item in documents[0]["calculations"] if item["formula_id"] == SCALING)
    assert recipe["tool"] == TOOL
    assert recipe["python_source"]
    assert recipe["example_call"]
    response = json.loads(requests[2]["messages"][-1]["content"])
    assert response["status"] == "ok" and response["evidence_id"]
    assert_q08(response["results"])
    assert response["source_kind"] == "illustrative"
    for key in Q08:
        assert response["input_sources"][key] == "provided_in_call"
    for key in ("K", "vin_V", "frequency_Hz"):
        assert response["input_sources"][key].startswith("illustrative:")
    saved = next(event for event in reply["tool_calls"] if event["name"] == TOOL)
    assert saved["evidence_id"] == response["evidence_id"]
    assert saved["results"] == response["results"]
    assert saved["input_sources"] == response["input_sources"]
    assert TOOL in REPLAYABLE_READS


def test_maintenance_read_scope_remains_restricted(monkeypatch):
    requests = fake_provider(monkeypatch, [
        call(TOOL, formula_id=SCALING, parameters=Q08, illustrative=True),
        {"role": "assistant", "content": "This maintenance guide has no numeric result."},
    ])
    reply = asyncio.run(chat.answer(ChatRequest(message="Help", maintenance_guide="no_csv"), no_execution))
    assert reply["mode"] == "deepseek"
    assert TOOL not in {spec["function"]["name"] for spec in requests[0]["tools"]}
    feedback = json.loads(requests[1]["messages"][-1]["content"])
    assert feedback.get("error") and "results" not in feedback


def test_physical_parameters_match_q08_and_input_is_immutable():
    # From SI values, K1 = 2 * 55.25 µH * 100 kHz / 100 Ω = 0.1105.
    physical = dict(Q08, vin_V=20, frequency_Hz=100000, inductance_H=55.25e-6, resistance_ohm=100)
    given = physical.copy()
    response = calculate_buck_knowledge(SCALING, physical)
    assert response["status"] == "ok"
    assert_q08(response["results"])
    assert physical == given
    assert response["source_kind"] == "provided_inputs"
    assert response["input_sources"]["K"].startswith("derived:")


def test_q08_without_a_scale_does_not_acquire_invented_measurements():
    response = calculate_buck_knowledge(SCALING, Q08)
    assert response["status"] == "missing_inputs"
    assert response["missing_inputs"]
    assert not response.get("results")


def test_tool_reports_missing_operating_point_and_preserves_given_scale_on_retry(monkeypatch):
    given = dict(Q08, vin_V=12)
    requests = fake_provider(monkeypatch, [
        call(TOOL, formula_id=SCALING, parameters=given),
        call(TOOL, formula_id=SCALING, parameters=given, illustrative=True),
        {"role": "assistant", "content": "The gain decreases at the two illustrative operating points."},
    ])
    request = ChatRequest(message="For a 12 V ideal Buck already in DCM, illustrate the effect of reducing R.")
    reply = asyncio.run(chat.answer(request, no_execution))
    rejection = json.loads(requests[1]["messages"][-1]["content"])
    accepted = json.loads(requests[2]["messages"][-1]["content"])
    assert rejection["status"] == "missing_inputs" and rejection["missing_inputs"]
    assert "results" not in rejection
    assert accepted["input_sources"]["vin_V"] == "provided_in_call"
    assert accepted["source_kind"] == "illustrative"
    assert accepted["results"]["before"]["output_V"] == pytest.approx(12 * 0.6050094766738371)
    assert [event["calculation_status"] for event in reply["tool_calls"]] == ["missing_inputs", "ok"]


def test_supplied_k_without_scales_reports_relative_results_only():
    response = calculate_buck_knowledge(SCALING, dict(Q08, K=0.1105))
    assert response["source_kind"] == "provided_inputs"
    result = response["results"]
    assert result["before"]["gain"] == pytest.approx(0.6050094766738371)
    assert result["after"]["gain"] == pytest.approx(0.5313259063527899)
    for key in ("output_V", "zero_time_s"):
        assert result["before"][key] is result["after"][key] is None
        assert result["directions"][key] == "lower"


@pytest.mark.parametrize("lookup", ["direct_calculation", "search_then_read"])
def test_citations_keep_the_actual_calculation_or_read_receipt_across_turns(monkeypatch, lookup):
    if lookup == "direct_calculation":
        calls = [call(TOOL, formula_id=SCALING, parameters=Q08, illustrative=True)]
    else:
        calls = [call("search_knowledge", query=SCALING, top_k=1), call("read_knowledge", ids=["buck-dcm"])]
    cited = {"role": "assistant", "content": "Steady-state example. [kb:buck-dcm]"}
    requests = fake_provider(monkeypatch, [*calls, cited, cited])
    token = harness_runtime.scope.set({"owner": "q08-review", "id": "test-citations"})
    try:
        first = asyncio.run(chat.answer(ChatRequest(message="Check the DCM relation"), no_execution))
        second = asyncio.run(chat.answer(ChatRequest(message="Recall that same relation"), no_execution))
    finally:
        harness_runtime.scope.reset(token)
    receipt = json.loads(requests[len(calls)]["messages"][-1]["content"])
    assert [doc["id"] for doc in receipt["documents"]] == ["buck-dcm"]
    doc = receipt["documents"][0]
    if lookup == "search_then_read":
        searched = json.loads(requests[1]["messages"][-1]["content"])["documents"][0]
        assert searched["id"] == doc["id"] and not any("python_source" in item for item in searched["calculations"])
        assert all(item["python_source"] for item in doc["calculations"])
    for answer in (first, second):
        assert answer["mode"] == "deepseek"
        assert answer["sources"] == answer["retrieved_sources"] == [doc]
    assert second["tool_calls"] == []


@pytest.mark.parametrize("illustrative,cited", [(False, "buck-dcm"), (True, "buck-ccm-steady")])
def test_calculator_cannot_authorize_failed_or_unrelated_knowledge(monkeypatch, illustrative, cited):
    requests = fake_provider(monkeypatch, [
        call(TOOL, formula_id=SCALING, parameters=Q08, illustrative=illustrative),
        {"role": "assistant", "content": f"Unsupported reference. [kb:{cited}]"},
    ])
    result = asyncio.run(chat.answer(ChatRequest(message="Check the DCM relation"), no_execution))
    receipt = json.loads(requests[1]["messages"][-1]["content"])
    assert cited not in [doc["id"] for doc in receipt.get("documents", [])]
    assert result["error_code"] == "citation_validation_failed"


def test_changed_python_recipe_is_not_reused_as_a_current_source(monkeypatch):
    read_current = chat.read_knowledge
    def read_previous_version(**args):
        record = read_current(**args)
        record["documents"][0]["calculations"][0]["python_source"] += "\n# Previous implementation"
        return record

    cited = {"role": "assistant", "content": "From the selected formula. [kb:buck-dcm]"}
    fake_provider(monkeypatch, [call("read_knowledge", ids=["buck-dcm"]), cited, cited])
    token = harness_runtime.scope.set({"owner": "q08-review", "id": "changed-code"})
    try:
        monkeypatch.setattr(chat, "read_knowledge", read_previous_version)
        first = asyncio.run(chat.answer(ChatRequest(message="Read the Python implementation"), no_execution))
        assert first["mode"] == "deepseek"
        monkeypatch.setattr(chat, "read_knowledge", read_current)
        later = asyncio.run(chat.answer(ChatRequest(message="Recall that implementation"), no_execution))
    finally:
        harness_runtime.scope.reset(token)
    assert later["error_code"] == "citation_validation_failed"
    assert later["retrieved_sources"] == []


@pytest.mark.parametrize("initial_k,expected", [(0.05, "lower"), (0.599, "higher")])
def test_absolute_zero_time_with_changing_frequency_depends_on_initial_point(initial_k, expected):
    response = calculate_buck_knowledge(SCALING, dict(
        duty=0.4, R_factor=4, fs_factor=2, K=initial_k, frequency_Hz=100000,
    ))
    result = response["results"]
    assert result["directions"]["zero_fraction"] == "higher"
    assert result["directions"]["zero_time_s"] == expected
    assert result["after"]["zero_time_s"] == pytest.approx(result["after"]["zero_fraction"] / 200000)


@pytest.mark.parametrize("parameters,expected_status", [
    (dict(Q08, duty=True), "invalid_input"),
    (dict(Q08, fs_factor=0), "invalid_input"),
    (dict(Q08, K=float("nan")), "invalid_input"),
    (dict(Q08, vin_V=float("inf")), "invalid_input"),
    (dict(Q08, duty=0.5, K=0.5), "outside_domain"),  # Starts at the boundary.
    (dict(Q08, duty=0.5, K=0.25, R_factor=0.5), "outside_domain"),  # Ends at the boundary.
    (dict(Q08, duty=0.5, K=0.25, R_factor=0.4), "outside_domain"),  # Enters CCM.
])
def test_invalid_or_out_of_regime_inputs_have_no_successful_numeric_result(parameters, expected_status):
    response = calculate_buck_knowledge(SCALING, parameters)
    assert response["status"] == expected_status
    assert not response.get("results")
    json.dumps(response, allow_nan=False)


def test_conduction_hypotheses_distinguish_command_from_actual_gate_measurement():
    question = {"vin_V": 20, "mean_output_V": 10, "command_d": 0.4}
    result = calculate_buck_knowledge(CONDUCTION, question)["results"]
    assert result["observed_mode"] == "unknown_without_waveform"
    assert result["required_actual_duty_if_ccm"] == pytest.approx(0.5)
    assert result["required_positive_fraction_if_at_command"] == pytest.approx(0.8)
    assert result["strict_dcm_possible_at_command"]

    question.update(actual_duty=0.4, positive_fraction=0.8, valley_A=0)
    observed = calculate_buck_knowledge(CONDUCTION, question)["results"]
    assert observed["observed_mode"] == "DCM"
    assert observed["ccm_reference_V"] == pytest.approx(8)
    assert observed["interval_balance_output_V"] == pytest.approx(10)
    assert observed["output_residual_V"] == pytest.approx(0)


@pytest.mark.parametrize("waveform,mode", [
    ({}, "CCM_or_boundary"), ({"valley_A": 0}, "boundary"), ({"valley_A": 0.16}, "CCM"),
])
def test_full_positive_interval_requires_valley_to_distinguish_ccm_from_boundary(waveform, mode):
    question = dict(vin_V=30, mean_output_V=12, command_d=0.3,
                    actual_duty=0.4, positive_fraction=1, **waveform)
    result = calculate_buck_knowledge(CONDUCTION, question)["results"]
    assert result["observed_mode"] == mode
    assert result["interval_balance_output_V"] == pytest.approx(12)
    assert result["actual_minus_command_duty"] == pytest.approx(0.1)


@pytest.mark.parametrize("fraction", [math.nextafter(1, 0), math.nextafter(1, math.inf)])
@pytest.mark.parametrize("waveform,mode", [({}, "CCM_or_boundary"), ({"valley_A": 0}, "boundary"), ({"valley_A": 0.01}, "CCM")])
def test_positive_fraction_rounded_at_full_period_keeps_input_receipt(fraction, waveform, mode):
    parameters = dict(vin_V=30, mean_output_V=12, actual_duty=0.4, positive_fraction=fraction, **waveform)
    response = calculate_buck_knowledge(CONDUCTION, parameters)
    assert response["status"] == "ok"
    assert response["parameters"]["positive_fraction"] == fraction
    assert response["results"]["observed_mode"] == mode
    assert response["results"]["zero_fraction"] == 0


def test_resolvable_zero_current_interval_stays_dcm():
    fraction = 1 - 1e-10
    parameters = dict(vin_V=30, mean_output_V=12, actual_duty=0.4, positive_fraction=fraction, valley_A=0)
    response = calculate_buck_knowledge(CONDUCTION, parameters)
    assert response["status"] == "ok"
    assert response["results"]["observed_mode"] == "DCM"
    assert response["results"]["zero_fraction"] == 1 - fraction
