import numpy as np
import pytest
from pydantic import ValidationError

from backend.full_stage_circuit import simulate
from backend.pann_adapter import available
from backend.pann_full_stage import fit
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


@pytest.mark.parametrize("invalid", [dict(pwm_source="controller"), dict(capacitor_esr_ohm=None),
                                     dict(capacitance_f=5e-4), dict(inductance_h=4e-5)])
def test_full_pann_execution_requires_measured_gate_and_only_two_unknowns(invalid):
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
    assert training["best_training_loss"] < training["epoch_history"][0]["loss"]
    assert [item["epoch"] for item in training["epoch_history"]] == list(range(11))
