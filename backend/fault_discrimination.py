"""Independent physical checks for paired, single-event Case C waveforms.

All time windows are relative to measured gate transitions or the detected
change. Coefficients describe this terminal model, not measured part values.
There is no access to filenames, injection times or nominal part settings.
"""
from dataclasses import dataclass

import numpy as np

from .fault_features import BINS, bin_means


CAPACITOR = {"capacitor_leakage", "output_load_step", "capacitance_loss", "capacitor_esr"}
SWITCHING = {"core_damage", "shorted_turns", "diode_short", "mosfet_open"}


@dataclass(frozen=True)
class Port:
    resistance: float
    capacitance: float
    conductance: float


def _port(values, period):
    """Robust integral fit of v = b + r*i + a*∫i - d*∫v + ell*di/dt.

    In this approximation 1/a is an effective capacitance in µF and d/a
    is an effective parallel conductance in S. The derivative term absorbs
    part of the ESL transient. No direct differentiating of noisy voltage.
    """
    i, v = values[:, :2].T
    dt = period*1e6/BINS
    if len(i) < 10*BINS or np.ptp(i) < .12:
        return None
    qi, qv = (np.cumsum(x)*dt - .5*x*dt for x in (i, v))
    x = np.column_stack((np.ones(len(i)-2), i[1:-1], qi[1:-1], -qv[1:-1],
                         (i[2:]-i[:-2])/(2*dt)))
    y = v[1:-1]
    weights = np.ones_like(y)
    try:
        for _ in range(6):
            coef, _, rank, _ = np.linalg.lstsq(x*weights[:, None], y*weights, rcond=None)
            if rank != x.shape[1]:
                return None
            residual = np.abs(x @ coef - y)
            error = max(np.median(residual), 1e-9)
            weights = np.minimum(1., 1.5*error/(residual+1e-12))
    except np.linalg.LinAlgError:
        return None
    _, r, a, d, _ = coef
    if not (np.isfinite(coef).all() and error < .025 and .02 < r < 3 and .0003 < a < .04
            and .03 < d/a < 2):
        return None
    return Port(float(r), float(1/a), float(d/a))


def _plateaus(record, start, end, period):
    """Median high/low slopes and decay on high plateaus away from both edges."""
    t = record[:, 0]
    edges = np.flatnonzero(np.diff(record[:, 3]))+1
    left, right = t[edges[:-1]], t[edges[1:]]
    span = right-left
    mid = (right+left)/2
    high = record[edges[:-1], 3] > .5
    keep = ((mid >= start) & (mid < end) & (span > .065*period) & (span < .95*period)
            & (np.diff(edges) >= 6))
    if min(np.sum(keep & high), np.sum(keep & ~high)) < 4:
        return None
    width, high = span[keep], high[keep]
    frac = np.linspace(.15, .85, 29)
    ts = left[keep, None]+width[:, None]*frac
    current = np.interp(ts, t, record[:, 1])

    def slope(part):
        x = frac[part] - np.mean(frac[part])
        return (current[:, part] @ x)/(x @ x)/(width*1e6)

    full = slope(slice(None))
    rising = high & (full*width*1e6 > .10)
    decay = None
    if np.count_nonzero(rising) >= 4:
        change = slope(slice(0, 13)) - slope(slice(-13, None))
        decay = float(np.median(change[rising]/full[rising]*period/width[rising]))
    return float(np.median(full[high])), float(np.median(full[~high])), decay


def reference_load(healthy, period):
    """Estimate the shunt load from the excited healthy startup, in ohms."""
    t = healthy[:, 0]
    if t[-1]-t[0] < 32*period or np.max(np.diff(t)) > period/30:
        return None
    grid = t[0] + np.arange(32*BINS+1)*period/BINS
    port = _port(bin_means(healthy, grid), period)
    if port and .125 < port.conductance < .225:
        return 1/port.conductance
    return None


