"""Display-only measurements on paired Buck records. No fault labels or ranking.

Inputs have columns (time in seconds, iL in A, terminal voltage in V, measured
gate 0/1). The two grids may differ. Integrals use linear analog interpolation
and zero-order hold for the gate. Peaks use original points in [start, end).
"""
import numpy as np


BINS = 16  # time bins per reference period used by the paired detector


def bin_means(record, times):
    # Exact integral of piecewise-linear analog and zero-order-held digital samples.
    t, y = record[:, 0], record[:, 1:4]
    dt = np.diff(t)
    dy = np.diff(y, axis=0)
    dy[:, 2] = 0.
    total = np.vstack((np.zeros(3), np.cumsum(dt[:, None] * (y[:-1] + dy / 2), axis=0)))
    index = np.clip(np.searchsorted(t, times, side="right") - 1, 0, len(t) - 2)
    offset = (times-t[index])[:, None]
    integrals = total[index] + offset * (y[index] + .5 * dy[index] * offset / dt[index, None])
    return np.diff(integrals, axis=0) / np.diff(times)[:, None]


def deviation_mask(delta, initial):
    """Use exactly the paired detector's prefix and sustained-change rule."""
    center = np.median(initial, axis=0)
    floor = np.maximum([.005, .003, .12], 6*np.quantile(abs(initial-center), .90, axis=0))
    score = np.max(np.abs(delta-center)/floor, axis=1)
    flags = score > 1.
    sustained = np.convolve(flags.astype(int), np.ones(4, dtype=int), mode="full")[3:len(flags)+3] >= 3
    return center, flags & sustained


def _slopes(t, analog, edges, gate):
    """Median slope on measured high/low plateaus, not proof of conduction."""
    bounds = np.r_[t[0], edges, t[-1]]
    spans = np.diff(bounds)
    # Trim both ends of each plateau to avoid switching spikes. Require real
    # observations there; interpolation must not fabricate resolution.
    first, last = bounds[:-1]+.2*spans, bounds[:-1]+.8*spans
    enough = np.searchsorted(t, last, side="right")-np.searchsorted(t, first) >= 3
    if not len(edges) or not enough.any():
        return None, None, None
    grid = first[enough, None] + spans[enough, None]*np.linspace(0., .6, 7)
    high = gate[np.searchsorted(t, grid[:, 3], side="right")-1] > .5
    # Slope of the best-fit line through seven equally spaced time samples.
    weights = np.arange(-3., 4.) / 28.
    di, dv = (np.interp(grid, t, channel) @ weights for channel in analog.T)
    slopes = di/(spans[enough]*.1*1e6)
    # Local terminal dVo/diL is not a component ESR. Reject small swings.
    use = np.abs(6*di) > .02
    return (float(np.median(slopes[high])) if high.any() else None,
            float(np.median(slopes[~high])) if (~high).any() else None,
            float(np.median(dv[use]/di[use])) if use.any() else None)


def _metrics(record, start, end, period):
    t = record[:, 0]
    # Snap nanoscopic timing roundoff around a window edge to the sample.
    eps = period*1e-9
    lo, hi = np.searchsorted(t, [start-eps, end-eps])
    inside = record[lo:hi]
    if not len(inside):
        return None
    peaks = np.max(inside[:, 1:3], axis=0)
    troughs = np.min(inside[:, 1:3], axis=0)
    # Integrate with exact interpolated endpoints. Use only the left sample
    # of each interval for gate duty, including clipped intervals.
    a, b = np.searchsorted(t, start+eps, side="right"), hi
    x = np.r_[start, t[a:b], end]
    analog = np.column_stack([np.interp(x, t, col) for col in record[:, 1:3].T])
    gate = record[np.clip(np.searchsorted(t, x+eps, side="right")-1, 0, len(t)-1), 3]
    means = np.trapezoid(analog, x, axis=0)/(end-start)
    duty = 100*np.dot(gate[:-1], np.diff(x))/(end-start)
    edge_idx = np.flatnonzero(np.diff(gate[:-1]))+1
    edge_count = len(edge_idx) + int(lo > 0 and abs(t[lo]-start)<=eps and record[lo, 3]!=record[lo-1, 3])
    on, off, ratio = _slopes(x, analog, x[edge_idx], gate)
    # The raw peak-to-peak retains switching spikes. The 5–95% range
    # uses equal phase weights, not adaptive-sampler point frequencies.
    pp, ripple = (None, None), (None, None)
    count = int(np.floor((end-start)/period+1e-8))
    if count:
        boundaries = start+period*np.arange(count+1)
        idx = np.searchsorted(t, boundaries-eps)
        if np.min(np.diff(idx)) >= 3:
            pp = np.mean([np.ptp(record[l:r, 1:3], axis=0) for l,r in zip(idx[:-1],idx[1:])], axis=0)
        if np.max(np.diff(x)) <= period/16 + eps:
            grid = boundaries[:-1,None]+period*np.arange(64)/64
            ripple = [np.mean(np.diff(np.quantile(np.interp(grid, t, col), [.05,.95], axis=1), axis=0))
                      for col in record[:, 1:3].T]
    values = dict(current_mean_A=means[0], voltage_mean_V=means[1],
                  current_peak_A=peaks[0], voltage_peak_V=peaks[1],
                  current_min_A=troughs[0], voltage_min_V=troughs[1],
                  current_pp_A=pp[0], voltage_pp_V=pp[1],
                  current_ripple_A=ripple[0], voltage_ripple_V=ripple[1],
                  on_slope_A_per_us=on, off_slope_A_per_us=off, dv_di_ohm=ratio,
                  duty_pct=np.clip(duty, 0, 100))
    return {**{k:float(v) if v is not None and np.isfinite(v) else None for k,v in values.items()},
            "gate_edges": edge_count}


