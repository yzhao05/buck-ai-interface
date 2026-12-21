import asyncio
import gzip
import json
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
import numpy as np
from pypdf import PdfReader
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend import chat, main
from backend.comparison import DeviceComparison
from backend.comparison_report import ComparisonReport, build_comparison_pdf
from backend.data import chart_data
from backend.schemas import ChatRequest, Mapping
from test_agent_knowledge import fake_provider, no_execution


ROOT = Path(__file__).resolve().parents[1]
MAP = Mapping(time="time",current="iL",voltage="vo",pwm="pwm").model_dump()
SIGNALS = [MAP[field] for field in ("time","current","voltage","pwm","time_unit","current_unit","voltage_unit")]


def snapshot():
    waves=[dict(id=name,filename=name+".csv",sha256=char*64,signals=SIGNALS) for name,char in [("reference","a"),("subject","b")]]
    runs=[dict(**w, method="pann", mode="FULL_STAGE") for w in waves]
    return dict(workspace=dict(id="",name="Default workspace"),waves=waves,runs=runs,
                assessment=dict(manual="capacitance_loss",manual_label="Capacitance loss",reference_healthy=True),
                parameters=[dict(key="C_F",label="C",unit="µF",a=470.,b=330.,statusA="unknown",statusB="estimated")])


@pytest.mark.parametrize("side", ["A", "B"])
def test_comparison_pdf_shows_single_gate_trace(side):
    charts=[dict(time_s=[0,1],current_A=[1,2],voltage_V=[10,11]) for _ in range(2)]
    charts["AB".index(side)]["pwm"]=[0,0]
    report=ComparisonReport(language="en",exported_at="2026-12-03T00:00:00Z",comparison=snapshot(),charts=charts)
    pages=PdfReader(BytesIO(build_comparison_pdf(report))).pages
    text=" ".join(p.extract_text() for p in pages)
    assert "Measured gate PWM" in text and f"{side} only" in text


@pytest.mark.parametrize("language, expected", [
    ("zh", ["尚未判定", "存在多个可能原因", "MOSFET 驱动信号丢失", "MOSFET Vgs 过低"]),
    ("en", ["Unassessed", "Multiple Possible Causes", "Loss of MOSFET Gate Drive", "Low MOSFET Vgs"]),
])
def test_gate_candidates_remain_unresolved_in_export(language, expected):
    pair=snapshot()
    pair["assessment"].update(manual=None, manual_label=None, candidate_labels=expected[2:],
        diagnosis=dict(status="abnormal", reason="change", interpretation="ambiguous",
                       candidates=["gate_drive_loss", "gate_source_damage"]))
    report=ComparisonReport(language=language, exported_at="2026-12-03T00:00:00Z", comparison=pair)
    pages=PdfReader(BytesIO(build_comparison_pdf(report))).pages
    text=" ".join(p.extract_text() for p in pages)
    for label in expected:
        assert label in text


def test_clustered_gate_edges_survive_chart_decimation():
    times = np.arange(6000, dtype=float) * 2e-9
    gate = np.zeros(len(times))
    gate[[2, 4, 6, 8]] = 1
    chart = chart_data(np.column_stack((times, times, times, gate)))
    displayed_edges = np.asarray(chart["time_s"])[1:][np.diff(chart["pwm"]) != 0]
    np.testing.assert_array_equal(displayed_edges, times[1:][np.diff(gate) != 0])


def test_decimated_chart_keeps_gate_pulse_and_model_transient():
    samples=np.zeros((5000,4))
    samples[:,0]=np.arange(len(samples))*1e-7
    samples[7:9,3]=1
    predicted=np.zeros((len(samples),2))
    predicted[12,1]=2
    chart=chart_data(samples,predicted)
    assert chart["display_points"]<=2400
    assert chart["pwm"][chart["time_s"].index(samples[7,0])]==1
    assert chart["pwm"][chart["time_s"].index(samples[9,0])]==0
    assert max(chart["predicted_voltage_V"])==2


