"""Executable, read-only companions to the ideal Buck KB entries.

The controller passes named numeric arguments. Knowledge text and user-supplied
code are never executed. All parameter origins refer to this tool call.
"""
import inspect
import math

from copy import deepcopy


_DCM = 'buck-dcm-scaling'
_CONDUCTION = 'buck-conduction-check'
_TOOL = 'calculate_buck_knowledge'
_ASSUMPTIONS = ('Ideal open-loop diode Buck in periodic steady state, resistive load, '
                'negligible losses and small output ripple.')
_PARAMETERS = {
    'duty': 'Fixed actual gate duty (0 to 1, exclusive).',
    'R_factor': 'After/before load resistance ratio; e.g. 0.65 for R reduced to 65%.',
    'fs_factor': 'After/before switching frequency ratio; 1 means frequency held fixed.',
    'vin_V': 'Fixed positive input voltage in volts.',
    'frequency_Hz': 'Initial switching frequency in hertz.',
    'K': 'Initial normalized parameter K = 2 L fs/R, dimensionless.',
    'inductance_H': 'Fixed inductance in henries.',
    'resistance_ohm': 'Initial positive load resistance in ohms.',
    'mean_output_V': 'Given steady mean output voltage, in volts (0 < Vo < Vin).',
    'command_d': 'Commanded gate duty (fraction; separate from measured actual gate duty).',
    'actual_duty': 'Given actual gate on-time fraction.',
    'positive_fraction': 'Given fraction of the period with positive inductor current, 0 < p <= 1. Values within floating-point roundoff of 1 are treated as a full period.',
    'valley_A': 'Optional given minimum inductor current in amperes.',
}
_SCALING_KEYS = ('duty', 'R_factor', 'fs_factor', 'vin_V', 'frequency_Hz', 'K', 'inductance_H', 'resistance_ohm')
_CHECK_KEYS = ('vin_V', 'mean_output_V', 'command_d', 'actual_duty', 'positive_fraction', 'valley_A')
_RECIPES = {
    _DCM: {
        'document_ids': ('buck-dcm',),
        'keys': _SCALING_KEYS,
        'assumptions': _ASSUMPTIONS + ' Constant actual duty, Vin and L; both points strictly inside DCM.',
        'variants': [
            'Use duty, R_factor and fs_factor in every comparison; explicitly supply 1 for an unchanged quantity.',
            'Operating point: supply K, or inductance_H + resistance_ohm + frequency_Hz. '
            'vin_V enables volts and frequency_Hz enables seconds. Without those scales the tool returns dimensionless results and directions.',
            'For a direction-only question expressly in strict DCM, set illustrative=true to allow '
            'explicitly labelled example scales (never observations). Supply actual known quantities as given.',
        ],
        'example_call': {'formula_id': _DCM, 'parameters': {'duty': 0.32, 'R_factor': 0.65, 'fs_factor': 1},
                         'illustrative': True},
    },
    _CONDUCTION: {
        'document_ids': ('buck-dcm', 'buck-ccm-steady'),
        'keys': _CHECK_KEYS,
        'assumptions': _ASSUMPTIONS,
        'variants': [
            'With vin_V, mean_output_V and command_d only: calculate what the DCM-at-command and CCM hypotheses would each require.',
            'With a supplied waveform: give vin_V, mean_output_V, actual_duty, positive_fraction, optional valley_A and command_d. '
            'Compare interval-balance prediction against the supplied output. A positive fraction of 1 alone cannot distinguish CCM from its boundary.',
        ],
        'example_call': {'formula_id': _CONDUCTION, 'parameters': {'vin_V': 20, 'mean_output_V': 10,
                         'command_d': 0.4, 'actual_duty': 0.4, 'positive_fraction': 0.8}},
    },
}

