import asyncio
import gzip
import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend import chat, main
from backend.comparison import DeviceComparison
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
