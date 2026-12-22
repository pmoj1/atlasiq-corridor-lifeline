"""A405 deterministic synthetic tests for pilot lifting equipment registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real lifting
equipment, inspections, certifications, load tests, authorities, customers,
contacts, prices, network, email, provider, deployment, secrets or package
calls. Covers caller-supplied tenant equipment records (asset/type/site/unit
labels, positive bounded capacity, inspection-due dates, warning windows with
in_service/quarantined/retired lifecycle), computed due-today/due-soon/overdue
flags, list/filter/pagination, due and history queries, deterministic site/
type/status rollups, tenant isolation, immutable/no-delete triggers, private
persistence, concurrency/id collisions, clock formats, secret/PII-free
non-echoing errors, and caller-supplied/no-real-inspection honesty hygiene.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_lifting_equipment as lifting

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
MINUTE = timedelta(minutes=1)
SECRET_MARKER = 'SYNTHETIC-A405-SECRET-MARKER-61'
PII_MARKER = 'synthetic.inspector@example.invalid'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
TENANT_C = 'tenant_gamma'
LFT_A = 'lft_' + 'a' * 24
LFT_B = 'lft_' + 'b' * 24


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class DeterministicIds:
    def __init__(self, values=None):
        self._values = list(values) if values is not None else None
        self._index = 0
        self._counts = {}

    def __call__(self, prefix):
        if self._values is not None:
            value = self._values[self._index]
            self._index += 1
            assert value.startswith(prefix)
            return value
        index = self._counts.get(prefix, 0)
        self._counts[prefix] = index + 1
        return prefix + f'{index:024x}'


def iso(instant):
    return instant.isoformat(timespec='microseconds')


def equipment_payload(**overrides):
    value = {
        'asset_label': 'Synthetic Lifting Asset A',
        'equipment_type_label': 'Synthetic Type Crane',
        'site_label': 'Synthetic Site A',
        'rated_capacity_value': '12.5',
        'capacity_unit_label': 'tonnes',
        'inspection_due_date': '2027-03-15',
        'warning_days': 30,
    }
    value.update(overrides)
    return value


class ConstructorStorageTests(unittest.TestCase):
    def test_constants_constructor_private_storage_aliases_bounds(self):
        self.assertEqual(lifting.EQUIPMENT_TABLE,
                         'pilot_lifting_equipment')
        self.assertEqual(lifting.EVENTS_TABLE,
                         'pilot_lifting_equipment_events')
        self.assertEqual(lifting.EQUIPMENT_ID_PREFIX, 'lft_')
        self.assertEqual(lifting.EQUIPMENT_ID_PATTERN,
                         r'^lft_[0-9a-f]{24}$')
        self.assertEqual(lifting.STATUSES,
                         ('in_service', 'quarantined', 'retired'))
        self.assertEqual(lifting.LEGAL_TRANSITIONS, {
            'in_service': ('quarantined', 'retired'),
            'quarantined': ('in_service', 'retired'),
            'retired': (),
        })
        self.assertEqual(lifting.EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(lifting.GROUP_BYS,
                         ('site', 'equipment_type', 'status'))
        self.assertEqual(lifting.DUE_STATES,
                         ('not_due', 'due_soon', 'due_today', 'overdue'))
        self.assertEqual(lifting.MAX_CAPACITY, Decimal('1000000000'))
        self.assertEqual(lifting.MAX_DECIMAL_PLACES, 6)
        self.assertEqual(lifting.DEFAULT_WARNING_DAYS, 30)
        self.assertEqual(lifting.MAX_WARNING_DAYS, 3650)
        self.assertEqual(lifting.DEFAULT_MAX_EQUIPMENT_PER_TENANT, 2000)
        self.assertEqual(lifting.HARD_MAX_EQUIPMENT_PER_TENANT, 5000)
        self.assertEqual(lifting.MAX_LIST_LIMIT, 500)
        self.assertEqual(lifting.MAX_LIST_OFFSET, 100000)
        self.assertIn('not a real inspection',
                      lifting.CALLER_SUPPLIED_NOTICE)
        self.assertIs(lifting.LiftingError, lifting.LiftingEquipmentError)
        self.assertIs(lifting.LiftingEquipmentRegistry,
                      lifting.PilotLiftingEquipmentRegistry)
        self.assertIs(lifting.PilotLiftingEquipmentStore,
                      lifting.PilotLiftingEquipmentRegistry)
        self.assertIs(lifting.LiftingEquipmentStore,
                      lifting.PilotLiftingEquipmentRegistry)
        self.assertEqual(
            lifting.LiftingEquipmentValidationError.status, 422)
        self.assertEqual(lifting.LiftingEquipmentSecretError.code,
                         'lifting_equipment_secret_error')
        self.assertEqual(lifting.LiftingEquipmentPIIError.code,
                         'lifting_equipment_pii_error')
        self.assertEqual(
            lifting.LiftingEquipmentStorageError.status, 503)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError):
                lifting.PilotLiftingEquipmentRegistry(':memory:', now=bad_now)
        for bad_generator in (42, 'ids', []):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError):
                lifting.PilotLiftingEquipmentRegistry(
                    ':memory:', id_generator=bad_generator)
        for bad_max in (None, 0, -1, True, 1.5, '2', 5001):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                lifting.PilotLiftingEquipmentRegistry(
                    ':memory:', max_equipment_per_tenant=bad_max)
            self.assertIn('max_equipment_per_tenant', str(caught.exception))

        limited = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=FakeClock(BASE), max_equipment_per_tenant=1,
            id_generator=DeterministicIds())
        self.addCleanup(limited.close)
        first = limited.create_equipment(TENANT_A, **equipment_payload())
        self.assertEqual(first['equipment_id'], 'lft_' + '0' * 24)
        with self.assertRaises(
                lifting.LiftingEquipmentLimitError) as caught:
            limited.create_equipment(
                TENANT_A, **equipment_payload(
                    asset_label='Synthetic Lifting Asset Limit B'))
        self.assertEqual(
            str(caught.exception),
            'Lifting equipment limit reached for this tenant')
        other = limited.create_equipment(
            TENANT_B, **equipment_payload(
                asset_label='Synthetic Lifting Asset Limit C'))
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(len(limited.list_history(TENANT_A)), 1)
        self.assertFalse(hasattr(limited, 'delete_equipment'))
        self.assertFalse(hasattr(limited, 'update_equipment'))

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            real = root / 'real.sqlite3'
            real.write_bytes(b'')
            link = root / 'link.sqlite3'
            link.symlink_to(real)
            for bad_path in (root, link, '', None, 123):
                with self.assertRaises(
                        lifting.LiftingEquipmentStorageError) as caught:
                    lifting.PilotLiftingEquipmentRegistry(bad_path)
                self.assertEqual(
                    str(caught.exception),
                    'Lifting equipment registry storage unavailable')

        with lifting.PilotLiftingEquipmentRegistry(
                ':memory:', now=FakeClock(BASE),
                id_generator=DeterministicIds()) as store:
            created = store.create_equipment(TENANT_A, **equipment_payload())
            self.assertEqual(created['equipment_id'], 'lft_' + '0' * 24)
            self.assertEqual(store.get_equipment(
                TENANT_A, created['equipment_id']), created)
            self.assertIsNone(store.get_equipment(
                TENANT_B, created['equipment_id']))
        store.close()
        store.close()
        with self.assertRaises(lifting.LiftingEquipmentStorageError) as caught:
            store.list_equipment(TENANT_A)
        self.assertEqual(
            str(caught.exception),
            'Lifting equipment registry storage unavailable')

        bad_output = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda prefix: 'bad_' + '0' * 24)
        self.addCleanup(bad_output.close)
        with self.assertRaises(
                lifting.LiftingEquipmentValidationError) as caught:
            bad_output.create_equipment(TENANT_A, **equipment_payload())
        self.assertEqual(
            str(caught.exception), 'Lifting equipment id generator is invalid')
        self.assertEqual(bad_output.list_equipment(TENANT_A)['items'], [])
        self.assertEqual(bad_output.list_history(TENANT_A), [])

        def raising_generator(prefix):
            raise RuntimeError('generator failed ' + SECRET_MARKER)

        raising = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=raising_generator)
        self.addCleanup(raising.close)
        with self.assertRaises(
                lifting.LiftingEquipmentValidationError) as caught:
            raising.create_equipment(TENANT_A, **equipment_payload())
        self.assertEqual(
            str(caught.exception), 'Lifting equipment id generator is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising.list_equipment(TENANT_A)['items'], [])


class CreateValidationTests(unittest.TestCase):
    def test_create_validation_labels_pii_secrets_capacity_date_warning_extra(
            self):
        store = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(store.close)
        first = store.create_equipment(TENANT_A, **equipment_payload())
        self.assertEqual(first['equipment_id'], 'lft_' + '0' * 24)
        self.assertEqual(first['tenant_id'], TENANT_A)
        self.assertEqual(first['asset_label'], 'Synthetic Lifting Asset A')
        self.assertEqual(first['equipment_type_label'],
                         'Synthetic Type Crane')
        self.assertEqual(first['site_label'], 'Synthetic Site A')
        self.assertEqual(first['rated_capacity_value'], '12.5')
        self.assertEqual(first['capacity_unit_label'], 'tonnes')
        self.assertEqual(first['inspection_due_date'], '2027-03-15')
        self.assertEqual(first['warning_days'], 30)
        self.assertEqual(first['status'], 'in_service')
        self.assertIs(first['is_in_service'], True)
        self.assertIs(first['is_quarantined'], False)
        self.assertIs(first['is_retired'], False)
        self.assertEqual(first['days_until_due'], 83)
        self.assertIs(first['is_overdue'], False)
        self.assertIs(first['is_due_today'], False)
        self.assertIs(first['is_due_soon'], False)
        self.assertIs(first['is_due_or_overdue'], False)
        self.assertEqual(first['due_state'], 'not_due')
        self.assertEqual(first['evaluated_at'], iso(BASE))
        self.assertEqual(first['created_at'], iso(BASE))
        self.assertEqual(first['updated_at'], iso(BASE))
        self.assertEqual(first['status_changed_at'], iso(BASE))
        self.assertEqual(first['created_by'], 'system')
        self.assertEqual(first['updated_by'], 'system')
        self.assertEqual(first['revision'], 1)
        self.assertIsNone(first['quarantined_at'])
        self.assertIsNone(first['retired_at'])
        self.assertEqual(first['record_source'],
                         'caller_supplied_synthetic')
        self.assertIs(first['caller_supplied_only'], True)
        self.assertIs(first['real_inspection_verified'], False)
        self.assertIs(first['live_equipment_integration'], False)
        self.assertEqual(first['caller_supplied_notice'],
                         lifting.CALLER_SUPPLIED_NOTICE)
        self.assertEqual(first['external_calls'], 0)
        history = store.list_history(
            TENANT_A, first['equipment_id'], limit=500)
        self.assertEqual([row['action'] for row in history], ['created'])
        self.assertEqual(history[0]['detail'], {
            'asset_label': 'Synthetic Lifting Asset A',
            'equipment_type_label': 'Synthetic Type Crane',
            'site_label': 'Synthetic Site A',
            'rated_capacity_value': '12.5',
            'capacity_unit_label': 'tonnes',
            'inspection_due_date': '2027-03-15',
            'warning_days': 30,
            'raw_status': 'in_service',
            'revision': 1,
        })

        plus8 = timezone(timedelta(hours=8))
        canonical = store.create_equipment(
            TENANT_A, **equipment_payload(
                asset_label='  Synthetic   Lift Asset B  ',
                equipment_type_label='Synthetic Type Forklift',
                site_label='Synthetic Site B',
                rated_capacity_value=Decimal('2.5000000'),
                capacity_unit_label='  metric-tonnes  ',
                inspection_due_date=date(2027, 1, 15),
                warning_days=30, actor='  ops  ',
                at=(BASE + 5 * SECOND).astimezone(plus8)))
        self.assertEqual(canonical['asset_label'], 'Synthetic   Lift Asset B')
        self.assertEqual(canonical['rated_capacity_value'], '2.5')
        self.assertEqual(canonical['capacity_unit_label'], 'metric-tonnes')
        self.assertEqual(canonical['inspection_due_date'], '2027-01-15')
        self.assertEqual(canonical['days_until_due'], 24)
        self.assertIs(canonical['is_due_soon'], True)
        self.assertEqual(canonical['due_state'], 'due_soon')
        self.assertEqual(canonical['created_by'], 'ops')
        self.assertEqual(canonical['created_at'], iso(BASE + 5 * SECOND))
        self.assertEqual(canonical['evaluated_at'], iso(BASE + 5 * SECOND))
        int_capacity = store.create_equipment(
            TENANT_A, **equipment_payload(
                asset_label='Synthetic Lift Integer',
                rated_capacity_value=20, capacity_unit_label='kg'))
        self.assertEqual(int_capacity['rated_capacity_value'], '20')
        float_capacity = store.create_equipment(
            TENANT_A, **equipment_payload(
                asset_label='Synthetic Lift Float',
                rated_capacity_value=2.25,
                inspection_due_date='2028-02-29',
                warning_days=0))
        self.assertEqual(float_capacity['rated_capacity_value'], '2.25')
        self.assertEqual(float_capacity['inspection_due_date'], '2028-02-29')
        zero_warning = store.create_equipment(
            TENANT_A, **equipment_payload(
                asset_label='Synthetic Lift Zero Window',
                inspection_due_date='2026-12-22', warning_days=0))
        self.assertEqual(zero_warning['warning_days'], 0)
        self.assertIs(zero_warning['is_due_today'], True)
        self.assertIs(zero_warning['is_due_soon'], True)
        max_warning = store.create_equipment(
            TENANT_A, **equipment_payload(
                asset_label='Synthetic Lift Max Window',
                inspection_due_date='2026-12-22', warning_days=3650))
        self.assertIs(max_warning['is_due_soon'], True)

        entries_before = store.list_equipment(
            TENANT_A, limit=500, at=BASE)['items']
        history_before = store.list_history(TENANT_A, limit=500)
        for bad_tenant in (None, 123, '', ' tenant', 'tenant ', 'a b',
                           'a\tb', 'x\n', 't' * 201, ['tenant']):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.create_equipment(
                    bad_tenant, **equipment_payload(
                        asset_label='Synthetic Bad Tenant'))
            self.assertEqual(
                str(caught.exception), 'A valid tenant_id is required')

        for field, label, limit in (
                ('asset_label', 'asset_label', 160),
                ('equipment_type_label', 'equipment_type_label', 160),
                ('site_label', 'site_label', 160),
                ('capacity_unit_label', 'capacity_unit_label', 40)):
            for bad_label in (None, 123, '', '   ', 'bad\nlabel',
                              'bad\x00label', '\ud800', 'x' * (limit + 1)):
                payload = equipment_payload()
                payload[field] = bad_label
                with self.assertRaises(
                        lifting.LiftingEquipmentValidationError) as caught:
                    store.create_equipment(TENANT_A, **payload)
                message = str(caught.exception)
                self.assertTrue(message.startswith(label), message)
                self.assertNotIn(SECRET_MARKER, message)
            for secret_label in (
                    'token=' + SECRET_MARKER, 'Bearer SYNTHETICTOKEN',
                    'sk-' + 'a' * 12, 'password: ' + SECRET_MARKER):
                payload = equipment_payload()
                payload[field] = secret_label
                with self.assertRaises(
                        lifting.LiftingEquipmentSecretError) as caught:
                    store.create_equipment(TENANT_A, **payload)
                self.assertEqual(
                    str(caught.exception),
                    label + ' must not contain secret-like values')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
            for pii_label in (PII_MARKER, '+61 400 123 456', '123456789',
                              'inspector 987654321'):
                payload = equipment_payload()
                payload[field] = pii_label
                with self.assertRaises(
                        lifting.LiftingEquipmentPIIError) as caught:
                    store.create_equipment(TENANT_A, **payload)
                self.assertEqual(
                    str(caught.exception),
                    label + ' must not contain personal data')
                self.assertNotIn(PII_MARKER, str(caught.exception))
                self.assertNotIn('987654321', str(caught.exception))

        for bad_capacity in (None, True, False, [], {}, ' 10', '10 ',
                             '1e3', 'abc', '-1', math.nan, math.inf,
                             -math.inf, Decimal('NaN'), 10 ** 12,
                             '1000000000.000001', '1.1234567'):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.create_equipment(
                    TENANT_A, **equipment_payload(
                        asset_label='Synthetic Bad Capacity',
                        rated_capacity_value=bad_capacity))
            self.assertTrue(
                str(caught.exception).startswith('rated_capacity_value'))
        for non_positive in (0, -1, Decimal('0'), Decimal('-0.5'), -1.5):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.create_equipment(
                    TENANT_A, **equipment_payload(
                        asset_label='Synthetic Non Positive Capacity',
                        rated_capacity_value=non_positive))
            self.assertEqual(
                str(caught.exception),
                'rated_capacity_value must be greater than zero')

        for bad_date in (None, 123, '', '2027-02-30', '2027-2-3',
                         '20270315', datetime(2027, 3, 15,
                                              tzinfo=timezone.utc),
                         ['2027-03-15']):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.create_equipment(
                    TENANT_A, **equipment_payload(
                        asset_label='Synthetic Bad Due Date',
                        inspection_due_date=bad_date))
            self.assertEqual(
                str(caught.exception),
                'inspection_due_date must be a valid YYYY-MM-DD date')
        for bad_days in (None, True, False, -1, 3651, 1.5, '30', [], float(2)):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.create_equipment(
                    TENANT_A, **equipment_payload(
                        asset_label='Synthetic Bad Warning Days',
                        warning_days=bad_days))
            self.assertEqual(
                str(caught.exception),
                'warning_days must be an integer from 0 to 3650')

        for bad_actor in ('', '   ', 'bad\x00actor', 123, ['ops'],
                          'a' * 255, '\ud800'):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.create_equipment(
                    TENANT_A, **equipment_payload(
                        asset_label='Synthetic Bad Actor', actor=bad_actor))
            self.assertEqual(str(caught.exception), 'actor is invalid')
        redacted = store.create_equipment(
            TENANT_A, **equipment_payload(
                asset_label='Synthetic Redacted Actor',
                actor='token=' + SECRET_MARKER))
        self.assertEqual(redacted['created_by'], lifting.REDACTED)
        redacted_history = store.list_history(
            TENANT_A, redacted['equipment_id'])
        self.assertEqual(redacted_history[0]['actor'], lifting.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            redacted_history, sort_keys=True))

        for bad_id in ('', 'lft_', 'lft_123', 'LFT_' + 'a' * 24,
                       'pmt_' + 'a' * 24, 'lft_' + 'G' * 24,
                       'lft_' + 'a' * 25, 123, [], '\ud800'):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.create_equipment(
                    TENANT_A, **equipment_payload(
                        asset_label='Synthetic Bad Equipment Id'),
                    equipment_id=bad_id)
            self.assertEqual(
                str(caught.exception), 'equipment_id is invalid')

        for extra in (
                {'inspector': PII_MARKER}, {'certificate_number': 'SYNTH-CERT'},
                {'serial_number': 'SYNTH-SERIAL'},
                {'registration': 'SYNTH-REG'}, {'price': 10},
                {'cost': 10}, {'currency': 'AUD'},
                {'customer': SECRET_MARKER}, {'contact': 'Synthetic'},
                {'email': PII_MARKER}, {'phone': '+61 400 123 456'},
                {'address': 'Synthetic Address'},
                {'authority': SECRET_MARKER}, {'token': SECRET_MARKER},
                {'notes': 'Synthetic note'}):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.create_equipment(
                    TENANT_A, **equipment_payload(
                        asset_label='Synthetic Extra Field', **extra))
            self.assertEqual(
                str(caught.exception),
                'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertNotIn(PII_MARKER, str(caught.exception))

        entries_before = store.list_equipment(
            TENANT_A, limit=500, at=BASE)['items']
        history_before = store.list_history(TENANT_A, limit=500)
        explicit = store.create_equipment(
            TENANT_A, **equipment_payload(
                asset_label='Synthetic Explicit Equipment'),
            equipment_id=LFT_A)
        self.assertEqual(explicit['equipment_id'], LFT_A)
        with self.assertRaises(
                lifting.LiftingEquipmentConflictError) as caught:
            store.create_equipment(
                TENANT_A, **equipment_payload(
                    asset_label='Synthetic Explicit Duplicate'),
                equipment_id=LFT_A)
        self.assertEqual(
            str(caught.exception), 'Lifting equipment already exists')
        with self.assertRaises(
                lifting.LiftingEquipmentConflictError) as caught:
            store.create_equipment(
                TENANT_A, **equipment_payload(
                    asset_label='  synthetic lifting asset a  '))
        self.assertEqual(
            str(caught.exception), 'Lifting equipment already exists')
        tenant_b = store.create_equipment(
            TENANT_B, **equipment_payload(
                asset_label='Synthetic Lifting Asset A'),
            equipment_id=LFT_A)
        self.assertEqual(tenant_b['tenant_id'], TENANT_B)
        self.assertEqual(tenant_b['equipment_id'], LFT_A)
        self.assertEqual(store.list_equipment(
            TENANT_B, at=BASE)['items'], [tenant_b])
        self.assertEqual(store.get_equipment(TENANT_A, LFT_A), explicit)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            entries_before + history_before, sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            entries_before + history_before, sort_keys=True))


class DueAndLifecycleTests(unittest.TestCase):
    def test_due_flags_boundaries_explicit_at_due_queries_and_overdue(self):
        clock = FakeClock(BASE)
        store = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        ids = {}
        cases = (
            ('a', '2027-03-15', 30),
            ('b', '2027-01-15', 30),
            ('c', '2026-12-22', 30),
            ('d', '2026-12-21', 30),
            ('e', '2027-01-21', 30),
            ('f', '2027-01-22', 30),
            ('g', '2026-12-22', 0),
            ('h', '2026-12-23', 0),
        )
        for index, (tag, due, warning) in enumerate(cases):
            clock.value = BASE + index * SECOND
            item = store.create_equipment(
                TENANT_A, **equipment_payload(
                    asset_label='Synthetic Due Asset ' + tag.upper(),
                    inspection_due_date=due, warning_days=warning))
            ids[tag] = item['equipment_id']
        clock.value = BASE

        a = store.get_equipment(TENANT_A, ids['a'])
        self.assertEqual(a['days_until_due'], 83)
        self.assertEqual(a['due_state'], 'not_due')
        self.assertIs(a['is_due_or_overdue'], False)
        b = store.get_equipment(TENANT_A, ids['b'])
        self.assertEqual(b['days_until_due'], 24)
        self.assertEqual(b['due_state'], 'due_soon')
        self.assertIs(b['is_due_soon'], True)
        self.assertIs(b['is_due_or_overdue'], True)
        c = store.get_equipment(TENANT_A, ids['c'])
        self.assertEqual(c['days_until_due'], 0)
        self.assertEqual(c['due_state'], 'due_today')
        self.assertIs(c['is_due_today'], True)
        self.assertIs(c['is_due_soon'], True)
        self.assertIs(c['is_overdue'], False)
        d = store.get_equipment(TENANT_A, ids['d'])
        self.assertEqual(d['days_until_due'], -1)
        self.assertEqual(d['due_state'], 'overdue')
        self.assertIs(d['is_overdue'], True)
        self.assertIs(d['is_due_soon'], False)
        self.assertIs(d['is_due_today'], False)
        self.assertIs(d['is_due_or_overdue'], True)
        e = store.get_equipment(TENANT_A, ids['e'])
        self.assertEqual(e['days_until_due'], 30)
        self.assertEqual(e['due_state'], 'due_soon')
        self.assertIs(e['is_due_soon'], True)
        f = store.get_equipment(TENANT_A, ids['f'])
        self.assertEqual(f['days_until_due'], 31)
        self.assertEqual(f['due_state'], 'not_due')
        self.assertIs(f['is_due_soon'], False)
        g = store.get_equipment(TENANT_A, ids['g'])
        self.assertEqual(g['days_until_due'], 0)
        self.assertIs(g['is_due_soon'], True)
        self.assertIs(g['is_due_today'], True)
        h = store.get_equipment(TENANT_A, ids['h'])
        self.assertEqual(h['days_until_due'], 1)
        self.assertIs(h['is_due_soon'], False)
        self.assertEqual(h['due_state'], 'not_due')

        # Exact UTC day boundaries under injected clock and explicit aware at.
        clock.value = datetime(2026, 12, 22, 23, 59, 59, tzinfo=timezone.utc)
        before_midnight = store.get_equipment(TENANT_A, ids['c'])
        self.assertIs(before_midnight['is_overdue'], False)
        self.assertIs(before_midnight['is_due_today'], True)
        clock.value = datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc)
        after_midnight = store.get_equipment(TENANT_A, ids['c'])
        self.assertIs(after_midnight['is_overdue'], True)
        self.assertEqual(after_midnight['days_until_due'], -1)
        plus8 = timezone(timedelta(hours=8))
        before_utc = store.get_equipment(
            TENANT_A, ids['c'],
            at=datetime(2026, 12, 23, 7, 59, tzinfo=plus8))
        self.assertIs(before_utc['is_overdue'], False)
        after_utc = store.get_equipment(
            TENANT_A, ids['c'],
            at=datetime(2026, 12, 23, 8, 0, tzinfo=plus8))
        self.assertIs(after_utc['is_overdue'], True)
        self.assertEqual(after_utc['evaluated_at'],
                         iso(datetime(2026, 12, 23, 0, 0,
                                      tzinfo=timezone.utc)))

        # Retire an overdue asset to prove due-query retired filtering.
        clock.value = BASE
        retired = store.create_equipment(
            TENANT_A, **equipment_payload(
                asset_label='Synthetic Retired Overdue',
                inspection_due_date='2026-12-20', warning_days=30))
        store.retire_equipment(TENANT_A, retired['equipment_id'], at=BASE)

        due = store.list_due_equipment(TENANT_A, limit=500, at=BASE)
        self.assertEqual(
            [item['equipment_id'] for item in due['items']],
            [ids['d'], ids['c'], ids['g'], ids['b'], ids['e']])
        self.assertEqual(
            [item['days_until_due'] for item in due['items']],
            [-1, 0, 0, 24, 30])
        self.assertEqual(due['evaluated_at'], iso(BASE))
        overdue = store.list_overdue_equipment(TENANT_A, limit=500, at=BASE)
        self.assertEqual([item['equipment_id'] for item in overdue['items']],
                         [ids['d']])
        with_retired = store.list_due_equipment(
            TENANT_A, include_retired=True, limit=500, at=BASE)
        self.assertEqual(
            [item['equipment_id'] for item in with_retired['items']],
            [retired['equipment_id'], ids['d'], ids['c'], ids['g'],
             ids['b'], ids['e']])
        overdue_retired = store.list_due_equipment(
            TENANT_A, overdue_only=True, include_retired=True,
            limit=500, at=BASE)
        self.assertEqual(
            [item['equipment_id'] for item in overdue_retired['items']],
            [retired['equipment_id'], ids['d']])
        self.assertEqual(store.list_due_equipment(
            TENANT_A, site_label='Synthetic Site A', limit=500,
            at=BASE)['items'], due['items'])
        self.assertEqual(store.due_equipment(
            TENANT_A, equipment_type_label='Synthetic Type Crane',
            limit=500, at=BASE)['items'], due['items'])
        self.assertEqual(store.inspection_due(
            TENANT_A, limit=2, offset=2, at=BASE)['items'],
            due['items'][2:4])
        self.assertEqual(store.list_due_equipment(
            TENANT_A, limit=500, offset=100000, at=BASE),
            {'items': [], 'count': 0, 'evaluated_at': iso(BASE)})

        filtered = store.list_equipment(
            TENANT_A, due=True, limit=500, at=BASE)
        self.assertEqual(
            [item['equipment_id'] for item in filtered['items']],
            [ids['g'], ids['e'], ids['d'], ids['c'], ids['b'],
             retired['equipment_id']])
        self.assertEqual(filtered['count'], 6)
        self.assertNotIn(ids['a'], [item['equipment_id']
                                    for item in filtered['items']])
        not_due = store.list_equipment(
            TENANT_A, due=False, limit=500, at=BASE)
        self.assertEqual(
            [item['equipment_id'] for item in not_due['items']],
            [ids['h'], ids['f'], ids['a']])
        for bad_bool in ('yes', 1, 0):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.list_equipment(TENANT_A, due=bad_bool)
            self.assertEqual(str(caught.exception), 'due must be a boolean')
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.list_due_equipment(TENANT_A, overdue_only=bad_bool)
            self.assertEqual(
                str(caught.exception), 'overdue_only must be a boolean')
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.list_due_equipment(TENANT_A, include_retired=bad_bool)
            self.assertEqual(
                str(caught.exception), 'include_retired must be a boolean')
        with self.assertRaises(
                lifting.LiftingEquipmentValidationError) as caught:
            store.list_equipment(TENANT_A, due=None, at=datetime(2026, 12, 22))
        self.assertEqual(
            str(caught.exception), 'at must be a timezone-aware timestamp')
        with self.assertRaises(
                lifting.LiftingEquipmentValidationError) as caught:
            store.list_due_equipment('bad tenant')
        self.assertEqual(
            str(caught.exception), 'A valid tenant_id is required')

    def test_status_lifecycle_idempotency_errors_redaction_and_history(self):
        clock = FakeClock(BASE)
        store = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        item = store.create_equipment(TENANT_A, **equipment_payload())
        eid = item['equipment_id']
        clock.value = BASE + 10 * MINUTE
        quarantined = store.quarantine_equipment(
            TENANT_A, eid, actor='token=' + SECRET_MARKER)
        self.assertEqual(quarantined['status'], 'quarantined')
        self.assertIs(quarantined['is_quarantined'], True)
        self.assertEqual(quarantined['revision'], 2)
        self.assertEqual(quarantined['quarantined_at'],
                         iso(BASE + 10 * MINUTE))
        self.assertIsNone(quarantined['retired_at'])
        self.assertEqual(quarantined['updated_by'], lifting.REDACTED)
        self.assertEqual(quarantined['created_at'], iso(BASE))
        history = store.list_history(TENANT_A, eid, limit=500)
        self.assertEqual([row['action'] for row in history],
                         ['created', 'status_changed'])
        self.assertEqual(history[1]['detail'], {
            'from_status': 'in_service',
            'to_status': 'quarantined',
            'revision': 2,
        })
        self.assertEqual(history[1]['actor'], lifting.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(history, sort_keys=True))

        clock.value = BASE + 15 * MINUTE
        history_before = store.list_history(TENANT_A, limit=500)
        noop = store.quarantine_equipment(TENANT_A, eid)
        self.assertEqual(noop['status'], 'quarantined')
        self.assertEqual(noop['revision'], 2)
        self.assertEqual(noop['quarantined_at'], iso(BASE + 10 * MINUTE))
        self.assertEqual(noop['updated_at'], iso(BASE + 10 * MINUTE))
        self.assertEqual(noop['evaluated_at'], iso(BASE + 15 * MINUTE))
        self.assertEqual(store.list_history(TENANT_A, limit=500),
                         history_before)

        clock.value = BASE + 20 * MINUTE
        reinstated = store.return_to_service(TENANT_A, eid, actor='ops')
        self.assertEqual(reinstated['status'], 'in_service')
        self.assertEqual(reinstated['revision'], 3)
        self.assertEqual(reinstated['quarantined_at'],
                         iso(BASE + 10 * MINUTE))
        self.assertIsNone(reinstated['retired_at'])
        self.assertEqual(reinstated['updated_by'], 'ops')
        self.assertEqual(reinstated['status_changed_at'],
                         iso(BASE + 20 * MINUTE))
        noop_reinstate = store.reinstate_equipment(TENANT_A, eid)
        self.assertEqual(noop_reinstate['revision'], 3)

        clock.value = BASE + 30 * MINUTE
        retired = store.retire_equipment(TENANT_A, eid, actor='ops')
        self.assertEqual(retired['status'], 'retired')
        self.assertEqual(retired['revision'], 4)
        self.assertEqual(retired['retired_at'], iso(BASE + 30 * MINUTE))
        self.assertEqual(retired['quarantined_at'],
                         iso(BASE + 10 * MINUTE))
        noop_retire = store.retire_equipment(TENANT_A, eid)
        self.assertEqual(noop_retire['revision'], 4)
        for target in ('in_service', 'quarantined'):
            with self.assertRaises(
                    lifting.LiftingEquipmentStateError) as caught:
                store.set_status(TENANT_A, eid, target)
            self.assertEqual(
                str(caught.exception),
                'Retired lifting equipment cannot change status')
        with self.assertRaises(
                lifting.LiftingEquipmentValidationError) as caught:
            store.set_status(TENANT_A, eid, 'broken')
        self.assertEqual(
            str(caught.exception),
            'status must be one of: in_service, quarantined, retired')

        clock.value = BASE + 40 * MINUTE
        direct_retire = store.create_equipment(
            TENANT_A, **equipment_payload(
                asset_label='Synthetic Direct Retire'))
        retired_direct = store.retire_equipment(
            TENANT_A, direct_retire['equipment_id'])
        self.assertEqual(retired_direct['status'], 'retired')
        self.assertEqual(retired_direct['revision'], 2)
        self.assertEqual(retired_direct['retired_at'],
                         iso(BASE + 40 * MINUTE))
        with self.assertRaises(
                lifting.LiftingEquipmentValidationError) as caught:
            store.quarantine_equipment(TENANT_A, eid, actor='bad\x00actor')
        self.assertEqual(str(caught.exception), 'actor is invalid')
        with self.assertRaises(
                lifting.LiftingEquipmentValidationError) as caught:
            store.quarantine_equipment(
                TENANT_A, eid, at=datetime(2026, 12, 22))
        self.assertEqual(
            str(caught.exception), 'at must be a timezone-aware timestamp')
        with self.assertRaises(
                lifting.LiftingEquipmentNotFoundError) as caught:
            store.set_status(TENANT_A, LFT_B, 'quarantined')
        self.assertEqual(
            str(caught.exception), 'Lifting equipment not found')
        with self.assertRaises(
                lifting.LiftingEquipmentNotFoundError) as caught:
            store.quarantine_equipment(TENANT_B, eid)
        self.assertEqual(
            str(caught.exception), 'Lifting equipment not found')
        with self.assertRaises(
                lifting.LiftingEquipmentValidationError) as caught:
            store.get_equipment(TENANT_A, 'bad')
        self.assertEqual(str(caught.exception), 'equipment_id is invalid')
        with self.assertRaises(
                lifting.LiftingEquipmentValidationError) as caught:
            store.list_equipment(TENANT_A, status='in-service')
        self.assertEqual(
            str(caught.exception),
            'status must be one of: in_service, quarantined, retired')
        self.assertEqual(
            store.get_equipment(TENANT_A, eid, at=BASE + 30 * MINUTE),
            noop_retire)
        history_final = store.list_history(TENANT_A, eid, limit=500)
        self.assertEqual(
            [row['action'] for row in history_final],
            ['created', 'status_changed', 'status_changed',
             'status_changed'])
        self.assertEqual(
            [row['detail']['to_status'] for row in history_final
             if row['action'] == 'status_changed'],
            ['quarantined', 'in_service', 'retired'])


class ListingRollupHistoryTests(unittest.TestCase):
    def test_list_filters_pagination_isolations_rollups_and_history(self):
        clock = FakeClock(BASE)
        store = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        specs = (
            ('Synthetic Site A', 'Crane', '2027-03-15'),
            ('Synthetic Site A', 'Crane', '2027-01-15'),
            ('Synthetic Site A', 'Forklift', '2026-12-21'),
            ('Synthetic Site B', 'Forklift', '2026-12-22'),
            ('Synthetic Site B', 'Crane', '2027-01-22'),
            ('Synthetic Site B', 'Telehandler', '2027-01-10'),
        )
        ids = []
        for index, (site, etype, due) in enumerate(specs):
            clock.value = BASE + index * SECOND
            item = store.create_equipment(
                TENANT_A, **equipment_payload(
                    asset_label=f'Synthetic Asset {index}',
                    site_label=site, equipment_type_label=etype,
                    inspection_due_date=due, warning_days=30))
            ids.append(item['equipment_id'])
        clock.value = BASE + 6 * SECOND
        store.quarantine_equipment(TENANT_A, ids[2], at=BASE + 6 * SECOND)
        store.quarantine_equipment(TENANT_A, ids[5], at=BASE + 6 * SECOND)
        store.retire_equipment(TENANT_A, ids[4], at=BASE + 6 * SECOND)
        tenant_b = store.create_equipment(
            TENANT_B, **equipment_payload(
                asset_label='Synthetic Asset A0', site_label='Synthetic Site A',
                equipment_type_label='Crane',
                inspection_due_date='2027-01-15'), equipment_id=LFT_A)
        clock.value = BASE
        eval_at = BASE

        listed = store.list_equipment(TENANT_A, limit=500, at=eval_at)
        self.assertEqual(listed['count'], 6)
        self.assertEqual(listed['evaluated_at'], iso(eval_at))
        self.assertEqual(
            [item['equipment_id'] for item in listed['items']],
            [ids[5], ids[4], ids[3], ids[2], ids[1], ids[0]])
        by_id = {item['equipment_id']: item for item in listed['items']}
        self.assertEqual(by_id[ids[0]]['due_state'], 'not_due')
        self.assertEqual(by_id[ids[1]]['due_state'], 'due_soon')
        self.assertEqual(by_id[ids[2]]['due_state'], 'overdue')
        self.assertEqual(by_id[ids[2]]['status'], 'quarantined')
        self.assertEqual(by_id[ids[3]]['due_state'], 'due_today')
        self.assertEqual(by_id[ids[4]]['status'], 'retired')
        self.assertEqual(by_id[ids[4]]['due_state'], 'not_due')
        self.assertEqual(by_id[ids[5]]['status'], 'quarantined')
        self.assertEqual(by_id[ids[5]]['due_state'], 'due_soon')
        self.assertEqual(
            store.list_equipment(
                TENANT_B, at=BASE + 6 * SECOND)['items'], [tenant_b])
        self.assertEqual(store.get_equipment(TENANT_A, ids[0], at=eval_at),
                         by_id[ids[0]])
        self.assertIsNone(store.get_equipment(TENANT_A, LFT_A, at=eval_at))
        self.assertEqual(
            store.get_equipment(TENANT_B, LFT_A, at=BASE + 6 * SECOND),
            tenant_b)
        self.assertIsNone(store.get_equipment(TENANT_C, ids[0], at=eval_at))

        def listed_ids(**kwargs):
            return [item['equipment_id'] for item in store.list_equipment(
                TENANT_A, limit=500, at=eval_at, **kwargs)['items']]

        self.assertEqual(listed_ids(status='in_service'),
                         [ids[3], ids[1], ids[0]])
        self.assertEqual(listed_ids(status='quarantined'),
                         [ids[5], ids[2]])
        self.assertEqual(listed_ids(status='retired'), [ids[4]])
        self.assertEqual(listed_ids(site_label='  SYNTHETIC   SITE A  '),
                         [ids[2], ids[1], ids[0]])
        self.assertEqual(listed_ids(equipment_type_label='CRANE'),
                         [ids[4], ids[1], ids[0]])
        self.assertEqual(listed_ids(due=True),
                         [ids[5], ids[3], ids[2], ids[1]])
        self.assertEqual(listed_ids(due=False), [ids[4], ids[0]])
        self.assertEqual(listed_ids(site_label='Synthetic Site A', due=True),
                         [ids[2], ids[1]])
        self.assertEqual(
            listed_ids(equipment_type_label='Crane', due=True), [ids[1]])

        full = [ids[5], ids[4], ids[3], ids[2], ids[1], ids[0]]
        for offset in range(len(full) + 2):
            page = store.list_equipment(
                TENANT_A, limit=1, offset=offset, at=eval_at)
            self.assertEqual([item['equipment_id'] for item in page['items']],
                             full[offset:offset + 1])
        self.assertEqual(store.list_equipment(
            TENANT_A, limit=500, offset=100000, at=eval_at),
            {'items': [], 'count': 0, 'evaluated_at': iso(eval_at)})
        for bad_limit in (0, -1, 501, True, '2', 1.0, None):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.list_equipment(TENANT_A, limit=bad_limit)
            self.assertEqual(
                str(caught.exception),
                'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0', 1.0):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.list_equipment(TENANT_A, offset=bad_offset)
            self.assertEqual(
                str(caught.exception),
                'offset must be an integer from 0 to 100000')
        with self.assertRaises(
                lifting.LiftingEquipmentSecretError) as caught:
            store.list_equipment(
                TENANT_A, site_label='token=' + SECRET_MARKER)
        self.assertEqual(
            str(caught.exception),
            'site_label must not contain secret-like values')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(lifting.LiftingEquipmentPIIError) as caught:
            store.list_equipment(
                TENANT_A, equipment_type_label=PII_MARKER)
        self.assertEqual(
            str(caught.exception),
            'equipment_type_label must not contain personal data')
        for bad_id in ('', 'lft_', 'lft_123', 'LFT_' + 'a' * 24,
                       'pmt_' + 'a' * 24, 'lft_' + 'G' * 24,
                       'lft_' + 'a' * 25, 123, None, []):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.get_equipment(TENANT_A, bad_id)
            self.assertEqual(
                str(caught.exception), 'equipment_id is invalid')

        due = store.list_due_equipment(TENANT_A, limit=500, at=eval_at)
        self.assertEqual([item['equipment_id'] for item in due['items']],
                         [ids[2], ids[3], ids[5], ids[1]])
        self.assertEqual(store.list_due_equipment(
            TENANT_A, overdue_only=True, limit=500,
            at=eval_at)['items'], [by_id[ids[2]]])
        self.assertEqual(
            [item['equipment_id'] for item in store.list_due_equipment(
                TENANT_A, site_label='Synthetic Site B', limit=500,
                at=eval_at)['items']],
            [ids[3], ids[5]])
        self.assertEqual(
            [item['equipment_id'] for item in store.list_due_equipment(
                TENANT_A, equipment_type_label='Crane',
                limit=500, at=eval_at)['items']],
            [ids[1]])
        self.assertEqual(store.list_due_equipment(
            TENANT_A, limit=2, offset=1, at=eval_at)['items'],
            due['items'][1:3])
        self.assertEqual(
            store.list_due_equipment(
                TENANT_B, at=BASE + 6 * SECOND)['items'], [tenant_b])
        self.assertEqual(store.list_due_equipment(TENANT_C), {
            'items': [], 'count': 0, 'evaluated_at': iso(BASE)})

        site_rollup = store.site_rollup(TENANT_A, at=eval_at)
        self.assertEqual(site_rollup, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(eval_at),
            'group_by': 'site',
            'groups': [
                {
                    'group_key': 'synthetic site a',
                    'label': 'Synthetic Site A',
                    'equipment_count': 3,
                    'in_service_count': 2,
                    'quarantined_count': 1,
                    'retired_count': 0,
                    'due_soon_count': 1,
                    'overdue_count': 1,
                    'due_count': 2,
                },
                {
                    'group_key': 'synthetic site b',
                    'label': 'Synthetic Site B',
                    'equipment_count': 3,
                    'in_service_count': 1,
                    'quarantined_count': 1,
                    'retired_count': 1,
                    'due_soon_count': 2,
                    'overdue_count': 0,
                    'due_count': 2,
                },
            ],
            'group_count': 2,
            'total_equipment': 6,
            'in_service_count': 3,
            'quarantined_count': 2,
            'retired_count': 1,
            'due_soon_count': 3,
            'overdue_count': 1,
            'due_count': 4,
        })
        type_rollup = store.type_rollup(TENANT_A, at=eval_at)
        self.assertEqual(
            [group['group_key'] for group in type_rollup['groups']],
            ['crane', 'forklift', 'telehandler'])
        self.assertEqual(type_rollup['groups'][0], {
            'group_key': 'crane',
            'label': 'Crane',
            'equipment_count': 3,
            'in_service_count': 2,
            'quarantined_count': 0,
            'retired_count': 1,
            'due_soon_count': 1,
            'overdue_count': 0,
            'due_count': 1,
        })
        self.assertEqual(type_rollup['groups'][1], {
            'group_key': 'forklift',
            'label': 'Forklift',
            'equipment_count': 2,
            'in_service_count': 1,
            'quarantined_count': 1,
            'retired_count': 0,
            'due_soon_count': 1,
            'overdue_count': 1,
            'due_count': 2,
        })
        self.assertEqual(type_rollup['groups'][2], {
            'group_key': 'telehandler',
            'label': 'Telehandler',
            'equipment_count': 1,
            'in_service_count': 0,
            'quarantined_count': 1,
            'retired_count': 0,
            'due_soon_count': 1,
            'overdue_count': 0,
            'due_count': 1,
        })
        status_rollup = store.status_rollup(TENANT_A, at=eval_at)
        self.assertEqual(
            [group['group_key'] for group in status_rollup['groups']],
            ['in_service', 'quarantined', 'retired'])
        self.assertEqual(status_rollup['groups'][0], {
            'group_key': 'in_service',
            'label': 'in_service',
            'equipment_count': 3,
            'in_service_count': 3,
            'quarantined_count': 0,
            'retired_count': 0,
            'due_soon_count': 2,
            'overdue_count': 0,
            'due_count': 2,
        })
        self.assertEqual(status_rollup['groups'][1], {
            'group_key': 'quarantined',
            'label': 'quarantined',
            'equipment_count': 2,
            'in_service_count': 0,
            'quarantined_count': 2,
            'retired_count': 0,
            'due_soon_count': 1,
            'overdue_count': 1,
            'due_count': 2,
        })
        self.assertEqual(status_rollup['groups'][2], {
            'group_key': 'retired',
            'label': 'retired',
            'equipment_count': 1,
            'in_service_count': 0,
            'quarantined_count': 0,
            'retired_count': 1,
            'due_soon_count': 0,
            'overdue_count': 0,
            'due_count': 0,
        })
        self.assertEqual(store.rollup_equipment(
            TENANT_A, group_by='site', at=eval_at), site_rollup)
        self.assertEqual(store.rollup_equipment(
            TENANT_A, group_by='equipment_type', at=eval_at), type_rollup)
        self.assertEqual(store.rollup_equipment(
            TENANT_A, group_by='status', at=eval_at), status_rollup)
        due_site = store.site_rollup(TENANT_A, due=True, at=eval_at)
        self.assertEqual(due_site['total_equipment'], 4)
        self.assertEqual(due_site['due_count'], 4)
        self.assertEqual(due_site['due_soon_count'], 3)
        self.assertEqual(due_site['overdue_count'], 1)
        self.assertEqual(due_site['groups'][0]['equipment_count'], 2)
        self.assertEqual(due_site['groups'][1]['equipment_count'], 2)
        empty_rollup = store.site_rollup(TENANT_C, at=eval_at)
        self.assertEqual(empty_rollup['groups'], [])
        self.assertEqual(empty_rollup['group_count'], 0)
        self.assertEqual(empty_rollup['total_equipment'], 0)
        self.assertEqual(empty_rollup['due_count'], 0)
        self.assertEqual(empty_rollup['evaluated_at'], iso(eval_at))
        with self.assertRaises(
                lifting.LiftingEquipmentValidationError) as caught:
            store.rollup_equipment(TENANT_A, group_by='asset')
        self.assertEqual(
            str(caught.exception),
            'group_by must be one of: site, equipment_type, status')
        with self.assertRaises(
                lifting.LiftingEquipmentValidationError) as caught:
            store.rollup_equipment(TENANT_A, due='yes')
        self.assertEqual(str(caught.exception), 'due must be a boolean')

        history_a = store.list_history(TENANT_A, limit=500)
        self.assertEqual(len(history_a), 9)
        self.assertEqual([row['event_id'] for row in history_a],
                         sorted(row['event_id'] for row in history_a))
        self.assertTrue(all(row['tenant_id'] == TENANT_A
                            for row in history_a))
        self.assertEqual([row['action'] for row in history_a],
                         ['created'] * 6 + ['status_changed'] * 3)
        self.assertEqual([row['equipment_id'] for row in history_a[:6]], ids)
        self.assertEqual([row['equipment_id'] for row in history_a[6:]],
                         [ids[2], ids[5], ids[4]])
        self.assertEqual(
            [row['action'] for row in store.list_history(
                TENANT_A, ids[2])], ['created', 'status_changed'])
        self.assertEqual(
            [row['equipment_id'] for row in store.list_history(
                TENANT_A, action='created', limit=500)], ids)
        self.assertEqual(
            [row['equipment_id'] for row in store.list_history(
                TENANT_A, action='status_changed', limit=500)],
            [ids[2], ids[5], ids[4]])
        for offset in range(len(history_a) + 2):
            page = store.list_history(TENANT_A, limit=2, offset=offset)
            self.assertEqual(page, history_a[offset:offset + 2])
        self.assertEqual(store.list_history(
            TENANT_A, limit=500, offset=100000), [])
        self.assertEqual(store.list_audit(TENANT_A, limit=500), history_a)
        self.assertEqual(store.list_events(TENANT_A, limit=500), history_a)
        self.assertEqual(store.equipment_history(TENANT_A, limit=500),
                         history_a)
        history_b = store.list_history(TENANT_B, limit=500)
        self.assertEqual(len(history_b), 1)
        self.assertEqual(history_b[0]['tenant_id'], TENANT_B)
        self.assertEqual(history_b[0]['equipment_id'], LFT_A)
        self.assertEqual(store.list_history(TENANT_C), [])
        with self.assertRaises(
                lifting.LiftingEquipmentValidationError) as caught:
            store.list_history(TENANT_A, action='deleted')
        self.assertEqual(
            str(caught.exception),
            'action must be one of: created, status_changed')
        with self.assertRaises(
                lifting.LiftingEquipmentValidationError) as caught:
            store.list_history(TENANT_A, 'bad')
        self.assertEqual(str(caught.exception), 'equipment_id is invalid')
        for bad_limit in (0, 501, True, '2'):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.list_history(TENANT_A, limit=bad_limit)
            self.assertEqual(
                str(caught.exception),
                'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0'):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.list_history(TENANT_A, offset=bad_offset)
            self.assertEqual(
                str(caught.exception),
                'offset must be an integer from 0 to 100000')
        self.assertEqual(store.list_history(TENANT_A, limit=500), history_a)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            history_a + history_b, sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            history_a + history_b + [tenant_b], sort_keys=True))


class PersistenceConcurrencyHygieneTests(unittest.TestCase):
    def test_persistence_reopen_schema_raw_bytes_no_delete_triggers_closed(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-lifting' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = lifting.PilotLiftingEquipmentRegistry(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            first = store.create_equipment(
                TENANT_A, **equipment_payload(
                    asset_label='Synthetic Persisted One',
                    actor='token=' + SECRET_MARKER))
            self.assertEqual(first['created_by'], lifting.REDACTED)
            second = store.create_equipment(
                TENANT_A, **equipment_payload(
                    asset_label='Synthetic Persisted Two',
                    equipment_type_label='Synthetic Type Forklift',
                    site_label='Synthetic Site B', rated_capacity_value='3',
                    capacity_unit_label='tonnes',
                    inspection_due_date='2027-01-15', actor='ops'))
            clock.value = BASE + 10 * MINUTE
            quarantined = store.quarantine_equipment(
                TENANT_A, second['equipment_id'], actor='ops')
            history_before = store.list_history(TENANT_A, limit=500)
            self.assertEqual(len(history_before), 3)
            self.assertEqual(
                [row['action'] for row in history_before],
                ['created', 'created', 'status_changed'])
            self.assertEqual(
                [row['actor'] for row in history_before],
                [lifting.REDACTED, 'ops', 'ops'])
            self.assertNotIn(SECRET_MARKER, json.dumps(
                history_before, sort_keys=True))

            with self.assertRaises(
                    lifting.LiftingEquipmentSecretError) as caught:
                store.create_equipment(
                    TENANT_A, **equipment_payload(
                        asset_label='token=' + SECRET_MARKER))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(lifting.LiftingEquipmentPIIError) as caught:
                store.create_equipment(
                    TENANT_A, **equipment_payload(asset_label=PII_MARKER))
            self.assertNotIn(PII_MARKER, str(caught.exception))
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                store.create_equipment(
                    TENANT_A, **equipment_payload(
                        asset_label='Synthetic Rejected Extra',
                        certificate_number=SECRET_MARKER))
            self.assertEqual(
                str(caught.exception),
                'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(store.list_history(TENANT_A, limit=500),
                             history_before)

            columns = set()
            for table in (lifting.EQUIPMENT_TABLE, lifting.EVENTS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            for forbidden in (
                    'name', 'person', 'email', 'phone', 'address',
                    'customer', 'contact', 'price', 'cost', 'currency',
                    'secret', 'credential', 'password', 'token', 'cookie',
                    'authorization', 'api_key', 'notes', 'certificate',
                    'certification', 'serial', 'registration', 'inspector',
                    'authority', 'feed', 'sensor', 'device', 'invoice',
                    'payment'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            self.assertEqual(columns, {
                'tenant_id', 'equipment_id', 'asset_label', 'asset_key',
                'equipment_type_label', 'equipment_type_key', 'site_label',
                'site_key', 'rated_capacity_value', 'capacity_unit_label',
                'capacity_unit_key', 'inspection_due_date', 'warning_days',
                'raw_status', 'created_at', 'created_by', 'updated_at',
                'updated_by', 'status_changed_at', 'quarantined_at',
                'retired_at', 'revision', 'event_id', 'action', 'actor',
                'at', 'detail',
            })
            self.assertEqual(len(columns), 27)
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())
            self.assertNotIn(PII_MARKER.encode('utf-8'), path.read_bytes())

            store.close()
            store.close()
            reopened = lifting.PilotLiftingEquipmentRegistry(
                path, now=lambda: BASE + 20 * MINUTE)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_equipment(
                TENANT_A, first['equipment_id'], at=BASE), first)
            self.assertEqual(reopened.get_equipment(
                TENANT_A, second['equipment_id'], at=BASE + 10 * MINUTE),
                quarantined)
            self.assertEqual(reopened.list_history(TENANT_A, limit=500),
                             history_before)
            reopened_list = reopened.list_equipment(
                TENANT_A, limit=500, at=BASE + 20 * MINUTE)
            self.assertEqual(
                [item['equipment_id'] for item in reopened_list['items']],
                [first['equipment_id'], second['equipment_id']])
            self.assertEqual(reopened_list['items'][0]['status'],
                             'in_service')
            self.assertEqual(reopened_list['items'][1]['status'],
                             'quarantined')
            self.assertEqual(reopened_list['items'][1]['days_until_due'], 24)
            self.assertIs(reopened_list['items'][1]['is_due_soon'], True)

            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_lifting_equipment'
                    ' WHERE tenant_id=? AND equipment_id=?',
                    (TENANT_A, first['equipment_id']))
            reopened._db.rollback()
            for column, value in (
                    ('asset_label', 'Tampered Asset'),
                    ('asset_key', 'tampered asset'),
                    ('equipment_type_label', 'Tampered Type'),
                    ('equipment_type_key', 'tampered type'),
                    ('site_label', 'Tampered Site'),
                    ('site_key', 'tampered site'),
                    ('rated_capacity_value', '1'),
                    ('capacity_unit_label', 'kg'),
                    ('capacity_unit_key', 'kg'),
                    ('inspection_due_date', '2026-12-22'),
                    ('warning_days', 0),
                    ('created_at', iso(BASE + timedelta(days=1))),
                    ('created_by', 'mallory')):
                with self.assertRaises(sqlite3.Error):
                    reopened._db.execute(
                        'UPDATE pilot_lifting_equipment SET '
                        f'{column}=?, revision=revision+1'
                        ' WHERE tenant_id=? AND equipment_id=?',
                        (value, TENANT_A, first['equipment_id']))
                reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_lifting_equipment SET revision=1'
                    ' WHERE tenant_id=? AND equipment_id=?',
                    (TENANT_A, second['equipment_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    "UPDATE pilot_lifting_equipment SET raw_status='in_service',"
                    ' revision=revision+1'
                    ' WHERE tenant_id=? AND equipment_id=?',
                    (TENANT_A, first['equipment_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    "UPDATE pilot_lifting_equipment SET raw_status='quarantined',"
                    ' revision=revision+1'
                    ' WHERE tenant_id=? AND equipment_id=?',
                    (TENANT_A, second['equipment_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_lifting_equipment_events SET actor=?'
                    ' WHERE event_id=1', ('mallory',))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_lifting_equipment_events'
                    ' WHERE event_id=1')
            reopened._db.rollback()
            self.assertEqual(reopened.list_history(TENANT_A, limit=500),
                             history_before)
            self.assertEqual(reopened.get_equipment(
                TENANT_A, first['equipment_id'], at=BASE), first)
            reopened.close()
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())
            self.assertNotIn(PII_MARKER.encode('utf-8'), path.read_bytes())

        closed = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        entry = closed.create_equipment(TENANT_A, **equipment_payload())
        closed.close()
        closed.close()
        calls = (
            lambda: closed.create_equipment(TENANT_A, **equipment_payload()),
            lambda: closed.get_equipment(TENANT_A, entry['equipment_id']),
            lambda: closed.list_equipment(TENANT_A),
            lambda: closed.list_due_equipment(TENANT_A),
            lambda: closed.list_overdue_equipment(TENANT_A),
            lambda: closed.set_status(
                TENANT_A, entry['equipment_id'], 'quarantined'),
            lambda: closed.quarantine_equipment(TENANT_A, entry['equipment_id']),
            lambda: closed.reinstate_equipment(TENANT_A, entry['equipment_id']),
            lambda: closed.retire_equipment(TENANT_A, entry['equipment_id']),
            lambda: closed.rollup_equipment(TENANT_A),
            lambda: closed.site_rollup(TENANT_A),
            lambda: closed.type_rollup(TENANT_A),
            lambda: closed.status_rollup(TENANT_A),
            lambda: closed.list_history(TENANT_A),
            lambda: closed.list_audit(TENANT_A),
        )
        for call in calls:
            with self.assertRaises(
                    lifting.LiftingEquipmentStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Lifting equipment registry storage unavailable')

    def test_concurrent_limit_duplicate_id_retry_and_generator(self):
        limited = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=FakeClock(BASE), max_equipment_per_tenant=5)
        self.addCleanup(limited.close)

        def attempt_unique(index):
            try:
                return limited.create_equipment(
                    TENANT_A, **equipment_payload(
                        asset_label=f'Synthetic Limited Asset {index}'))
            except lifting.LiftingEquipmentLimitError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(attempt_unique, range(12)))
        succeeded = [item for item in results if isinstance(item, dict)]
        limited_errors = [item for item in results
                          if isinstance(item,
                                        lifting.LiftingEquipmentLimitError)]
        self.assertEqual(len(succeeded), 5)
        self.assertEqual(len(limited_errors), 7)
        self.assertTrue(all(
            str(item) == 'Lifting equipment limit reached for this tenant'
            for item in limited_errors))
        self.assertEqual(len(limited.list_equipment(
            TENANT_A, limit=500)['items']), 5)
        self.assertEqual(len(limited.list_history(
            TENANT_A, action='created', limit=500)), 5)
        other = limited.create_equipment(TENANT_B, **equipment_payload())
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(len(limited.list_equipment(
            TENANT_A, limit=500)['items']), 5)

        raced = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=FakeClock(BASE), max_equipment_per_tenant=50)
        self.addCleanup(raced.close)

        def attempt_duplicate(index):
            try:
                return raced.create_equipment(
                    TENANT_A, **equipment_payload(
                        asset_label=('Synthetic Race Asset',
                                     '  SYNTHETIC   RACE ASSET  ')[index % 2]))
            except lifting.LiftingEquipmentConflictError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=8) as pool:
            race_results = list(pool.map(attempt_duplicate, range(8)))
        winners = [item for item in race_results if isinstance(item, dict)]
        conflicts = [item for item in race_results
                     if isinstance(item,
                                   lifting.LiftingEquipmentConflictError)]
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(conflicts), 7)
        self.assertTrue(all(
            str(item) == 'Lifting equipment already exists'
            for item in conflicts))
        self.assertEqual(len(raced.list_equipment(TENANT_A)['items']), 1)
        self.assertEqual(len(raced.list_history(TENANT_A)), 1)

        colliding_values = iter([
            'lft_' + '0' * 23 + '1',
            'lft_' + '0' * 23 + '1',
            'lft_' + '0' * 23 + '2',
        ])

        def colliding_generator(prefix):
            self.assertEqual(prefix, 'lft_')
            return next(colliding_values)

        retry = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=colliding_generator)
        self.addCleanup(retry.close)
        retry_first = retry.create_equipment(
            TENANT_A, **equipment_payload(asset_label='Synthetic Retry One'))
        retry_second = retry.create_equipment(
            TENANT_A, **equipment_payload(asset_label='Synthetic Retry Two'))
        self.assertEqual(retry_first['equipment_id'], 'lft_' + '0' * 23 + '1')
        self.assertEqual(retry_second['equipment_id'], 'lft_' + '0' * 23 + '2')
        self.assertEqual(len(retry.list_history(TENANT_A)), 2)

        constant_id = 'lft_' + 'a' * 24
        exhausted = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda prefix: constant_id)
        self.addCleanup(exhausted.close)
        exhausted.create_equipment(
            TENANT_A, **equipment_payload(asset_label='Synthetic Exhausted One'))
        with self.assertRaises(lifting.LiftingEquipmentStorageError) as caught:
            exhausted.create_equipment(
                TENANT_A, **equipment_payload(
                    asset_label='Synthetic Exhausted Two'))
        self.assertEqual(
            str(caught.exception), 'Could not allocate lifting equipment id')
        self.assertEqual(len(exhausted.list_equipment(
            TENANT_A, limit=500)['items']), 1)
        self.assertEqual(len(exhausted.list_history(TENANT_A)), 1)

    def test_clock_formats_explicit_at_import_schema_and_honesty_hygiene(self):
        plus8 = timezone(timedelta(hours=8))
        aware = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=lambda: BASE.astimezone(plus8))
        self.addCleanup(aware.close)
        aware_item = aware.create_equipment(TENANT_A, **equipment_payload())
        self.assertEqual(aware_item['created_at'], iso(BASE))
        self.assertEqual(aware_item['evaluated_at'], iso(BASE))
        self.assertEqual(aware.list_history(TENANT_A)[0]['at'], iso(BASE))
        epoch = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=lambda: BASE.timestamp())
        self.addCleanup(epoch.close)
        self.assertEqual(epoch.create_equipment(
            TENANT_A, **equipment_payload())['created_at'], iso(BASE))
        iso_clock = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=lambda: '2026-12-22T08:00:00+08:00')
        self.addCleanup(iso_clock.close)
        self.assertEqual(iso_clock.create_equipment(
            TENANT_A, **equipment_payload())['created_at'], iso(BASE))

        bad_clock_values = (
            math.nan, math.inf, -math.inf, True, False, '1000', None, [],
            datetime(2026, 12, 22),
        )
        for bad_clock_value in bad_clock_values:
            bad_store = lifting.PilotLiftingEquipmentRegistry(
                ':memory:', now=FakeClock(bad_clock_value))
            self.addCleanup(bad_store.close)
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                bad_store.create_equipment(TENANT_A, **equipment_payload())
            self.assertEqual(
                str(caught.exception),
                'Lifting equipment registry clock is invalid')
            self.assertEqual(
                bad_store.list_equipment(TENANT_A, at=BASE)['items'], [])
            self.assertEqual(bad_store.list_history(TENANT_A), [])
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                bad_store.list_equipment(TENANT_A)
            self.assertEqual(
                str(caught.exception),
                'Lifting equipment registry clock is invalid')

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=raising_clock)
        self.addCleanup(raising.close)
        with self.assertRaises(
                lifting.LiftingEquipmentValidationError) as caught:
            raising.create_equipment(TENANT_A, **equipment_payload())
        self.assertEqual(
            str(caught.exception),
            'Lifting equipment registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising.list_history(TENANT_A), [])

        override = lifting.PilotLiftingEquipmentRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(override.close)
        override.create_equipment(TENANT_A, **equipment_payload(
            asset_label='Synthetic Clock One'))
        override._now = FakeClock('bad clock value')
        moment = BASE + 5 * MINUTE
        second = override.create_equipment(
            TENANT_A, **equipment_payload(asset_label='Synthetic Clock Two'),
            at=moment.astimezone(plus8))
        self.assertEqual(second['created_at'], iso(moment))
        self.assertEqual(second['evaluated_at'], iso(moment))
        self.assertEqual(override.list_history(TENANT_A)[-1]['at'],
                         iso(moment))
        history_before = override.list_history(TENANT_A, limit=500)
        for bad_at in ('bad', datetime(2026, 12, 22), True, [], SECRET_MARKER,
                       '2026-12-22T00:00:00', 'x' * 100):
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                override.create_equipment(
                    TENANT_A, **equipment_payload(
                        asset_label='Synthetic Bad Explicit At'), at=bad_at)
            self.assertEqual(
                str(caught.exception),
                'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(
                    lifting.LiftingEquipmentValidationError) as caught:
                override.quarantine_equipment(
                    TENANT_A, second['equipment_id'], at=bad_at)
            self.assertEqual(
                str(caught.exception),
                'at must be a timezone-aware timestamp')
        self.assertEqual(override.list_history(TENANT_A, limit=500),
                         history_before)
        get_at = override.get_equipment(
            TENANT_A, second['equipment_id'],
            at=(moment + SECOND).astimezone(plus8))
        self.assertEqual(get_at['evaluated_at'], iso(moment + SECOND))
        self.assertEqual(get_at['created_at'], iso(moment))
        quarantined = override.quarantine_equipment(
            TENANT_A, second['equipment_id'],
            at=(moment + 2 * SECOND).astimezone(plus8))
        self.assertEqual(quarantined['status'], 'quarantined')
        self.assertEqual(quarantined['quarantined_at'], iso(moment + 2 * SECOND))

        source = Path(lifting.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    imported.add(node.module.split('.')[0])
                else:
                    imported.add(node.module or '')
        self.assertTrue(imported <= {
            '__future__', 'datetime', 'decimal', 'json', 'math', 'pathlib',
            're', 'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth',
        }, imported)
        self.assertTrue(imported.isdisjoint({
            'urllib', 'requests', 'http', 'socket', 'smtplib', 'subprocess',
            'ftplib', 'ssl', 'asyncio', 'aiohttp', 'httpx', 'email', 'os',
            'shutil', 'pickle', 'marshal', 'ctypes',
        }), imported)
        for forbidden_call in (
                'urlopen', 'requests.', 'smtplib', 'subprocess', 'socket.',
                'os.system', 'os.popen', 'eval(', 'exec('):
            self.assertNotIn(forbidden_call, source)

        self.assertIn('NOT YET READY FOR PILOTS', lifting.__doc__)
        self.assertIn('caller-supplied', lifting.__doc__.lower())
        self.assertIn('real inspection', lifting.__doc__.lower())
        self.assertIn("'caller_supplied_only': True", source)
        self.assertIn("'real_inspection_verified': False", source)
        self.assertIn("'live_equipment_integration': False", source)
        self.assertIn("'external_calls': 0", source)
        for payload in (aware_item, second, quarantined):
            self.assertEqual(payload['record_source'],
                             'caller_supplied_synthetic')
            self.assertIs(payload['caller_supplied_only'], True)
            self.assertIs(payload['real_inspection_verified'], False)
            self.assertIs(payload['live_equipment_integration'], False)
            self.assertEqual(payload['caller_supplied_notice'],
                             lifting.CALLER_SUPPLIED_NOTICE)
            self.assertEqual(payload['external_calls'], 0)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            [aware_item, second, quarantined,
             override.list_history(TENANT_A, limit=500)], sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            [aware_item, second, quarantined,
             override.list_history(TENANT_A, limit=500)], sort_keys=True))


if __name__ == '__main__':
    unittest.main()