def test_generated_reference_requires_a_measured_subject_with_gate():
    replay=dict(parameters=dict(L_uH=82,rL_ohm=.31,Cw_pF=39,C_uF=470,rC_ohm=.18,ESL_nH=18,Ron_ohm=.052),
                vin=28,resistance_ohm=6,frequency_hz=100000,current_rmse_A=0,voltage_rmse_V=0)
    pair=snapshot()
    pair["assessment"]["reference_healthy"]=False
    pair["waves"][0]["model_reference"]=replay
    DeviceComparison(**pair)
    pair["waves"][1]["signals"]=[*SIGNALS[:3],None,*SIGNALS[4:]]
    with pytest.raises(ValidationError):
        DeviceComparison(**pair)
    pair["waves"].pop()
    with pytest.raises(ValidationError):
        DeviceComparison(**pair)


def test_comparison_scope_and_mapping():
    selected=snapshot()
    assert DeviceComparison(**selected).sources_match()
    selected["runs"][1]["signals"]=[*SIGNALS[:-1],"mV"]
    assert not DeviceComparison(**selected).sources_match()
    selected["runs"][1]["signals"]=selected["waves"][1]["signals"]=[None]*7
    assert not DeviceComparison(**selected).sources_match()
    selected["assessment"]["diagnosis"]={"status":"normal","reason":"quiet","interpretation":"baseline_match"}
    selected["assessment"]["reference_healthy"]=False
    with pytest.raises(ValidationError):
        DeviceComparison(**selected)
    with pytest.raises(ValidationError):
        ChatRequest(message="compare",device_comparison=snapshot(),identification_enabled=True)


def test_comparison_passes_only_selected_evidence_to_agent(monkeypatch):
    requests = fake_provider(monkeypatch,[{"role":"assistant","content":"A and B have different capacitance estimates."}])
    selected = snapshot()
    result = asyncio.run(chat.answer(ChatRequest(message="Compare selected records",device_comparison=selected),no_execution))
    assert result["mode"] == "deepseek"
    call=requests[0]
    assert {t["function"]["name"] for t in call["tools"]} == {"search_knowledge","read_knowledge","list_knowledge"}
    evidence = json.loads(call["messages"][1]["content"].split("：",1)[1])
    assert evidence["analysis_scope"] == "device_comparison" and evidence["runs_match_waveform_files_and_mappings"]
    assert [item["id"] for item in evidence["device_comparison"]["waves"]] == ["reference","subject"]
    assert evidence["device_comparison"]["assessment"]["diagnosis"] is None
    assert evidence["device_comparison"]["parameters"][0]["statusA"] == "unknown"


