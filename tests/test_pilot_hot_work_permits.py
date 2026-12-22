"""A409 deterministic synthetic tests for pilot hot work permit registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real permits,
authorities, safety systems, sites, crews, sensors, customers, prices,
contacts, network, email, provider or external calls. Covers caller-supplied
tenant hot work permit records (permit/site/work-type labels, status labels
requested/approved/active/closed/expired-style, valid-from/valid-to date
labels, warning-day windows and deterministic expiry flags), list/filter/
pagination, expiry/report/history queries, deterministic site/type/status
rollups, strict tenant isolation, immutable/no-delete triggers, private
persistence, id collisions/limits, clock formats, secret/PII-free non-echoing
errors and caller-supplied/no-real-permit honesty hygiene.
"""
import ast
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_hot_work_permits as hwp
from corridor_lifeline.pilot_hot_work_permits import (
    CALLER_SUPPLIED_NOTICE,
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_PERMITS_PER_TENANT,
    DEFAULT_WARNING_DAYS,
    EVENT_ACTIONS,
    EXPIRY_STATES,
    GROUP_BYS,
    HARD_MAX_PERMITS_PER_TENANT,
    HOT_WORK_EVENTS_TABLE,
    HOT_WORK_PERMITS_TABLE,
    HotWorkPermitConflictError,
    HotWorkPermitError,
    HotWorkPermitLimitError,
    HotWorkPermitNotFoundError,
    HotWorkPermitPIIError,
    HotWorkPermitRegistry,
    HotWorkPermitSecretError,
    HotWorkPermitStorageError,
    HotWorkPermitStore,
    HotWorkPermitValidationError,
    ID_ALLOCATION_ATTEMPTS,
    MAX_ACTOR_CHARS,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_TENANT_ID_LENGTH,
    MAX_WARNING_DAYS,
    PERMIT_ID_PATTERN,
    PERMIT_ID_PREFIX,
    PERMIT_STATUSES,
    PilotHotWorkPermitRegistry,
    PilotHotWorkPermitStore,
    REDACTED,
)

T0 = 1_800_000_000.0
UTC = timezone.utc
BASE_DATE = datetime.fromtimestamp(T0, UTC).date()
SECRET_MARKER = 'SYNTHETIC_A409_SECRET_MARKER_DO_NOT_ECHO'
PUBLIC_FIELDS = {
    'permit_id', 'tenant_id', 'permit_label', 'site_label', 'work_type_label',
    'status_label', 'is_requested', 'is_approved', 'is_active', 'is_closed',
    'is_status_expired', 'valid_from', 'valid_to', 'warning_days',
    'expiry_state', 'is_normal', 'is_expiring_soon', 'is_expired',
    'expiry_flagged', 'days_until_expiry', 'evaluated_at', 'created_at',
    'created_by', 'record_source', 'caller_supplied_only',
    'live_permit_system_integration', 'permit_verified',
    'regulatory_compliance_claimed', 'caller_supplied_notice',
    'external_calls',
}
EVENT_FIELDS = {
    'event_id', 'tenant_id', 'permit_id', 'action', 'actor', 'at', 'detail',
}


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


def _d(offset):
    return (BASE_DATE + timedelta(days=offset)).isoformat()


class PilotHotWorkPermitRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clock = [T0]
        self.ids = iter('hwp_%024x' % i for i in range(1, 100))
        self.store = PilotHotWorkPermitRegistry(
            self.root / 'pilot.sqlite3', now=lambda: self.clock[0],
            id_generator=lambda prefix: next(self.ids))

    def _create(self, tenant='ten_a', *, permit='Example Hot Work Permit',
                site='Example Site One', work_type='Example Welding Work',
                status='active', valid_from=None, valid_to=None,
                warning_days=DEFAULT_WARNING_DAYS,
                actor='admin@example.invalid', at=None, **extra):
        return self.store.create_permit(
            tenant, permit_label=permit, site_label=site,
            work_type_label=work_type, status_label=status,
            valid_from=valid_from if valid_from is not None else _d(0),
            valid_to=valid_to if valid_to is not None else _d(10),
            warning_days=warning_days, actor=actor, at=at, **extra)

    def test_constants_constructor_storage_aliases_context_and_closed(self):
        self.assertEqual(HOT_WORK_PERMITS_TABLE, 'pilot_hot_work_permits')
        self.assertEqual(HOT_WORK_EVENTS_TABLE,
                         'pilot_hot_work_permit_events')
        self.assertEqual(PERMIT_ID_PREFIX, 'hwp_')
        self.assertEqual(PERMIT_ID_PATTERN, r'^hwp_[0-9a-f]{24}$')
        self.assertEqual(PERMIT_STATUSES, (
            'requested', 'approved', 'active', 'closed', 'expired'))
        self.assertEqual(EXPIRY_STATES, ('normal', 'expiring_soon', 'expired'))
        self.assertEqual(EVENT_ACTIONS, ('created', 'expiry_flagged'))
        self.assertEqual(GROUP_BYS, ('site', 'type', 'status'))
        self.assertEqual(DEFAULT_WARNING_DAYS, 30)
        self.assertEqual(MAX_WARNING_DAYS, 3650)
        self.assertEqual(DEFAULT_MAX_PERMITS_PER_TENANT, 5000)
        self.assertEqual(HARD_MAX_PERMITS_PER_TENANT, 10000)
        self.assertEqual(DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(MAX_LIST_LIMIT, 500)
        self.assertEqual(MAX_LIST_OFFSET, 100000)
        self.assertIn('not a real permit', CALLER_SUPPLIED_NOTICE)
        self.assertIn('not a live permit system', CALLER_SUPPLIED_NOTICE)
        self.assertIs(HotWorkPermitRegistry, PilotHotWorkPermitRegistry)
        self.assertIs(PilotHotWorkPermitStore, PilotHotWorkPermitRegistry)
        self.assertIs(HotWorkPermitStore, PilotHotWorkPermitRegistry)
        self.assertEqual(HotWorkPermitValidationError.status, 422)
        self.assertEqual(HotWorkPermitSecretError.code,
                         'hot_work_permit_secret_error')
        self.assertEqual(HotWorkPermitPIIError.code, 'hot_work_permit_pii_error')
        self.assertEqual(HotWorkPermitStorageError.status, 503)

        db_path = self.root / 'nested' / 'hotwork.sqlite3'
        store = PilotHotWorkPermitRegistry(
            db_path, now=lambda: T0, max_permits_per_tenant=3)
        try:
            self.assertEqual(stat.S_IMODE(db_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(db_path.parent.stat().st_mode), 0o700)
            record = store.create_permit(
                'ten_a', permit_label='Example Permit', site_label='Example Site',
                work_type_label='Example Work', status_label='requested',
                valid_from=_d(0), valid_to=_d(60), actor='synthetic@example.invalid')
            self.assertRegex(record['permit_id'], re.compile(PERMIT_ID_PATTERN))
            with sqlite3.connect(db_path) as db:
                names = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                triggers = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertTrue({HOT_WORK_PERMITS_TABLE,
                             HOT_WORK_EVENTS_TABLE} <= names)
            self.assertTrue({
                'trg_pilot_hot_work_permits_no_delete',
                'trg_pilot_hot_work_permits_no_update',
                'trg_pilot_hot_work_events_no_update',
                'trg_pilot_hot_work_events_no_delete',
            } <= triggers)
        finally:
            store.close()
            store.close()
        with self.assertRaises(HotWorkPermitStorageError) as ctx:
            store.list_permits('ten_a')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (503, 'hot_work_permit_storage_unavailable'))
        self.assertEqual(str(ctx.exception),
                         'Hot work permit registry storage unavailable')

        with PilotHotWorkPermitRegistry(':memory:', now=lambda: T0) as memory:
            memory.create_permit(
                'ten_a', permit_label='Example Permit', site_label='Example Site',
                work_type_label='Example Work', status_label='active',
                valid_from=_d(0), valid_to=_d(60),
                actor='synthetic@example.invalid')
        with self.assertRaises(HotWorkPermitStorageError):
            memory.list_permits('ten_a')

        for bad_now in (1, 'now', True):
            with self.assertRaises(HotWorkPermitValidationError):
                PilotHotWorkPermitRegistry(':memory:', now=bad_now)
        for bad_gen in (1, 'gen', True):
            with self.assertRaises(HotWorkPermitValidationError):
                PilotHotWorkPermitRegistry(':memory:', id_generator=bad_gen)
        for bad_max in (0, -1, True, 10001, '5', None):
            with self.assertRaises(HotWorkPermitValidationError):
                PilotHotWorkPermitRegistry(
                    ':memory:', max_permits_per_tenant=bad_max)
        for bad_path in ('', '   ', self.root):
            with self.assertRaises((HotWorkPermitStorageError,
                                    HotWorkPermitValidationError)):
                PilotHotWorkPermitRegistry(bad_path)
        link = self.root / 'link.sqlite3'
        try:
            link.symlink_to(self.root / 'pilot.sqlite3')
        except OSError:
            link = None
        if link is not None:
            with self.assertRaises(HotWorkPermitStorageError):
                PilotHotWorkPermitRegistry(link)

        limited = PilotHotWorkPermitRegistry(
            ':memory:', now=lambda: T0, max_permits_per_tenant=1,
            id_generator=lambda prefix: next(self.ids))
        first = limited.create_permit(
            'ten_limit', permit_label='Example Permit',
            site_label='Example Site', work_type_label='Example Work',
            status_label='requested', valid_from=_d(0), valid_to=_d(60),
            actor='synthetic@example.invalid')
        self.assertRegex(first['permit_id'], re.compile(PERMIT_ID_PATTERN))
        with self.assertRaises(HotWorkPermitLimitError) as ctx:
            limited.create_permit(
                'ten_limit', permit_label='Example Permit Two',
                site_label='Example Site', work_type_label='Example Work',
                status_label='requested', valid_from=_d(0), valid_to=_d(60),
                actor='synthetic@example.invalid')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, 'hot_work_permit_limit_reached'))
        self.assertEqual(str(ctx.exception),
                         'Hot work permit limit reached for this tenant')
        other = limited.create_permit(
            'ten_other', permit_label='Example Permit',
            site_label='Example Site', work_type_label='Example Work',
            status_label='requested', valid_from=_d(0), valid_to=_d(60),
            actor='synthetic@example.invalid')
        self.assertEqual(other['tenant_id'], 'ten_other')
        self.assertFalse(hasattr(limited, 'delete_permit'))
        self.assertFalse(hasattr(limited, 'update_permit'))

    def test_create_validation_exact_fields_events_and_honesty(self):
        created = self._create(at=T0)
        self.assertEqual(set(created), PUBLIC_FIELDS)
        permit_id = created['permit_id']
        self.assertRegex(permit_id, re.compile(PERMIT_ID_PATTERN))
        self.assertEqual(created, {
            'permit_id': permit_id,
            'tenant_id': 'ten_a',
            'permit_label': 'Example Hot Work Permit',
            'site_label': 'Example Site One',
            'work_type_label': 'Example Welding Work',
            'status_label': 'active',
            'is_requested': False,
            'is_approved': False,
            'is_active': True,
            'is_closed': False,
            'is_status_expired': False,
            'valid_from': _d(0),
            'valid_to': _d(10),
            'warning_days': 30,
            'expiry_state': 'expiring_soon',
            'is_normal': False,
            'is_expiring_soon': True,
            'is_expired': False,
            'expiry_flagged': True,
            'days_until_expiry': 10,
            'evaluated_at': _iso(T0),
            'created_at': _iso(T0),
            'created_by': 'admin@example.invalid',
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'live_permit_system_integration': False,
            'permit_verified': False,
            'regulatory_compliance_claimed': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        })
        history = self.store.list_history('ten_a')
        self.assertEqual([row['action'] for row in history],
                         ['created', 'expiry_flagged'])
        self.assertEqual(set(history[0]), EVENT_FIELDS)
        self.assertEqual(history[0]['detail'], {
            'permit_label': 'Example Hot Work Permit',
            'site_label': 'Example Site One',
            'work_type_label': 'Example Welding Work',
            'status_label': 'active',
            'valid_from': _d(0),
            'valid_to': _d(10),
            'warning_days': 30,
            'expiry_state': 'expiring_soon',
            'days_until_expiry': 10,
            'expiry_flagged': True,
        })
        self.assertEqual(history[1]['detail'], {
            'expiry_state': 'expiring_soon',
            'days_until_expiry': 10,
            'warning_days': 30,
            'valid_to': _d(10),
            'status_label': 'active',
        })
        normal = self._create(
            tenant='ten_normal', valid_to=_d(60), status='requested')
        self.assertEqual(
            (normal['expiry_state'], normal['is_normal'],
             normal['expiry_flagged'], normal['days_until_expiry'],
             normal['is_requested']),
            ('normal', True, False, 60, True))
        self.assertEqual([row['action'] for row in
                          self.store.list_history('ten_normal')], ['created'])
        for status, flag in (('requested', 'is_requested'),
                             ('approved', 'is_approved'),
                             ('active', 'is_active'),
                             ('closed', 'is_closed'),
                             ('expired', 'is_status_expired')):
            record = self._create(
                tenant=f'ten_status_{status}', status=status,
                valid_to=_d(60))
            self.assertTrue(record[flag], status)
        # valid_to equal to valid_from is allowed; date objects accepted.
        equal = self._create(
            tenant='ten_equal', valid_from=_d(0), valid_to=_d(0),
            warning_days=0)
        self.assertEqual((equal['valid_from'], equal['valid_to'],
                          equal['expiry_state'], equal['days_until_expiry']),
                         (_d(0), _d(0), 'expiring_soon', 0))
        date_obj = self._create(
            tenant='ten_dateobj', valid_from=date(2026, 4, 1),
            valid_to=date(2026, 4, 10))
        self.assertEqual((date_obj['valid_from'], date_obj['valid_to']),
                         ('2026-04-01', '2026-04-10'))

        # Validation: labels, status, dates, warning days, secrets/PII.
        for kwargs in (
            {'permit': ''}, {'permit': 'bad\x00permit'},
            {'permit': 'x' * (MAX_LABEL_CHARS + 1)},
            {'site': ''}, {'site': 'bad\nsite'},
            {'work_type': ''}, {'work_type': 'bad\x7fwork'},
            {'status': 'unknown'}, {'status': ''}, {'status': None},
            {'valid_from': ''}, {'valid_from': '2026-1-1'},
            {'valid_from': '2026-02-30'},
            {'valid_from': datetime(2026, 1, 1)},
            {'valid_to': 'not-date'},
            {'valid_from': _d(2), 'valid_to': _d(1)},
            {'warning_days': -1}, {'warning_days': 3651},
            {'warning_days': True}, {'warning_days': '30'},
            {'warning_days': 30.0},
        ):
            with self.assertRaises(HotWorkPermitValidationError):
                self._create(**kwargs)
        for kwargs in (
            {'permit': 'token=' + SECRET_MARKER},
            {'site': 'password=' + SECRET_MARKER},
            {'work_type': 'secret=' + SECRET_MARKER},
        ):
            with self.assertRaises(HotWorkPermitSecretError) as ctx:
                self._create(**kwargs)
            self.assertEqual((ctx.exception.status, ctx.exception.code),
                             (422, 'hot_work_permit_secret_error'))
            self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        for kwargs in (
            {'permit': 'contact synthetic@example.invalid'},
            {'site': 'call +61 400 123 456'},
            {'work_type': 'phone 0400 123 456'},
        ):
            with self.assertRaises(HotWorkPermitValidationError) as ctx:
                self._create(**kwargs)
            self.assertEqual((ctx.exception.status, ctx.exception.code),
                             (422, 'hot_work_permit_pii_error'))
        for bad_tenant in ('', ' ten', 'ten ', 'te n',
                           't' * (MAX_TENANT_ID_LENGTH + 1)):
            with self.assertRaises(HotWorkPermitValidationError):
                self._create(tenant=bad_tenant)
        for bad_actor in ('', 'bad\x00actor', 'a' * (MAX_ACTOR_CHARS + 1)):
            with self.assertRaises(HotWorkPermitValidationError):
                self._create(actor=bad_actor)
        with self.assertRaises(HotWorkPermitValidationError) as ctx:
            self._create(extra_field='synthetic')
        self.assertEqual(str(ctx.exception), 'Unsupported fields are not accepted')
        self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        # Secret-like actor is redacted, never echoed.
        redacted = self._create(
            tenant='ten_redacted', actor='token=' + SECRET_MARKER)
        self.assertEqual((redacted['created_by'], redacted['expiry_state']),
                         (REDACTED, 'expiring_soon'))
        self.assertNotIn(SECRET_MARKER, json.dumps(redacted))
        self.assertNotIn(SECRET_MARKER, json.dumps(
            self.store.list_history('ten_redacted')))

    def test_expiry_flags_boundaries_queries_and_report(self):
        cases = (
            ('ten_exp_0', _d(-1), 30, 'expired', True, False, -1),
            ('ten_exp_1', _d(0), 30, 'expiring_soon', False, True, 0),
            ('ten_exp_2', _d(0), 0, 'expiring_soon', False, True, 0),
            ('ten_exp_3', _d(1), 0, 'normal', False, False, 1),
            ('ten_exp_4', _d(30), 30, 'expiring_soon', False, True, 30),
            ('ten_exp_5', _d(31), 30, 'normal', False, False, 31),
            ('ten_exp_6', _d(10), 0, 'normal', False, False, 10),
        )
        created = {}
        for tenant, valid_to, warning, state, expired, soon, days in cases:
            valid_from = _d(-30) if valid_to < _d(0) else None
            record = self._create(
                tenant=tenant, valid_from=valid_from, valid_to=valid_to,
                warning_days=warning)
            self.assertEqual(
                (record['expiry_state'], record['is_expired'],
                 record['is_expiring_soon'], record['is_normal'],
                 record['expiry_flagged'], record['days_until_expiry']),
                (state, expired, soon, state == 'normal', state != 'normal',
                 days),
                (tenant, valid_to, warning))
            created[tenant] = record
            history = self.store.list_history(tenant)
            self.assertEqual([row['action'] for row in history],
                             ['created'] if state == 'normal'
                             else ['created', 'expiry_flagged'])
        # Same record changes expiry state with explicit as-of instant.
        rec = created['ten_exp_4']
        permit_id = rec['permit_id']
        self.assertEqual(self.store.get_permit(
            'ten_exp_4', permit_id, at=T0)['expiry_state'], 'expiring_soon')
        self.assertEqual(self.store.get_permit(
            'ten_exp_4', permit_id, at=T0 + 31 * 86400)['expiry_state'],
            'expired')
        self.assertEqual(self.store.get_permit(
            'ten_exp_4', permit_id, at=T0 + 31 * 86400)['days_until_expiry'],
            -1)
        self.assertIsNone(self.store.get_permit(
            'ten_exp_4', 'hwp_' + '0' * 24))
        self.assertEqual(self.store.get_permit(
            'ten_exp_4', permit_id, at=T0)['permit_id'], permit_id)

        # List/filter/pagination/expiry queries over one tenant.
        a = self._create(tenant='ten_list', permit='Permit A', site='Site A',
                         work_type='Welding', status='requested',
                         valid_to=_d(60), warning_days=30, at=T0 + 1)
        b = self._create(tenant='ten_list', permit='Permit B', site='Site A',
                         work_type='Cutting', status='approved',
                         valid_to=_d(10), warning_days=30, at=T0 + 2)
        c = self._create(tenant='ten_list', permit='Permit C', site='Site B',
                         work_type='Welding', status='active',
                         valid_from=_d(-30), valid_to=_d(-1), warning_days=30,
                         at=T0 + 3)
        d = self._create(tenant='ten_list', permit='Permit D', site='Site B',
                         work_type='Cutting', status='closed',
                         valid_to=_d(5), warning_days=30, at=T0 + 4)
        e = self._create(tenant='ten_list', permit='Permit E', site='Site A',
                         work_type='Welding', status='expired',
                         valid_to=_d(40), warning_days=30, at=T0 + 5)
        listed = self.store.list_permits('ten_list')
        self.assertEqual(
            [row['permit_id'] for row in listed['items']],
            [c['permit_id'], d['permit_id'], b['permit_id'],
             e['permit_id'], a['permit_id']])
        self.assertEqual(listed['count'], 5)
        self.assertEqual(set(listed['items'][0]), PUBLIC_FIELDS)
        self.assertEqual(
            self.store.list_permits('ten_list', status_label='active')['items']
            [0]['permit_id'], c['permit_id'])
        self.assertEqual(
            self.store.list_permits('ten_list', status_label='expired')['items']
            [0]['permit_id'], e['permit_id'])
        self.assertEqual(
            self.store.list_permits('ten_list', site_label='site a')['count'], 3)
        self.assertEqual(
            self.store.list_permits('ten_list', work_type_label='welding')['count'],
            3)
        self.assertEqual(
            self.store.list_permits('ten_list', permit_label='permit b')['count'],
            1)
        self.assertEqual(
            self.store.list_permits('ten_list', expiry_state='normal')['count'],
            2)
        self.assertEqual(
            self.store.list_permits('ten_list', expiry_state='expiring_soon')
            ['count'], 2)
        self.assertEqual(
            self.store.list_permits('ten_list', expiry_state='expired')['count'],
            1)
        paged = self.store.list_permits('ten_list', limit=2, offset=1)
        self.assertEqual(
            [row['permit_id'] for row in paged['items']],
            [d['permit_id'], b['permit_id']])
        expiring = self.store.expiring_soon('ten_list')
        self.assertEqual(
            [row['permit_id'] for row in expiring['items']],
            [b['permit_id']])
        expiring_all = self.store.expiring_soon('ten_list', include_closed=True)
        self.assertEqual(
            [row['permit_id'] for row in expiring_all['items']],
            [d['permit_id'], b['permit_id']])
        expired = self.store.expired_permits('ten_list')
        self.assertEqual(
            [row['permit_id'] for row in expired['items']],
            [c['permit_id']])
        self.assertEqual(self.store.list_expiring('ten_list')['count'], 1)
        self.assertEqual(self.store.list_expired('ten_list')['count'], 1)
        report = self.store.expiry_report('ten_list')
        self.assertEqual(set(report), {
            'tenant_id', 'as_of_date', 'checked_at', 'include_closed',
            'considered_count', 'normal_count', 'expiring_soon_count',
            'expired_count', 'items', 'count'})
        self.assertEqual(
            (report['tenant_id'], report['as_of_date'],
             report['include_closed'], report['considered_count'],
             report['normal_count'], report['expiring_soon_count'],
             report['expired_count'], report['count'],
             [row['permit_id'] for row in report['items']]),
            ('ten_list', _d(0), False, 4, 2, 1, 1, 2,
             [c['permit_id'], b['permit_id']]))
        report_all = self.store.expiry_report('ten_list', include_closed=True)
        self.assertEqual(
            (report_all['considered_count'], report_all['normal_count'],
             report_all['expiring_soon_count'], report_all['expired_count'],
             report_all['count'],
             [row['permit_id'] for row in report_all['items']]),
            (5, 2, 2, 1, 3,
             [c['permit_id'], d['permit_id'], b['permit_id']]))
        paged_exp = self.store.expiring_soon('ten_list', include_closed=True,
                                             limit=1, offset=1)
        self.assertEqual(paged_exp['items'][0]['permit_id'], b['permit_id'])
        self.assertEqual(self.store.list_permits('ten_other'), {
            'items': [], 'count': 0})
        self.assertEqual(self.store.expiry_report('ten_other')['count'], 0)
        for op in (
            lambda: self.store.list_permits('ten_list', status_label='bad'),
            lambda: self.store.list_permits('ten_list', expiry_state='bad'),
            lambda: self.store.list_permits('ten_list', limit=0),
            lambda: self.store.list_permits('ten_list', limit=501),
            lambda: self.store.list_permits('ten_list', offset=-1),
            lambda: self.store.expiring_soon('ten_list', include_closed='yes'),
            lambda: self.store.expired_permits('ten_list', include_closed=1),
            lambda: self.store.expiring_soon('ten_list', limit=0),
            lambda: self.store.expired_permits('ten_list', offset=100001),
            lambda: self.store.expiry_report('ten_list', include_closed=None),
        ):
            with self.assertRaises(HotWorkPermitValidationError):
                op()

    def test_rollups_site_type_status_filters_and_empty(self):
        self._create(
            tenant='ten_roll', site=' Example Site A ', work_type='Welding',
            status='active', valid_to=_d(60), warning_days=30, at=T0 + 1)
        self._create(
            tenant='ten_roll', site='Example Site A', work_type='Cutting',
            status='approved', valid_to=_d(10), warning_days=30, at=T0 + 2)
        self._create(
            tenant='ten_roll', site='Example Site B', work_type='Welding',
            status='requested', valid_from=_d(-30), valid_to=_d(-1),
            warning_days=30, at=T0 + 3)
        self._create(
            tenant='ten_roll', site='Example Site A', work_type='Welding',
            status='closed', valid_to=_d(5), warning_days=30, at=T0 + 4)
        self._create(
            tenant='ten_roll', site='Example Site B', work_type='Welding',
            status='expired', valid_from=_d(-30), valid_to=_d(-5),
            warning_days=30, at=T0 + 5)
        sites = self.store.site_rollup('ten_roll')
        self.assertEqual(
            (sites['tenant_id'], sites['group_by'], sites['group_count'],
             sites['total_permits'], sites['normal_count'],
             sites['expiring_soon_count'], sites['expired_count'],
             sites['requested_count'], sites['approved_count'],
             sites['active_count'], sites['closed_count'],
             sites['status_expired_count']),
            ('ten_roll', 'site', 2, 5, 1, 2, 2, 1, 1, 1, 1, 1))
        self.assertEqual([row['group_key'] for row in sites['groups']],
                         ['example site a', 'example site b'])
        self.assertEqual(sites['groups'][0], {
            'group_key': 'example site a',
            'label': 'Example Site A',
            'permit_count': 3,
            'normal_count': 1,
            'expiring_soon_count': 2,
            'expired_count': 0,
            'requested_count': 0,
            'approved_count': 1,
            'active_count': 1,
            'closed_count': 1,
            'status_expired_count': 0,
        })
        self.assertEqual(sites['groups'][1], {
            'group_key': 'example site b',
            'label': 'Example Site B',
            'permit_count': 2,
            'normal_count': 0,
            'expiring_soon_count': 0,
            'expired_count': 2,
            'requested_count': 1,
            'approved_count': 0,
            'active_count': 0,
            'closed_count': 0,
            'status_expired_count': 1,
        })
        types = self.store.type_rollup('ten_roll')
        self.assertEqual(
            [row['group_key'] for row in types['groups']],
            ['cutting', 'welding'])
        self.assertEqual(types['groups'][0], {
            'group_key': 'cutting',
            'label': 'Cutting',
            'permit_count': 1,
            'normal_count': 0,
            'expiring_soon_count': 1,
            'expired_count': 0,
            'requested_count': 0,
            'approved_count': 1,
            'active_count': 0,
            'closed_count': 0,
            'status_expired_count': 0,
        })
        self.assertEqual(types['groups'][1], {
            'group_key': 'welding',
            'label': 'Welding',
            'permit_count': 4,
            'normal_count': 1,
            'expiring_soon_count': 1,
            'expired_count': 2,
            'requested_count': 1,
            'approved_count': 0,
            'active_count': 1,
            'closed_count': 1,
            'status_expired_count': 1,
        })
        statuses = self.store.status_rollup('ten_roll')
        self.assertEqual(
            [(row['group_key'], row['label'], row['permit_count'],
              row['normal_count'], row['expiring_soon_count'],
              row['expired_count'], row['status_expired_count'])
             for row in statuses['groups']],
            [('active', 'active', 1, 1, 0, 0, 0),
             ('approved', 'approved', 1, 0, 1, 0, 0),
             ('closed', 'closed', 1, 0, 1, 0, 0),
             ('expired', 'expired', 1, 0, 0, 1, 1),
             ('requested', 'requested', 1, 0, 0, 1, 0)])
        filtered = self.store.rollup_permits(
            'ten_roll', group_by='site', status_label='active')
        self.assertEqual(filtered['total_permits'], 1)
        only_welding = self.store.rollup_permits(
            'ten_roll', group_by='site', work_type_label='Welding')
        self.assertEqual(
            (only_welding['total_permits'], only_welding['group_count'],
             only_welding['normal_count'], only_welding['expiring_soon_count'],
             only_welding['expired_count']), (4, 2, 1, 1, 2))
        expired_only = self.store.site_rollup(
            'ten_roll', expiry_state='expired')
        self.assertEqual(
            (expired_only['total_permits'], expired_only['expired_count'],
             [row['group_key'] for row in expired_only['groups']]),
            (2, 2, ['example site b']))
        active_only = self.store.site_rollup('ten_roll', status_label='active')
        self.assertEqual(
            (active_only['total_permits'], active_only['active_count'],
             active_only['groups'][0]['group_key']),
            (1, 1, 'example site a'))
        empty = self.store.site_rollup('ten_empty')
        self.assertEqual(
            (empty['groups'], empty['group_count'], empty['total_permits'],
             empty['normal_count'], empty['expiring_soon_count'],
             empty['expired_count'], empty['requested_count'],
             empty['approved_count'], empty['active_count'],
             empty['closed_count'], empty['status_expired_count']),
            ([], 0, 0, 0, 0, 0, 0, 0, 0, 0, 0))
        for op in (
            lambda: self.store.rollup_permits('ten_roll', group_by='bad'),
            lambda: self.store.rollup_permits('ten_roll', expiry_state='bad'),
            lambda: self.store.rollup_permits('ten_roll', status_label='bad'),
            lambda: self.store.rollup_permits('ten_roll', site_label=''),
        ):
            with self.assertRaises(HotWorkPermitValidationError):
                op()
        # Rollups never mutate or add events: 5 created + 4 expiry_flagged.
        self.assertEqual(len(self.store.list_history('ten_roll')), 9)

    def test_history_tenant_isolation_clock_persistence_triggers_and_hygiene(self):
        rec = self._create(
            tenant='ten_iso', permit='Example Shared Permit',
            site='Example Shared Site', work_type='Example Shared Work',
            status='active', valid_to=_d(10), actor='synthetic@example.invalid')
        other = self._create(
            tenant='ten_iso_b', permit='Example Shared Permit',
            site='Example Shared Site', work_type='Example Shared Work',
            status='requested', valid_to=_d(60),
            actor='synthetic-b@example.invalid')
        self.assertNotEqual(rec['permit_id'], other['permit_id'])
        self.assertEqual(self.store.get_permit('ten_iso', rec['permit_id']), rec)
        self.assertIsNone(self.store.get_permit('ten_iso_b', rec['permit_id']))
        self.assertEqual(self.store.list_permits('ten_iso_b')['items'], [other])
        self.assertEqual(self.store.expiring_soon('ten_iso_b')['count'], 0)
        self.assertEqual(self.store.expired_permits('ten_iso_b')['count'], 0)
        self.assertEqual(self.store.expiry_report('ten_iso_b')['normal_count'], 1)
        self.assertEqual(self.store.site_rollup(
            'ten_iso_b', expiry_state='expiring_soon')['total_permits'], 0)
        self.assertEqual(self.store.list_history('ten_iso_b')[0]['tenant_id'],
                         'ten_iso_b')
        self.assertEqual(self.store.list_history('ten_iso_b', rec['permit_id']),
                         [])
        self.assertEqual(self.store.list_history(
            'ten_iso', rec['permit_id'], action='expiry_flagged')[0]['action'],
            'expiry_flagged')
        self.assertEqual(self.store.list_events(
            'ten_iso', rec['permit_id'])[0]['action'], 'created')
        self.assertEqual(self.store.list_audit(
            'ten_iso', action='created')[0]['permit_id'], rec['permit_id'])
        self.assertEqual(self.store.permit_history(
            'ten_iso', rec['permit_id'], limit=1, offset=1)[0]['action'],
            'expiry_flagged')
        for op in (
            lambda: self.store.list_history('ten_iso', action='bad'),
            lambda: self.store.list_history('ten_iso', 'bad-id'),
            lambda: self.store.list_history('ten_iso', limit=0),
            lambda: self.store.get_permit('ten_iso', 'bad-id'),
            lambda: self.store.get_permit('ten_iso', 'hwp_' + '0' * 24 + 'x'),
        ):
            with self.assertRaises(HotWorkPermitValidationError):
                op()

        # Explicit duplicate id conflict same tenant; same id other tenant OK.
        explicit = self._create(
            tenant='ten_exp', permit_id='hwp_' + 'a' * 24, valid_to=_d(60))
        self.assertEqual(explicit['permit_id'], 'hwp_' + 'a' * 24)
        with self.assertRaises(HotWorkPermitConflictError) as ctx:
            self._create(tenant='ten_exp', permit_id='hwp_' + 'a' * 24)
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, 'hot_work_permit_conflict'))
        self.assertEqual(str(ctx.exception), 'Hot work permit already exists')
        other_same = self._create(
            tenant='ten_exp_b', permit_id='hwp_' + 'a' * 24, valid_to=_d(60))
        self.assertEqual(other_same['permit_id'], 'hwp_' + 'a' * 24)

        # Clock formats: aware datetime, ISO string and epoch.
        for index, clock_value in enumerate((
                datetime.fromtimestamp(T0, UTC), _iso(T0), T0)):
            store = PilotHotWorkPermitRegistry(
                ':memory:', now=lambda v=clock_value: v,
                id_generator=lambda prefix: next(self.ids))
            record = store.create_permit(
                f'ten_clock_{index}', permit_label='Example Permit',
                site_label='Example Site', work_type_label='Example Work',
                status_label='active', valid_from=_d(0), valid_to=_d(10),
                actor='synthetic@example.invalid')
            self.assertEqual(record['created_at'], _iso(T0))
            self.assertEqual(record['expiry_state'], 'expiring_soon')
        for bad_now in (lambda: datetime(2026, 1, 1), lambda: 'naive',
                        lambda: 1 / 0, lambda: float('nan')):
            store = PilotHotWorkPermitRegistry(':memory:', now=bad_now)
            with self.assertRaises(HotWorkPermitValidationError):
                store.create_permit(
                    'ten_badclock', permit_label='Example Permit',
                    site_label='Example Site', work_type_label='Example Work',
                    status_label='active', valid_from=_d(0), valid_to=_d(10),
                    actor='synthetic@example.invalid')
        bad_at_store = PilotHotWorkPermitRegistry(':memory:', now=lambda: T0)
        for bad_at in ('not-a-date', '2026-01-01T00:00:00', True, math.inf):
            with self.assertRaises(HotWorkPermitValidationError):
                bad_at_store.create_permit(
                    'ten_badat', permit_label='Example Permit',
                    site_label='Example Site', work_type_label='Example Work',
                    status_label='active', valid_from=_d(0), valid_to=_d(10),
                    actor='synthetic@example.invalid', at=bad_at)

        # Persistence/reopen, private permissions, schema privacy, triggers.
        raw_path = self.root / 'durable' / 'hotwork.sqlite3'
        durable = PilotHotWorkPermitRegistry(
            raw_path, now=lambda: T0,
            id_generator=lambda prefix: next(self.ids))
        created = durable.create_permit(
            'ten_dur', permit_label='Example Durable Permit',
            site_label='Example Durable Site',
            work_type_label='Example Durable Work', status_label='approved',
            valid_from=_d(0), valid_to=_d(10),
            actor='synthetic@example.invalid')
        durable.close()
        self.assertEqual(stat.S_IMODE(raw_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(raw_path.parent.stat().st_mode), 0o700)
        with sqlite3.connect(raw_path) as db:
            columns = {row[1] for row in db.execute(
                f'PRAGMA table_info({HOT_WORK_PERMITS_TABLE})')}
            event_columns = {row[1] for row in db.execute(
                f'PRAGMA table_info({HOT_WORK_EVENTS_TABLE})')}
            raw_bytes = raw_path.read_bytes()
        self.assertTrue({
            'permit_id', 'permit_label', 'permit_key', 'site_label',
            'site_key', 'work_type_label', 'work_type_key', 'status_label',
            'valid_from', 'valid_to', 'warning_days', 'created_at',
            'created_by'} <= columns)
        self.assertIn('detail', event_columns)
        lowered = {column.lower() for column in columns | event_columns}
        for fragment in ('email', 'phone', 'address', 'person', 'name',
                         'customer', 'price', 'cost', 'currency', 'secret',
                         'token', 'password', 'sensor_id', 'device',
                         'authority', 'url'):
            self.assertFalse(any(fragment in column for column in lowered),
                             fragment)
        self.assertNotIn(SECRET_MARKER.encode(), raw_bytes)
        with sqlite3.connect(raw_path) as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {HOT_WORK_PERMITS_TABLE}')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {HOT_WORK_PERMITS_TABLE} SET status_label=?'
                    ' WHERE permit_id=?', ('closed', created['permit_id']))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {HOT_WORK_EVENTS_TABLE}')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {HOT_WORK_EVENTS_TABLE} SET actor=?', ('x',))
        reopened = PilotHotWorkPermitRegistry(raw_path, now=lambda: T0)
        try:
            self.assertEqual(
                reopened.get_permit('ten_dur', created['permit_id']), created)
            self.assertEqual(
                [row['action'] for row in reopened.list_history('ten_dur')],
                ['created', 'expiry_flagged'])
        finally:
            reopened.close()

        # Bad id generator and exhaustion fail closed with fixed errors.
        bad_gen = PilotHotWorkPermitRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: 'bad_' + '0' * 24)
        with self.assertRaises(HotWorkPermitValidationError):
            bad_gen.create_permit(
                'ten_gen', permit_label='Example Permit',
                site_label='Example Site', work_type_label='Example Work',
                status_label='active', valid_from=_d(0), valid_to=_d(10),
                actor='synthetic@example.invalid')
        exhausted = PilotHotWorkPermitRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: 'hwp_' + 'f' * 24)
        exhausted.create_permit(
            'ten_ex', permit_label='Example Permit',
            site_label='Example Site', work_type_label='Example Work',
            status_label='active', valid_from=_d(0), valid_to=_d(10),
            actor='synthetic@example.invalid')
        with self.assertRaises(HotWorkPermitStorageError):
            exhausted.create_permit(
                'ten_ex', permit_label='Example Permit Two',
                site_label='Example Site', work_type_label='Example Work',
                status_label='active', valid_from=_d(0), valid_to=_d(10),
                actor='synthetic@example.invalid')

        # Pure-stdlib/SQLite imports only; no external hooks or real claims.
        source = Path(hwp.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split('.')[0]
                               for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split('.')[0])
        self.assertTrue(imports <= {
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth'}, imports)
        for forbidden in ('socket', 'urllib', 'http', 'smtplib', 'requests',
                          'email', 'subprocess'):
            self.assertNotIn(forbidden, imports)
        self.assertIn('never contacts a permit authority', source)
        self.assertIn('permit_verified=False', source)


if __name__ == '__main__':
    unittest.main()
