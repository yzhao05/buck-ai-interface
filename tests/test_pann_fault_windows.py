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
