"""Deterministic mine fuel planning. Synthetic examples are not predictions.

All money is AUD; time is hours from the assessment snapshot. Minimum reserve
is an advisory threshold unless explicit policy preserves it. Confirmed delivery
arrivals and piecewise consumption schedules are planning assumptions.
"""
import copy
import math
from datetime import datetime, timezone
from decimal import Decimal, DecimalException, ROUND_HALF_UP, localcontext
from fractions import Fraction
from urllib.parse import urlsplit

VERSION = '1.3'
MONETARY_ROUNDING = {'quantum': '0.01', 'currency': 'AUD', 'mode': 'ROUND_HALF_UP',
                     'basis': 'Decimal(str(value)); exposure and cost line items rounded before comparison arithmetic.',
                     'timing_basis': 'Exact rational inventory segments from canonical decimal inputs; engineering durations retain floating-point precision.'}



def validate_unit_metadata(record):
    """Canonical field names define L, L/hour, elapsed hours and AUD.

    Explicit unit/currency metadata is not in the published input contract, even
    when it repeats canonical units. Reject it rather than imply conversion or
    retain contradictory metadata. Inspect only known input/override structures.
    """
    if not isinstance(record, dict):
        raise ValueError('Expected a canonical input object')
    for key in record:
        if not isinstance(key, str):
            raise ValueError('Input field names must be strings')
        name = key.casefold()
        if name in ('unit', 'units', 'currency', 'currency_code') or name.endswith(('_unit', '_units', '_currency')) or name.startswith('currency_'):
            raise ValueError('Explicit unit/currency metadata is unsupported; canonical fields use litres, litres/hour, elapsed hours and AUD. No conversion is performed.')
    for key in ('deliveries', 'burn_schedule'):
        if isinstance(record.get(key), list):
            for row in record[key]:
                if isinstance(row, dict):
                    validate_unit_metadata(row)
    if isinstance(record.get('overrides'), dict):
        validate_unit_metadata(record['overrides'])


def _number(data, key, default=None, positive=False):
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{key} must be a finite number')
    value = float(value)
    if not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError(f'{key} must be finite and {"positive" if positive else "nonnegative"}')
    return value



def _money(value):
    """Cent-quantize money and reject values that JSON numbers cannot preserve.

    Precision accommodates products of two finite IEEE float inputs. The final
    str(float) roundtrip check prevents silently dropping cents at large scales.
    """
    try:
        with localcontext() as context:
            context.prec = 700
            amount = value if isinstance(value, Decimal) else Decimal(str(value))
            if not amount.is_finite():
                raise ValueError('Non-finite monetary value')
            rounded = amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            result = float(rounded)
            if not math.isfinite(result) or Decimal(str(result)) != rounded:
                raise ValueError('Monetary value cannot retain cents as a finite JSON number')
            return 0.0 if result == 0 else result
    except (DecimalException, ValueError, OverflowError):
        raise ValueError('Calculated monetary results exceed finite JSON cent precision range') from None


def _decimal_money_operation(left, right, operation):
    with localcontext() as context:
        context.prec = 700
        a, b = Decimal(str(left)), Decimal(str(right))
        return _money(a * b if operation == 'multiply' else a + b if operation == 'add' else a - b)



