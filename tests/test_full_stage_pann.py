import numpy as np
import pytest
from pydantic import ValidationError

from backend import pann_full_stage
from backend.controller import PROFILE
from backend.full_stage import PARTS
from backend.full_stage_circuit import STEP, simulate
from backend.pann_adapter import available
from backend.pann_full_stage import _joint_seed, fit
from backend.schemas import FitOptions, FitOptionsDraft


def settings():
    return dict(mode="FULL_STAGE", method="pann", pwm_source="measured", epochs=10,
                inductor_resistance_ohm=.21, winding_capacitance_f=4e-9,
                capacitor_esr_ohm=.12, capacitor_esl_h=2e-7, switch_resistance_ohm=.24)


def test_omitted_pwm_source_matches_full_stage_method():
    values = settings()
    del values["pwm_source"]
    assert FitOptions(**values).pwm_source == "measured"
    assert FitOptions(mode="FULL_STAGE").pwm_source == "controller"


def test_joint_initialization_separates_capacitor_charge_and_unknown_esr():
    opts = FitOptions(mode="FULL_STAGE", method="pann", vin=28, resistance_ohm=6, frequency_hz=1e5)
    truth = [53e-6, .27, 51e-12, 385e-6, .17, 19e-9, .07]
    t = np.arange(2501)*1e-7
    gate = (np.arange(len(t))%100 < 45).astype(float)
    y = simulate(t,gate,opts.vin,opts.resistance_ohm,truth,opts.frequency_hz)
    parts = [part[2] for part in PARTS]
    seeded = _joint_seed(np.column_stack((t,y,gate)),(t,gate),opts,parts,list(range(7)),STEP,PROFILE)
    assert {"L_H","C_F","rC_ohm","rL_ohm","Ron_ohm"}.issubset(seeded)
    np.testing.assert_allclose(np.array(parts)[[0,3,4]],np.array(truth)[[0,3,4]],rtol=.02)


def test_joint_fit_sends_native_sampling_interval_and_reports_fallback(monkeypatch):
    opts = FitOptions(mode="FULL_STAGE", method="pann")
    # Cropped, constant record: no integral, plateau, or startup seed is available.
    t = np.arange(1, 8194) * 2e-9
    train = np.column_stack((t, np.zeros((len(t), 3))))
    gate_t = np.r_[0., t]

    def capture(**payload):
        loss_times = np.asarray(payload["train"])[:, 0]
        assert np.median(np.diff(loss_times)) > 1.5 * payload["median_training_sample_step_s"]
        assert payload["median_training_sample_step_s"] == pytest.approx(2e-9, rel=1e-10, abs=0)
        return payload["parts"], {"parameter_at_bound": False}

    monkeypatch.setattr(pann_full_stage.importlib.util, "find_spec", lambda name: True)
    monkeypatch.setattr(pann_full_stage, "train_model", capture)
    _, diagnostics = fit(train, opts, (gate_t, np.zeros_like(gate_t)))
    training = diagnostics["pann"]
    assert training["initialization"] == "nominal starting scale"
    assert training["waveform_seeded_parameters"] == []
    assert set(training["initialization_sources"]) == {part[0] for part in PARTS}


def test_unchanged_startup_candidate_does_not_count_as_waveform_seed(monkeypatch):
    opts = FitOptions(mode="FULL_STAGE", method="pann")
    t = np.arange(101) * 100e-9
    train = np.column_stack((t, np.zeros((len(t), 3))))
    parts = [part[2] for part in PARTS]
    monkeypatch.setattr(pann_full_stage, "simulate", lambda times, *args, **kw: np.zeros((len(times), 2)))
    seeded = _joint_seed(train, (t, train[:, 3]), opts, parts, list(range(7)), STEP, PROFILE)
    assert seeded == {}


@pytest.mark.parametrize("invalid", [dict(pwm_source="controller"),
                                     dict(capacitance_f=5e-4), dict(inductance_h=4e-5)])
def test_full_pann_execution_requires_measured_gate_and_unknown_lc(invalid):
    draft = FitOptionsDraft(**{**settings(), **invalid})
    with pytest.raises(ValidationError):
        FitOptions(**draft.model_dump())


@pytest.mark.skipif(not available(), reason="Requires local or configured worker PyTorch")
def test_measured_full_pann_keeps_parasitics_and_trains_only_lc():
    opts = FitOptions(**settings())
    truth = [130e-6, .21, 4e-9, 83e-6, .12, 2e-7, .24]
    t = np.arange(1801)*1e-7
    gate = (np.arange(len(t))%100 < 45).astype(float)
    y = simulate(t, gate, opts.vin, opts.resistance_ohm, truth, opts.frequency_hz)
    # A cropped training segment still needs all gate edges from power-up.
    result, diag = fit(np.column_stack((t, y, gate))[100:], opts, (t, gate))
    training = diag["pann"]
    assert {k for k,v in diag["parameter_status"].items() if v == "estimate"} == {"L_H", "C_F"}
    assert all(result[i] == truth[i] for i in (1, 2, 4, 5, 6))
    assert training["gate_transitions"] == np.count_nonzero(np.diff(gate))
    assert training["initial_state_mode"] == "model_power_up"
    assert training["initialization_sources"] == {"L_H": "weighted integral", "C_F": "weighted integral"}
    assert training["best_training_loss"] < training["epoch_history"][0]["loss"]
    assert [item["epoch"] for item in training["epoch_history"]] == list(range(11))


@pytest.mark.parametrize("fixed", [{}, {"winding_capacitance_f": 0., "inductor_resistance_ohm": .21}])
@pytest.mark.skipif(not available(), reason="Requires local or configured worker PyTorch")
def test_joint_full_pann_trains_only_blank_parameters(fixed):
    opts = FitOptions(mode="FULL_STAGE", method="pann", epochs=10, **fixed)
    truth = [130e-6, .21, fixed.get("winding_capacitance_f", 4e-9), 83e-6, .12, 2e-7, .24]
    t = np.arange(1801)*1e-7
    gate = (np.arange(len(t))%100 < 45).astype(float)
    y = simulate(t, gate, opts.vin, opts.resistance_ohm, truth, opts.frequency_hz)
    result, diag = fit(np.column_stack((t, y, gate)), opts, (t, gate))
    training = diag["pann"]
    keys = [key for key, field, _, _ in PARTS if field not in fixed]
    assert training["trainable_parameters"] == keys
    assert training["optimizer"] == "damped_gauss_newton"
    assert 0 < training["accepted_updates"] <= training["completed_epochs"] <= opts.epochs
    assert training["completed_epochs"] == len(training["epoch_history"])-1
    assert np.isfinite(diag["identifiability_condition_number"])
    assert training["best_training_loss"] < training["epoch_history"][0]["loss"]
    selected = training["epoch_history"][training["best_epoch"]]
    for i, (key, field, _, _) in enumerate(PARTS):
        assert selected[key] == result[i]
        if field in fixed:
            assert all(row[key] == fixed[field] for row in training["epoch_history"])
        else:
            assert diag["parameter_status"][key] == "estimate"
            assert any(row[key] != training["epoch_history"][0][key] for row in training["epoch_history"])
