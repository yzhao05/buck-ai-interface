"""Multistart switched-circuit fit for unknown L and C with recorded gate timing."""
import numpy as np
from scipy.optimize import least_squares
from .full_stage import PARTS


def observation_rows(t, history):
    # Retain a time grid plus the native samples around switching edges.
    # Integration always receives every gate transition back to power-up.
    if len(t) <= 4096:
        return np.arange(len(t))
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


def _training_lc_start(train, history, options, nominal):
    from .identification import weak_integral_seed

    seed = nominal.copy()
    seed_options = options.model_copy(update={'mode':'LC', 'inductor_resistance_ohm':nominal[1],
                                               'capacitor_esr_ohm':nominal[4]})
    if train.shape[1] < 4:
        # Direct fit() callers may provide the gate only through history.
        gate_t, gate = history
        index = np.clip(np.searchsorted(gate_t,train[:,0],side='right')-1,0,len(gate)-1)
        train = np.column_stack((train, gate[index]))
    try:
        lc, _ = weak_integral_seed(train, seed_options)
    except (ValueError, FloatingPointError, np.linalg.LinAlgError):
        seed[[0,3]] *= [2., .5]
        return 'scaled_lc', seed
    seed[[0,3]] = lc[:2]
    return 'training_integral', seed


def _relative_spread(values, keys):
    if len(values)<2:
        return {}
    pct = 100*np.ptp(values,axis=0)/np.mean(values,axis=0)
    return dict(zip(keys,pct.tolist()))