def _financial_exposure(inputs):
    """Exact accounting timing; do not turn a binary subtraction tail into cents.

    Fractions preserve canonical Decimal(str(input)) amounts through recurring
    burn-rate divisions. Integer half-up cent rounding resolves even exact ties
    without approximation; the resulting Decimal amount passes normal JSON checks.
    This mirrors the validated engineering event model, without changing its data.
    """
    def exact(value):
        return Fraction(Decimal(str(value)))
    stock = exact(inputs['fuel_l'])
    burn = exact(inputs['consumption_lph'])
    floor = exact(inputs.get('reserve_l', 0)) if inputs.get('preserve_reserve', False) else Fraction(0)
    capacity = exact(inputs['capacity_l']) if 'capacity_l' in inputs else None
    if 'deliveries' in inputs:
        delivery_rows = inputs['deliveries']
        default_horizon = max((exact(row['hours']) for row in delivery_rows),
                              default=exact(inputs.get('delivery_hours', 0)))
    else:
        delivery_rows = [{'hours': inputs['delivery_hours'], 'quantity_l': inputs['delivery_l'], 'confirmed': True}]
        default_horizon = exact(inputs['delivery_hours'])
    horizon = exact(inputs['horizon_hours']) if 'horizon_hours' in inputs else default_horizon
    changes = {exact(row['hours']): exact(row['consumption_lph']) for row in inputs.get('burn_schedule', [])}
    arrivals = {}
    for row in delivery_rows:
        if row['confirmed']:
            at = exact(row['hours'])
            arrivals[at] = arrivals.get(at, Fraction(0)) + exact(row['quantity_l'])
    boundaries = sorted({Fraction(0), horizon} | {t for t in changes if t <= horizon} | {t for t in arrivals if t <= horizon})
    downtime = Fraction(0)
    for index, at in enumerate(boundaries):
        burn = changes.get(at, burn)
        stock += arrivals.get(at, Fraction(0))
        if capacity is not None:
            stock = min(stock, capacity)
        if index == len(boundaries) - 1:
            break
        duration = boundaries[index + 1] - at
        if burn:
            runtime = min(duration, max(Fraction(0), stock - floor) / burn)
            downtime += duration - runtime
            stock -= runtime * burn
    amount = downtime * exact(inputs['downtime_cost_audph'])
    cents, remainder = divmod(abs(amount.numerator) * 100, amount.denominator)
    if 2 * remainder >= amount.denominator:
        cents += 1
    if amount < 0:
        cents = -cents
    with localcontext() as context:
        context.prec = 700
        return _money(Decimal(cents) / Decimal(100))


