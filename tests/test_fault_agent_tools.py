"""Local-only fault evidence, using synthetic records without any external provider."""
from copy import deepcopy
import json

import pandas as pd
import pytest

from backend.data import Dataset
from backend.fault_agent_tools import FaultAgentTools, TOOLS
from backend.schemas import Mapping
from test_fault_discrimination import EVENT, PERIOD, waveform


def tools_for(**changes):
    mapping = Mapping(time="privateTime", current="privateCurrent", voltage="privateV", pwm="privateG")

    def dataset(values):
        frame = pd.DataFrame(values, columns=["privateTime", "privateCurrent", "privateV", "privateG"])
        return Dataset("private.csv", frame, "privateDigest")

    diagnosis = dict(status="abnormal", evidence={"period_s": PERIOD}, event_time_s=EVENT,
                     knowledge_scope="matched", candidates=["core_damage"], reason="privateMemo")
    return FaultAgentTools(dataset(waveform(**changes)), mapping, dataset(waveform()), mapping, diagnosis)


def test_knowledge_by_exact_id_is_bounded_and_has_counterevidence():
    tools = FaultAgentTools(None, None, None, None, {})
    assert {t["function"]["name"] for t in TOOLS} == {
        "lookup_fault", "lookup_history", "lookup_manual", "measure_waveform"}
    ids = ["F06", "F07", "C01", "C02"]
    fault = tools.call("lookup_fault", {"fault_ids": ids})
    assert fault["status"] == "ok" and fault["fault_ids"] == ids
    assert fault["source_ids"] == ["fault-f06", "fault-f07", "fault-c01", "fault-c02"]
    assert all(card["support"] and card["contradiction"] and card["verify"] for card in fault["cards"])
    history = tools.call("lookup_history", {"fault_ids": ids})
    assert history["source_ids"] == ["history." + i for i in ids]
    assert history["cases"][0]["archive"][0]["injected_us"] == 413
    assert history["cases"][-1]["archive"][0]["pre_start"]
    assert len(history["cases"][-1]["calibration"]) == 2
    for answer in (history, fault):
        text = json.dumps(answer, ensure_ascii=False, allow_nan=False)
        assert len(text) < 5000
        assert all(s not in text for s in ("filename", "sha256", ".csv", ".plecs", ".png"))


def test_only_public_manuals_with_transparent_coverage(monkeypatch):
    monkeypatch.setenv("BUCK_MANUAL_ARCHIVE", "private.csv")
    tools = FaultAgentTools(None, None, None, None, {})
    result = tools.call("lookup_manual", {"fault_ids": ["F03", "F07", "F08", "T01"]})
    assert result["fault_ids"] == ["F03", "F07", "T01"]
    assert result["manual_ids_by_fault"]["F07"] == ["manual-07", "manual-08"]
    assert result["missing_fault_ids"] == ["F08"]
    assert {"manual-04", "manual-07", "manual-12"} <= set(result["source_ids"])
    assert all(set(d) == {"id", "title", "locator", "content"} for d in result["manuals"])
    absent = tools.call("lookup_manual", {"fault_ids": ["F08", "F09", "F11", "F13"]})
    assert absent["status"] == "unavailable" and absent["source_ids"] == []


@pytest.mark.parametrize("name,args", [
    ("run_python", {"code": "private"}), ("lookup_fault", ["F01"]),
    ("lookup_history", {"fault_ids": ["F04", "private"]}),
    ("lookup_fault", {"fault_ids": ["F01", "F02", "F03", "F04", "F05"]}),
    ("lookup_fault", {"fault_ids": [["F01"]]}), ("lookup_manual", {"fault_ids": []}),
    ("lookup_manual", {"fault_ids": ["F04", "F04"]}),
    ("lookup_manual", {"fault_ids": ["F04"], "source_file": "private"}),
    ("measure_waveform", {"check": "private"}), ("measure_waveform", {"check": "switching", "event": 0}),
])
def test_reject_non_schema_requests_without_echo(name, args):
    tools = FaultAgentTools(None, None, None, None, {})
    assert tools.call(name, args) == {"status": "invalid", "source_ids": []}


def test_independent_port_fit_uses_mapped_records_not_predicted_code():
    # Even with F07 as the only Python candidate, the model can request a fresh port check.
    tools = tools_for(esr=.52)
    old = deepcopy(tools._diagnosis)
    result = tools.call("measure_waveform", {"check": "port_fit"})
    assert result["source_ids"] == ["measure.port_fit"]
    assert result["early"]["port_r_ratio"] > 2.5
    assert result["tail"]["port_r_ratio"] > 2.5
    assert result["tail"]["port_c_ratio"] == pytest.approx(1., abs=.06)
    assert tools._diagnosis == old


def test_two_windows_and_transient_summaries_without_raw_data():
    tools = tools_for(ripple=1.7)
    slopes = tools.call("measure_waveform", {"check": "switching"})
    assert slopes["source_ids"] == ["measure.switching"]
    for key in ("early", "late"):
        assert slopes[key]["slope_contrast_ratio"] == pytest.approx(1.7, rel=.1)
    transient = tools.call("measure_waveform", {"check": "transient"})
    assert transient["source_ids"] == ["measure.transient"]
    assert len(transient["windows"]) == 4
    for answer in (slopes, transient):
        text = json.dumps(answer, ensure_ascii=False, allow_nan=False)
        assert "private" not in text and len(text) < 5000


def test_refuse_missing_measurements_and_out_of_scope_calls():
    missing = FaultAgentTools(None, None, None, None, {"status": "abnormal"})
    assert missing.call("measure_waveform", {"check": "switching"})["status"] == "unavailable"
    tools = tools_for(ripple=1.7)
    for patch in ({"knowledge_scope": "out_of_domain"}, {"event_time_s": None},
                  {"event_time_s": 59.9*PERIOD}, {"status": "normal"}):
        original = tools._diagnosis
        tools._diagnosis = {**original, **patch}
        for check in ("port_fit", "switching", "transient"):
            assert tools.call("measure_waveform", {"check": check}) == {"status": "unavailable", "source_ids": []}
        tools._diagnosis = original
