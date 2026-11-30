"""Fit an autonomous Buck feedback model before parameter errors accumulate at PWM edges."""
import numpy as np
from scipy.optimize import least_squares


def _startup_windows(train, frequency, n_free):
    t = train[:, 0]
    if t[0] != 0:
        return []
    windows = []
    for cycles in (.25, 1., 2.):
        end = cycles / frequency
        if end >= t[-1]:
            continue
        # Use comparable spacing in phase for coarse and dense scope exports.
        # Only the observations are thinned; the feedback loop runs every internal tick.
        grid = np.linspace(0., end, round(100 * cycles) + 1)
        stop = np.searchsorted(t, end, side='right')
        if stop < n_free + 2:
            continue
        right = np.clip(np.searchsorted(t, grid), 1, stop - 1)
        nearest = np.where(grid - t[right-1] < t[right] - grid, right-1, right)
        rows = np.unique(nearest)
        if len(rows) < n_free+2 or (windows and t[rows[-1]] <= windows[-1][0][-1]):
            continue
        times, values = t[rows], train[rows, 1:3]
        dt = np.diff(times)
        weight = np.sqrt(np.r_[dt[0], (dt[:-1]+dt[1:])/2, dt[-1]] / np.mean(dt))
        windows.append((times, values, np.maximum(np.ptp(values, axis=0), 1e-6), weight))
    return windows


def closed_loop_joint_fit(train, options, parts, free, bounds, residual, keys):
    windows = _startup_windows(train, options.frequency_hz, len(free))
    alternate = np.array([.5, .5, 1/3, 2., 2., 3., .5])
    seeds = (('nominal', parts[free]), ('scaled', parts[free] * alternate[free]))
    trials, candidates = [], []

    def run(label, seed, schedule, start_id):
        q = np.clip(np.log(seed), *bounds)
        initial = parts.copy()
        initial[free] = np.exp(q)
        trial = dict(start=label, start_id=start_id, start_SI=dict(zip(keys, initial.tolist())),
                     success=False)
        trials.append(trial)
        last = None
        try:
            for args in schedule:
                fitted = least_squares(residual, q, args=args, bounds=bounds, diff_step=1e-5,
                                       max_nfev=80, gtol=1e-13, ftol=1e-12, xtol=1e-12)
                if not fitted.success:
                    trial['optimization_warning'] = str(fitted.message)
                    break
                last = fitted
                q = last.x
                trial['sensitivity_window_end_s'] = float(args[0][-1] if args else train[-1,0])
        except (ValueError, FloatingPointError, np.linalg.LinAlgError) as exc:
            trial['optimization_warning'] = str(exc)
        if last is None:
            return
        try:
            full_residual = residual(last.x) if schedule[0] else last.fun
            error = float(np.sqrt(np.mean(full_residual**2)))
            if not np.isfinite(error):
                raise ValueError("Nonfinite training residual")
        except (ValueError, FloatingPointError, np.linalg.LinAlgError) as exc:
            trial['reason'] = str(exc)
            return
        values = parts.copy()
        values[free] = np.exp(last.x)
        trial.update(success=True, normalized_train_rmse=error, fitted_SI=dict(zip(keys, values.tolist())))
        candidates.append((error, trial, last, values))

    # Score every candidate on the complete training interval using autonomous feedback.
    # The more distant/full-interval solve cannot discard a better short-window estimate.
    for start_id, (label, seed) in enumerate(seeds):
        run(label, seed, windows or [()], start_id)
    if windows and (not candidates or min(row[0] for row in candidates) > 1e-5):
        if candidates:
            _, trial, _, best_values = min(candidates, key=lambda row: row[0])
            run('full_refinement', best_values[free], [()], trial['start_id'])
        else:
            for start_id, (label, seed) in enumerate(seeds):
                run('direct_'+label, seed, [()], start_id)
    if not candidates:
        raise ValueError("闭环联合辨识未收敛，请核对上电初态、控制器配置与采样波形。")
    best, winner, result, _ = min(candidates, key=lambda row: row[0])
    threshold = max(best * 1.05, best + 1e-7)
    near = [row for row in candidates if row[0] <= threshold]
    independent = len({row[1]['start_id'] for row in near})
    spreads = {}
    if independent >= 2:
        fitted = np.array([row[3][free] for row in near])
        relative_span = 100 * np.ptp(fitted, axis=0) / np.mean(fitted, axis=0)
        spreads = dict(zip((keys[i] for i in free), relative_span.tolist()))
    lc = {key: spreads[key] for key in ('L_H', 'C_F') if key in spreads}
    return result, dict(selected_start=winner['start'], trials=trials, distinct_starts=len(seeds),
                        comparable_starts=independent, comparable_train_rmse_limit=threshold,
                        lc_consensus=bool(lc and max(lc.values()) <= 5.), lc_span_pct=lc,
                        parameter_span_pct=spreads, observations=len(train),
                        sensitivity_window_end_s=winner['sensitivity_window_end_s'],
                        startup_windows_s=[float(w[0][-1]) for w in windows])
