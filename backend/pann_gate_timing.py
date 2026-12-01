"""Resolve coarse training gate timestamps using the continuous winding current."""
import numpy as np

from .full_stage import measured_replay_step
from .full_stage_circuit import TICK_TOLERANCE


def _crossing_tick(t, current, step, gate_change):
    # t[2] is the last old-level sample and t[3] the first new-level sample.
    # Exclude t[3] from both lines: the edge may already be inside this interval.
    ticks = (t-t[3])/step
    roundoff = np.spacing(np.max(np.abs(current)))
    current = current - current[2]  # A DC current offset must not set the crossing.
    def line(x, y):
        centered = x-x.mean()
        slope = np.dot(centered, y-y.mean())/np.dot(centered, centered)
        intercept = y.mean()-slope*x.mean()
        return slope, intercept, np.max(np.abs(y-(slope*x+intercept)))

    def intersection(n):
        left, b1, err1 = line(ticks[3-n:3], current[3-n:3])
        right, b2, err2 = line(ticks[4:4+n], current[4:4+n])
        # A positive-input Buck raises the winding-current slope at turn-on
        # and lowers it at turn-off. Other kinks can come from freewheeling
        # transitions, ringing, or noise, even when the two lines fit well.
        if (right-left)*gate_change <= 0:
            return np.nan, np.inf
        return (b2-b1)/(left-right), (err1+err2+2*roundoff)/abs(left-right)

    cross, uncertainty = intersection(3)
    check, check_uncertainty = intersection(2)
    # Reject ringing, conduction-mode changes and noisy/near-parallel slopes
    # when the residual or a different fit window moves the edge by half a tick.
    if not (ticks[2]-.5 <= cross <= .5 and abs(check-cross)<=.5 and
            max(uncertainty, check_uncertainty)<=.5):
        return None
    first = int(np.floor(t[2]/step+TICK_TOLERANCE))+1
    last = int(np.ceil(t[3]/step-TICK_TOLERANCE))
    return int(np.clip(np.rint(t[3]/step+cross),first,last))


def training_gate_history(train, history, end_s):
    """Use only training current; retain original gate times throughout holdout."""
    times, gate = history
    train_end = train[-1,0]
    step = measured_replay_step(train[:,0], times[times<=train_end])
    edges = np.flatnonzero(np.diff(gate)!=0)+1
    widths = times[edges]-times[edges-1]
    coarse = edges[widths>step*(1+TICK_TOLERANCE)]
    in_train = coarse[(times[coarse]>=train[0,0]) & (times[coarse]<=train_end)]
    in_holdout = coarse[(times[coarse]>train_end) & (times[coarse]<=end_s)]
    relevant = times[edges]<=end_s
    report = dict(coarse_before_training=int(np.count_nonzero(times[coarse]<train[0,0])),
                  coarse_training_edges=len(in_train), coarse_holdout_edges=len(in_holdout),
                  accepted_training_edges=0, adjusted_training_edges=0, max_adjustment_s=0.,
                  max_bracket_s=float(np.max(widths[relevant], initial=0.)),
                  uses_holdout_current_or_voltage=False, replay_step_s=step)
    aligned = times.copy()
    for edge in in_train:
        row = int(np.searchsorted(train[:,0],times[edge]))
        if row<3 or row+3>=len(train) or train[row,0]!=times[edge]:
            continue
        window = train[row-3:row+4]
        if np.any(window[:3,3]!=gate[edge-1]) or np.any(window[3:,3]!=gate[edge]):
            continue
        tick = _crossing_tick(window[:,0],window[:,1],step, float(gate[edge])-float(gate[edge-1]))
        if tick is None:
            continue
        report["accepted_training_edges"] += 1
        if tick < np.ceil(times[edge]/step-TICK_TOLERANCE):
            aligned[edge] = tick*step
            report["adjusted_training_edges"] += 1
            report["max_adjustment_s"] = max(report["max_adjustment_s"],float(times[edge]-aligned[edge]))
    return (aligned,gate), report