def _window(record, reference, start, end, period):
    if end-start < period*1e-8:
        return None
    observed, healthy = (_metrics(a, start, end, period) for a in (record, reference))
    if observed is None or healthy is None:
        return None
    delta = {k:v-healthy[k] if v is not None and healthy[k] is not None else None
             for k,v in observed.items()}
    return dict(start_s=float(start), end_s=float(end), cycles=float((end-start)/period),
                observed=observed, reference=healthy, delta=delta)


def _recovery(mask, cycles, period):
    """Count full periods with sustained waveform deviation, not component resets."""
    n = min(int(np.floor(cycles+1e-8)), len(mask)//BINS)
    changed = mask[:n*BINS].reshape((n, BINS)).any(axis=1)
    active = False
    quiet = count = 0
    first = None
    for i, flag in enumerate(changed):
        if flag:
            active, quiet = True, 0
        elif active:
            quiet += 1
            if quiet == 3:
                if first is None:
                    first = float((i-2)*period)
                count += 1
                active = False
    # Do not infer recovery from a truncated tail. A partial last cycle can
    # invalidate a claimed return, but never count as a full abnormal cycle.
    status = "insufficient_data"
    if n >= 3 and changed.any():
        if active:
            status = "persistent" if not quiet else "insufficient_data"
        elif not mask[n*BINS:].any():
            status = "recovered"
    return dict(status=status, abnormal_cycles=int(changed.sum()), observed_cycles=n,
                recovery_count=count, first_recovery_s=first)


def physical_features(record, reference, period_s, event_time_s=None, *, event_mask=None):
    """Measure synchronized, validated records. event_mask starts at event_time_s.

    Two periods on each side of onset, then up to eight periods at the end.
    Recovery means three consecutive full periods without a sustained paired
    deviation. It does not imply a component recovered. None means unavailable.
    """
    start = float(max(reference[0, 0], record[0, 0]))
    end = float(min(reference[-1, 0], record[-1, 0]))
    p = float(period_s)
    if not np.isfinite(p) or p <= 0 or not (0 < (end-start)/p < 3001):
        return None
    before = after = None
    recovery = dict(status="no_event", abnormal_cycles=0, observed_cycles=0,
                    recovery_count=0, first_recovery_s=None)
    if event_time_s is not None:
        event = float(event_time_s)
        if not start <= event < end:
            return None
        before = _window(record, reference, max(start, event-2*p), event, p)
        after = _window(record, reference, event, min(end, event+2*p), p)
        if event_mask is None:
            # Standalone use with the five healthy prefix cycles required by
            # the paired detector. The live path reuses its mask directly.
            bins = int(np.floor((end-start)*BINS/p+1e-8))
            times = np.minimum(end, start+np.arange(bins+1)*p/BINS)
            if end-times[-1] > p*1e-7:
                times = np.r_[times, end]
            healthy = bin_means(reference, times)
            scale = np.r_[np.maximum(np.quantile(np.abs(healthy[:, :2]), .9, axis=0), 1e-8), 1.]
            delta = (bin_means(record, times)-healthy)/scale
            _, flags = deviation_mask(delta, delta[:5*BINS])
            event_mask = flags[round((event-start)*BINS/p):]
        recovery = _recovery(event_mask, (end-event)/p, p)
    tail = _window(record, reference, max(start if event_time_s is None else event, end-8*p), end, p)
    return dict(period_s=p, event_time_s=event_time_s, before=before, after=after,
                tail=tail, recovery=recovery)
