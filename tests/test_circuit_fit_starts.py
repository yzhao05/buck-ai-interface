"""Exercise the recorded-PWM restart policy with deterministic small forward models."""
import numpy as np
import pytest

from backend.full_stage import PARTS
from backend.full_stage_measured import measured_lc_fit
from backend.schemas import FitOptions


def _run(predict, base, options, reference_lc=None):
    t = np.arange(32)*1e-8
    gate = np.zeros(len(t))
    nominal = np.array([part[2] for part in PARTS])
    truth = base.copy()
    truth[[0,3]] = nominal[[0,3]] if reference_lc is None else reference_lc
    y = predict(t, (t,gate), options, truth)
    free = np.array([0,3])
    bounds = np.log([1e-16]*2), np.log([1.]*2)
    return measured_lc_fit(np.column_stack((t,y,gate)), (t,gate), options, base,
                           free, bounds, predict, [part[0] for part in PARTS])


@pytest.mark.parametrize('expected_status', ['failed', 'higher_residual'])
def test_bad_candidate_does_not_move_independent_anchors_or_fixed_values(expected_status):
    base = np.array([1e-3, .21, 0., 1e-2, .31, 0., .22])
    options = FitOptions(mode='FULL_STAGE', method='circuit_fit', pwm_source='measured',
                         circuit_fit_initial={'L_H':.02})

    def predict(t, history, settings, p):
        np.testing.assert_array_equal(p[[1,2,4,5,6]], base[[1,2,4,5,6]])
        if p[0]>.01:
            if expected_status=='failed':
                raise ValueError('Invalid circuit at this candidate')
            # A locally flat, poorly fitting solution satisfies SciPy's gtol.
            return np.zeros((len(t),2))
        gain = 1 + t/t[-1]
        return np.column_stack((gain*p[0]*1e4, gain*p[3]*1e4))

    fit, diag = _run(predict, base, options)
    np.testing.assert_allclose(np.exp(fit.x), [1e-4,1e-4])
    user = next(trial for trial in diag['trials'] if trial['start']=='user_initial')
    assert user['fit_status']==expected_status
    assert user['success']==(expected_status=='higher_residual')
    np.testing.assert_allclose([user['start_SI']['L_H'], user['start_SI']['C_F']], [.02,.01])
    assert diag['lc_consensus'] and diag['comparable_starts']>=2


def test_duplicate_direct_and_staged_paths_cannot_confirm_lc():
    nominal = np.array([part[2] for part in PARTS])
    # Explicitly request the nominal vector. Only this small neighborhood can
    # be simulated, so direct and staged fitting are the only successful paths.
    options = FitOptions(mode='FULL_STAGE', method='circuit_fit', pwm_source='measured',
                         circuit_fit_initial={'L_H':nominal[0], 'C_F':nominal[3]})

    def predict(t, history, settings, p):
        if np.any(np.abs(np.log(p[[0,3]]/nominal[[0,3]]))>.01):
            raise ValueError('Outside the local region')
        return np.column_stack((t/t[-1], t/t[-1]))

    _, diag = _run(predict, nominal, options)
    successful = [trial for trial in diag['trials'] if trial['success']]
    assert len(successful)==2 and {trial['warmup'] for trial in successful}=={True,False}
    assert len({trial['start_id'] for trial in successful})==1
    assert diag['comparable_starts']==1 and diag['lc_span_pct']=={}
    assert diag['lc_consensus'] is False
    assert next(t for t in successful if t['start']=='default')['user_initial'] is True