CALCULATION_TOOL = {'type': 'function', 'function': {
    'name': _TOOL,
    'description': ('Run a registered Python calculation for ideal diode Buck knowledge. '
                    'Use buck-dcm-scaling for before/after strict DCM (duty, R_factor, fs_factor; '
                    'K or L/R/fs operating point, or illustrative=true). Use buck-conduction-check '
                    'for measured mean and possible modes. Use values from the question, convert to SI; '
                    'label any illustrative values and interpret results.directions from before to after.'),
    'parameters': {'type': 'object', 'properties': {
        'formula_id': {'type': 'string', 'enum': list(_RECIPES)},
        'parameters': {'type': 'object', 'properties': {
            k: {'type': 'number', 'description': v} for k, v in _PARAMETERS.items()},
            'additionalProperties': False},
        'illustrative': {'type': 'boolean', 'description': 'Explicitly allow a labelled example for DCM scaling only.'}},
        'required': ['formula_id', 'parameters'], 'additionalProperties': False}}}


class _InputProblem(ValueError):
    def __init__(self, status, message, missing=()):
        super().__init__(message)
        self.status = status
        self.missing = list(missing)


def _require(p, *keys):
    missing = [key for key in keys if key not in p]
    if missing:
        raise _InputProblem('missing_inputs', 'Supply ' + ', '.join(missing) + '.', missing)


def _finite(value):
    if not math.isfinite(value):
        raise ValueError('The calculation exceeds the finite numeric range; check units and magnitudes.')
    return value


def _positive(value):
    if _finite(value) <= 0:
        raise ValueError('Expected a positive representable value; check units and magnitudes.')
    return value


def _at_boundary(value, boundary):
    """Compare at floating-point precision, independently of measurement uncertainty."""
    return math.isclose(value, boundary, rel_tol=4e-15, abs_tol=0.0)


def dcm_point(duty, K, frequency_Hz=None, vin_V=None):
    """One ideal strict-DCM point. Voltage and time scales can be omitted."""
    if not 0 < duty < 1 or not 0 < K < 1 - duty:
        raise ValueError('Require 0 < duty < 1 and 0 < K < 1-duty.')
    root = math.hypot(duty, 2 * math.sqrt(K))
    gain = 2 * duty / (duty + root)
    # Rationalized form of 1 - duty/gain, accurate near the CCM boundary.
    zero_fraction = _positive(2 * (1 - duty - K) / (2 - duty + root))
    return {'K': K, 'gain': gain, 'zero_fraction': zero_fraction,
            'output_V': _positive(gain * vin_V) if vin_V is not None else None,
            'zero_time_s': _positive(zero_fraction / frequency_Hz) if frequency_Hz is not None else None}


def _direction(before, after):
    if math.isclose(before, after, rel_tol=1e-12, abs_tol=0.0):
        return 'unchanged'
    return 'higher' if after > before else 'lower'


def _compare_dcm(p):
    k2 = _positive(p['K'] * _positive(p['fs_factor'] / p['R_factor']))
    for label, value in [('before', p['K']), ('after', k2)]:
        boundary = 1 - p['duty']
        if value >= boundary or _at_boundary(value, boundary):
            raise _InputProblem('outside_domain', f'{label} K={value:g} is at, above, or numerically indistinguishable from the strict DCM boundary 1-duty={boundary:g}.')
    fs = p.get('frequency_Hz')
    before = dcm_point(p['duty'], p['K'], fs, p.get('vin_V'))
    after = dcm_point(p['duty'], k2, _positive(fs * p['fs_factor']) if fs is not None else None, p.get('vin_V'))
    # t0_after/t0_before = (q_after/q_before) / fs_factor even without fs in Hz.
    directions = {k: _direction(before[k], after[k]) for k in ('K', 'gain', 'zero_fraction')}
    directions['output_V'] = directions['gain']
    directions['zero_time_s'] = _direction(before['zero_fraction'], _positive(after['zero_fraction'] / p['fs_factor']))
    return {'before': before, 'after': after, 'directions': directions,
            'differences': {k: after[k] - start if start is not None else None for k, start in before.items()},
            'units': {'K': 'dimensionless', 'gain': 'V/V', 'output_V': 'V', 'zero_fraction': 'fraction', 'zero_time_s': 's'},
            'comparison': 'Changes compare these two points, with 1e-12 relative tolerance for equality. '
                          'For simultaneous changes to R and fs, the direction of absolute zero-current time can depend on the initial K.'}


