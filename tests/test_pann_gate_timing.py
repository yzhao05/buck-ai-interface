import numpy as np
import pytest

from backend.identification import review_reasons
from backend.pann_gate_timing import training_gate_history


def test_current_kinks_resolve_only_training_edges_inside_their_sample_intervals():
    t = np.arange(50)*100e-9
    edges = np.array([962e-9, 2134e-9, 3228e-9])
    level = np.searchsorted(edges,t) % 2
    current = 1e4*t + 2e5*(np.maximum(t-edges[0],0)-np.maximum(t-edges[1],0)+np.maximum(t-edges[2],0))
    samples = np.column_stack((t,current,np.zeros(len(t)),level))
    (aligned,g), info = training_gate_history(samples[:30],(t,level),t[-1])
    np.testing.assert_array_equal(g,level)
    np.testing.assert_allclose(aligned[[10,22,33]],[edges[0],edges[1],t[33]],rtol=0,atol=1e-18)
    np.testing.assert_array_equal(aligned[30:], t[30:])
    assert info["adjusted_training_edges"] == 2 and info["coarse_holdout_edges"] == 1
    assert np.all(np.diff(aligned)>0)
    # Without a measurable change in current slope the coarse gate is retained.
    samples[:,1]=0
    (fallback,_), info = training_gate_history(samples,(t,level),t[-1])
    np.testing.assert_array_equal(fallback,t)
    assert info["accepted_training_edges"] == 0


def test_native_edge_samples_are_preserved_without_adjustment():
    t = np.array([0,100,198,200,300,400,498,500,600,700])*1e-9
    gate = ((t >= t[3]) & (t < t[7])).astype(float)
    samples = np.column_stack((t,np.arange(len(t)),np.zeros(len(t)),gate))
    (aligned,_), info = training_gate_history(samples[:6],(t,gate),t[-1])
    np.testing.assert_array_equal(aligned,t)
    assert info["coarse_training_edges"] == info["coarse_holdout_edges"] == 0
    sparse = t[[0,3,4,5,6,7,8,9]]
    levels = gate[[0,3,4,5,6,7,8,9]]
    (_, _), info = training_gate_history(samples[4:7],(sparse,levels),t[-1])
    assert info["coarse_before_training"] == 1 and info["coarse_training_edges"] == 0


def test_opposite_direction_kinks_cannot_move_rising_or_falling_gates():
    t = np.arange(31)*100e-9
    edges = np.array([658e-9, 1858e-9])
    gate = np.searchsorted(edges, t) % 2
    current = .5+2e5*t-1e5*np.maximum(0., t-edges[0])+1e5*np.maximum(0., t-edges[1])
    samples = np.column_stack((t, current, np.zeros(len(t)), gate))
    (aligned, _), info = training_gate_history(samples, (t, gate), t[-1])
    np.testing.assert_array_equal(aligned, t)
    assert info["coarse_training_edges"] == 2 and info["accepted_training_edges"] == 0


def test_gate_near_split_keeps_timestamp_when_only_holdout_samples_complete_the_fit():
    t = np.arange(31)*100e-9
    edge = 1858e-9
    gate = t >= edge
    samples = np.column_stack((t, .5+1e5*np.maximum(0., t-edge), np.zeros(len(t)), gate))
    (aligned, _), info = training_gate_history(samples[:21], (t, gate), t[-1])
    np.testing.assert_array_equal(aligned, t)
    assert info["coarse_training_edges"] == 1 and info["accepted_training_edges"] == 0
    (within_training, _), info = training_gate_history(samples, (t, gate), t[-1])
    np.testing.assert_allclose(within_training[19], edge, rtol=0, atol=1e-18)
    assert info["adjusted_training_edges"] == 1


@pytest.mark.parametrize("segment", ["coarse_before_training", "coarse_training_edges", "coarse_holdout_edges"])
def test_review_reasons_preserve_gate_and_parameter_warnings_with_small_holdout_error(segment):
    metrics = {"current_nrmse_pct": .1, "voltage_nrmse_pct": .1}
    diagnostics = {"parameter_at_bound": False, "weak_parameters": ["Cw_F"],
                   "pann": {"convergence": {"reasons": []}}, "pwm_edge_timing": {segment: 1}}
    assert review_reasons(metrics, diagnostics, "pann") == [
        {"code": "pwm_edge_resolution"}, {"code": "weak_circuit_parameters"}]
