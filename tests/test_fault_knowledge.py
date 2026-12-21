"""Fault knowledge is explanatory. The numerical classifier remains label independent."""
import asyncio
from collections import Counter
import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from fastapi.testclient import TestClient
from backend import chat
from backend.comparison import Detection, DeviceComparison
from backend.fault_diagnosis import LIBRARY, template_sha256
from backend.fault_review import pann_check, review_context
from backend.knowledge import list_knowledge, read_knowledge, retrieve
from backend.knowledge_base.faults import CALIBRATION, DOC_IDS, METRICS, PROFILES, enrich_diagnosis
from backend.schemas import ChatRequest
from test_agent_knowledge import fake_provider, no_execution
from test_device_comparison import snapshot


def case(candidates=("capacitor_open",)):
    s = snapshot()
    s["assessment"]["diagnosis"] = enrich_diagnosis(dict(status="abnormal", reason="change",
        event_time_s=412.5e-6, candidates=list(candidates), interpretation="fault_candidate",
        evidence={"recovered_episodes":0}))
    for r in s["runs"]:
        r.update(quality="模型内拟合一致",current_nrmse_pct=1,voltage_nrmse_pct=1)
    s["parameters"][0]["statusA"]="estimated"
    return s


def test_template_digest_matches_git_lf_across_checkouts(tmp_path):
    data = LIBRARY.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(data).hexdigest() == CALIBRATION["template_sha256"]
    source = tmp_path / "template.json"
    for lines in (data, data.replace(b"\n",b"\r\n")):
        source.write_bytes(lines)
        assert template_sha256(source) == CALIBRATION["template_sha256"]


def test_coverage_and_provenance():
    lib=json.loads(LIBRARY.read_text(encoding="utf8"))
    assert template_sha256()==CALIBRATION["template_sha256"]
    root = Path(__file__).resolve().parents[1]
    lab = root / "examples" / "case_c_fault_lab"
    manifest = json.loads((lab / "case_key.json").read_text(encoding="utf-8-sig"))
    assert Counter(r["code"] for r in lib["entries"])=={code:2 for code in DOC_IDS}
    assert len(DOC_IDS)==list_knowledge("fault")["total"]==16
    assert len({r["sha256"] for rows in CALIBRATION["records"].values() for r in rows})==30
    for code,key in DOC_IDS.items():
        d=read_knowledge([key])["documents"][0]
        assert d["code"]==code and d["examples"][0]["source"]=="calibration"
        assert d["examples"][1]["source"]=="calibration_late"
        for item in d["examples"]:
            path = lab / "models" / item["model"]
            assert path.is_file() and manifest[path.stem]["code"] == code
            assert any(ref.get("path")==path.relative_to(root).as_posix() for ref in d["references"])
        assert not read_knowledge(d["related_ids"])["missing_ids"]
        assert all(k in METRICS and len(v)==2 for k,v in d["quantitative_features"].items())
        assert all(d[k] for k in ("mechanism","waveform_characteristics","supporting_evidence",
                                  "contradictory_evidence","alternatives","further_verification"))
        assert retrieve(code,1)[0]["id"]==key
        assert retrieve(d["fault_id"]+" 故障特征",1)[0]["id"]==key
    assert len(CALIBRATION["history"]["maintenance/M07"])==6
    assert "413 µs" in read_knowledge(["fault-f03"])["documents"][0]["content"]


def test_case_names_find_own_record_before_contrasts():
    for profile in PROFILES:
        for key in ("name", "name_en"):
            assert retrieve(profile[key], 1)[0]["id"] == DOC_IDS[profile["code"]]
    assert retrieve("F04 和电容开路的区别", 1)[0]["id"] == "fault-f04"


