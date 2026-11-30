"""Multistart switched-circuit fit for unknown L and C with recorded gate timing."""
import numpy as np
from scipy.optimize import least_squares


def observation_rows(t, history):
    # Retain a time grid plus the native samples around switching edges.
    # Integration always receives every gate transition back to power-up.
    gate_time, gate = history
    edges = gate_time[1:][np.diff(gate) != 0]
    edges = edges[(edges >= t[0]) & (edges <= t[-1])]
    grid = np.searchsorted(t, np.linspace(t[0], t[-1], min(4096, len(t))))
    near = np.searchsorted(t, edges)[:, None] + np.array([-2,-1,0,1,2,3,4,8,16,32])
    return np.unique(np.clip(np.r_[grid, near.ravel()], 0, len(t)-1))


def waveform_residual(data, history, options, predict):
    times, values = data[:,0], data[:,1:3]
    scale = np.maximum(np.ptp(values, axis=0), 1e-6)
    dt = np.diff(times)
    weights = np.sqrt(np.r_[dt[0], dt[:-1]+dt[1:], dt[-1]] * len(times)/(2*(times[-1]-times[0])))
    def residual(parts):
        return ((predict(times,history,options,parts)-values)*weights[:,None]/scale).ravel()
    return residual


def measured_lc_fit(train, history, options, base, free, bounds, predict, keys):
    t = train[:,0]
    obs = observation_rows(t, history)
    # Keep the early transient at higher resolution for short seed fits.
    stop = np.searchsorted(t, t[0] + 2/options.frequency_hz, side="right")
    early = np.unique(np.r_[np.linspace(0, stop-1, min(800,stop), dtype=int), obs[obs < stop]])
    slow = np.flatnonzero(~np.isin(free, [2,5]))
    all_free = np.arange(len(free))

    final_loss = waveform_residual(train[obs],history,options,predict)
    early_loss = waveform_residual(train[early],history,options,predict) if len(early)>=12 else None
    def optimize(p, indices, loss, budget):
        active = free[indices]
        def residual(q):
            values = p.copy()
            values[active] = np.exp(q)
            return loss(values)
        result = least_squares(residual, np.log(p[active]),
            bounds=(bounds[0][indices],bounds[1][indices]), diff_step=1e-5,
            max_nfev=budget, ftol=1e-11, xtol=1e-10, gtol=1e-12)
        values = p.copy()
        values[active] = np.exp(result.x)
        return values, result

    # These factors change only unknown entries and are independent of the device truth.
    factors = np.array([2.,2.,3.,.5,.5,1/3,2.])
    trials = []
    candidates = []
    def evaluate_start(label, p, warmup):
        p[free] = np.exp(np.clip(np.log(p[free]), *bounds))
        trial = {'start':label, 'start_SI':dict(zip(keys,p.tolist()))}
        trials.append(trial)
        if warmup and early_loss is not None:
            # A failed short-window candidate must not discard its full-window start.
            for indices in ([slow,all_free] if len(slow)<len(free) else [all_free]):
                try:
                    p, _ = optimize(p, indices, early_loss, 35)
                except (ValueError, FloatingPointError, np.linalg.LinAlgError):
                    break
        try:
            values, result = optimize(p, all_free, final_loss, 100)
        except (ValueError, FloatingPointError, np.linalg.LinAlgError) as exc:
            trial.update(success=False, reason=str(exc))
            return
        error = float(np.sqrt(np.mean(result.fun**2)))
        trial.update(success=bool(result.success), normalized_train_rmse=error,
                     fitted_SI=dict(zip(keys,values.tolist())), final_evaluations=result.nfev)
        if result.success:
            candidates.append((error, label, result, values))
    for label, multiplier in [('default',np.ones(7)),('high_L',factors),('low_L',1/factors)]:
        p = base.copy()
        p[free] *= multiplier[free]
        evaluate_start(label,p,True)
    if not candidates or min(row[0] for row in candidates)>1e-5:
        evaluate_start('direct_default',base.copy(),False)
        if 2 in free or 5 in free:
            p = base.copy()
            omega = np.pi/np.median(np.diff(t))
            for i, value in ((2,1/(omega*options.resistance_ohm)), (5,options.resistance_ohm/omega)):
                if i in free:
                    p[i] = value
            evaluate_start('sampling_bandwidth',p,False)
    if not candidates:
        raise ValueError("实测门极的多初值拟合未收敛，请检查波形、单位、固定参数与激励。")
    best, label, result, _ = min(candidates, key=lambda row:row[0])
    threshold = max(best*1.05, best+1e-7)
    near_best = np.array([v[[0,3]] for e,_,_,v in candidates if e<=threshold])
    distinct = {tuple(t['start_SI'].values()) for t in trials}
    comparable = {tuple(t['start_SI'].values()) for t in trials
                  if t['success'] and t['normalized_train_rmse']<=threshold}
    def spread(values):
        if len(values)<2:
            return {}
        pct = 100*np.ptp(values,axis=0)/np.mean(values,axis=0)
        return dict(zip(('L_H','C_F'),pct.tolist()))
    return result, dict(selected_start=label, trials=trials, observations=len(obs),
                        distinct_starts=len(distinct), comparable_train_rmse_limit=threshold,
                        comparable_starts=len(comparable), lc_span_pct=spread(near_best) if len(comparable)>1 else {},
                        all_converged_lc_span_pct=spread([row[3][[0,3]] for row in candidates]))