def paired_domain(healthy, domain, center, tolerance):
    """Keep frequency, voltage and PWM guards. Check wider startup current
    excursions only with a plausible independent healthy reference model.
    """
    difference = np.abs(domain-center)
    if abs(domain[0]/center[0]-1) > .04:
        return False
    if np.all(difference <= tolerance):
        return True
    if (np.any(difference[[2, 4, 5]] > tolerance[[2, 4, 5]]) or
            difference[1] > .40*center[1] or difference[3] > .90*center[3]):
        return False
    period = domain[0]
    t = healthy[:, 0]
    if t[-1]-t[0] < 40*period or np.max(np.diff(t)) > period/30:
        return False
    grid = t[0] + np.arange(32*BINS+1)*period/BINS
    port = _port(bin_means(healthy, grid), period)
    slopes = _plateaus(healthy, t[-1]-12*period, t[-1], period)
    if not port or not slopes:
        return False
    on, off, _ = slopes
    # Startup current scales with Vin/L. Normalize by the measured ramp
    # spread over a period and check the inferred L against the reference.
    if not (.075 < on < .30 and -.35 < off < -.12 and .22 < on-off < .60):
        return False
    startup = domain[3]/((on-off)*period*1e6)
    apparent_l = domain[2]/(-off)  # µH, neglecting diode and winding loss
    return (.09 < port.resistance < .30 and 310 < port.capacitance < 665 and
            .125 < port.conductance < .225 and .18 < startup < .65 and 48 < apparent_l < 120)


def _in_phase(record, event, period):
    """Median cosine of the PWM/current fundamental phase difference.

    Remove the linear ramp across each complete switching period. This
    relative feature is not a measurement of winding resistance or power.
    """
    t = record[:, 0]
    edges = t[1:][np.diff(record[:, 3]) > .5]
    keep = ((edges[:-1] >= event+2*period) & (edges[1:] <= event+19*period)
            & (abs(np.diff(edges)/period-1) < .03))
    if np.count_nonzero(keep) < 8:
        return None
    times = np.linspace(edges[:-1][keep], edges[1:][keep], BINS+1, axis=1)
    # Invalid cycles can leave gaps. Integrate over unique boundaries and
    # take only bins belonging to the retained complete cycles.
    grid, indices = np.unique(times.ravel(), return_inverse=True)
    values = bin_means(record, grid)[indices.reshape(times.shape)[:, :-1]]
    drift = np.diff(np.interp(times[:, [0, -1]], t, record[:, 1]), axis=1)[:, 0]
    mode = np.exp(-2j*np.pi*(np.arange(BINS)+.5)/BINS)/BINS
    gate = values[:, :, 2] @ mode
    current = values[:, :, 0] @ mode + drift/(2j*np.pi)
    valid = (abs(gate) > .075) & (abs(current) > .025)
    if np.count_nonzero(valid) < 8:
        return None
    cross = gate[valid]*np.conj(current[valid])
    return float(np.median(cross.real/abs(cross)))


def _inductor(signal, healthy, event, period, decay, evidence):
    """Require sustained slope changes in two disjoint post-event windows."""
    later = [_plateaus(a, event+11*period, event+19*period, period) for a in (signal, healthy)]
    if any(p is None or p[2] is None for p in later):
        return None
    (up, down, bend), (hi, lo, base_bend) = later
    if not (up > 0 > down and hi > 0 > lo and .18 < hi-lo < .60):
        return None
    late_gain, late_decay = (up-down)/(hi-lo), bend-base_bend
    evidence.update(late_slope_contrast_ratio=late_gain, late_on_slope_decay_delta=late_decay)
    if late_gain < 1.15:
        return None
    measured, nominal = (_in_phase(a, event, period) for a in (signal, healthy))
    phase = None
    if measured is not None and nominal is not None:
        phase = measured-nominal
        evidence["in_phase_delta"] = phase
    return inductor_choice(decay, late_gain, late_decay, phase)


def inductor_choice(decay, late_gain, late_decay, phase):
    """Use the same second-window and phase vetoes in B+, V2 fusion and Agent review."""
    if late_gain is None or late_gain < 1.15 or late_decay is None:
        return None
    if min(decay, late_decay) > .4 and (phase is None or phase > .1):
        return "shorted_turns"
    if max(abs(decay), abs(late_decay)) < .18 and (phase is None or abs(phase) < .25):
        return "core_damage"
    return None