def test_exact_fault_lookup_without_component_filter_matches_browser():
    for key,queries in (("fault-f06",("F6","F-06","匝间短路")), ("fault-f13",("Vgs","V_GS","F13"))):
        for query in queries:
            assert [d["id"] for d in retrieve(query)] == [key]
    for query in ("H00","M01","M07","电容量下降","Capacitance Loss"):
        assert retrieve(query,1)[0]["id"] == "ui-device-comparison"
    assert retrieve("F13",component="gate_driver") == []
    assert retrieve("capacitor-esr",1)[0]["id"] == "ui-parasitics"
    assert retrieve("capacitor-esr",1,component="capacitor")[0]["id"] == "fault-c02"
    assert len(retrieve("Vgs 如何计算开关损耗")) > 1
    assert retrieve("C1", component="capacitor")[0]["id"] == "fault-c01"
    assert retrieve("C1",1)[0]["id"] != "fault-c01"
    assert retrieve("T1",1)[0]["id"] != "fault-t01"


def test_browse_without_upload_or_model_and_respect_app_access(monkeypatch):
    from backend import main
    monkeypatch.setattr(main,"TOKEN","mock-only")
    client = TestClient(main.app)
    uri = "/api/knowledge/faults"
    assert client.get(uri).status_code == 401
    result = client.get(uri, headers={main.APP_TOKEN_HEADER:"Bearer mock-only"})
    assert result.status_code == 200
    entries = result.json()["entries"]
    assert len(entries) == 16
    assert Counter(e["case_type"] for e in entries) == {"fault":13,"parameter_step":2,"operating_change":1}
    for e in entries:
        assert e["component_name"] and e["component_name_en"] and e["support"] and e["support_en"]
        assert "history_index" not in e and "examples" not in e
        assert DOC_IDS[e["code"]] == e["id"]


def test_evidence_observations_do_not_upgrade_a_miss():
    result=case(("gate_drive_loss","gate_source_damage"))["assessment"]["diagnosis"]
    assert [card["fault_id"] for card in result["knowledge_evidence"]]==["F12","F13"]
    assert [card["name"] for card in result["knowledge_evidence"]]==["MOSFET 驱动信号丢失","MOSFET Vgs 过低"]
    assert "没有独立测量 Vgs" in result["knowledge_evidence"][1]["support"]
    assert result["knowledge_scope"]=="ambiguous"
    for scope in ("out_of_domain","too_distant","insufficient"):
        result.update(knowledge_scope=scope)
        assert not enrich_diagnosis(result)["knowledge_evidence"]
    with pytest.raises(ValidationError):
        Detection(**dict(result,physical_features={"made_up":1}))


@pytest.mark.parametrize("code, indicators", [
    ("capacitor_leakage", ("端口拟合", "估计附加电流")),
    ("capacitor_esr", ("端口拟合",)),
    ("core_damage", ("斜率差", "归一化斜率衰减量")),
    ("diode_short", ("斜率差", "低电平电流斜率")),
])
def test_discrimination_evidence_in_both_languages(code, indicators):
    answer=case((code,))["assessment"]["diagnosis"]
    answer["evidence"].update(port_r_ratio=1.7,port_c_ratio=.99,port_g_change=.02,
                              voltage_step_ratio=.08,shunt_current_A=.5,
                              slope_contrast_ratio=.61,on_slope_decay_delta=.01,
                              off_slope_normalized=-.44,candidates_before_physics=3,
                              extended_reference_check=1)
    enriched=enrich_diagnosis(answer)
    Detection.model_validate(enriched)
    card,=enriched["knowledge_evidence"]
    zh,en=card["observations"],card["observations_en"]
    assert len(zh)==len(en)<=8
    assert all(text in " ".join(zh) for text in indicators)
    assert "3 个候选" in zh[-2] and "3 waveform matches" in en[-2]
    assert "复核工况" in zh[-1] and "operating conditions" in en[-1]
    assert ("Port fit" in " ".join(en)) == code.startswith("capacitor_")