def _prepare_scaling(p, origins, illustrative):
    _require(p, 'duty', 'R_factor', 'fs_factor')
    has_components = 'inductance_H' in p or 'resistance_ohm' in p
    if has_components:
        if 'K' in p:
            raise ValueError('Specify K or initial L, R and fs; do not give both parameterizations.')
        _require(p, 'inductance_H', 'resistance_ohm', 'frequency_Hz')
        p['K'] = _positive(2 * p['inductance_H'] * p['frequency_Hz'] / p['resistance_ohm'])
        origins['K'] = 'derived: 2*inductance_H*frequency_Hz/resistance_ohm'
    if illustrative:
        if 'K' not in p:
            ratio = _positive(p['fs_factor'] / p['R_factor'])
            p['K'] = _positive((1-p['duty']) / (4 * max(1, ratio)))
            origins['K'] = 'illustrative: (1-duty)/(4*max(1,fs_factor/R_factor))'
        for key, value in [('vin_V', 20.0), ('frequency_Hz', 100_000.0)]:
            if key not in p:
                p[key] = value
                origins[key] = 'illustrative: fixed example scale'
    if 'K' not in p:
        raise _InputProblem('missing_inputs', 'Supply initial K or inductance_H + resistance_ohm + frequency_Hz. '
                            'For a qualitative example explicitly in DCM, illustrative=true is also available.',
                            ['K or (inductance_H, resistance_ohm, frequency_Hz)'])


def _conduction(p):
    _require(p, 'vin_V', 'mean_output_V')
    vin, vo = p['vin_V'], p['mean_output_V']
    if vo >= vin:
        raise _InputProblem('outside_domain', 'This positive, ideal step-down model requires 0 < mean_output_V < vin_V.')
    gain = _positive(vo / vin)
    result = {'given_gain': gain, 'units': {'given_gain': 'V/V', 'required_actual_duty_if_ccm': 'fraction',
              'required_positive_fraction_if_at_command': 'fraction', 'zero_fraction': 'fraction',
              'ccm_reference_V': 'V', 'interval_balance_output_V': 'V', 'output_residual_V': 'V',
              'required_duty_change_if_ccm': 'fraction', 'actual_minus_command_duty': 'fraction'}}
    if 'command_d' in p:
        d = p['command_d']
        required = _positive(d / gain)
        result.update(required_actual_duty_if_ccm=gain, required_positive_fraction_if_at_command=required,
                      strict_dcm_possible_at_command=(required < 1 and not _at_boundary(required, 1)),
                      required_duty_change_if_ccm=gain-d)
    if not any(k in p for k in ('actual_duty', 'positive_fraction', 'valley_A')):
        _require(p, 'command_d')
        result['observed_mode'] = 'unknown_without_waveform'
        return result
    _require(p, 'actual_duty', 'positive_fraction')
    d, pos, valley = p['actual_duty'], p['positive_fraction'], p.get('valley_A')
    if _at_boundary(pos, 1):
        pos = 1.0
    if d >= pos:
        raise _InputProblem('outside_domain', 'A nonzero ideal buck output needs a positive-current interval strictly longer than its gate on-time.')
    if pos < 1 and valley is not None and valley > 0:
        raise ValueError('A finite zero-current interval is inconsistent with a positive valley_A.')
    if pos < 1:
        mode = 'DCM'
    elif valley is None:
        mode = 'CCM_or_boundary'
    else:
        mode = 'CCM' if valley > 0 else 'boundary'
    predicted = _positive(vin * (d / pos))
    if 'command_d' in p:
        result['actual_minus_command_duty'] = d - p['command_d']
    result.update(observed_mode=mode, zero_fraction=1-pos, ccm_reference_V=_positive(vin*d),
                  interval_balance_output_V=predicted, output_residual_V=vo-predicted,
                  interval_balance_matches_at_numeric_precision=math.isclose(vo, predicted, rel_tol=1e-12, abs_tol=0.0))
    return result


