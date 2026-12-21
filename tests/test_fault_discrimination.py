"""Synthetic terminal-waveform tests independent of the fault library and CSV files."""
import numpy as np
import pytest

from backend.fault_discrimination import _port, discriminate, paired_domain
from backend.fault_diagnosis import compare_waveforms

PERIOD = 10e-6
SAMPLES = 96
EVENT = 23.375 * PERIOD
PORT = ["capacitor_leakage", "output_load_step", "capacitance_loss", "capacitor_esr"]
SWITCH = ["core_damage", "shorted_turns", "diode_short", "mosfet_open"]


def waveform(*, external=0., internal=0., capacitance=430e-6, esr=.16,
             ripple=1., curvature=0., interruption=None, event=EVENT):
    """Prescribe PWM ripple and integrate a loaded series-R capacitor in SI units.

    The external shunt draws terminal current, the internal shunt drains
    the ideal capacitor behind the series resistance. Both have units S.
    """
    idx = np.arange(60*SAMPLES+1)
    t = idx * (PERIOD/SAMPLES)
    after = idx >= round(event/PERIOD*SAMPLES)
    phase = idx % SAMPLES / SAMPLES
    gate = phase < .5
    f = 2*phase
    rise = f + after*curvature*f*(1-f)
    triangle = np.where(gate, rise, 2-f)
    current = (2.5 + .45*np.sin(2*np.pi*t/(17*PERIOD))
               + .9*np.where(after, ripple, 1.)*(triangle-.5))
    if interruption == "decay":
        current *= np.clip(1-(t-event)/(1.5*PERIOD), 0., 1.)
    elif interruption == "open":
        current[after] = 0.

    g = .17 + external*after
    leak = internal*after
    r = np.where(after, esr, .16)
    c = np.where(after, capacitance, 430e-6)
    u = np.empty_like(t)
    u[0] = 14.
    for k in range(len(t)-1):
        branch = (current[k]-g[k]*u[k])/(1+r[k]*g[k])
        u[k+1] = u[k] + PERIOD/SAMPLES*(branch-leak[k]*u[k])/c[k]
    voltage = (u+r*current)/(1+r*g)
    return np.column_stack((t, current, voltage, gate))


@pytest.fixture(scope="module")
def healthy():
    return waveform()


def choose(signal, healthy, pool, event=EVENT):
    evidence = {"period_s": PERIOD}
    candidates = discriminate(signal, healthy, list(pool), evidence, event)
    return candidates, evidence


@pytest.mark.parametrize("onset", [19.875*PERIOD, 30.25*PERIOD])
def test_internal_and_external_shunts_with_equal_dc_conductance(healthy, onset):
    # Moving a shunt behind the ESR adds that ESR to its DC path.
    load = .075
    internal = waveform(internal=load/(1-.16*load), event=onset)
    external = waveform(external=load, event=onset)
    # Detection can trail the physical change by a fraction of a cycle.
    leakage, slow = choose(internal, healthy, PORT, onset+.25*PERIOD)
    step, fast = choose(external, healthy, PORT, onset+.25*PERIOD)
    assert leakage == ["capacitor_leakage"]
    assert step == ["output_load_step"]
    assert slow["port_g_change"] == pytest.approx(load/.17, rel=.04)
    assert fast["port_g_change"] == pytest.approx(slow["port_g_change"], rel=.04)
    assert abs(slow["voltage_step_ratio"]) < .15
    assert fast["voltage_step_ratio"] == pytest.approx(1., abs=.15)


def test_late_detection_does_not_turn_a_load_step_into_leakage():
    # A noisy startup raises the paired detector's change threshold. A load
    # step can already have happened when the slower voltage drift crosses it.
    reference = waveform()
    signal = waveform(external=.04)
    rng = np.random.default_rng(123)
    for record in (reference, signal):
        record[:, 2] += rng.normal(0., .022, len(record)) * (record[:, 0] < 5*PERIOD)
    answer, _, _ = compare_waveforms(signal, reference)
    assert answer["status"] == "abnormal"
    candidates, _ = choose(signal, reference, PORT, answer["event_time_s"])
    assert candidates in (PORT, ["output_load_step"])


