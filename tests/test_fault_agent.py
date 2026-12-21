"""Diagnostic decisions on real paired records, without contacting a provider."""
import asyncio
from copy import deepcopy
from collections import OrderedDict
import gzip
from io import BytesIO
import json
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from pypdf import PdfReader
import pytest

from backend import fault_agent, harness_runtime, main
from backend.comparison import Detection
from backend.comparison_report import ComparisonReport, build_comparison_pdf
from backend.data import read_csv, suggest_mapping
from backend.fault_diagnosis import diagnose
from backend.schemas import Mapping

SAMPLES = Path(__file__).resolve().parents[1] / "examples/case_c_fault_lab/samples"


def samples():
    for name in ("Run_1a95006e7b.csv.gz", "healthy_C.csv.gz"):
        with gzip.open(SAMPLES / name) as stream:
            yield stream.read()


@pytest.fixture(scope="module")
def records():
    data = [read_csv(buf, "never-send-label.csv") for buf in samples()]
    args = tuple(x for d in data for x in (d, Mapping(**suggest_mapping(d))))
    answer = diagnose(*args, include_trace=True)
    trace = answer.pop("_agent_trace")
    assert answer["candidates"] == ["mosfet_short"]
    return (*args, answer, trace)


@pytest.fixture
def inputs(monkeypatch, records):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "mock-only")
    return (*records[:4], *deepcopy(records[4:]))


def vote(**changes):
    result = dict(status="decided", fault_id="F09", summary="Supported by this pair",
                  support=["Changed current"], contradictions=["An alternative is less consistent"],
                  next_check="Check a separate waveform.", evidence_ids=["tail.current_mean_A"],
                  source_ids=["fault-f09"])
    return json.dumps({**result, **changes})


def run(inputs, monkeypatch, output, calls=()):
    async def stub(messages, tools, invoke, budget):
        for name, args in calls:
            assert (await invoke(name, args))["status"] == "ok"
        return output
    monkeypatch.setattr(harness_runtime, "run", stub)
    return asyncio.run(fault_agent.decide(*inputs))


def test_rerank_or_abstain_without_overwriting_python(inputs, monkeypatch):
    inputs[-2]["candidates"] = ["shorted_turns", "core_damage", "capacitance_loss"]
    ids = ["F06", "F07", "C01"]
    result = run(inputs, monkeypatch, vote(fault_id="F07", source_ids=["fault-f07"]),
                 [("lookup_fault", {"fault_ids": ids})])
    assert result["candidate"] == "core_damage" and result["status"] == "decided"
    assert len(inputs[-2]["candidates"]) == 3
    assert result["observations"][0].startswith("tail.current_mean_A · A=")
    result = run(inputs, monkeypatch, vote(status="uncertain", fault_id=None, source_ids=[]),
                 [("lookup_fault", {"fault_ids": ids})])
    assert result["status"] == "uncertain" and result["candidate"] is None


@pytest.mark.parametrize("output", [
    "bad JSON", vote(fault_id="C02"), vote(source_ids=["manual-01"]),
    vote(evidence_ids=["missing"]), vote(evidence_ids=["pann.C_F"]), vote(evidence_ids=["distance.F09"]),
    vote(status="uncertain"), vote(extra="ignored?"), vote(summary="  "),
])
def test_untrusted_response_falls_back(inputs, monkeypatch, output):
    result = run(inputs, monkeypatch, output, [("lookup_fault", {"fault_ids": ["F09"]})])
    assert result["reason"] == "invalid_response" and result["candidate"] is None
    assert inputs[-2]["candidates"] == ["mosfet_short"]


def test_gate_equivalence_and_fabricated_retrieval(inputs, monkeypatch):
    assert run(inputs, monkeypatch, vote())["reason"] == "invalid_response"
    inputs[-2]["candidates"] = ["gate_drive_loss", "gate_source_damage"]
    result = run(inputs, monkeypatch, vote(fault_id="F12", source_ids=["fault-f12"]),
                 [("lookup_fault", {"fault_ids": ["F12", "F13"]})])
    assert result["reason"] == "insufficient" and not result["tools"]


def test_reopen_esr_requires_physical_check_two_windows_and_both_cards():
    data = dict(candidates=[{"fault_id": "F07"}], pann_status="no_pair",
                metrics={"port_r_ratio": 2.386, "slope_contrast_ratio": .99555})
    trace = dict(distances={"core_damage": .192, "capacitor_esr": .491}, limit=2.5)
    original = fault_agent._prepare(data, trace)
    assert data["review_ids"] == original == ["F07"]
    trace["physical_checks"] = ["capacitor_esr"]
    assert fault_agent._prepare(data, trace) == ["F07"]
    assert data["review_ids"] == ["F07", "C02"]
    calls = fault_agent._ToolSession(None)
    calls.read_ids.update(data["review_ids"])
    calls.sources.update(["fault-f07", "fault-c02", "measure.port_fit"])
    raw = vote(fault_id="C02", evidence_ids=["port_r_ratio", "slope_contrast_ratio"],
               source_ids=["fault-c02", "measure.port_fit"])
    missing = vote(fault_id="F07", evidence_ids=["slope_contrast_ratio"], source_ids=["fault-f07"])
    with pytest.raises(ValueError, match="Missing port check"):
        fault_agent._validate(missing, data, original, calls)
    fit = {"tail": {"port_r_ratio": 2.386}}
    calls.measurements["measure.port_fit"] = fit
    with pytest.raises(ValueError, match="Missing confirmation"):
        fault_agent._validate(raw, data, original, calls)
    fit["early"] = {"port_r_ratio": 2.383}
    decision = fault_agent._validate(raw, data, original, calls)
    assert decision["candidate"] == "capacitor_esr"
    assert any("early" in s and "2.383" in s for s in decision["observations"])
    calls.read_ids.remove("F07")
    with pytest.raises(ValueError, match="Missing required review"):
        fault_agent._validate(raw, data, original, calls)


