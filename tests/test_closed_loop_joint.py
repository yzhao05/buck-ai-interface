"""Regression for joint parameter identification with only time, iL and vo."""
import numpy as np
import pytest

from backend.full_stage import PARTS, fit, predict
from backend.schemas import FitOptions


@pytest.mark.parametrize('fixed', [(), (1, 2, 5)])
def test_autonomous_fit_recovers_lc_and_free_parasitics(fixed):
    # Different from the 28 V scope recording; the true values generate the
    # fixture only. The solver sees two measured outputs and the known settings.
    truth = np.array([58e-6, .28, 60e-12, 390e-6, .16, 26e-9, .075])
    options = FitOptions(mode='FULL_STAGE', pwm_source='controller', vin=27.,
                         **{PARTS[i][1]:truth[i] for i in fixed})
    time = np.arange(301)*1e-7
    train = np.column_stack((time,predict(time, None, options, truth)))
    fitted, diag = fit(train, options, None)
    np.testing.assert_allclose(fitted, truth, rtol=5e-5, atol=0)
    np.testing.assert_array_equal(fitted[list(fixed)], truth[list(fixed)])
    multi = diag['multistart']
    assert multi['startup_windows_s'][-1] < train[-1,0]
    assert multi['observations'] == len(train)
    assert all(t['normalized_train_rmse'] < 1e-5 for t in multi['trials'] if t['success'])
    assert multi['lc_consensus'] and multi['comparable_starts'] == 2
    assert diag['drive_source'] == 'PLECS RC closed loop'


def test_startup_windows_stop_at_the_last_sample_before_each_boundary():
    from backend.full_stage_closed import _startup_windows

    # At 2.5 us the nearest sample is later than the quarter-cycle cutoff.
    t = np.arange(301)*1e-7
    t[25] = 2.51e-6
    windows = _startup_windows(np.column_stack((t, t, t)), 1e5, 7)
    assert windows[0][0][-1] == t[24]
    assert len(windows) == 3