def test_capacitor_changes_have_distinct_port_evidence(healthy):
    loss, c = choose(waveform(capacitance=280e-6), healthy, PORT)
    esr, r = choose(waveform(esr=.52), healthy, PORT)
    assert loss == ["capacitance_loss"]
    assert esr == ["capacitor_esr"]
    assert c["port_c_ratio"] == pytest.approx(280/430, rel=.06)
    assert c["port_r_ratio"] == pytest.approx(1., abs=.05)
    assert r["port_r_ratio"] > 2.5
    assert max(abs(c["port_g_change"]), abs(r["port_g_change"])) < .05


@pytest.mark.parametrize("params, expected", [
    ({"ripple": 1.7}, "core_damage"),
    ({"ripple": 1.7, "curvature": .55}, "shorted_turns"),
    ({"ripple": .58}, "diode_short"),
    ({"interruption": "decay"}, "mosfet_open"),
])
def test_pwm_slope_curvature_and_current_decay(healthy, params, expected):
    result, evidence = choose(waveform(**params), healthy, SWITCH)
    assert result == [expected]
    assert evidence["candidates_before_physics"] == len(SWITCH)


def test_conflicting_port_and_slope_evidence_preserves_both_families(healthy):
    signal = waveform(ripple=1.7, capacitance=280e-6)
    candidates, evidence = choose(signal, healthy, PORT+SWITCH)
    assert evidence["port_c_ratio"] == pytest.approx(280/430, rel=.06)
    assert evidence["slope_contrast_ratio"] == pytest.approx(1.7, rel=.1)
    assert abs(evidence["on_slope_decay_delta"]) < .1
    assert candidates == PORT+SWITCH
    assert "candidates_before_physics" not in evidence


@pytest.mark.parametrize("params, pool", [
    ({"interruption": "open"}, SWITCH),  # no residual current to support MOSFET open
    ({"ripple": .58}, ["mosfet_open", "shorted_turns"]),  # F11 outside the candidate set
    ({"internal": .04, "external": .04}, PORT),  # intermediate step
    ({"esr": .52, "event": 40*PERIOD}, PORT),  # late-only change
    ({"capacitance": 280e-6, "event": 0.}, PORT),  # mismatched healthy prefix
    ({"external": .075}, ["diode_open", "winding_open"]),  # no supported candidates
    ({"external": .075}, ["capacitor_leakage"]),  # never replace a lone signature
])
def test_uncertain_or_unmatched_evidence_preserves_order(healthy, params, pool):
    result, evidence = choose(waveform(**params), healthy, pool)
    assert result == pool
    assert "candidates_before_physics" not in evidence


@pytest.mark.parametrize("window", [
    slice(15*SAMPLES, None),  # short healthy prefix
    slice(None, 36*SAMPLES),  # too little post-event evidence
    slice(None, None, 6),  # fewer than 30 samples per cycle
])
def test_insufficient_coverage_preserves_candidates(healthy, window):
    result, evidence = choose(waveform(external=.075)[window], healthy[window], PORT)
    assert result == PORT
    assert evidence == {"period_s": PERIOD}


def test_port_rejects_unexcited_and_rank_deficient_data():
    i = np.linspace(1., 4., 400)
    assert _port(np.column_stack((np.ones_like(i), i)), PERIOD) is None
    assert _port(np.column_stack((i, 3*i)), PERIOD) is None