def test_no_data_no_key_provider_failure_timeout_and_cancellation(inputs, monkeypatch):
    async def failing(*args):
        raise RuntimeError("sensitive-provider-message")
    monkeypatch.setattr(harness_runtime, "run", failing)
    def decide():
        return asyncio.run(fault_agent.decide(*inputs))
    result = decide()
    assert result["reason"] == "error" and "sensitive" not in str(result)
    async def slow(*args):
        await asyncio.sleep(4)
    monkeypatch.setattr(harness_runtime, "run", slow)
    monkeypatch.setattr(fault_agent, "TIMEOUT_SECONDS", .01)
    assert decide()["reason"] == "timeout"
    async def cancel(*args):
        raise asyncio.CancelledError
    monkeypatch.setattr(harness_runtime, "run", cancel)
    with pytest.raises(asyncio.CancelledError):
        decide()
    assert not list(harness_runtime.ROOT.iterdir())
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    assert decide()["reason"] == "unavailable"
    monkeypatch.setenv("DEEPSEEK_API_KEY", "mock-only")
    for guard in ("too_distant", "out_of_domain", "insufficient"):
        inputs[-2]["knowledge_scope"] = guard
        assert decide()["reason"] == "insufficient"


@pytest.mark.parametrize("upload", [True, False])
def test_routes_deliver_real_features_and_keep_original_result(inputs, monkeypatch, upload):
    monkeypatch.setattr(main, "datasets", OrderedDict())
    monkeypatch.setattr(main, "jobs", OrderedDict())
    seen = []

    async def provider(messages, tools, invoke, budget):
        seen.append(messages)
        assert not main.dataset_parse_slot.locked()
        assert budget.chat_model == "deepseek"
        for tool in ("lookup_fault", "lookup_history"):
            await invoke(tool, {"fault_ids": ["F09"]})
        await invoke("measure_waveform", {"check": "transient"})
        return vote(source_ids=["fault-f09", "history.F09", "measure.transient"])

    monkeypatch.setattr(harness_runtime, "run", provider)
    client = TestClient(main.app)
    client.headers.update({"X-Session-ID": str(uuid4())})
    if main.TOKEN:
        client.headers[main.APP_TOKEN_HEADER] = "Bearer " + main.TOKEN
    b, a = [(f"secret-{i}.csv", buf, "text/csv") for i, buf in enumerate(samples())]
    if upload:
        response = client.post("/api/comparisons/diagnose", files={"file_a": a, "file_b": b},
                               data={"mapping_a": inputs[3].model_dump_json(), "mapping_b": inputs[1].model_dump_json(),
                                     "use_agent": "true", "agent_language": "en"})
    else:
        ids = [client.post("/api/datasets", files={"file": f}).json()["dataset_id"] for f in (b, a)]
        body = dict(dataset_id=ids[0], mapping=inputs[1].model_dump(),
                    reference_dataset_id=ids[1], reference_mapping=inputs[3].model_dump())
        plain = client.post("/api/fault-diagnosis", json=body).json()
        assert not seen and "agent" not in plain and "_agent_trace" not in plain
        response = client.post("/api/fault-diagnosis", json=dict(body, use_agent=True, agent_language="en"))
    assert response.status_code == 200
    answer = response.json()
    Detection.model_validate(answer)
    agent = answer.pop("agent")
    if upload:
        stages = answer.pop("v2")
        assert stages["version"] == "V2" and stages["pann_status"] == "no_pair"
        assert stages["b"] == stages["c"] == stages["d"] == ["F09"]
    assert answer == inputs[-2] and "_agent_trace" not in answer
    assert agent["status"] == "decided" and agent["candidate"] == "mosfet_short"
    assert agent["tools"] == ["lookup_fault", "lookup_history", "measure_waveform"]
    messages, = seen
    assert "secret-" not in str(messages) and "healthy_C" not in str(messages)
    packet = json.loads(messages[1]["content"])
    assert packet["review_ids"] == ["F09"] and messages[1]["reply_language"] == "English"
    assert packet["metrics"]["distance.F09"] == pytest.approx(inputs[-1]["distances"]["mosfet_short"])
    assert packet["metrics"]["tail.current_mean_A"]["B"] == pytest.approx(
        answer["physical_features"]["tail"]["observed"]["current_mean_A"])
    assert len(messages[1]["content"]) < 9000


def test_comparison_report_keeps_both_conclusions(inputs, monkeypatch):
    decision = run(inputs, monkeypatch, vote(), [("lookup_fault", {"fault_ids": ["F09"]})])
    pair = dict(workspace={"id":"one", "name":"test"}, runs=[],
                waves=[dict(id=side, filename=side) for side in "AB"],
                assessment=dict(reference_healthy=True, diagnosis=dict(inputs[-2], agent=decision)))
    report = ComparisonReport(language="en", exported_at="2026-12-19T08:00:00Z", comparison=pair)
    text = " ".join(p.extract_text() for p in PdfReader(BytesIO(build_comparison_pdf(report))).pages)
    assert "mosfet_short" in text and "DeepSeek" in text and "F09" in text and "fault-f09" in text