def test_comparison_uploads_are_stateless_and_pdf_uses_selected_pair():
    samples=ROOT/"examples/case_c_fault_lab/samples"
    def sample(name):
        return ("signal.csv",gzip.decompress((samples/name).read_bytes()),"text/csv")
    owner=str(uuid4())
    headers={"X-Session-ID":owner}
    if main.TOKEN:
        headers[main.APP_TOKEN_HEADER]="Bearer "+main.TOKEN
    client=TestClient(main.app,headers=headers)
    mapping=json.dumps(MAP)
    waves={"file_a":sample("healthy_C.csv.gz"),"file_b":sample("Run_1a95006e7b.csv.gz")}
    measured=client.post("/api/comparisons/waveform",files={"file":waves["file_a"]},data={"mapping":mapping})
    assert measured.status_code == 200 and len(measured.json()["chart"]["pwm"]) > 0
    response=client.post("/api/comparisons/diagnose",files=waves,data={"mapping_a":mapping,"mapping_b":mapping})
    assert response.status_code == 200 and response.json()["candidates"] == ["mosfet_short"]
    assert not any(entry["owner"]==owner for entry in main.datasets.values())
    rejected=client.post("/api/comparisons/waveform",files={"file":waves["file_b"]},data={"mapping":"{}"})
    assert rejected.status_code == 422
    body=dict(language="en",exported_at="2026-12-02T03:00:00Z",comparison=snapshot(),
              charts=[dict(time_s=[0,1],current_A=[2,2],voltage_V=[10,11],pwm=[0,1]),
                      dict(time_s=[.1,.5,1.1],current_A=[3,3,3],voltage_V=[10,11,11],pwm=[1,0,1])])
    response=client.post("/api/reports/comparison/pdf",json=body)
    assert response.status_code == 200 and response.content.startswith(b"%PDF-")
    # A missing measured gate is valid for preview/parameter comparison, but not for fault evidence.
    no_gate=json.dumps({**MAP,"pwm":None})
    assert client.post("/api/comparisons/diagnose",files=waves,data={"mapping_a":no_gate,"mapping_b":mapping}).status_code == 422
    baseline=dict(L_uH=82,rL_ohm=.31,Cw_pF=39,C_uF=470,rC_ohm=.18,ESL_nH=18,Ron_ohm=.052)
    replay=dict(mapping=no_gate,parameters=json.dumps(baseline),vin=28,resistance_ohm=6,frequency_hz=100000)
    rejected=client.post("/api/comparisons/model-reference",files={"file":waves["file_a"]},data=replay)
    assert rejected.status_code==422 and "PWM" in rejected.json()["detail"]


def v2_pair(*codes, **indicators):
    from backend.fault_v2 import assess
    from backend.knowledge_base.faults import enrich_diagnosis

    pair = snapshot()
    answer = dict(status="abnormal", reason="change", candidates=list(codes), evidence={},
                  interpretation="ambiguous" if len(codes) > 1 else "fault_candidate")
    pair["assessment"]["diagnosis"] = assess(enrich_diagnosis(answer), indicators)
    return pair


@pytest.mark.parametrize("problem", ["gate", "no_refutation", "missing_card", "unverified",
                                     "fallback", "uncertain", "altered_stage", "missing_pair"])
def test_v2_snapshot_rejects_impossible_conclusions(problem):
    from backend.knowledge_base.faults import DOC_IDS

    pair = v2_pair("output_load_step", "capacitor_leakage", port_r_ratio=1., port_c_ratio=1.,
                   port_g_change=.3, voltage_step_ratio=1.)
    if problem == "gate":
        pair = v2_pair("gate_drive_loss", "gate_source_damage")
    detection = pair["assessment"]["diagnosis"]
    stages = detection["v2"]
    decision = detection["agent"] = dict(status="decided", candidate=detection["candidates"][0],
        source_ids=[DOC_IDS[c] for c in detection["candidates"]], evidence_ids=list(stages["indicators"]),
        support=["Measured change"], contradictions=["Other case ruled out"], tools=["lookup_fault"])
    if problem != "gate":
        DeviceComparison.model_validate(pair)
    if problem == "no_refutation":
        decision["evidence_ids"].remove("voltage_step_ratio")
    elif problem == "missing_card":
        decision["source_ids"].pop()
    elif problem == "unverified":
        stages["a"] = ["C02"]
    elif problem in ("fallback", "uncertain"):
        decision["status"] = problem
    elif problem == "altered_stage":
        stages["b"] = ["F07"]
    elif problem == "missing_pair":
        stages["pann_status"] = "accepted"
        pair["runs"][0]["signals"] = []
    with pytest.raises(ValidationError):
        DeviceComparison.model_validate(pair)


def test_v2_snapshot_allows_honest_abstention_and_legacy_reports():
    pair = v2_pair("gate_drive_loss")
    detection = pair["assessment"]["diagnosis"]
    detection["agent"] = dict(status="fallback", reason="insufficient")
    assert DeviceComparison.model_validate(pair).assessment.diagnosis.v2.d == ["F12", "F13"]
    detection.pop("v2")
    assert DeviceComparison.model_validate(pair).assessment.diagnosis.v2 is None