def test_domain_current_extension_still_requires_frequency_and_healthy_physics(healthy):
    center = np.array([PERIOD, 3., 15., 2., 14., .5])
    tolerance = .18*center
    wider = center.copy()
    wider[1] *= 1.3
    assert paired_domain(healthy, wider, center, tolerance)
    flat = healthy.copy()
    flat[:, 1] = 2.
    assert not paired_domain(flat, wider, center, tolerance)
    for domain in (center.copy(), wider):
        domain[0] *= 1.1
        assert not paired_domain(healthy, domain, center, tolerance)


def secondary_review(signal, healthy, primary, nearby):
    evidence = {"period_s": PERIOD}
    choices = discriminate(signal, healthy, list(primary), evidence, EVENT, secondary=nearby)
    return choices, evidence


@pytest.mark.parametrize("params, primary, nearby", [
    ({"external": .075}, ["core_damage"], "output_load_step"),
    ({"ripple": 1.7}, ["capacitor_leakage", "capacitor_esr"], "core_damage"),
])
def test_secondary_recovers_only_nearby_load_or_inductance_templates(healthy, params, primary, nearby):
    signal = waveform(**params)
    original, _ = choose(signal, healthy, primary)
    assert original == primary
    choices, evidence = secondary_review(signal, healthy, primary, [nearby])
    assert choices == [nearby]
    assert evidence["secondary_template_check"] == 1
    assert "slope_contrast_ratio" in evidence and "port_g_change" in evidence


@pytest.mark.parametrize("params, nearby", [
    ({}, ["core_damage", "output_load_step"]),  # unchanged signal
    ({"external": .075, "ripple": 1.7}, ["core_damage", "output_load_step"]),  # conflicting
    ({"external": .075}, ["core_damage"]),  # the load template is too far away
    ({"internal": .075}, ["capacitor_leakage"]),  # no secondary recovery for F01
])
def test_secondary_insufficient_or_conflicting_evidence_preserves_primary(healthy, params, nearby):
    primary = ["capacitance_loss", "shorted_turns"]
    choices, evidence = secondary_review(waveform(**params), healthy, primary, nearby)
    assert choices == primary
    assert "secondary_template_check" not in evidence


@pytest.mark.parametrize("curvature,expected", [(0., "core_damage"), (1.8, "shorted_turns")])
def test_cross_family_recheck_needs_strong_phase_and_two_windows(healthy, monkeypatch, curvature, expected):
    from backend import fault_discrimination as physics

    signal = waveform(ripple=1.7, curvature=curvature)
    primary = ["capacitance_loss"]
    nearby = ["shorted_turns", "core_damage"]
    result, evidence = secondary_review(signal, healthy, primary, nearby)
    assert result == [expected]
    assert evidence["secondary_template_check"] == 1
    assert evidence["late_slope_contrast_ratio"] == pytest.approx(1.7, rel=.1)
    assert secondary_review(signal, healthy, primary, [x for x in nearby if x != expected])[0] == primary
    monkeypatch.setattr(physics, "_in_phase", lambda *args: None)
    assert secondary_review(signal, healthy, primary, nearby)[0] == primary


def test_port_change_rules_out_cross_family_override(healthy):
    primary = ["capacitance_loss"]
    signal = waveform(ripple=1.7, curvature=1.8, capacitance=280e-6)
    result, evidence = secondary_review(signal, healthy, primary, ["shorted_turns", "core_damage"])
    assert evidence["in_phase_delta"] > .4 and evidence["port_c_ratio"] < .8
    assert result == primary
    assert "secondary_template_check" not in evidence


