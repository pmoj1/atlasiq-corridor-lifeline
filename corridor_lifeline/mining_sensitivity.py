"""Bounded, read-only scenario sensitivity over a saved immutable assessment.

Every cell calls the authoritative continuity engine. This module changes only
arrival/consumption assumptions; it does not calculate inventory or financials.
"""
import copy
from datetime import datetime, timezone
from decimal import Decimal, DecimalException, localcontext
import math
from .mining import calculate_continuity

DEFAULT_OFFSETS = [-12, -6, 0, 6, 12]
DEFAULT_MULTIPLIERS = [.8, 1, 1.2]
METRICS = ('exposure_aud', 'interruption_hours', 'hours_to_reserve',
           'reserve_breach_hours', 'hours_to_physical_depletion',
           'fuel_at_horizon_l', 'capacity_overflow_l')


def _axis(values, maximum, name, nonnegative=False):
    if not isinstance(values, list) or not 1 <= len(values) <= maximum:
        raise ValueError(f'{name} requires 1–{maximum} values')
    result = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f'{name} values must be finite numbers')
        try:
            valid = math.isfinite(value)
        except OverflowError:
            valid = False
        if not valid or (nonnegative and value < 0):
            raise ValueError(f'{name} values must be finite' + (' and nonnegative' if nonnegative else ''))
        result.append(value)
    return result


def _adjust(value, modifier, multiply=False):
    try:
        with localcontext() as context:
            context.prec = 700
            original, change = Decimal(str(value)), Decimal(str(modifier))
            adjusted = original * change if multiply else original + change
            if not adjusted.is_finite() or adjusted < 0:
                raise ValueError('Adjusted arrival time or consumption is negative or non-finite')
            result = float(adjusted)
            if not math.isfinite(result) or (adjusted != 0 and result == 0):
                raise ValueError('Adjusted assumption exceeds supported finite range or underflows to zero')
            return result
    except (DecimalException, ValueError, OverflowError):
        raise ValueError('Adjusted arrival time or consumption is negative or exceeds the supported finite range') from None


def _cell(base_inputs, horizon, offset, multiplier):
    candidate = copy.deepcopy(base_inputs)
    candidate['horizon_hours'] = horizon
    try:
        if 'deliveries' in candidate:
            for delivery in candidate['deliveries']:
                delivery['hours'] = _adjust(delivery['hours'], offset)
        else:
            candidate['delivery_hours'] = _adjust(candidate['delivery_hours'], offset)
        candidate['consumption_lph'] = _adjust(candidate['consumption_lph'], multiplier, multiply=True)
        for entry in candidate.get('burn_schedule', []):
            entry['consumption_lph'] = _adjust(entry['consumption_lph'], multiplier, multiply=True)
        result = calculate_continuity(candidate)
        return {'arrival_offset_hours': offset, 'consumption_multiplier': multiplier,
                'status': 'ok', 'inputs': candidate,
                'metrics': {key: result[key] for key in METRICS}, 'error': None}
    except (ValueError, TypeError, KeyError, OverflowError):
        return {'arrival_offset_hours': offset, 'consumption_multiplier': multiplier,
                'status': 'invalid', 'inputs': None, 'metrics': None,
                'error': 'Adjusted assumptions are invalid: arrival times must stay nonnegative and all engine inputs/results must remain supported and finite.'}


def sensitivity(assessment, arrival_offsets_hours=None, consumption_multipliers=None):
    """Return at most 63 cells plus explicit (0,1) baseline, without saving."""
    offsets = _axis(DEFAULT_OFFSETS if arrival_offsets_hours is None else arrival_offsets_hours,
                    9, 'arrival_offsets_hours')
    multipliers = _axis(DEFAULT_MULTIPLIERS if consumption_multipliers is None else consumption_multipliers,
                        7, 'consumption_multipliers', nonnegative=True)
    scenario = assessment['scenario']
    base = copy.deepcopy(scenario['inputs'])
    original = calculate_continuity(base)
    horizon = original['horizon_hours']
    # Preserve the exact validated original baseline instead of applying float
    # transformations even when axes omit its canonical (0 hours, 1x) position.
    baseline_inputs = copy.deepcopy(base)
    baseline_inputs['horizon_hours'] = horizon
    baseline = {'arrival_offset_hours': 0, 'consumption_multiplier': 1, 'status': 'ok',
                'inputs': baseline_inputs, 'metrics': {key: original[key] for key in METRICS}, 'error': None}
    matrix = [{'arrival_offset_hours': offset,
               'cells': [_cell(base, horizon, offset, multiplier) for multiplier in multipliers]}
              for offset in offsets]
    valid = sum(cell['status'] == 'ok' for row in matrix for cell in row['cells'])
    return {'assessment_id': assessment['assessment_id'], 'scenario_id': scenario.get('id'),
            'mode': scenario.get('mode', assessment.get('mode', 'unknown')),
            'as_of': datetime.now(timezone.utc).isoformat(), 'rule_version': original['rule_version'],
            'currency': original['currency'], 'monetary_rounding': original.get('monetary_rounding'),
            'horizon_hours': horizon, 'base_inputs': base,
            'arrival_offsets_hours': offsets, 'consumption_multipliers': multipliers,
            'baseline': baseline, 'matrix': matrix, 'valid_cells': valid,
            'invalid_cells': len(offsets) * len(multipliers) - valid,
            'provenance': {'assessment_as_of': assessment.get('as_of'),
                           'incident_verification': assessment.get('incident_verification'),
                           'evidence': copy.deepcopy(assessment.get('evidence', [])),
                           'gaps': copy.deepcopy(assessment.get('gaps', []))},
            'basis': {'arrival_shift': 'Shift every arrival by the stated hours; preserve quantities and confirmation status. Explicit deliveries replace legacy timing.',
                      'consumption_scale': 'Scale the initial burn rate and every scheduled burn rate; retain burn-change times.',
                      'horizon': 'Fixed at the original saved scenario horizon for every cell.',
                      'calculation': 'Each cell uses calculate_continuity; contingency options are excluded.',
                      'persistence': 'Read-only calculation; no assessment, decision or provider state changed.'},
            'limitations': ['Deterministic assumption scenarios, not probabilities or calibrated forecasts.',
                            'Saved synthetic/unknown provenance remains unchanged; these are not live inventory measurements.',
                            'Negative shifted arrivals are invalid; they are never clipped to zero or represented as zero exposure.',
                            'No alternative supplier feasibility, closure, mine impact or operational decision is established.']}