def _switching(signal, healthy, event, period, x, ref, k, evidence):
    start, end = event+2*period, event+10*period
    measured, nominal = (_plateaus(a, start, end, period) for a in (signal, healthy))
    if not measured or not nominal:
        return None
    up, down, bend = measured
    hi, lo, base_bend = nominal
    spread = hi-lo
    if not (hi > 0 > lo and .18 < spread < .60):
        return None
    window = slice(k+2*BINS, k+10*BINS)
    scale = np.mean(np.abs(ref[window, 0]))
    voltage = np.mean(ref[window, 1])
    if scale < .2 or voltage < 5:
        return None
    gain, low = (up-down)/spread, down/spread
    activity = float(np.mean(np.abs(x[window, 0]))/scale)
    v_ratio = np.mean(x[window, 1])/voltage
    evidence.update(slope_contrast_ratio=gain, off_slope_normalized=low,
                    current_activity_ratio=activity)
    if not .5 < v_ratio < 1.3:
        return None
    # The sign of the mean current can change with fault impedance. Require
    # a surviving PWM response AND a falling low plateau, absent for F08/F10.
    if .15 < gain < .85 and low < -.20 and activity > .04:
        return "diode_short"
    if abs(gain) < .10 and abs(low) < .10 and activity < .025:
        initial = slice(k, k+2*BINS)
        # A winding open can also leave no current after two cycles.
        if np.mean(np.abs(x[initial, 0])) > .12*np.mean(np.abs(ref[initial, 0])):
            return "mosfet_open"
    if gain > 1.18 and up > 0 > down and bend is not None and base_bend is not None:
        decay = bend-base_bend
        evidence["on_slope_decay_delta"] = decay
        return _inductor(signal, healthy, event, period, decay, evidence)
    return None


def _capacitor(x, ref, period, k, evidence):
    # A persistent fault must differ from an initially comparable circuit.
    prefix = slice(BINS, 12*BINS)
    before, baseline = (_port(a[prefix], period) for a in (x, ref))
    if not before or not baseline or not (
        .85 < before.resistance/baseline.resistance < 1.15 and
        .88 < before.capacitance/baseline.capacitance < 1.12 and
        .8 < before.conductance/baseline.conductance < 1.2
    ):
        return None
    j = max(k+3*BINS, len(x)-32*BINS)
    if len(x)-j < 16*BINS:
        return None
    tail, base = (_port(a[j:], period) for a in (x, ref))
    if not tail or not base:
        return None
    z = tail.resistance/base.resistance
    c = tail.capacitance/base.capacitance
    g = tail.conductance/base.conductance-1
    evidence.update(port_r_ratio=z, port_c_ratio=c, port_g_change=g)
    if 1.5 < z < 10 and .70 < c < 1.5 and abs(g) < .12:
        # An intermittent branch may also look highly resistive in the tail.
        early = _port(x[k+BINS:k+12*BINS], period)
        if early and early.resistance/baseline.resistance > 1.5:
            return "capacitor_esr"
    # Closed-loop pulse timing may shift despite comparable mean duty.
    if not .8 < z < 1.2 or abs(np.mean(x[j:, 2]-ref[j:, 2])) > .10:
        return None
    if abs(g) < .09 and .2 < c < .88:
        return "capacitance_loss"
    if not (.12 < g < 1.1 and .70 < c < 1.3):
        return None
    # External shunt: a prompt voltage step comparable to r * extra current.
    # C1 leakage behind the ESR: gradual discharge, much smaller prompt step.
    extra = (tail.conductance-base.conductance)*np.median(ref[k-BINS:k, 1])
    scale = base.resistance*extra
    delta = x-ref
    drop = base.resistance*delta[:, 0] - delta[:, 1]
    quiet = drop[prefix]
    # A noisy startup can delay the change flag by several periods. Scan
    # from the end of the healthy prefix so a missed load edge cannot look
    # like slow leakage. Both medians exclude the transition itself.
    def steps(series):
        windows = np.lib.stride_tricks.sliding_window_view(series, 14)
        return np.median(windows[:, 9:], axis=1) - np.median(windows[:, :7], axis=1)

    # Estimate noise after the same two median filters as the event.
    quiet_steps = steps(quiet)
    noise = 1.4826*np.median(abs(quiet_steps-np.median(quiet_steps)))
    if scale <= max(8*noise, .015):
        return None
    jump = np.max(steps(drop[5*BINS:k+10]))/scale
    evidence.update(shunt_current_A=float(extra), voltage_step_ratio=float(jump))
    if -.2 < jump < .25:
        return "capacitor_leakage"
    if .7 < jump < 1.35:
        return "output_load_step"
    return None


