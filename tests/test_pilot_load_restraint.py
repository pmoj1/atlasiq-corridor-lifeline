"""A390 deterministic synthetic tests for tenant load restraint inspections.

Temp SQLite/in-memory fixtures and injected clocks only; no real freight or
compliance certification, customer/checker personal data, secrets, network,
GPS/telematics, provider, deployment, email or external calls. Proves
caller-supplied labels, bounded defect notes, pass/fail/rectified lifecycle,
re-inspection linkage, append-only events, tenant isolation and private
storage/trigger protections.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_load_restraint as lr

T0 = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a390_alpha'
TENANT_B = 'ten_a390_beta'
SECRET_MARKER = 'SYNTHETIC-A390-SECRET-MARKER-9f2a'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'
FIXED_ID_A = 'lri_' + 'a' * 24
FIXED_ID_B = 'lri_' + 'b' * 24
RECORD_KEYS = {
    'inspection_id', 'tenant_id', 'vehicle_label', 'load_label',
    'restraint_method_label', 'checker_label', 'result', 'is_pass',
    'is_fail', 'is_rectified', 'defect_notes', 're_inspection_of',
    'is_re_inspection', 'created_at', 'created_by', 'updated_at',
    'updated_by', 'result_changed_at', 'rectified_at', 'revision',
    'record_source', 'real_compliance_certification', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'inspection_id', 'action', 'actor', 'at',
    'detail',
}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


class FakeClock:
    def __init__(self, values):
        self.values = (
            list(values) if isinstance(values, (list, tuple)) else [values])
        self.calls = 0

    def __call__(self):
        value = self.values[min(self.calls, len(self.values) - 1)]
        self.calls += 1
        return value


class DeterministicIds:
    def __init__(self, values=None):
        self._values = list(values) if values is not None else None
        self._index = 0
        self._fallback = 0

    def __call__(self, prefix):
        if self._values is not None and self._index < len(self._values):
            value = self._values[self._index]
            self._index += 1
            assert value.startswith(prefix)
            return value
        self._fallback += 1
        value = prefix + format(self._fallback, '024x')
        self._index += 1
        return value


def valid_args(**overrides):
    value = {
        'vehicle_label': '  Synthetic Vehicle 001  ',
        'load_label': '  Synthetic Load 001  ',
        'restraint_method_label': '  Ratchet Strap Method A  ',
        'checker_label': '  Synthetic Checker 01  ',
        'result': 'pass',
        'defect_notes': None,
        'actor': '  synthetic-inspector  ',
    }
    value.update(overrides)
    return value


class LoadRestraintBase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock([T0]))
        store = lr.PilotLoadRestraintRegistry(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store

    def assert_safe_error(self, operation, error_type=lr.LoadRestraintError,
                          *, status=None):
        with self.assertRaises(error_type) as caught:
            operation()
        error = caught.exception
        if status is not None:
            self.assertEqual(error.status, status)
        self.assertNotIn(SECRET_MARKER, str(error))
        self.assertNotIn(SECRET_ASSIGNMENT, str(error))
        self.assertNotIn(EMAIL_FIXTURE, str(error))
        self.assertNotIn(PHONE_FIXTURE, str(error))
        self.assertNotIn(URL_FIXTURE, str(error))
        return error


class CreateValidationTests(LoadRestraintBase):
    def test_create_exact_keys_labels_notes_redaction_events_and_validation(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        created = store.create_inspection(TENANT_A, **valid_args(
            defect_notes='  Synthetic strap chafe noted\nSecond line\tcheck.  '))
        self.assertEqual(set(created), RECORD_KEYS)
        self.assertEqual(
            (created['tenant_id'], created['inspection_id'],
             created['vehicle_label'], created['load_label'],
             created['restraint_method_label'], created['checker_label'],
             created['result'], created['is_pass'], created['is_fail'],
             created['is_rectified'], created['defect_notes'],
             created['re_inspection_of'], created['is_re_inspection'],
             created['created_at'], created['created_by'],
             created['updated_at'], created['updated_by'],
             created['result_changed_at'], created['rectified_at'],
             created['revision'], created['record_source'],
             created['real_compliance_certification'],
             created['external_calls']),
            (TENANT_A, 'lri_' + '0' * 23 + '1', 'Synthetic Vehicle 001',
             'Synthetic Load 001', 'Ratchet Strap Method A',
             'Synthetic Checker 01', 'pass', True, False, False,
             'Synthetic strap chafe noted\nSecond line\tcheck.', None, False,
             iso(T0), 'synthetic-inspector', iso(T0), 'synthetic-inspector',
             iso(T0), None, 1, 'caller_supplied_synthetic', False, 0))
        self.assertEqual(
            store.get_inspection(TENANT_A, created['inspection_id']), created)
        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(
            (event['event_id'], event['tenant_id'], event['inspection_id'],
             event['action'], event['actor'], event['at']),
            (1, TENANT_A, created['inspection_id'], 'created',
             'synthetic-inspector', iso(T0)))
        self.assertEqual(
            event['detail'],
            {'result': 'pass', 'vehicle_label': 'Synthetic Vehicle 001',
             'load_label': 'Synthetic Load 001',
             'restraint_method_label': 'Ratchet Strap Method A',
             'checker_label': 'Synthetic Checker 01',
             're_inspection_of': None, 'revision': 1,
             'record_source': 'caller_supplied_synthetic',
             'real_compliance_certification': False, 'external_calls': 0,
             'defect_notes':
                 'Synthetic strap chafe noted\nSecond line\tcheck.'})

        # Empty notes normalize to None; sensitive actor is redacted.
        second = store.create_inspection(
            TENANT_A, **valid_args(
                load_label='Synthetic Load 002', result='fail',
                defect_notes='   ', actor=SECRET_ASSIGNMENT))
        self.assertIsNone(second['defect_notes'])
        self.assertEqual(second['created_by'], lr.REDACTED)
        self.assertEqual(
            store.list_events(
                TENANT_A, inspection_id=second['inspection_id'])[0]['actor'],
            lr.REDACTED)
        dumped = json.dumps(store.list_events(TENANT_A), sort_keys=True)
        self.assertNotIn(SECRET_MARKER, dumped)
        self.assertNotIn(SECRET_ASSIGNMENT, dumped)

        base = valid_args()
        before_records = store.list_inspections(TENANT_A)['count']
        before_events = len(store.list_events(TENANT_A))
        for tenant in ('', ' ten', 'ten a', 'ten\nname', 123, None,
                       'x' * (lr.MAX_TENANT_ID_LENGTH + 1),
                       SECRET_ASSIGNMENT, EMAIL_FIXTURE):
            self.assert_safe_error(
                lambda value=tenant: store.create_inspection(value, **base),
                lr.LoadRestraintValidationError, status=422)
        for key in ('vehicle_label', 'load_label',
                    'restraint_method_label', 'checker_label'):
            for bad in (None, 123, '', '   ', 'bad\nlabel', 'bad\x00label',
                        'x' * (lr.MAX_LABEL_CHARS + 1),
                        SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                        URL_FIXTURE, '\ud800'):
                args = dict(base)
                args[key] = bad
                self.assert_safe_error(
                    lambda kwargs=args: store.create_inspection(
                        TENANT_A, **kwargs),
                    lr.LoadRestraintValidationError, status=422)
        for bad_result in ('rectified', 'Pass', 'FAIL', 'passed', '',
                           None, 1, True):
            self.assert_safe_error(
                lambda value=bad_result: store.create_inspection(
                    TENANT_A, **valid_args(result=value)),
                lr.LoadRestraintValidationError, status=422)
        for bad_notes in (123, True, [], 'bad\x00notes', 'bad\x01notes',
                          'x' * (lr.MAX_DEFECT_NOTES_CHARS + 1),
                          SECRET_ASSIGNMENT, 'mail ' + EMAIL_FIXTURE,
                          'call ' + PHONE_FIXTURE, URL_FIXTURE):
            self.assert_safe_error(
                lambda value=bad_notes: store.create_inspection(
                    TENANT_A, **valid_args(defect_notes=value)),
                lr.LoadRestraintValidationError, status=422)
        for bad_actor in (123, '', '   ', 'bad\nactor', 'a\x00actor',
                          'a' * (lr.MAX_ACTOR_CHARS + 1)):
            self.assert_safe_error(
                lambda value=bad_actor: store.create_inspection(
                    TENANT_A, **valid_args(actor=value)),
                lr.LoadRestraintValidationError, status=422)
        for bad_ref in ('', 'lri_1', 'LRI_' + 'a' * 24, 123):
            self.assert_safe_error(
                lambda value=bad_ref: store.create_inspection(
                    TENANT_A, **valid_args(re_inspection_of=value)),
                lr.LoadRestraintValidationError, status=422)
        for bad_id in ('', 'lri_1', 'LRI_' + 'a' * 24, 123):
            self.assert_safe_error(
                lambda value=bad_id: store.create_inspection(
                    TENANT_A, **base, inspection_id=value),
                lr.LoadRestraintValidationError, status=422)
        for extra in ({'price': 100}, {'cost': '1'}, {'customer': 'x'},
                      {'contact': SECRET_ASSIGNMENT},
                      {'email': EMAIL_FIXTURE}, {'phone': PHONE_FIXTURE},
                      {'licence': 'x'}, {'gps': '1,2'},
                      {'certified': True}, {'tracking_url': 'x'}):
            self.assert_safe_error(
                lambda values=extra: store.create_inspection(
                    TENANT_A, **base, **values),
                lr.LoadRestraintValidationError, status=422)
        self.assertEqual(store.list_inspections(TENANT_A)['count'],
                         before_records)
        self.assertEqual(len(store.list_events(TENANT_A)), before_events)
        self.assertEqual(store.list_inspections(TENANT_B)['items'], [])


class LifecycleAndLinkageTests(LoadRestraintBase):
    def test_result_lifecycle_illegal_transitions_events_and_terminal_states(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        passed = store.create_inspection(TENANT_A, **valid_args(result='pass'))
        self.assertEqual(passed['result'], 'pass')
        before = store.get_inspection(TENANT_A, passed['inspection_id'])
        event_count = len(store.list_events(TENANT_A))
        for target in ('pass', 'fail', 'rectified'):
            self.assert_safe_error(
                lambda value=target: store.update_result(
                    TENANT_A, passed['inspection_id'], value),
                lr.LoadRestraintStateError, status=409)
        self.assertEqual(
            store.get_inspection(TENANT_A, passed['inspection_id']), before)
        self.assertEqual(len(store.list_events(TENANT_A)), event_count)

        failed = store.create_inspection(
            TENANT_A, **valid_args(
                load_label='Synthetic Load 002', result='fail',
                defect_notes='Synthetic loose strap end.'))
        failed_id = failed['inspection_id']
        self.assertEqual(
            (failed['is_fail'], failed['is_pass'], failed['is_rectified'],
             failed['rectified_at']),
            (True, False, False, None))
        rectified = store.rectify_inspection(
            TENANT_A, failed_id, actor='synthetic-rectifier',
            at=T0 + timedelta(minutes=45))
        self.assertEqual(
            (rectified['result'], rectified['is_rectified'],
             rectified['is_fail'], rectified['is_pass'],
             rectified['rectified_at'], rectified['result_changed_at'],
             rectified['updated_at'], rectified['updated_by'],
             rectified['revision']),
            ('rectified', True, False, False,
             iso(T0 + timedelta(minutes=45)),
             iso(T0 + timedelta(minutes=45)),
             iso(T0 + timedelta(minutes=45)), 'synthetic-rectifier', 2))
        after_rectified = store.get_inspection(TENANT_A, failed_id)
        count_after = len(store.list_events(TENANT_A))
        for target in ('pass', 'fail', 'rectified'):
            self.assert_safe_error(
                lambda value=target: store.update_result(
                    TENANT_A, failed_id, value),
                lr.LoadRestraintStateError, status=409)
        self.assertEqual(
            store.get_inspection(TENANT_A, failed_id), after_rectified)
        self.assertEqual(len(store.list_events(TENANT_A)), count_after)
        events = store.list_events(TENANT_A, inspection_id=failed_id)
        self.assertEqual(
            [item['action'] for item in events], ['created', 'result_changed'])
        self.assertEqual(events[1]['detail'], {
            'from_result': 'fail', 'to_result': 'rectified', 'revision': 2})
        self.assertEqual(events[1]['actor'], 'synthetic-rectifier')
        self.assertEqual(
            events[1]['at'], iso(T0 + timedelta(minutes=45)))
        self.assertEqual(
            store.list_events(TENANT_A, action='result_changed')[0]['detail'],
            {'from_result': 'fail', 'to_result': 'rectified', 'revision': 2})
        for bad_result in (None, '', 'Rectified', 'open', 123):
            self.assert_safe_error(
                lambda value=bad_result: store.update_result(
                    TENANT_A, failed_id, value),
                lr.LoadRestraintValidationError, status=422)
        self.assert_safe_error(
            lambda: store.update_result(
                TENANT_A, 'lri_' + 'f' * 24, 'rectified'),
            lr.LoadRestraintNotFoundError, status=404)
        self.assert_safe_error(
            lambda: store.rectify_inspection(TENANT_A, failed_id,
                                             at=T0 + timedelta(hours=1)),
            lr.LoadRestraintStateError, status=409)

    def test_reinspection_linkage_validation_and_tenant_scoping(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        failed = store.create_inspection(TENANT_A, **valid_args(
            result='fail', defect_notes='Synthetic failed original.'))
        failed_id = failed['inspection_id']
        reinspection = store.create_inspection(TENANT_A, **valid_args(
            load_label='Synthetic Load 001', result='pass',
            re_inspection_of=failed_id, actor='synthetic-reinspector',
            at=T0 + timedelta(minutes=20)))
        self.assertEqual(
            (reinspection['re_inspection_of'], reinspection['is_re_inspection'],
             reinspection['result'], reinspection['revision']),
            (failed_id, True, 'pass', 1))
        linked = store.list_reinspections(TENANT_A, failed_id)
        self.assertEqual([item['inspection_id'] for item in linked],
                         [reinspection['inspection_id']])
        self.assertEqual(store.list_reinspections(TENANT_B, failed_id), [])
        self.assertEqual(store.list_reinspections(
            TENANT_A, 'lri_' + 'e' * 24), [])
        self.assertEqual(
            store.list_events(
                TENANT_A,
                inspection_id=reinspection['inspection_id'])[0]['detail'][
                    're_inspection_of'],
            failed_id)

        passed = store.create_inspection(TENANT_A, **valid_args(
            load_label='Synthetic Load Passed', result='pass'))
        self.assert_safe_error(
            lambda: store.create_inspection(
                TENANT_A, **valid_args(
                    re_inspection_of=passed['inspection_id'])),
            lr.LoadRestraintStateError, status=409)
        self.assert_safe_error(
            lambda: store.create_inspection(
                TENANT_B, **valid_args(re_inspection_of=failed_id)),
            lr.LoadRestraintNotFoundError, status=404)
        self.assert_safe_error(
            lambda: store.create_inspection(
                TENANT_A, **valid_args(
                    re_inspection_of='lri_' + 'd' * 24)),
            lr.LoadRestraintNotFoundError, status=404)

        store.rectify_inspection(TENANT_A, failed_id,
                                 at=T0 + timedelta(minutes=30))
        self.assertEqual(
            [item['inspection_id'] for item in
             store.list_reinspections(TENANT_A, failed_id)],
            [reinspection['inspection_id']])
        self.assert_safe_error(
            lambda: store.create_inspection(
                TENANT_A, **valid_args(
                    re_inspection_of=failed_id,
                    load_label='Synthetic Post-Rectify')),
            lr.LoadRestraintStateError, status=409)
        self.assertEqual(store.list_inspections(TENANT_A)['count'], 3)
        self.assertEqual(store.list_inspections(TENANT_B)['count'], 0)


class QueryAndIsolationTests(LoadRestraintBase):
    def test_listing_filters_order_pagination_aliases_and_tenant_isolation(self):
        clock = FakeClock([T0])
        fixed_id_c = 'lri_' + 'c' * 24
        ids = DeterministicIds([FIXED_ID_A, FIXED_ID_B, fixed_id_c,
                                FIXED_ID_B, fixed_id_c])
        store = self.make_store(now=clock, id_generator=ids)
        a = store.create_inspection(TENANT_A, **valid_args(
            vehicle_label='Synthetic Vehicle A', load_label='Synthetic Load A',
            checker_label='Synthetic Checker A', result='pass',
            at=T0 + timedelta(minutes=1)))
        b = store.create_inspection(TENANT_A, **valid_args(
            vehicle_label='Synthetic Vehicle B', load_label='Synthetic Load B',
            restraint_method_label='Chain Method B',
            checker_label='Synthetic Checker B', result='fail',
            defect_notes='Synthetic defect B.', at=T0 + timedelta(minutes=2)))
        b_re = store.create_inspection(TENANT_A, **valid_args(
            vehicle_label='Synthetic Vehicle B', load_label='Synthetic Load B',
            restraint_method_label='Chain Method B',
            checker_label='Synthetic Checker A', result='pass',
            re_inspection_of=b['inspection_id'],
            at=T0 + timedelta(minutes=3)))
        self.assertEqual(
            (a['inspection_id'], b['inspection_id'],
             b_re['inspection_id']),
            (FIXED_ID_A, FIXED_ID_B, fixed_id_c))
        self.assertEqual(
            [item['inspection_id'] for item in
             store.list_inspections(TENANT_A)['items']],
            [b_re['inspection_id'], b['inspection_id'], a['inspection_id']])
        self.assertEqual(store.list_inspections(TENANT_A)['count'], 3)
        self.assertEqual(
            store.list_inspections(TENANT_A, result='fail')['items'],
            [b])
        self.assertEqual(
            {item['inspection_id'] for item in store.list_inspections(
                TENANT_A, result='pass')['items']},
            {a['inspection_id'], b_re['inspection_id']})
        self.assertEqual(
            store.list_inspections(TENANT_A, result='rectified')['count'], 0)
        self.assertEqual(
            store.list_inspections(
                TENANT_A, vehicle_label='  synthetic vehicle b  ')['count'], 2)
        self.assertEqual(
            store.list_inspections(
                TENANT_A, load_label='Synthetic Load A')['items'], [a])
        self.assertEqual(
            store.list_inspections(
                TENANT_A, restraint_method_label='chain method b')['count'],
            2)
        self.assertEqual(
            store.list_inspections(
                TENANT_A, checker_label='Synthetic Checker A')['count'], 2)
        self.assertEqual(
            store.list_inspections(
                TENANT_A, re_inspection_of=b['inspection_id'])['items'],
            [b_re])
        page = store.list_inspections(TENANT_A, limit=1, offset=1)
        self.assertEqual(page, {'items': [b], 'count': 1})
        self.assertEqual(
            store.list_inspections(TENANT_A, limit=1, offset=5),
            {'items': [], 'count': 0})

        # Same explicit ID and labels in another tenant stay independent.
        other = store.create_inspection(TENANT_B, **valid_args(
            vehicle_label='Synthetic Vehicle A', load_label='Synthetic Load A',
            checker_label='Synthetic Checker A', result='pass',
            at=T0 + timedelta(minutes=4)))
        self.assertEqual(other['inspection_id'], FIXED_ID_B)
        self.assertEqual(other['inspection_id'], b['inspection_id'])
        self.assertEqual(other['tenant_id'], TENANT_B)
        store.update_result(TENANT_A, b['inspection_id'], 'rectified',
                            at=T0 + timedelta(minutes=5))
        self.assertEqual(store.get_inspection(
            TENANT_A, b['inspection_id'])['result'], 'rectified')
        self.assertEqual(store.get_inspection(
            TENANT_B, b['inspection_id']), other)
        self.assertEqual(store.list_inspections(TENANT_A)['count'], 3)
        self.assertEqual(store.list_inspections(TENANT_B)['count'], 1)
        self.assertEqual(len(store.list_events(TENANT_A)), 4)
        self.assertEqual(len(store.list_events(TENANT_B)), 1)
        self.assertIsNone(store.get_inspection(TENANT_A, 'lri_' + 'f' * 24))
        self.assert_safe_error(
            lambda: store.update_result(
                TENANT_B, 'lri_' + 'f' * 24, 'rectified'),
            lr.LoadRestraintNotFoundError, status=404)
        self.assert_safe_error(
            lambda: store.rectify_inspection(TENANT_B, b['inspection_id']),
            lr.LoadRestraintStateError, status=409)
        self.assertEqual(store.list_inspections('ten_a390_unknown')['count'], 0)
        self.assertEqual(store.list_events('ten_a390_unknown'), [])
        self.assertEqual(store.list_reinspections(
            'ten_a390_unknown', b['inspection_id']), [])
        for kwargs in (
                {'result': 'loaded'}, {'limit': 0}, {'limit': True},
                {'offset': -1}, {'vehicle_label': SECRET_ASSIGNMENT},
                {'load_label': ''}, {'restraint_method_label': 'x\n'},
                {'checker_label': EMAIL_FIXTURE},
                {'re_inspection_of': 'bad-id'}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_inspections(
                    TENANT_A, **values),
                lr.LoadRestraintValidationError, status=422)
        for kwargs in (
                {'limit': 0}, {'offset': -1}, {'inspection_id': 'bad-id'},
                {'action': 'deleted'}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_events(TENANT_A, **values),
                lr.LoadRestraintValidationError, status=422)
        history = store.list_events(TENANT_A)
        self.assertEqual(store.list_history(TENANT_A), history)
        self.assertEqual(store.list_audit(TENANT_A), history)


class PersistenceTriggersTests(LoadRestraintBase):
    def test_persistence_private_triggers_schema_hygiene_and_ast_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'nested' / 'load-restraint'
            path = private_dir / 'load_restraint.sqlite3'
            with lr.PilotLoadRestraintRegistry(
                    path, now=FakeClock([T0]),
                    id_generator=DeterministicIds()) as store:
                created = store.create_inspection(
                    TENANT_A, **valid_args(
                        result='fail', defect_notes='Synthetic defect note.',
                        actor=SECRET_ASSIGNMENT))
                self.assertEqual(created['created_by'], lr.REDACTED)
                rectified = store.rectify_inspection(
                    TENANT_A, created['inspection_id'],
                    actor='synthetic-rectifier',
                    at=T0 + timedelta(minutes=10))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(private_dir.stat().st_mode & 0o777, 0o700)
            raw_bytes = path.read_bytes()
            self.assertNotIn(SECRET_MARKER.encode('ascii'), raw_bytes)
            self.assertNotIn(SECRET_ASSIGNMENT.encode('ascii'), raw_bytes)
            self.assertNotIn(EMAIL_FIXTURE.encode('ascii'), raw_bytes)
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%'")}
                self.assertEqual(tables, {
                    'pilot_load_restraint_inspections',
                    'pilot_load_restraint_events'})
                columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_load_restraint_inspections)')}
                event_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_load_restraint_events)')}
                self.assertTrue({
                    'tenant_id', 'inspection_id', 'vehicle_label',
                    'load_label', 'restraint_method_label', 'checker_label',
                    'result', 'defect_notes', 're_inspection_of',
                    'created_at', 'created_by', 'updated_at', 'updated_by',
                    'result_changed_at', 'rectified_at',
                    'revision'} <= columns)
                self.assertTrue({
                    'event_id', 'tenant_id', 'inspection_id', 'action',
                    'actor', 'at', 'detail'} <= event_columns)
                for forbidden in (
                        'price', 'cost', 'currency', 'customer', 'email',
                        'phone', 'contact', 'address', 'licence',
                        'license', 'recipient', 'message', 'tracking_url',
                        'gps', 'telematics', 'secret', 'token', 'password'):
                    self.assertNotIn(forbidden, columns)
                    self.assertNotIn(forbidden, event_columns)
            reopened = lr.PilotLoadRestraintRegistry(
                path, now=FakeClock([T0]))
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_inspection(
                TENANT_A, created['inspection_id']), rectified)
            history = reopened.list_events(TENANT_A)
            self.assertEqual(
                [item['action'] for item in history],
                ['created', 'result_changed'])
            self.assertEqual(history[0]['actor'], lr.REDACTED)
            self.assertEqual(reopened.list_history(TENANT_A), history)
            self.assertEqual(reopened.list_audit(TENANT_A), history)
            self.assertNotIn(SECRET_MARKER, json.dumps(
                [rectified, history], sort_keys=True, default=str))
            tamper = [
                ('DELETE FROM pilot_load_restraint_inspections '
                 'WHERE tenant_id=?', (TENANT_A,)),
                ('UPDATE pilot_load_restraint_inspections '
                 'SET vehicle_label=? WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_load_restraint_inspections '
                 'SET defect_notes=? WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_load_restraint_inspections SET result=?, '
                 'revision=revision+1 WHERE tenant_id=?', ('fail', TENANT_A)),
                ('UPDATE pilot_load_restraint_inspections SET result=?, '
                 'revision=revision+1 WHERE tenant_id=?', ('pass', TENANT_A)),
                ('UPDATE pilot_load_restraint_inspections SET result=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('rectified', TENANT_A)),
                ('UPDATE pilot_load_restraint_events SET actor=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('DELETE FROM pilot_load_restraint_events WHERE tenant_id=?',
                 (TENANT_A,)),
            ]
            with sqlite3.connect(path) as db:
                for sql, params in tamper:
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(sql, params)
                db.rollback()
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_load_restraint_inspections '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 1)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_load_restraint_events '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 2)
                row = db.execute(
                    'SELECT result, vehicle_label, defect_notes, revision '
                    'FROM pilot_load_restraint_inspections '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()
                self.assertEqual(
                    tuple(row), ('rectified', 'Synthetic Vehicle 001',
                                 'Synthetic defect note.', 2))
            self.assertEqual(reopened.get_inspection(
                TENANT_A, created['inspection_id']), rectified)

        source = Path(lr.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0]
                                for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertLessEqual(imported, {
            '__future__', 'datetime', 'json', 'math', 'os', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth'})
        for forbidden in ('urllib', 'requests', 'socket', 'httpx', 'aiohttp'):
            self.assertNotIn(forbidden, source)
        self.assertEqual(lr.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(lr.INITIAL_RESULTS, ('pass', 'fail'))
        self.assertEqual(lr.LEGAL_TRANSITIONS,
                         {'pass': (), 'fail': ('rectified',),
                          'rectified': ()})
        self.assertIs(lr.PilotLoadRestraintRegistry,
                      lr.PilotLoadRestraintInspectionRegistry)
        self.assertIs(lr.PilotLoadRestraintRegistry,
                      lr.LoadRestraintRegistry)
        self.assertIs(lr.PilotLoadRestraintRegistry,
                      lr.LoadRestraintInspectionRegistry)


class ClockQuotaStorageTests(LoadRestraintBase):
    def test_clock_forms_explicit_at_quota_generator_paths_and_closed(self):
        for clock_value, label in (
                (T0, 'datetime'), (T0.timestamp(), 'epoch'),
                ('2026-12-22T00:00:00Z', 'iso')):
            store = lr.PilotLoadRestraintRegistry(
                ':memory:', now=FakeClock([clock_value]),
                id_generator=DeterministicIds())
            self.addCleanup(store.close)
            record = store.create_inspection(TENANT_A, **valid_args())
            self.assertEqual(record['created_at'], iso(T0), label)
            self.assertEqual(record['updated_at'], iso(T0), label)
            self.assertEqual(record['result_changed_at'], iso(T0), label)
            self.assertEqual(store.list_events(TENANT_A)[0]['at'], iso(T0))
        explicit_tz = timezone(timedelta(hours=8))
        explicit = datetime(2026, 12, 22, 8, 0, 0, tzinfo=explicit_tz)
        for at_value in (explicit, explicit.isoformat(), explicit.timestamp()):
            store = self.make_store(now=lambda: (_ for _ in ()).throw(
                RuntimeError('bad clock')))
            record = store.create_inspection(
                TENANT_A, **valid_args(result='fail', at=at_value))
            self.assertEqual(record['created_at'], iso(T0))
            self.assertEqual(record['result_changed_at'], iso(T0))
            rectified = store.update_result(
                TENANT_A, record['inspection_id'], 'rectified', at=at_value)
            self.assertEqual(rectified['rectified_at'], iso(T0))
            self.assertEqual(store.get_inspection(
                TENANT_A, record['inspection_id']), rectified)
        for bad_value in (None, True, 'not-a-time', math.nan, math.inf,
                          T0.replace(tzinfo=None)):
            store = lr.PilotLoadRestraintRegistry(
                ':memory:', now=FakeClock([bad_value]))
            self.addCleanup(store.close)
            self.assert_safe_error(
                lambda s=store: s.create_inspection(
                    TENANT_A, **valid_args()),
                lr.LoadRestraintValidationError, status=422)
            record = store.create_inspection(
                TENANT_A, **valid_args(at=T0))
            self.assertEqual(record['created_at'], iso(T0))
            self.assert_safe_error(
                lambda s=store: s.update_result(
                    TENANT_A, record['inspection_id'], 'rectified'),
                lr.LoadRestraintValidationError, status=422)
        raising = lr.PilotLoadRestraintRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(RuntimeError('bad')))
        self.addCleanup(raising.close)
        self.assert_safe_error(
            lambda: raising.create_inspection(TENANT_A, **valid_args()),
            lr.LoadRestraintValidationError, status=422)
        self.assertEqual(raising.list_inspections(TENANT_A)['count'], 0)
        for bad_at in (None, True, 'not-a-time', T0.replace(tzinfo=None)):
            if bad_at is None:
                continue
            self.assert_safe_error(
                lambda value=bad_at: raising.create_inspection(
                    TENANT_A, **valid_args(at=value)),
                lr.LoadRestraintValidationError, status=422)

        limited = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds(),
            max_inspections_per_tenant=2)
        first = limited.create_inspection(
            TENANT_A, **valid_args(load_label='Synthetic Load One'))
        second = limited.create_inspection(
            TENANT_A, **valid_args(load_label='Synthetic Load Two'))
        events_before = limited.list_events(TENANT_A)
        self.assert_safe_error(
            lambda: limited.create_inspection(
                TENANT_A, **valid_args(load_label='Synthetic Load Three')),
            lr.LoadRestraintLimitError, status=409)
        self.assertEqual(
            limited.list_inspections(TENANT_A)['count'], 2)
        self.assertEqual(limited.list_events(TENANT_A), events_before)
        self.assertEqual(limited.get_inspection(
            TENANT_A, first['inspection_id']), first)
        self.assertEqual(limited.get_inspection(
            TENANT_A, second['inspection_id']), second)
        b_first = limited.create_inspection(TENANT_B, **valid_args())
        self.assertEqual(
            (b_first['tenant_id'], b_first['result']), (TENANT_B, 'pass'))

        duplicate_store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        dup_first = duplicate_store.create_inspection(
            TENANT_A, **valid_args())
        self.assert_safe_error(
            lambda: duplicate_store.create_inspection(
                TENANT_A, **valid_args(),
                inspection_id=dup_first['inspection_id']),
            lr.LoadRestraintConflictError, status=409)
        self.assertEqual(
            duplicate_store.list_inspections(TENANT_A)['count'], 1)

        bad_gen = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: (
                _ for _ in ()).throw(RuntimeError('x')))
        self.assert_safe_error(
            lambda: bad_gen.create_inspection(TENANT_A, **valid_args()),
            lr.LoadRestraintValidationError, status=422)
        self.assertEqual(bad_gen.list_inspections(TENANT_A)['count'], 0)
        wrong_prefix = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: 'wrong_' + 'b' * 24)
        self.assert_safe_error(
            lambda: wrong_prefix.create_inspection(TENANT_A, **valid_args()),
            lr.LoadRestraintValidationError, status=422)
        self.assertEqual(wrong_prefix.list_inspections(TENANT_A)['count'], 0)
        collision = self.make_store(
            now=FakeClock([T0]),
            id_generator=DeterministicIds([FIXED_ID_A, FIXED_ID_A, FIXED_ID_B]))
        first_collision = collision.create_inspection(
            TENANT_A, **valid_args())
        self.assertEqual(first_collision['inspection_id'], FIXED_ID_A)
        second_collision = collision.create_inspection(
            TENANT_A, **valid_args(load_label='Synthetic Load Collision'))
        self.assertEqual(second_collision['inspection_id'], FIXED_ID_B)
        always_duplicate = self.make_store(
            now=FakeClock([T0]), id_generator=lambda prefix: FIXED_ID_A)
        self.assertEqual(always_duplicate.create_inspection(
            TENANT_A, **valid_args())['inspection_id'], FIXED_ID_A)
        self.assert_safe_error(
            lambda: always_duplicate.create_inspection(
                TENANT_A, **valid_args(load_label='Synthetic Duplicate')),
            lr.LoadRestraintStorageError, status=503)
        self.assertEqual(
            always_duplicate.list_inspections(TENANT_A)['count'], 1)

        closed = self.make_store(now=FakeClock([T0]))
        closed.close()
        closed.close()
        for operation in (
                lambda: closed.create_inspection(TENANT_A, **valid_args()),
                lambda: closed.get_inspection(TENANT_A, FIXED_ID_A),
                lambda: closed.list_inspections(TENANT_A),
                lambda: closed.list_reinspections(TENANT_A, FIXED_ID_A),
                lambda: closed.update_result(
                    TENANT_A, FIXED_ID_A, 'rectified'),
                lambda: closed.rectify_inspection(TENANT_A, FIXED_ID_A),
                lambda: closed.list_events(TENANT_A)):
            self.assert_safe_error(operation, lr.LoadRestraintStorageError,
                                   status=503)
        for kwargs in ({'now': 'x'}, {'id_generator': 'x'},
                       {'max_inspections_per_tenant': 0},
                       {'max_inspections_per_tenant': True},
                       {'max_inspections_per_tenant':
                        lr.HARD_MAX_INSPECTIONS_PER_TENANT + 1}):
            self.assert_safe_error(
                lambda values=kwargs: lr.PilotLoadRestraintRegistry(
                    ':memory:', **values), lr.LoadRestraintError)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            symlink = root / 'lr-link'
            target = root / 'target'
            target.write_text('synthetic', encoding='utf-8')
            symlink.symlink_to(target)
            blocker = root / 'not-dir'
            blocker.write_text('synthetic', encoding='utf-8')
            for bad_path in ('', root, symlink, blocker / 'lr.sqlite3'):
                self.assert_safe_error(
                    lambda value=bad_path: lr.PilotLoadRestraintRegistry(
                        value, now=FakeClock([T0])),
                    lr.LoadRestraintStorageError, status=503)


if __name__ == '__main__':
    unittest.main()
