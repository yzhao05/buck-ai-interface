import gzip
from io import StringIO
from pathlib import Path
from uuid import uuid4
from collections import OrderedDict

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend import main
from backend import fault_diagnosis
from backend.data import read_csv, suggest_mapping
from backend.fault_diagnosis import compare_waveforms, diagnose
from backend.schemas import Mapping


def waves(num_points=4001):
    idx=np.arange(num_points)
    t=idx*1e-7
    gate=(idx%100<40).astype(float)
    return np.column_stack((t,2+np.sin(2*np.pi*idx/100),12+.05*np.cos(2*np.pi*idx/100),gate))


def csv_text(samples):
    data = StringIO()
    np.savetxt(data, samples, delimiter=",", header="time,iL,vo,pwm", comments="")
    return data.getvalue()


@pytest.mark.parametrize(("filename", "expected"), [
    ("Run_1a95006e7b.csv.gz", "mosfet_short"),
    ("Run_1f7974f0ac.csv.gz", "mosfet_open"),
])
def test_distributed_plecs_records_and_signature_library(filename, expected):
    directory = Path(__file__).resolve().parents[1] / "examples" / "case_c_fault_lab" / "samples"

    def read_sample(name):
        with gzip.open(directory / name, "rb") as fixture:
            data = read_csv(fixture.read(), "anonymous.csv")
        return data, Mapping(**suggest_mapping(data))

    result = diagnose(*read_sample(filename), *read_sample("healthy_C.csv.gz"))
    assert result["status"] == "abnormal"
    assert result["candidates"] == [expected]
    assert abs(result["event_time_s"] - 403e-6) < 1e-6


def test_equal_waveforms_and_late_sensor_change():
    healthy=waves()
    same=compare_waveforms(healthy.copy(),healthy)[0]
    assert same["status"]=="normal" and same["event_time_s"] is None
    current=healthy.copy()
    current[1700:,2]-=.8
    result,signature,_=compare_waveforms(current,healthy)
    assert result["status"]=="abnormal" and signature is not None
    assert abs(result["event_time_s"]-current[1700,0])<1e-6


def test_unmatched_prefix_short_window_or_missing_gate_timing():
    healthy=waves()
    other=healthy.copy(); other[:,2]*=1.3
    assert compare_waveforms(other,healthy)[0]["reason"]=="baseline_mismatch"
    assert compare_waveforms(healthy[:-500],healthy)[0]["status"]=="inconclusive"
    other=healthy.copy();other[:,3]=0
    assert compare_waveforms(healthy,other)[0]["reason"]=="reference_timing"


def test_low_duty_reference_rejects_missing_gate_at_power_up():
    healthy = waves()
    healthy[:, 3] = (np.arange(len(healthy)) % 100 < 4)
    observed = healthy.copy()
    observed[:, 3] = 0
    assert compare_waveforms(observed, healthy)[0]["reason"] == "baseline_mismatch"


def test_supported_cycle_limit_is_reported_separately():
    # Only the event timestamps are needed to reach the duration guard.
    t = np.arange(6202) * 5e-6
    gate = np.arange(len(t)) % 2
    signal = np.column_stack((t, t, t, gate))
    assert compare_waveforms(signal, signal)[0]["reason"] == "cycle_limit"


def test_resolved_small_excursion_does_not_backdate_later_fault():
    healthy = waves()
    observed = healthy.copy()
    observed[1100:1200, 2] += .003  # visible to the fine onset search only
    observed[1800:, 2] += 1
    result = compare_waveforms(observed, healthy)[0]
    assert result["status"] == "abnormal"
    assert result["event_time_s"] == pytest.approx(observed[1800, 0], abs=1e-6)


def test_sustained_change_in_incomplete_last_cycle():
    healthy = waves(4081)
    observed = healthy.copy()
    observed[4023:, 2] -= .8

    result, signature, _ = compare_waveforms(observed, healthy)

    assert result["status"] == "abnormal"
    assert result["event_time_s"] == pytest.approx(
        observed[4023, 0], abs=result["evidence"]["time_resolution_s"]
    )
    assert 0 < result["evidence"]["post_event_cycles"] < 1
    assert signature is None
    assert result["candidates"] == []


def test_matching_gate_phase_with_different_sample_grids():
    healthy = waves(4081)
    edges = np.flatnonzero(np.diff(healthy[:, 3]))
    keep = np.unique(np.r_[np.arange(0, len(healthy), 3), edges, edges + 1, len(healthy) - 1])
    observed = healthy[keep]

    result = compare_waveforms(observed, healthy)[0]

    assert result["status"] == "normal"
    assert result["event_time_s"] is None
    assert result["candidates"] == []