def discriminate(signal, healthy, matches, evidence, event, *, secondary=(), trace=None):
    """Disambiguate supported signatures only. Abstain on conflicting evidence."""
    pool = set(matches)
    if not pool.intersection(CAPACITOR | SWITCHING):
        return matches
    period = evidence["period_s"]
    start = max(signal[0, 0], healthy[0, 0])
    end = min(signal[-1, 0], healthy[-1, 0])
    k = int(round((event-start)*BINS/period))
    n = int(np.floor((end-start)*BINS/period+1e-8))
    if (k < 12*BINS or n-k < 20*BINS or
            any(np.max(np.diff(a[:, 0])) > period/30 for a in (signal, healthy))):
        return matches
    grid = np.minimum(end, start+np.arange(n+1)*period/BINS)
    x, ref = (bin_means(a, grid) for a in (signal, healthy))
    # A duty transient can displace a load or inductive event from
    # the shortlist. Recheck in-domain templates with both families of
    # evidence, never overriding gate, hard open/short or contact candidates.
    fallback = set(secondary) - pool if pool <= (CAPACITOR | {"core_damage", "shorted_turns"}) else set()
    choices = set()
    if pool & SWITCHING or fallback:
        choices.add(_switching(signal, healthy, event, period, x, ref, k, evidence))
    if pool & CAPACITOR or fallback:
        choices.add(_capacitor(x, ref, period, k, evidence))
    choices.discard(None)
    if (choices == {"shorted_turns", "capacitance_loss"} and "shorted_turns" in pool
            and n-k >= 25*BINS and evidence.get("in_phase_delta", 0.) > .4):
        # A near-steady tail can poorly excite the integral fit. Recheck
        # during the transient. True concurrent capacitance loss or an
        # unobservable early window must preserve the conflict.
        early, baseline = (_port(a[k+BINS:k+25*BINS], period) for a in (x, ref))
        if early and baseline:
            ratio = early.capacitance/baseline.capacitance
            evidence["early_port_c_ratio"] = ratio
            if (.90 < ratio < 1.10 and .88 < early.resistance/baseline.resistance < 1.12
                    and .92 < early.conductance/baseline.conductance < 1.08):
                choices.remove("capacitance_loss")
    if trace is not None:
        trace["physical_checks"] = sorted(choices)
    if len(choices) == 1 and choices <= pool and len(matches) > 1:
        evidence["candidates_before_physics"] = len(matches)
        return list(choices)
    if len(choices) == 1 and choices <= fallback and "port_g_change" in evidence:
        r, c, g = (evidence[key] for key in ("port_r_ratio", "port_c_ratio", "port_g_change"))
        gain = evidence.get("slope_contrast_ratio")
        if gain is None or not (.88 < r < 1.12 and .85 < c < 1.15):
            return matches
        load = choices == {"output_load_step"} and .9 < gain < 1.1 and .8 < evidence["voltage_step_ratio"] < 1.2
        # The initial shortlist may contain only C or load changes. Recover
        # an inductive candidate only with two consistent gain windows and
        # a measurable, corroborating fundamental phase difference.
        phase = evidence.get("in_phase_delta")
        late_gain = evidence.get("late_slope_contrast_ratio")
        inductive = False
        if (phase is not None and late_gain is not None and abs(g) < .07
                and gain > 1.18 and abs(late_gain/gain-1) < .25):
            early, late = evidence["on_slope_decay_delta"], evidence["late_on_slope_decay_delta"]
            inductive = ((choices == {"core_damage"} and abs(phase) < .18
                          and max(abs(early), abs(late)) < .12) or
                         (choices == {"shorted_turns"} and phase > .4 and min(early, late) > .4))
        if load or inductive:
            evidence["secondary_template_check"] = 1
            return list(choices)
    return matches