def calculate_continuity(inputs):
    """Piecewise inventory simulation over a fixed planning horizon.

    Legacy delivery_hours/delivery_l remains supported. An explicit deliveries
    list replaces it; only confirmed entries replenish inventory. Reserve is an
    advisory threshold unless preserve_reserve=True explicitly stops production.
    Null depletion times mean the threshold was not reached within this horizon.
    """
    validate_unit_metadata(inputs)
    fuel = _number(inputs, 'fuel_l')
    initial_burn = _number(inputs, 'consumption_lph')
    reserve = _number(inputs, 'reserve_l', 0)
    _number(inputs, 'downtime_cost_audph')  # Validate before exact accounting simulation.
    preserve = inputs.get('preserve_reserve', False)
    if not isinstance(preserve, bool):
        raise ValueError('preserve_reserve must be boolean')
    capacity = _number(inputs, 'capacity_l', fuel) if 'capacity_l' in inputs else None
    if capacity is not None and fuel > capacity:
        raise ValueError('fuel_l cannot exceed capacity_l')
    explicit_deliveries = 'deliveries' in inputs
    if explicit_deliveries:
        raw_deliveries = inputs['deliveries']
        if not isinstance(raw_deliveries, list) or len(raw_deliveries) > 100:
            raise ValueError('deliveries must be a list of at most 100 records')
        deliveries = []
        for entry in raw_deliveries:
            if not isinstance(entry, dict) or not isinstance(entry.get('confirmed'), bool):
                raise ValueError('Each delivery requires boolean confirmed status')
            deliveries.append({'hours': _number(entry, 'hours'),
                               'quantity_l': _number(entry, 'quantity_l'), 'confirmed': entry['confirmed']})
        eta = min((entry['hours'] for entry in deliveries if entry['confirmed']), default=None)
        quantity = sum(entry['quantity_l'] for entry in deliveries if entry['confirmed'])
        default_horizon = max((entry['hours'] for entry in deliveries), default=inputs.get('delivery_hours', 0))
    else:
        eta = _number(inputs, 'delivery_hours')
        quantity = _number(inputs, 'delivery_l')
        deliveries = [{'hours': eta, 'quantity_l': quantity, 'confirmed': True}]
        default_horizon = eta
    horizon = _number(inputs, 'horizon_hours', default_horizon)
    raw_schedule = inputs.get('burn_schedule', [])
    if not isinstance(raw_schedule, list) or len(raw_schedule) > 100:
        raise ValueError('burn_schedule must be a list of at most 100 records')
    schedule = []
    for entry in raw_schedule:
        if not isinstance(entry, dict):
            raise ValueError('Each burn schedule entry must be an object')
        schedule.append({'hours': _number(entry, 'hours'),
                         'consumption_lph': _number(entry, 'consumption_lph')})
    if len({entry['hours'] for entry in schedule}) != len(schedule):
        raise ValueError('Burn schedule change times must be unique')
    if not math.isfinite(quantity):
        raise ValueError('Delivery total exceeds finite calculation range')
    changes = {entry['hours']: entry['consumption_lph'] for entry in schedule}
    arrivals = {}
    for entry in deliveries:
        if entry['confirmed']:
            arrivals.setdefault(entry['hours'], []).append(entry['quantity_l'])
    boundaries = sorted({0.0, horizon} | {t for t in changes if t <= horizon} | {t for t in arrivals if t <= horizon})
    stock, burn, downtime = fuel, initial_burn, 0.0
    floor = reserve if preserve else 0.0
    reserve_at = None
    physical_at = None
    trace, overflow = [], 0.0
    for index, at in enumerate(boundaries):
        burn = changes.get(at, burn)
        received = sum(arrivals.get(at, []))
        supplied = stock + received
        if not math.isfinite(supplied):
            raise ValueError('Inventory exceeds finite calculation range')
        discarded = max(0.0, supplied - capacity) if capacity is not None else 0.0
        overflow += discarded
        stock = supplied - discarded
        trace.append({'hours': at, 'fuel_l': stock, 'consumption_lph': burn,
                      'received_l': received, 'capacity_overflow_l': discarded})
        # Snapshot thresholds use inventory after simultaneous arrivals/capacity
        # and the effective burn rate, including a zero-duration horizon.
        if burn:
            if reserve_at is None and stock <= reserve:
                reserve_at = at
            if physical_at is None and stock == 0:
                physical_at = at
        if index == len(boundaries) - 1:
            break
        duration = boundaries[index + 1] - at
        available = max(0.0, stock - floor)
        potential_runtime = available / burn if burn else None
        if potential_runtime is not None and not math.isfinite(potential_runtime):
            raise ValueError('Inputs exceed finite calculation range')
        runtime = min(duration, potential_runtime) if burn else duration
        if burn:
            if reserve_at is None and stock >= reserve and (stock - reserve) / burn <= runtime:
                reserve_at = at + (stock - reserve) / burn
            if physical_at is None and stock / burn <= runtime:
                physical_at = at + stock / burn
            downtime += duration - runtime
            stock = max(0.0, stock - runtime * burn)
            if 0 < runtime < duration:
                trace.append({'hours': at + runtime, 'fuel_l': stock, 'consumption_lph': burn,
                              'event': 'reserve_policy_stop' if preserve else 'physical_depletion'})
        trace.append({'hours': at + duration, 'fuel_l': stock, 'consumption_lph': burn,
                      'running_hours': runtime, 'interruption_hours': duration - runtime})
    exposure = _financial_exposure(inputs)
    empty_without = fuel / initial_burn if initial_burn else None
    if not all(math.isfinite(value) for value in (stock, downtime, exposure, overflow)) or (empty_without is not None and not math.isfinite(empty_without)):
        raise ValueError('Inputs exceed finite calculation range')
    return {
        'rule_version': VERSION, 'currency': 'AUD', 'monetary_rounding': dict(MONETARY_ROUNDING),
        'cost_coverage': 'complete_within_stated_model',
        'usable_fuel_l': max(0.0, fuel - reserve) if preserve else fuel,
        'hours_to_reserve': reserve_at, 'reserve_breach_hours': reserve_at,
        'hours_to_physical_depletion': physical_at,
        'hours_to_empty_without_delivery': empty_without,
        'delivery_hours': eta, 'delivery_l': quantity,
        'horizon_hours': horizon, 'interruption_hours': downtime,
        'exposure_aud': exposure, 'fuel_at_horizon_l': stock,
        'preserve_reserve': preserve, 'inventory_trace': trace,
        'capacity_overflow_l': overflow,
        'ignored_unconfirmed_deliveries': sum(not entry['confirmed'] for entry in deliveries),
        'assumptions': ['Consumption follows supplied schedule while production runs; no fuel burn during interruption.',
                        'Reserve is advisory; production stops at physical depletion unless preserve_reserve is explicitly enabled.',
                        'Only confirmed deliveries replenish stock; arrival times and quantities remain planning assumptions.',
                        'Threshold times are null when not reached within the planning horizon.',
                        'Legacy hours_to_empty_without_delivery assumes initial consumption remains constant.',
                        'Capacity overflow is excluded from usable inventory.',
                        'Fuel exhaustion is assumed to halt the dependent production; delivery restores fuel availability.',
                        'Financial exposure is interruption hours × stated hourly loss; not a probability.'],
    }