def calculate_buck_knowledge(formula_id, parameters, illustrative=False):
    """Dispatch only fixed callables with finite numeric arguments and explicit provenance."""
    if not isinstance(formula_id, str) or formula_id not in _RECIPES:
        return {'status': 'invalid_input', 'error': 'Unknown formula_id. Supported: ' + ', '.join(_RECIPES)}
    recipe = _RECIPES[formula_id]
    response = {'formula_id': formula_id, 'document_ids': list(recipe['document_ids']),
                'assumptions': recipe['assumptions']}
    try:
        if not isinstance(illustrative, bool) or not isinstance(parameters, dict):
            raise ValueError('Provide a parameters object and a boolean illustrative flag.')
        if set(parameters) - set(recipe['keys']):
            raise ValueError('Unrecognized parameter for this formula. Allowed fields: ' + ', '.join(recipe['keys']))
        p = {}
        for key, value in parameters.items():
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f'{key} must be a finite number in the specified unit.')
            if key in ('duty', 'actual_duty', 'command_d') and not 0 < value < 1:
                raise ValueError(f'{key} must be strictly between 0 and 1.')
            if key == 'positive_fraction' and (value <= 0 or (value > 1 and not _at_boundary(value, 1))):
                raise ValueError('positive_fraction must be in (0, 1].')
            if value < 0 or (value == 0 and key != 'valley_A'):
                raise ValueError(f'{key} must be positive (valley_A may be zero).')
            p[key] = float(value)
        origins = dict.fromkeys(p, 'provided_in_call')
        if formula_id == _DCM:
            _prepare_scaling(p, origins, illustrative)
            result = _compare_dcm(p)
        else:
            if illustrative:
                raise ValueError('A conduction check uses only supplied observations; omit illustrative or set it false.')
            result = _conduction(p)
    except _InputProblem as exc:
        return {**response, 'status': exc.status, 'error': str(exc), 'missing_inputs': exc.missing}
    except (ValueError, ArithmeticError) as exc:
        return {**response, 'status': 'invalid_input', 'error': str(exc)}
    has_example = any(source.startswith('illustrative:') for source in origins.values())
    return {**response, 'status': 'ok', 'parameters': p, 'input_sources': origins,
            'source_kind': 'illustrative' if has_example else 'provided_inputs', 'results': result}


def calculation_specs_for(document_id, *, include_source=True):
    """KB descriptions and executable equation source with the same implementation as the tool."""
    descriptions = []
    for key, spec in _RECIPES.items():
        if document_id not in spec['document_ids']:
            continue
        description = {'formula_id': key, 'tool': _TOOL, 'parameters': {k: _PARAMETERS[k] for k in spec['keys']},
                       'assumptions': spec['assumptions'], 'variants': list(spec['variants']),
                       'example_call': deepcopy(spec['example_call'])}
        if include_source:
            funcs = (_InputProblem, _finite, _positive, _at_boundary, dcm_point, _direction, _compare_dcm, _require, _prepare_scaling) if key == _DCM else (_InputProblem, _finite, _positive, _at_boundary, _require, _conduction)
            entry = ('origins = dict.fromkeys(p, "provided_in_call")\n_prepare_scaling(p, origins, illustrative=True)\n'
                     'print(_compare_dcm(p))' if key == _DCM else 'print(_conduction(p))')
            description['python_source'] = ('import math\n\n' + '\n\n'.join(inspect.getsource(f) for f in funcs)
                                             + '\n\np = ' + repr(spec['example_call']['parameters']) + '\n' + entry + '\n')
        descriptions.append(description)
    return descriptions