def test_agreeing_user_seed_cannot_suppress_automatic_fallback():
    base = np.array([part[2] for part in PARTS])
    blank = FitOptions(mode='FULL_STAGE', method='circuit_fit', pwm_source='measured')
    supplied = blank.model_copy(update={'circuit_fit_initial':{'L_H':1.3e-4}})

    def predict(t, history, settings, p):
        if not .95<p[0]/base[0]<1.4:
            raise ValueError('Outside the convergent neighborhood')
        gain = 1+t/t[-1]
        return np.column_stack((gain*p[0]*1e4, gain*p[3]*1e4))

    _, automatic = _run(predict, base, blank)
    _, augmented = _run(predict, base, supplied)
    expected = [trial['start'] for trial in automatic['trials']]
    assert 'direct_default' in expected
    assert [trial['start'] for trial in augmented['trials']]==expected+['user_initial']
    assert automatic['lc_consensus'] is False and augmented['lc_consensus'] is True


def test_uncorroborated_better_user_fit_gets_independent_probes():
    base = np.array([part[2] for part in PARTS])
    options = FitOptions(mode='FULL_STAGE', method='circuit_fit', pwm_source='measured',
                         circuit_fit_initial={'L_H':.02})

    def predict(t, history, settings, p):
        if p[0]<.01:
            return np.zeros((len(t),2))
        return np.column_stack((t/t[-1], t/t[-1]))

    _, diag = _run(predict, base, options, reference_lc=[.02,base[3]])
    assert diag['selected_start']=='user_initial'
    assert {trial['start'] for trial in diag['trials']} >= {'confirm_L_H','confirm_C_F'}
    assert diag['lc_consensus'] is False and diag['comparable_starts']==1


def test_candidate_ranking_includes_rows_outside_the_optimization_grid(monkeypatch):
    from backend import full_stage_measured as solver

    t = np.arange(10001)*1e-7
    history = (t, np.zeros_like(t))
    rows = solver.observation_rows(t, history)
    missed = np.setdiff1d(np.arange(len(t)), rows)
    event = t[missed[-1]]
    base = np.array([part[2] for part in PARTS])
    free = np.array([0, 3])
    bounds = np.log([1e-16, 1e-16]), np.log([1., 1.])
    settings = FitOptions(mode='FULL_STAGE', pwm_source='measured')

    def predict(times, history, options, parts):
        drive = times/t[-1]
        return np.column_stack((drive, drive + ((times == event) & (parts[0] < .75*base[0]))))

    truth = base.copy()
    truth[0] *= .5
    train = np.column_stack((t, predict(t, history, settings, truth), history[1]))
    monkeypatch.setattr(solver, '_training_lc_start', lambda *args: ('same_nominal', base))
    _, diag = measured_lc_fit(train, history, settings, base, free, bounds, predict,
                              [part[0] for part in PARTS])
    assert diag['observations'] == len(rows) < diag['scoring_observations'] == len(t)
    assert diag['selected_start'] == 'low_L'
    assert diag['trials'][0]['normalized_train_rmse'] > 0


def test_near_optimal_parasitic_disagreement_is_reported_independently_of_lc(monkeypatch):
    from backend import full_stage

    t = np.arange(301)*1e-7
    gate = np.zeros_like(t)
    truth = np.array([part[2] for part in PARTS])
    fixed = {part[1]: truth[i] for i, part in enumerate(PARTS) if i not in (0, 1, 3)}
    settings = FitOptions(mode='FULL_STAGE', pwm_source='measured', **fixed)

    def predict(times, history, options, parts, **kwargs):
        x = times/t[-1]
        # Both rL=.05 and rL=.1 match the data with locally nonzero sensitivity.
        curvature = 1000*(parts[1]-.05)*(parts[1]-.1)
        return np.column_stack((x*parts[0]/truth[0] + curvature*x**2, x*parts[3]/truth[3]))

    monkeypatch.setattr(full_stage, 'predict', predict)
    train = np.column_stack((t, predict(t, (t, gate), settings, truth), gate))
    _, diag = full_stage.fit(train, settings, (t, gate))
    assert diag['multistart']['lc_consensus']
    assert diag['multistart']['parameter_span_pct']['rL_ohm'] > 5
    assert diag['weak_parameters'] == ['rL_ohm']