def compare_contingencies(inputs, options):
    """Compare options against the SAME baseline horizon; no orders are placed."""
    baseline = calculate_continuity(inputs)
    results = []
    for option in options:
        validate_unit_metadata(option)
        if not isinstance(option.get('id'), str) or not option['id'].strip():
            raise ValueError('Each contingency needs an id')
        cost = _money(_number(option, 'cost_aud'))
        cost_coverage = option.get('cost_coverage', 'partial')
        excluded_costs = option.get('excluded_costs', [])
        verification = option.get('comparison_requires_verification', True)
        if cost_coverage not in ('complete_within_stated_model', 'partial'):
            raise ValueError('Unsupported cost coverage')
        if not isinstance(excluded_costs, list) or len(excluded_costs) > 20 or any(
                not isinstance(item, str) or not 1 <= len(item.strip()) <= 500 for item in excluded_costs):
            raise ValueError('Excluded costs must be a bounded list of descriptions')
        if cost_coverage == 'complete_within_stated_model' and excluded_costs:
            raise ValueError('Complete cost coverage cannot contain excluded costs')
        if type(verification) is not bool:
            raise ValueError('comparison_requires_verification must be boolean')
        revised = dict(inputs, horizon_hours=baseline['horizon_hours'])
        overrides = option.get('overrides', {})
        if not isinstance(overrides, dict) or set(overrides) - {'delivery_hours', 'delivery_l', 'consumption_lph', 'deliveries', 'burn_schedule', 'preserve_reserve'}:
            raise ValueError('Unsupported contingency overrides')
        revised.update(overrides)
        effects = []
        # Scalar interventions explicitly replace the corresponding baseline
        # schedule. Otherwise a legacy ETA/rate edit would be silently ignored.
        # Explicit option schedules remain authoritative when supplied together.
        if {'delivery_hours', 'delivery_l'} & overrides.keys() and 'deliveries' not in overrides:
            if 'deliveries' in revised:
                effects.append('This option replaces all baseline planned arrivals with one assumed confirmed delivery at its stated time and quantity.')
            revised.pop('deliveries', None)
        if 'consumption_lph' in overrides and 'burn_schedule' not in overrides:
            if revised.get('burn_schedule'):
                effects.append('This option replaces the baseline consumption schedule with its constant consumption rate.')
            revised.pop('burn_schedule', None)
        result = calculate_continuity(revised)
        result['assumptions'].extend(effects)
        avoided = _decimal_money_operation(baseline['exposure_aud'], result['exposure_aud'], 'subtract')
        net_benefit = _decimal_money_operation(avoided, cost, 'subtract')
        total_cost = _decimal_money_operation(result['exposure_aud'], cost, 'add')
        if not all(math.isfinite(value) for value in (avoided, net_benefit, total_cost)):
            raise ValueError('Contingency monetary results exceed finite calculation range')
        results.append({'id': option['id'], 'name': option.get('name', option['id']),
                        'cost_aud': cost, 'avoided_exposure_aud': avoided,
                        'cost_coverage': cost_coverage, 'excluded_costs': list(excluded_costs),
                        'comparison_requires_verification': verification,
                        'override_effects': effects,
                        'net_benefit_aud': net_benefit,
                        'total_cost_aud': total_cost,
                        'continuity': result, 'approval_status': 'requires_human_approval',
                        'execution_status': 'not_executed'})
    if len({r['id'] for r in results}) != len(results):
        raise ValueError('Contingency ids must be unique')
    complete = [option for option in results if option['cost_coverage'] == 'complete_within_stated_model']
    headline = min(complete, key=lambda option: option['total_cost_aud']) if complete else None
    return {'baseline': baseline, 'options': sorted(results, key=lambda r: r['total_cost_aud']),
            'headline_option_id': headline['id'] if headline else None,
            'headline_basis': 'Lowest modelled total cost among options with complete costs within the stated model; feasibility still requires review.',
            'monetary_rounding': dict(MONETARY_ROUNDING),
            'decision': 'Human review required; comparison does not approve or execute any action.'}