def test_asynchronous_reference_is_inconclusive_despite_same_analog_channels():
    observed = waves()
    reference = observed.copy()
    reference[:, 3] = ((np.arange(len(reference)) + 25) % 100 < 40).astype(float)

    result = compare_waveforms(observed, reference)[0]

    assert result["status"] == "inconclusive"
    assert result["reason"] == "baseline_mismatch"
    assert result["evidence"]["peak_current_delta_A"] == pytest.approx(0)
    assert result["evidence"]["peak_voltage_delta_V"] == pytest.approx(0)
    assert result["event_time_s"] is None
    assert result["candidates"] == []


def test_out_of_calibration_range_keeps_event_and_withholds_cause():
    def dataset(samples):
        return read_csv(csv_text(samples).encode(), "wave.csv")

    healthy = waves()
    healthy[:, 2] += 400
    observed = healthy.copy()
    observed[1300:, 2] -= 50
    assert compare_waveforms(observed, healthy)[1] is not None
    reference = dataset(healthy)
    mapping = Mapping(**suggest_mapping(reference))

    result = diagnose(dataset(observed), mapping, reference, mapping)

    assert result["status"] == "abnormal"
    assert result["event_time_s"] == pytest.approx(observed[1300, 0], abs=1e-6)
    assert result["evidence"]["peak_voltage_delta_V"] == pytest.approx(50)
    assert result["candidates"] == []
    assert "signature_distance" not in result["evidence"]


@pytest.mark.parametrize("gate_continues", [True, False])
def test_lost_gate_candidates_require_a_low_measured_gate(monkeypatch, gate_continues):
    healthy = waves()
    observed = healthy.copy()
    observed[1300:, 2] -= 1
    if not gate_continues:
        observed[1300:, 3] = 0
    _, feature, domain = compare_waveforms(observed, healthy)
    # Pin a perfect template match to exercise the independent physics check.
    trained = {"domain": domain, "feature_scale": np.ones_like(feature), "distance_limit": 1.,
               "entries": [{"code": "gate_drive_loss", "feature": feature}]}
    monkeypatch.setattr(fault_diagnosis, "_library", lambda: trained)
    reference = read_csv(csv_text(healthy).encode(), "same.csv")
    dataset = read_csv(csv_text(observed).encode(), "same.csv")
    mapping = Mapping(**suggest_mapping(reference))
    result = diagnose(dataset, mapping, reference, mapping)
    assert result["status"] == "abnormal"
    assert result["candidates"] == ([] if gate_continues else ["gate_drive_loss", "gate_source_damage"])
    assert result["interpretation"] == "ambiguous"


def test_fault_endpoint_preserves_owner_boundary(monkeypatch):
    monkeypatch.setattr(main, "datasets", OrderedDict())
    client=TestClient(main.app)
    data=StringIO()
    np.savetxt(data,waves(),delimiter=',',header='time,iL,vo,pwm',comments='')
    first,second=str(uuid4()),str(uuid4())
    headers=lambda user:{"X-Session-ID":user,**({main.APP_TOKEN_HEADER:"Bearer "+main.TOKEN} if main.TOKEN else {})}
    def upload(user):
        response=client.post('/api/datasets',files={'file':('wave.csv',data.getvalue(),'text/csv')},headers=headers(user))
        assert response.status_code==200
        return response.json()
    a,b=upload(first),upload(second)
    body={'dataset_id':a['dataset_id'],'mapping':a['suggested_mapping'],'reference_dataset_id':b['dataset_id'],'reference_mapping':b['suggested_mapping']}
    assert client.post('/api/fault-diagnosis',json=body,headers=headers(first)).status_code==404
    body['reference_dataset_id']=a['dataset_id']
    resp=client.post('/api/fault-diagnosis',json=body,headers=headers(first))
    assert resp.status_code==200 and resp.json()['status']=='normal'
    body['reference_mapping']={**a['suggested_mapping'],'pwm':None}
    assert client.post('/api/fault-diagnosis',json=body,headers=headers(first)).status_code==422


def test_fault_and_chat_reference_slots_do_not_evict_each_other(monkeypatch):
    monkeypatch.setattr(main, "datasets", OrderedDict())
    client = TestClient(main.app)
    headers = {"X-Session-ID": str(uuid4())}
    if main.TOKEN:
        headers[main.APP_TOKEN_HEADER] = "Bearer " + main.TOKEN
    files = {"file": ("wave.csv", csv_text(waves()), "text/csv")}

    def upload(query):
        response = client.post("/api/datasets" + query, files=files, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()["dataset_id"]

    def status(identifier):
        return client.get("/api/datasets/" + identifier, headers=headers).status_code

    current = upload("")
    old_chat = upload("?reference=true")
    old_fault = upload("?reference=true&reference_purpose=fault")
    new_chat = upload("?reference=true")
    assert status(old_fault) == 200
    new_fault = upload("?reference=true&reference_purpose=fault")
    assert [status(key) for key in (current, old_chat, old_fault, new_chat, new_fault)] == [200, 404, 404, 200, 200]
    invalid = client.post("/api/datasets?reference_purpose=fault", files=files, headers=headers)
    assert invalid.status_code == 422