def measured_lc_fit(train, history, options, base, free, bounds, predict, keys):
    t = train[:,0]
    obs = observation_rows(t, history)
    # Keep the early transient at higher resolution for short seed fits.
    stop = np.searchsorted(t, t[0] + 2/options.frequency_hz, side="right")
    early = np.unique(np.r_[np.linspace(0, stop-1, min(800,stop), dtype=int), obs[obs < stop]])
    slow = np.flatnonzero(~np.isin(free, [2,5]))
    all_free = np.arange(len(free))

    final_loss = waveform_residual(train[obs],history,options,predict)
    # Thinning is for optimization only. Rank candidates using every measured
    # training row, including transients missed by the optimization grid.
    score_loss = waveform_residual(train,history,options,predict) if len(obs)<len(t) else None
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

    trials = []
    candidates = []
    start_vectors = []
    def evaluate_start(label, seed, warmup=True):
        p = base.copy()
        p[free] = seed[free]
        p[free] = np.exp(np.clip(np.log(p[free]), *bounds))
        # The same starting vector cannot corroborate itself. Different fitting
        # paths from it (direct / staged) may still give useful candidates.
        log_start = np.log(p[free])
        for start_id, previous in enumerate(start_vectors):
            if np.allclose(previous, log_start, rtol=0, atol=1e-8):
                match = next((trial for trial in trials if trial['start_id']==start_id
                              and trial['warmup']==warmup), None)
                if match is not None:
                    if label=='user_initial':
                        match['user_initial'] = True
                    return
                break
        else:
            start_id = len(start_vectors)
            start_vectors.append(log_start)
        trial = dict(start=label, start_SI=dict(zip(keys,p.tolist())),
                     start_id=start_id, warmup=warmup, fit_status='failed')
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
            residuals = score_loss(values) if score_loss is not None else result.fun
            error = float(np.sqrt(np.mean(residuals**2)))
            if not np.isfinite(error):
                raise ValueError("Nonfinite training residual")
        except (ValueError, FloatingPointError, np.linalg.LinAlgError) as exc:
            trial.update(success=False, reason=str(exc))
            return
        trial.update(success=bool(result.success), termination=str(result.message), normalized_train_rmse=error,
                     fitted_SI=dict(zip(keys,values.tolist())), final_evaluations=result.nfev)
        if result.success:
            candidates.append((error, label, result, values))
    def consensus():
        if not candidates:
            return False, 0, 0., {}
        best = min(row[0] for row in candidates)
        threshold = max(best*1.05, best+1e-7)
        comparable = [trial for trial in trials if trial['success'] and trial['normalized_train_rmse']<=threshold]
        ids = {trial['start_id'] for trial in comparable}
        estimates = [row[3][free] for row in candidates if row[0]<=threshold]
        spans = _relative_spread(estimates, [keys[i] for i in free]) if len(ids)>1 else {}
        return bool(spans and max(spans['L_H'], spans['C_F'])<=5), len(ids), threshold, spans

    # Read fixed components from the request; build all autonomous starts with
    # independent scales so a poor user guess cannot shift the entire search.
    nominal = base.copy()
    nominal[free] = [PARTS[i][2] for i in free]
    evaluate_start('default', nominal)
    factors = np.array([.5, .5, 1/3, 2., 2., 3., .5])
    evaluate_start('low_L', nominal*factors)

    waveform_label, waveform = _training_lc_start(train, history, options, nominal)
    evaluate_start(waveform_label, waveform)

    confirmed, _, _, _ = consensus()
    if not confirmed or min(row[0] for row in candidates)>1e-5:
        evaluate_start('direct_default', nominal, False)
        if 2 in free or 5 in free:
            p = waveform.copy()
            omega = np.pi/np.median(np.diff(t))
            for i, value in ((2,1/(omega*options.resistance_ohm)), (5,options.resistance_ohm/omega)):
                if i in free:
                    p[i] = value
            evaluate_start('sampling_bandwidth',p,False)
    def probe_resonance():
        # Vary the two resonance parameters separately. Correlating a high Cw
        # with a low ESL at every start can mask a different L/C solution.
        for i, label in ((2,'winding_capacitance'), (5,'capacitor_esl')):
            if i in free:
                for factor in (.1, 10.):
                    seed = waveform.copy()
                    seed[i] *= factor
                    evaluate_start(f'{label}_{factor:g}x', seed)
                    if consensus()[0]:
                        return
    if not consensus()[0]:
        probe_resonance()

    # Finish the autonomous search before introducing an optional user start:
    # even an apparently corroborating result must not suppress its fallbacks.
    provided = options.circuit_fit_initial or {}
    if provided or not np.array_equal(base[free], nominal[free]):
        requested = base.copy()
        requested[free] = [provided.get(keys[i], base[i]) for i in free]
        evaluate_start('user_initial', requested)
        confirmed, _, threshold, _ = consensus()
        user_trial = trials[-1]
        if (not confirmed and user_trial['start']=='user_initial' and user_trial['success']
                and user_trial['normalized_train_rmse']<=threshold):
            probe_resonance()
            # Cross L and C independently of the user's candidate. Re-running
            # a perturbation of its optimized answer would not confirm it.
            for index in (0,3):
                if consensus()[0]:
                    break
                seed = waveform.copy()
                seed[index] *= 3.
                evaluate_start(f'confirm_{keys[index]}', seed)
    if not candidates:
        raise ValueError("实测门极的多初值拟合未收敛，请检查波形、单位、固定参数与激励。")
    _, label, result, _ = min(candidates, key=lambda row:row[0])
    confirmed, count, threshold, spans = consensus()
    for trial in trials:
        if trial['success']:
            trial['fit_status'] = ('selected' if trial['start']==label else 'comparable'
                                   if trial['normalized_train_rmse']<=threshold else 'higher_residual')
    lc_keys = ('L_H','C_F')
    return result, dict(selected_start=label, trials=trials, observations=len(obs), scoring_observations=len(t),
                        distinct_starts=len(start_vectors), comparable_train_rmse_limit=threshold,
                        comparable_starts=count, lc_span_pct={k:spans[k] for k in lc_keys if k in spans},
                        parameter_span_pct=spans, lc_consensus=confirmed,
                        all_converged_lc_span_pct=_relative_spread([row[3][[0,3]] for row in candidates], lc_keys))
