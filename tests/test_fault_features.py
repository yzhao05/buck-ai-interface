"""Physical evidence must stay independent of signature calibration and names."""
import json

import numpy as np
import pytest

from backend.fault_diagnosis import compare_waveforms
from backend.fault_features import physical_features


PERIOD = 10e-6


def triangle(samples=4001):
    idx = np.arange(samples)
    phase = idx % 100
    i = 1 + np.minimum(phase / 40, (100-phase) / 60)
    return np.column_stack((idx*1e-7, i, 12+.2*i, phase < 40))


def test_healthy_triangle_on_two_unequal_grids():
    ref = triangle()
    # Denser near the gate; a row-count duty calculation would be incorrect.
    mask = (np.arange(len(ref)) % 100 < 45) | (np.arange(len(ref)) % 4 == 0)
    observed = ref[mask]
    result, signature, _ = compare_waveforms(observed, ref)
    assert result["status"] == "normal" and signature is None
    feature = result["physical_features"]
    assert feature["before"] is feature["after"] is None
    assert feature["recovery"]["status"] == "no_event"
    tail = feature["tail"]
    assert tail["cycles"] == pytest.approx(8)
    assert tail["observed"] == pytest.approx({
        "current_mean_A": 1.5, "voltage_mean_V": 12.3,
        "current_peak_A": 2., "voltage_peak_V": 12.4,
        "current_min_A": 1., "voltage_min_V": 12.2,
        "current_pp_A": 1., "voltage_pp_V": .2,
        "current_ripple_A": .88151041667, "voltage_ripple_V": .17630208333,
        "on_slope_A_per_us": .25, "off_slope_A_per_us": -1/6,
        "dv_di_ohm": .2, "duty_pct": 40., "gate_edges": 16
    })
    assert max(abs(v) for v in tail["delta"].values()) < 1e-10
    json.dumps(result, allow_nan=False)


def test_before_after_and_gate_loss_no_invented_slopes():
    ref = triangle()
    obs = ref.copy()
    obs[1500:, 1:] = [0, 9, 0]
    result, _, _ = compare_waveforms(obs, ref)
    x = result["physical_features"]
    assert physical_features(obs, ref, x["period_s"], x["event_time_s"]) == x
    assert x["before"]["end_s"] == x["after"]["start_s"] == result["event_time_s"]
    assert x["before"]["cycles"] == pytest.approx(2.)
    assert x["before"]["delta"]["current_mean_A"] == pytest.approx(0, abs=.01)
    assert x["after"]["delta"]["current_mean_A"] < -1.4
    assert x["tail"]["delta"]["voltage_mean_V"] == pytest.approx(-3.3)
    assert x["tail"]["delta"]["duty_pct"] == pytest.approx(-40)
    assert x["tail"]["observed"]["gate_edges"] == 0
    for key in ("on_slope_A_per_us", "off_slope_A_per_us", "dv_di_ohm"):
        assert x["tail"]["observed"][key] is None
        assert x["tail"]["delta"][key] is None
    assert x["recovery"]["status"] == "persistent"
    assert x["recovery"]["recovery_count"] == 0
    assert x["recovery"]["first_recovery_s"] is None
    json.dumps(result, allow_nan=False)


def test_two_transient_excursions_then_return_to_reference():
    ref = triangle()
    obs = ref.copy()
    obs[1200:1500, 2] -= .5
    obs[2400:2700, 2] -= .5
    x = compare_waveforms(obs, ref)[0]["physical_features"]
    rec = x["recovery"]
    assert rec["status"] == "recovered"
    assert rec["recovery_count"] == 2
    assert rec["first_recovery_s"] == pytest.approx(3*PERIOD, abs=PERIOD)
    assert 6 <= rec["abnormal_cycles"] <= 8
    assert rec["observed_cycles"] > rec["abnormal_cycles"]


def test_short_event_does_not_borrow_healthy_cycles_or_report_recovery():
    ref = triangle(4051)
    obs = ref.copy()
    obs[4000:, 1] += 1
    x = compare_waveforms(obs, ref)[0]["physical_features"]
    assert x["tail"]["start_s"] == x["event_time_s"]
    assert 0 < x["tail"]["cycles"] < 1
    assert x["tail"]["observed"]["current_pp_A"] is None
    assert x["tail"]["observed"]["current_ripple_A"] is None
    assert x["recovery"]["status"] == "insufficient_data"
    assert x["recovery"]["observed_cycles"] == 0


def test_spike_retained_in_raw_extrema_without_dominating_robust_ripple():
    ref = triangle()
    obs = ref.copy()
    obs[3201::100, 2] += 32.
    tail = physical_features(obs, ref, PERIOD)["tail"]
    assert tail["observed"]["voltage_peak_V"] > 44
    assert tail["observed"]["voltage_pp_V"] > 31
    assert tail["observed"]["voltage_ripple_V"] < .3


def test_invalid_pair_and_insufficient_slope_signal():
    ref = triangle()
    obs = ref.copy()
    obs[:, 2] += 10
    assert compare_waveforms(obs, ref)[0]["physical_features"] is None
    ref[:, 1] = 1.
    tail = physical_features(ref, ref, PERIOD)["tail"]
    assert tail["observed"]["dv_di_ohm"] is None
    assert tail["observed"]["on_slope_A_per_us"] == pytest.approx(0)
    assert physical_features(ref, ref, 0.) is None
