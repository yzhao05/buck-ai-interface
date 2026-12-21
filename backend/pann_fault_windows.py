"""Cycle evidence shared by measured-PWM PANN and the Case C paired classifier."""
import numpy as np

OPEN = {"winding_open", "diode_open"}


def _cycles(a, period):
    # Equal time weights even in dense PLECS switching-edge windows.
    t = a[:, 0]
    count = int(np.floor((t[-1]-t[0])/period+1e-6))
    if count < 8 or count > 3000 or np.max(np.diff(t)) > period/30:
        return None
    grid = t[0]+np.arange(count*64).reshape(count, 64)*period/64
    i, v = (np.interp(grid, t, col) for col in a[:, 1:3].T)
    g = a[np.searchsorted(t, grid, side="right")-1, 3] > .5
    # Estimate local dVo/dIL on flat gate plateaus. Reject samples near edges
    # (ESL spikes) and negligible current differences. This is not a DC ESR.
    on = np.lib.stride_tricks.sliding_window_view(g, 9, axis=1)
    di = i[:, 6:-2]-i[:, 2:-6]
    dv = v[:, 6:-2]-v[:, 2:-6]
    ok = (on.all(axis=2) | ~on.any(axis=2)) & (abs(di) > .02)
    ratios = np.divide(dv, di, out=np.full_like(di, np.inf), where=ok)
    n = ok.sum(axis=1)
    slope = np.sort(ratios, axis=1)[np.arange(count), n//2]
    slope[n < 8] = np.nan
    ripple = np.ptp(np.quantile(i, [.05, .95], axis=1), axis=0)
    voltage = np.ptp(np.quantile(v, [.05, .95], axis=1), axis=0)
    off = np.min(np.where(g, np.inf, i), axis=1)
    rapid = np.min(i[:, 6:]-i[:, :-6], axis=1)
    return slope, ripple, voltage, off, rapid, np.max(abs(i), axis=1), g.mean(axis=1)


def _starts(mask, length):
    if len(mask) < length:
        return np.array([], dtype=int)
    return np.flatnonzero(np.lib.stride_tricks.sliding_window_view(mask, length).all(axis=1))


def refine(signal, matches, evidence, event, *, reference=None):
    """Check existing hypotheses. Standalone Case C replay defaults to 6 Ω.

    Paired diagnosis always fits the load from the healthy reference.
    """
    capacitor = set(matches).intersection({"capacitor_open", "intermittent_contact"})
    if not capacitor and (len(matches) < 2 or not set(matches) <= OPEN):
        return matches
    period = evidence["period_s"]
    data = _cycles(signal, period)
    if data is None:
        return matches
    z, ripple, dv, off, _, peak, duty = data
    j = int(np.ceil((event-signal[0, 0])/period)) + 1
    if j < 6 or len(z)-j < 12:
        return matches
    chosen = None
    if capacitor:
        if reference is not None:
            from .fault_discrimination import reference_load
            load_ohm = reference_load(reference, period)
            if load_ohm is None:
                return matches
        else:
            load_ohm = 6.
        # With a disconnected branch Vo follows Rload*iL. Require both
        # local plateau slopes and whole-cycle ripple to support this.
        local = z/load_ohm
        span = dv/(np.maximum(ripple, .15)*load_ohm)
        times = signal[0, 0] + (np.arange(len(z))[:, None]+(np.arange(16)+.5)/16)*period
        def levels(a):
            return np.median(np.interp(times, a[:, 0], a[:, 2]), axis=1)
        v = levels(signal)
        healthy_v = levels(reference) if reference is not None else np.median(v[:j-1])
        powered = (healthy_v > 5.) & (v > .7*healthy_v) & (v < 1.3*healthy_v)
        valid = powered & (ripple > .15) & np.isfinite(local)
        high = valid & (local > .14) & (span > .14) & (dv > .8)
        normal = valid & (local > 0) & (local < .09) & (span < .10) & (dv < .9)
        opened = valid & (abs(local-1) < .15) & (abs(span-1) < .20) & (dv > 2)
        starts = _starts(high[j:], 3)
        returns = _starts(normal[j:], 3)
        episodes = 0
        last = -1
        for start in starts:
            if start <= last:
                continue
            later = returns[returns > start]
            if not len(later):
                break
            last = later[0]+2
            episodes += 1
        fraction = float(np.mean(opened[j:]))
        evidence.update(recovered_episodes=int(episodes), reference_load_ohm=float(load_ohm),
                        open_cycle_fraction=fraction, voltage_ripple_V=float(np.median(dv[j:j+5])))
        if episodes >= 2 and len(starts) and starts[0] <= 2:
            chosen = "intermittent_contact"
        elif fraction > .90 and not normal[j:].any():
            chosen = "capacitor_open"
        if chosen in matches and len(matches) > 1:
            evidence["candidates_before_physics"] = len(matches)
    else:
        pp = float(np.median(ripple[j:]))
        low = off[j:]
        low = low[np.isfinite(low)]
        if len(low) < 8:
            return matches
        reverse = float(np.median(low))
        evidence.update(current_ripple_A=pp, off_current_A=reverse)
        if np.median(duty[j:]) > .6:
            if pp < .10 and np.median(peak[j:]) < .08 and reverse > -.10:
                chosen = "winding_open"
            elif pp > .45 and reverse < -.18:
                chosen = "diode_open"
    return [chosen] if chosen in matches else matches


def training_prefix(train, options):
    """Exclude abrupt topology changes from the constant-parameter loss only.

    Never inspect the holdout. Use conservative gates specific to the validated
    28 V, 100 kHz, 6 ohm circuit. No training label or fault time is supplied.
    """
    if not np.allclose([options.vin, options.frequency_hz, options.resistance_ohm],
                       [28., 100000., 6.], rtol=1e-6) or options.controller is not None:
        return None
    period = 1/options.frequency_hz
    data = _cycles(train, period)
    if data is None:
        return None
    z, ripple, dv, off, rapid, peak, duty = data
    cap = (z > 1) & (dv > 1)
    normal = (z > 0) & (z < .5) & (dv < .9)
    # A sudden current collapse with the gate still active, or sustained
    # reversed off-state current with large ripple, invalidates the topology.
    quiet = (peak < .08) & (ripple < .10) & (duty > .5)
    reverse = (off < -.18) & (ripple > .45) & (duty > .5)
    for j in range(18, len(z)-4):
        if np.sum(normal[j-8:j]) < 6 or np.median(ripple[j-8:j]) < .25:
            continue
        if cap[j:j+5].all() and (np.median(z[j:j+5]) > 5 or len(_starts(normal[j+5:], 2))):
            reason = "capacitor_path"
        elif quiet[j:j+5].all() and min(rapid[j-2:j+1]) < -1:
            reason = "winding_path"
        elif reverse[j:j+5].all() and min(rapid[j-3:j+1]) < -1:
            reason = "freewheel_path"
        else:
            continue
        end = np.searchsorted(train[:, 0], train[0, 0]+(j-3)*period, side="right")
        if end >= 100:
            return end, reason
    return None