def _time(value):
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError('Timestamp must be ISO 8601 with timezone') from exc
    if result.tzinfo is None:
        raise ValueError('Timestamp requires timezone')
    return result


def investigate(scenario, evidence=None, now=None):
    """Run auditable analytical tools; external evidence is never fabricated.

    evidence records: title, url (http/s), observed_at, retrieved_at,
    max_age_hours, summary. Fetched time does not renew observed freshness.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('now requires timezone')
    sources, gaps = [], []
    for entry in evidence or []:
        item = copy.deepcopy(entry)
        try:
            url = urlsplit(item.get('url', ''))
            if url.scheme not in {'http', 'https'} or not url.netloc or url.username or url.password:
                raise ValueError('Source URL must be public HTTP(S) without credentials')
            observed = _time(item.get('observed_at'))
            retrieved = _time(item.get('retrieved_at'))
            age = (now - observed).total_seconds() / 3600
            max_age = _number(item, 'max_age_hours', positive=True)
            if age < -5 / 60 or (retrieved - now).total_seconds() > 300:
                raise ValueError('Source timestamp is in the future')
            item['health'] = 'stale' if age > max_age else 'current'
            item['age_hours'] = age
            if item['health'] == 'stale':
                gaps.append(f"Stale source: {item.get('title', item['url'])}")
        except ValueError as exc:
            item['health'] = 'invalid'
            item['error'] = str(exc)
            gaps.append(f'Invalid source: {exc}')
        sources.append(item)
    if not sources:
        gaps.append('No external incident evidence supplied; disruption is synthetic and unverified.')
    comparison = compare_contingencies(scenario['inputs'], scenario.get('options', []))
    return {'id': scenario.get('id', 'mine-assessment'), 'title': scenario.get('title', 'Mine continuity assessment'),
            'as_of': now.isoformat(), 'mode': scenario.get('mode', 'synthetic'),
            'analysis_type': 'deterministic_tools_not_ai',
            'mining_context': copy.deepcopy(scenario.get('mining_context', {})),
            'incident': copy.deepcopy(scenario.get('incident', {})),
            'comparison': comparison, 'evidence': sources, 'gaps': gaps,
            'incident_verification': 'requires_human_verification',
            'tool_trace': [{'tool': 'calculate_continuity', 'status': 'completed'},
                           {'tool': 'compare_contingencies', 'status': 'completed'},
                           {'tool': 'check_source_freshness', 'status': 'completed', 'source_count': len(sources)}],
            'ai_status': 'not_connected', 'approval_status': 'pending_human_review',
            'execution_status': 'not_executed'}


def demo_scenario():
    return {'id': 'synthetic-mine-fuel', 'title': 'Synthetic West African mine fuel disruption',
            'mode': 'synthetic',
            'mining_context': {'site': 'Demonstration Gold Mine', 'region': 'West Africa (illustrative)',
                               'resource': 'Diesel', 'dependency': 'Road supply corridor',
                               'supplier': 'Synthetic supplier; no commercial relationship'},
            'incident': {'summary': 'Synthetic severe weather delays a diesel delivery to 48 hours.',
                         'status': 'synthetic_unverified'},
            'inputs': {'fuel_l': 96000, 'consumption_lph': 2500, 'reserve_l': 0,
                       'delivery_hours': 48, 'delivery_l': 120000, 'downtime_cost_audph': 25000},
            'options': [{'id': 'alternative', 'name': 'Alternative supplier (synthetic)', 'cost_aud': 35000,
                         'cost_coverage': 'complete_within_stated_model', 'excluded_costs': [],
                         'comparison_requires_verification': True,
                         'overrides': {'delivery_hours': 30, 'delivery_l': 120000}},
                        {'id': 'reduce-burn', 'name': 'Reduce consumption (production impact excluded)', 'cost_aud': 15000,
                         'cost_coverage': 'partial',
                         'excluded_costs': ['Production loss or reduced throughput caused by lower fuel consumption.'],
                         'comparison_requires_verification': True,
                         'overrides': {'consumption_lph': 2000}}]}


def demo():
    return investigate(demo_scenario())