def test_secondary_requires_both_port_fit_and_pwm_plateaus(healthy):
    signal = waveform(external=.075)
    # Long gate plateaus preserve mean duty but cannot validate switching slopes.
    after = signal[:, 0] >= EVENT
    signal[after, 3] = (np.arange(len(signal))[after] // (2*SAMPLES)) % 2
    choices, evidence = secondary_review(signal, healthy, ["core_damage"], ["output_load_step"])
    assert "voltage_step_ratio" in evidence and "slope_contrast_ratio" not in evidence
    assert choices == ["core_damage"]

    signal = waveform(ripple=1.7)
    signal[:12*SAMPLES, 1] = 2.  # no current excitation for the initial port fit
    choices, evidence = secondary_review(signal, healthy, ["capacitor_leakage"], ["core_damage"])
    assert "on_slope_decay_delta" in evidence and "port_g_change" not in evidence
    assert choices == ["capacitor_leakage"]


@pytest.mark.parametrize("protected", [
    "winding_open", "mosfet_open", "capacitor_short", "intermittent_contact", "gate_drive_loss",
])
def test_secondary_preserves_hard_fault_or_gate_candidates(healthy, protected):
    primary = [protected, "capacitor_leakage"]
    choices, evidence = secondary_review(waveform(external=.075), healthy, primary, ["output_load_step"])
    assert choices == primary
    assert "secondary_template_check" not in evidence


def test_domain_extension_checks_startup_current_against_ramp_spread(healthy):
    center = np.array([PERIOD, 3., 15., 2., 14., .5])
    domain = center.copy()
    domain[3] = 1.3
    assert paired_domain(healthy, domain, center, .18*center)
    for startup in (.4, 3.2):
        domain[3] = startup
        assert not paired_domain(healthy, domain, center, .18*center)


@pytest.mark.parametrize("ripple, voltage", [(1.55, 12.5), (.76, 17.5)])
def test_domain_extension_rejects_implausible_voltage_to_off_slope_ratio(ripple, voltage):
    reference = waveform(ripple=ripple, event=0.)
    center = np.array([PERIOD, 3., 15., 2., 14., .5])
    domain = center.copy()
    domain[3] = 1.28
    assert paired_domain(reference, domain, center, .18*center)
    domain[2] = voltage
    assert abs(voltage-center[2]) < .18*center[2]
    assert not paired_domain(reference, domain, center, .18*center)


@pytest.mark.parametrize("drift", [-.6, .6])
def test_in_phase_removes_linear_drift_and_skips_missing_cycles(healthy, drift):
    from backend.fault_discrimination import _in_phase

    record = healthy.copy()
    cycles = np.arange(len(record))/SAMPLES
    # The 50% duty gate's fundamental is a sine. A 60° lead has cosine 0.5.
    record[:, 1] = 40 + .2*np.sin(2*np.pi*cycles + np.pi/3) + drift*cycles
    assert _in_phase(record, EVENT, PERIOD) == pytest.approx(.5, abs=.01)
    record[(cycles >= 31) & (cycles < 34), 3] = 0.
    assert _in_phase(record, EVENT, PERIOD) == pytest.approx(.5, abs=.01)


@pytest.mark.parametrize("missing", ["cycles", "current", "gate"])
def test_in_phase_requires_enough_observable_fundamentals(healthy, missing):
    from backend.fault_discrimination import _in_phase

    record = healthy.copy()
    if missing == "cycles":
        record = record[record[:, 0] < EVENT+8*PERIOD]
    elif missing == "current":
        record[:, 1] = 2.
    else:
        record[:, 3] = np.arange(len(record)) % SAMPLES < 2  # pulses too narrow
    assert _in_phase(record, EVENT, PERIOD) is None


@pytest.mark.parametrize("early_bend, late_bend, late_ripple", [
    (.55, 0., 1.7), (0., .55, 1.7), (.55, .55, 1.), (0., 0., 1.),
])
def test_recovery_or_changed_curvature_in_second_window_prevents_inductor_choice(
        healthy, early_bend, late_bend, late_ripple):
    signal = waveform(ripple=1.7, curvature=early_bend)
    later = waveform(ripple=late_ripple, curvature=late_bend)
    cut = np.searchsorted(signal[:, 0], EVENT+10.5*PERIOD)
    signal[cut:] = later[cut:]
    choices, evidence = choose(signal, healthy, SWITCH)
    assert evidence["slope_contrast_ratio"] == pytest.approx(1.7, rel=.08)
    assert evidence["late_slope_contrast_ratio"] == pytest.approx(late_ripple, rel=.08)
    assert (evidence["on_slope_decay_delta"] > .4) == bool(early_bend)
    assert (evidence["late_on_slope_decay_delta"] > .4) == bool(late_bend)
    assert choices == SWITCH


def test_inductor_requires_late_gate_plateaus(healthy):
    signal = waveform(ripple=1.7, curvature=.55)
    signal[signal[:, 0] >= EVENT+10.5*PERIOD, 3] = 0.
    choices, evidence = choose(signal, healthy, SWITCH)
    assert evidence["on_slope_decay_delta"] > .4
    assert "late_slope_contrast_ratio" not in evidence
    assert choices == SWITCH


@pytest.mark.parametrize("curvature, contrary_phase", [(.55, 0.), (0., .65)])
def test_phase_can_contradict_two_consistent_slope_windows(healthy, monkeypatch, curvature, contrary_phase):
    from backend import fault_discrimination as physics

    signal = waveform(ripple=1.7, curvature=curvature)
    monkeypatch.setattr(physics, "_in_phase", lambda a, *_: contrary_phase if a is signal else 0.)
    choices, evidence = choose(signal, healthy, SWITCH)
    assert evidence["in_phase_delta"] == contrary_phase
    assert evidence["late_slope_contrast_ratio"] > 1.5
    assert choices == SWITCH


@pytest.mark.parametrize("case", ["confirmed", "tail_bias", "missing_early", "weak_phase"])
def test_inductor_and_capacitance_conflict_requires_independent_evidence(healthy, monkeypatch, case):
    from backend import fault_discrimination as physics

    signal = waveform(ripple=1.7, curvature=.55 if case == "weak_phase" else 1.8,
                      capacitance=280e-6 if case == "confirmed" else 430e-6)
    fit = physics._port

    def observed_port(values, period):
        if case == "missing_early" and len(values) == 24*physics.BINS:
            return None
        port = fit(values, period)
        # Simulate bias only in the long tail fit of the higher-ripple signal.
        if (case != "confirmed" and len(values) == 32*physics.BINS
                and np.ptp(values[:, 0]) > np.ptp(healthy[:, 1])):
            return physics.Port(port.resistance, .65*port.capacitance, port.conductance)
        return port

    monkeypatch.setattr(physics, "_port", observed_port)
    pool = ["shorted_turns", "core_damage", "capacitance_loss"]
    choices, evidence = choose(signal, healthy, pool)
    assert evidence["port_c_ratio"] == pytest.approx(.65, abs=.04)
    assert (evidence["in_phase_delta"] > .4) == (case != "weak_phase")
    if case == "tail_bias":
        assert evidence["early_port_c_ratio"] == pytest.approx(1., abs=.04)
        assert choices == ["shorted_turns"]
    else:
        assert choices == pool
        if case == "confirmed":
            assert evidence["early_port_c_ratio"] == pytest.approx(.65, abs=.04)
        else:
            assert "early_port_c_ratio" not in evidence


def test_v2_preserves_recovery_counterevidence(healthy):
    from backend.fault_v2 import can_narrow, measure

    signal = waveform(ripple=1.7, curvature=.55)
    cut = np.searchsorted(signal[:, 0], EVENT+10.5*PERIOD)
    signal[cut:] = healthy[cut:]
    candidates = ["shorted_turns", "core_damage"]
    choices, evidence = choose(signal, healthy, candidates)
    assert choices == candidates
    metrics = measure(signal, healthy, dict(event_time_s=EVENT, candidates=choices, evidence=evidence))
    assert metrics["on_slope_decay_delta"] > .4
    assert metrics["late_slope_contrast_ratio"] == pytest.approx(1.)
    assert not can_narrow(["F06", "F07"], "F06", metrics)
