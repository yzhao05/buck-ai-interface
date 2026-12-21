from types import SimpleNamespace

import numpy as np
import pytest

from backend.pann_fault_windows import refine, training_prefix


def wave(kind):
    ticks = np.arange(80*64+1)
    cycle = ticks//64
    phase = ticks % 64 / 64
    ripple = 1-abs(phase*2-1)
    post = cycle >= 40
    current = 2+ripple
    voltage = 15+.18*ripple
    gate = phase < .6
    if kind == "open":
        voltage[post] = 6*current[post]
    if kind in ("twice", "once"):
        spike = ((cycle >= 40) & (cycle < 48)) | ((kind == "twice") & (cycle >= 63) & (cycle < 70))
        voltage[spike] = 15+2*ripple[spike]
    if kind in ("winding", "diode"):
        gate[post] = phase[post] < .9
        current[post] = .01*ripple[post] if kind=="winding" else 2*ripple[post]-1
        current[40*64-3:40*64] = 0.
    return np.c_[ticks/64*1e-5, current, voltage, gate]


@pytest.mark.parametrize("kind,expected", [
    ("open", "capacitor_open"), ("twice", "intermittent_contact"),
    ("winding", "winding_open"), ("diode", "diode_open")])
def test_independent_cycle_evidence(kind, expected):
    inputs = wave(kind)
    matches = (["winding_open", "diode_open"] if kind in ("winding", "diode")
               else ["capacitor_open", "intermittent_contact", "capacitor_esr"])
    ev = {"period_s": 1e-5}
    assert refine(inputs, matches, ev, .0004) == [expected]
    if kind == "twice":
        assert ev["recovered_episodes"] == 2
    # Insufficient cycle resolution must leave the original hypotheses intact.
    assert refine(inputs[::8], matches, ev, .0004) == matches


def test_conservative_screening():
    choices = ["intermittent_contact", "capacitor_esr"]
    assert refine(wave("once"), choices, {"period_s": 1e-5}, .0004) == choices
    opts = SimpleNamespace(vin=28., frequency_hz=100000., resistance_ohm=6., controller=None)
    assert training_prefix(wave("healthy"), opts) is None
    for kind in ["open", "twice"]:
        train = wave(kind)[:56*64+1]
        stop, reason = training_prefix(train, opts)
        assert train[stop-1, 0] < .0004 and reason=="capacitor_path"
        assert training_prefix(train[:40*64], opts) is None
    opts.vin = 24
    assert training_prefix(wave("open"), opts) is None


CAPACITOR = ["capacitor_open", "intermittent_contact", "capacitor_esr"]


def capacitor_pair(load, *, intermittent=False):
    """Excite the healthy RC port, then disconnect its branch after cycle 40."""
    reference = wave("healthy")
    t, current, voltage, _ = reference.T
    current += 15/load - 2.5
    current[:32*64] += .6*np.sin(2*np.pi*t[:32*64]/(16e-5))
    # The input contains only time, iL, Vo and PWM. The load must be fitted.
    u = np.empty_like(t)
    u[0] = 14.
    for k in range(len(t)-1):
        branch = (load*current[k]-u[k])/(load+.18)
        u[k+1] = u[k]+branch*(t[k+1]-t[k])/470e-6
    voltage[:] = (u+.18*current)/(1+.18/load)
    signal = reference.copy()
    if intermittent:
        for start, stop in [(40, 48), (63, 70)]:
            section = slice(start*64, stop*64)
            signal[section, 2] = 15+2*(current[section]-15/load)
    else:
        signal[40*64:, 2] = load*current[40*64:]
    return signal, reference


@pytest.mark.parametrize("load", [5., 7.])
@pytest.mark.parametrize("intermittent", [False, True])
def test_paired_capacitor_evidence_uses_measured_load(load, intermittent):
    signal, reference = capacitor_pair(load, intermittent=intermittent)
    evidence = {"period_s": 1e-5}
    expected = "intermittent_contact" if intermittent else "capacitor_open"
    assert refine(signal, CAPACITOR, evidence, .0004, reference=reference) == [expected]
    assert evidence["reference_load_ohm"] == pytest.approx(load, rel=.02)
    assert evidence["open_cycle_fraction"] == (0. if intermittent else 1.)
    assert evidence["recovered_episodes"] == (2 if intermittent else 0)
    assert evidence["candidates_before_physics"] == len(CAPACITOR)


@pytest.mark.parametrize("case", ["once", "truncated", "short"])
def test_two_complete_powered_recoveries_required(case):
    signal, reference = capacitor_pair(5., intermittent=True)
    if case == "once":
        signal[63*64:] = reference[63*64:]
    elif case == "truncated":
        # Only two complete cycles are visible after the second high-resistance interval.
        signal, reference = signal[:72*64+1], reference[:72*64+1]
    else:
        # Low slope and ripple on a collapsed output are not a recovery.
        signal[70*64:, 2] = .18*signal[70*64:, 1]
    evidence = {"period_s": 1e-5}
    assert refine(signal, CAPACITOR, evidence, .0004, reference=reference) == CAPACITOR
    assert evidence["recovered_episodes"] == 1
    assert "candidates_before_physics" not in evidence


def test_open_branch_needs_consistent_slope_span_and_persistence():
    signal, reference = capacitor_pair(7.)
    # One normal cycle contradicts persistent opening without proving intermittency.
    signal[55*64:56*64] = reference[55*64:56*64]
    evidence = {"period_s": 1e-5}
    assert refine(signal, CAPACITOR, evidence, .0004, reference=reference) == CAPACITOR
    assert .90 < evidence["open_cycle_fraction"] < 1.
    assert evidence["recovered_episodes"] == 0
    # A gate-dependent voltage offset preserves plateau slopes but changes ripple.
    signal[40*64:, 2] = 7*signal[40*64:, 1]+4*(signal[40*64:, 3]-.5)
    evidence = {"period_s": 1e-5}
    assert refine(signal, CAPACITOR, evidence, .0004, reference=reference) == CAPACITOR
    assert evidence["open_cycle_fraction"] == 0.


def test_unusable_reference_does_not_default_to_six_ohms():
    signal, reference = capacitor_pair(6.)
    evidence = {"period_s": 1e-5}
    assert refine(signal, CAPACITOR, evidence, .0004, reference=reference[:31*64]) == CAPACITOR
    assert "reference_load_ohm" not in evidence