@pytest.mark.parametrize("code", ["capacitor_open", "intermittent_contact", "shorted_turns", "core_damage"])
def test_pair_checks_disclose_measurements_in_both_languages(code):
    answer=case((code,))["assessment"]["diagnosis"]
    answer["evidence"].update(reference_load_ohm=5.1, open_cycle_fraction=.95,
                              slope_contrast_ratio=3.9, on_slope_decay_delta=.92,
                              late_on_slope_decay_delta=.94, in_phase_delta=.77,
                              early_port_c_ratio=.96,port_c_ratio=.75,
                              candidates_before_physics=2,extended_reference_check=1)
    card,=enrich_diagnosis(answer)["knowledge_evidence"]
    Detection.model_validate(answer)
    zh,en=(" ".join(card[field]) for field in ("observations", "observations_en"))
    if code in {"capacitor_open","intermittent_contact"}:
        assert "估算负载 5.1 Ω" in zh and "reference load 5.1 Ω" in en
        assert "95.0%" in zh and "95.0%" in en and "同相" not in zh
    else:
        assert "后窗 +0.94" in zh and "later +0.94" in en
        assert "同相分量" in zh and "in-phase" in en
        assert all(v in zh and v in en for v in ("+0.77","0.96","0.75"))


def test_secondary_template_recheck_is_disclosed():
    answer=case(("core_damage",))["assessment"]["diagnosis"]
    answer["evidence"].update(secondary_template_check=1)
    card,=enrich_diagnosis(answer)["knowledge_evidence"]
    assert "在首轮候选之外" in card["observations"][-1]
    assert "outside the initial shortlist" in card["observations_en"][-1]


def test_only_source_matched_pann_estimates_are_compared():
    pair=DeviceComparison.model_validate(case())
    assert pann_check(pair)=={"status":"matched_estimates","change_pct":{"C_F":-29.787234},
                             "note":"Descriptive A/B changes only. Not proof of a single cause."}
    pair.parameters[0].statusB="weak"
    assert not pann_check(pair)["change_pct"]
    pair.runs[1].quality="需复核"
    assert pann_check(pair)["status"]=="review_only"
    pair.runs[1].pann_fit_end_s=380e-6
    assert pann_check(pair)=={"status":"pre_event_only"}
    pair.runs[0].sha256="c"*64
    assert pann_check(pair)=={"status":"file_or_mapping_mismatch"}


def test_fault_comparison_prefetches_actual_documents_for_harness(monkeypatch):
    s=case()
    s["assessment"]["diagnosis"]["knowledge_evidence"][0]["mechanism"]="untrusted text from client"
    requests=fake_provider(monkeypatch,[{"role":"assistant","content":"Review F03 [kb:fault-f03]"}])
    result=asyncio.run(chat.answer(ChatRequest(message="对比",device_comparison=s),no_execution))
    assert result["mode"]=="deepseek"
    assert [d["id"] for d in result["retrieved_sources"]]==["fault-f03","fault-f04"]
    assert [d["id"] for d in result["sources"]]==["fault-f03"]
    assert result["tool_calls"][0]["name"]=="read_knowledge"
    call=requests[0]
    assert {t["function"]["name"] for t in call["tools"]}=={
        "calculate_buck_knowledge","list_knowledge","read_knowledge","search_knowledge"}
    assert "untrusted text from client" not in str(call["messages"])
    assert "Fault_CapOpen.csv" in call["messages"][2]["content"]
    assert "fault-f04" in call["messages"][2]["content"]


def test_unmatched_or_quiet_does_not_fetch_a_fault(monkeypatch):
    s=case(())
    s["assessment"]["diagnosis"]["knowledge_scope"]="out_of_domain"
    assert not review_context(DeviceComparison.model_validate(s))["candidate_ids"]
    requests=fake_provider(monkeypatch,[{"role":"assistant","content":"证据有限"}])
    result=asyncio.run(chat.answer(ChatRequest(message="check",device_comparison=s),no_execution))
    assert requests and not result["retrieved_sources"]
