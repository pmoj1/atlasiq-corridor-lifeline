"""A463 deterministic synthetic tests for tenant pilot runbook registry.

No real procedures, SOPs, operational instructions, safety advice, customers,
contacts, secrets, network, provider, deployment or email calls are involved.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_runbook_registry as rb

T0 = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
SECRET_MARKER = 'SYNTHETIC-A463-SECRET-MARKER-2ac9'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic-procedure'

PUBLIC_KEYS = {
    'runbook_id', 'tenant_id', 'runbook_label', 'category_label', 'steps',
    'status', 'is_draft', 'is_approved', 'is_archived', 'version',
    'step_count', 'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'approved_at', 'approved_by', 'archived_at',
    'archived_by', 'record_source', 'labels_only',
    'real_procedure_claimed', 'operational_instruction_claimed',
    'safety_compliance_claimed', 'customer_data_stored', 'external_calls',
    'notice',
}
REVISION_KEYS = {
    'history_id', 'tenant_id', 'runbook_id', 'version', 'action',
    'runbook_label', 'category_label', 'steps', 'status', 'actor', 'at',
    'record_source', 'labels_only',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'runbook_id', 'action', 'actor', 'at',
    'detail',
}
LIST_KEYS = {'items', 'count', 'total'}
SEARCH_KEYS = {'items', 'count', 'total', 'query', 'category_label', 'status'}
EVENT_LIST_KEYS = {'items', 'count'}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


def fixed_id(token='a', number=0):
    return 'rbk_' + (token * 24)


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

    def __call__(self, prefix):
        if self._values is not None and self._index < len(self._values):
            value = self._values[self._index]
            self._index += 1
            assert value.startswith(prefix)
            return value
        value = prefix + format(self._index, '024x')
        self._index += 1
        return value


def valid_args(**overrides):
    value = {
        'runbook_label': '  Synthetic Opening Runbook  ',
        'category_label': '  Synthetic Operations  ',
        'steps': [
            '  Synthetic Step One: Verify label  ',
            'Synthetic Step Two: Confirm synthetic fixture',
            'Synthetic Step Three: Record synthetic note',
        ],
        'actor': '  synthetic-author  ',
    }
    value.update(overrides)
    return value


class RunbookBase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock([T0]))
        store = rb.PilotRunbookRegistry(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store

    def create(self, store, tenant=TENANT_A, **kwargs):
        kwargs.setdefault('at', T0)
        args = valid_args()
        args.update(kwargs)
        return store.create_runbook(tenant, **args)

    def assert_safe_error(self, operation, error_type=rb.RunbookError,
                          *, status=None):
        with self.assertRaises(error_type) as caught:
            operation()
        error = caught.exception
        if status is not None:
            self.assertEqual(error.status, status)
        for marker in (SECRET_MARKER, SECRET_ASSIGNMENT, EMAIL_FIXTURE,
                       PHONE_FIXTURE, URL_FIXTURE):
            self.assertNotIn(marker, str(error))
        return error


class ConstructorStorageTests(RunbookBase):
    def test_constants_aliases_constructor_private_storage_reopen_and_schema(self):
        self.assertEqual(rb.RUNBOOKS_TABLE, 'pilot_runbooks')
        self.assertEqual(rb.REVISIONS_TABLE, 'pilot_runbook_revisions')
        self.assertEqual(rb.EVENTS_TABLE, 'pilot_runbook_events')
        self.assertEqual(rb.RUNBOOK_ID_PREFIX, 'rbk_')
        self.assertEqual(rb.RUNBOOK_ID_PATTERN, r'^rbk_[0-9a-f]{24}$')
        self.assertEqual(rb.STATUSES, ('draft', 'approved', 'archived'))
        self.assertEqual(rb.LEGAL_TRANSITIONS, {
            'draft': ('approved', 'archived'),
            'approved': ('archived',), 'archived': ()})
        self.assertEqual(rb.EVENT_ACTIONS,
                         ('created', 'revised', 'approved', 'archived'))
        self.assertEqual(rb.REVISION_ACTIONS, ('created', 'revised'))
        self.assertEqual(rb.DEFAULT_MAX_RUNBOOKS_PER_TENANT, 1000)
        self.assertEqual(rb.HARD_MAX_RUNBOOKS_PER_TENANT, 5000)
        self.assertEqual(rb.MAX_STEPS_PER_RUNBOOK, 100)
        self.assertEqual(rb.MAX_LABEL_CHARS, 160)
        self.assertIn('not a real procedure', rb.RUNBOOK_NOTICE.lower())
        self.assertIs(rb.PilotRunbookRegistry, rb.PilotRunbookStore)
        self.assertIs(rb.PilotRunbookRegistry, rb.RunbookRegistry)
        self.assertIs(rb.PilotRunbookRegistry, rb.RunbookStore)
        for bad_now in (42, 'clock', []):
            self.assert_safe_error(
                lambda value=bad_now: rb.PilotRunbookRegistry(
                    ':memory:', now=value),
                rb.RunbookValidationError, status=422)
        for bad_gen in (42, 'ids', []):
            self.assert_safe_error(
                lambda value=bad_gen: rb.PilotRunbookRegistry(
                    ':memory:', id_generator=value),
                rb.RunbookValidationError, status=422)
        for bad_cap in (0, -1, True, None, 1.5, '2',
                        rb.HARD_MAX_RUNBOOKS_PER_TENANT + 1):
            self.assert_safe_error(
                lambda value=bad_cap: rb.PilotRunbookRegistry(
                    ':memory:', max_runbooks_per_tenant=value),
                rb.RunbookValidationError, status=422)

        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'nested' / 'runbooks'
            path = private_dir / 'runbooks.sqlite3'
            with rb.PilotRunbookRegistry(
                    path, now=FakeClock([T0])) as store:
                created = self.create(
                    store, runbook_id='rbk_' + 'a' * 24,
                    actor=SECRET_ASSIGNMENT)
                revised = store.revise_runbook(
                    TENANT_A, created['runbook_id'],
                    steps=['Synthetic Revised Step One',
                           'Synthetic Revised Step Two'],
                    at=T0 + SECOND)
                store.approve_runbook(
                    TENANT_A, created['runbook_id'],
                    actor='synthetic-approver', at=T0 + 2 * SECOND)
                store.archive_runbook(
                    TENANT_A, created['runbook_id'],
                    actor='synthetic-archiver', at=T0 + 3 * SECOND)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(private_dir.stat().st_mode & 0o777, 0o700)
            raw_bytes = path.read_bytes()
            self.assertNotIn(SECRET_MARKER.encode(), raw_bytes)
            self.assertNotIn(SECRET_ASSIGNMENT.encode(), raw_bytes)
            self.assertNotIn(EMAIL_FIXTURE.encode(), raw_bytes)
            self.assertNotIn(PHONE_FIXTURE.encode(), raw_bytes)
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%'")}
                self.assertEqual(tables, {
                    'pilot_runbooks', 'pilot_runbook_revisions',
                    'pilot_runbook_events'})
                columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_runbooks)')}
                revision_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_runbook_revisions)')}
                event_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_runbook_events)')}
                self.assertEqual(columns, {
                    'tenant_id', 'runbook_id', 'runbook_label', 'runbook_key',
                    'category_label', 'category_key', 'steps', 'status',
                    'version', 'created_at', 'created_by', 'updated_at',
                    'updated_by', 'status_changed_at', 'approved_at',
                    'approved_by', 'archived_at', 'archived_by'})
                self.assertTrue({
                    'history_id', 'tenant_id', 'runbook_id', 'version',
                    'action', 'runbook_label', 'category_label', 'steps',
                    'status', 'actor', 'at'} <= revision_columns)
                self.assertTrue({
                    'event_id', 'tenant_id', 'runbook_id', 'action', 'actor',
                    'at', 'detail'} <= event_columns)
                for forbidden in (
                        'customer', 'contact', 'email', 'phone', 'address',
                        'licence', 'license', 'price', 'cost', 'currency',
                        'secret', 'token', 'password', 'body', 'attachment',
                        'notes', 'note', 'url', 'source_url', 'body_text',
                        'procedure_body', 'sop_body'):
                    self.assertNotIn(forbidden, columns)
                    self.assertNotIn(forbidden, revision_columns)
                    self.assertNotIn(forbidden, event_columns)
            reopened = rb.PilotRunbookRegistry(
                path, now=FakeClock([T0 + 4 * SECOND]))
            self.addCleanup(reopened.close)
            final = reopened.get_runbook(TENANT_A, created['runbook_id'])
            self.assertEqual(final['status'], 'archived')
            self.assertEqual(final['version'], 2)
            self.assertEqual(final['steps'], [
                'Synthetic Revised Step One', 'Synthetic Revised Step Two'])
            self.assertEqual(final['created_by'], rb.REDACTED)
            self.assertEqual(reopened.list_events(
                TENANT_A, runbook_id=created['runbook_id'])['count'], 4)
            self.assertEqual(reopened.list_revisions(
                TENANT_A, created['runbook_id'])['total'], 2)
            self.assertEqual(iso(T0 + 3 * SECOND),
                             final['archived_at'])

        closed = self.make_store()
        closed.close()
        closed.close()
        for operation in (
                lambda: closed.create_runbook(TENANT_A, **valid_args()),
                lambda: closed.revise_runbook(
                    TENANT_A, 'rbk_' + 'a' * 24, runbook_label='x'),
                lambda: closed.set_status(
                    TENANT_A, 'rbk_' + 'a' * 24, 'approved'),
                lambda: closed.approve_runbook(TENANT_A, 'rbk_' + 'a' * 24),
                lambda: closed.archive_runbook(TENANT_A, 'rbk_' + 'a' * 24),
                lambda: closed.get_runbook(TENANT_A, 'rbk_' + 'a' * 24),
                lambda: closed.list_runbooks(TENANT_A),
                lambda: closed.search_runbooks(TENANT_A, query='x'),
                lambda: closed.list_revisions(TENANT_A),
                lambda: closed.get_revision(TENANT_A, 1),
                lambda: closed.list_events(TENANT_A)):
            self.assert_safe_error(operation, rb.RunbookStorageError,
                                   status=503)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / 'target'
            target.write_text('synthetic', encoding='utf-8')
            symlink = root / 'link'
            symlink.symlink_to(target)
            blocker = root / 'blocker'
            blocker.write_text('synthetic', encoding='utf-8')
            for bad_path in ('', root, symlink, blocker / 'runbook.sqlite3'):
                self.assert_safe_error(
                    lambda value=bad_path: rb.PilotRunbookRegistry(
                        value, now=FakeClock([T0])),
                    rb.RunbookStorageError, status=503)


class CreateValidationTests(RunbookBase):
    def test_create_exact_fields_steps_order_ids_honesty_validation_cap_and_conflict(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        created = store.create_runbook(TENANT_A, **valid_args())
        self.assertEqual(set(created), PUBLIC_KEYS)
        self.assertEqual(created['runbook_id'], 'rbk_' + '0' * 24)
        self.assertEqual(
            (created['tenant_id'], created['runbook_label'],
             created['category_label'], created['steps'],
             created['status'], created['is_draft'], created['is_approved'],
             created['is_archived'], created['version'],
             created['step_count'], created['created_at'],
             created['created_by'], created['updated_at'],
             created['updated_by'], created['status_changed_at'],
             created['approved_at'], created['approved_by'],
             created['archived_at'], created['archived_by'],
             created['record_source'], created['labels_only'],
             created['real_procedure_claimed'],
             created['operational_instruction_claimed'],
             created['safety_compliance_claimed'],
             created['customer_data_stored'], created['external_calls']),
            (TENANT_A, 'Synthetic Opening Runbook',
             'Synthetic Operations',
             ['Synthetic Step One: Verify label',
              'Synthetic Step Two: Confirm synthetic fixture',
              'Synthetic Step Three: Record synthetic note'],
             'draft', True, False, False, 1, 3, iso(T0),
             'synthetic-author', iso(T0), 'synthetic-author', iso(T0),
             None, None, None, None, 'caller_supplied_synthetic', True,
             False, False, False, False, 0))
        self.assertIn('not a real procedure', created['notice'].lower())
        self.assertIn('synthetic', created['notice'].lower())
        self.assertEqual(store.get_runbook(
            TENANT_A, created['runbook_id']), created)
        revisions = store.list_revisions(TENANT_A)
        self.assertEqual(set(revisions), LIST_KEYS)
        self.assertEqual(revisions['total'], 1)
        revision = revisions['items'][0]
        self.assertEqual(set(revision), REVISION_KEYS)
        self.assertEqual(
            (revision['history_id'], revision['tenant_id'],
             revision['runbook_id'], revision['version'],
             revision['action'], revision['runbook_label'],
             revision['category_label'], revision['steps'],
             revision['status'], revision['actor'], revision['at'],
             revision['record_source'], revision['labels_only']),
            (1, TENANT_A, created['runbook_id'], 1, 'created',
             'Synthetic Opening Runbook', 'Synthetic Operations',
             created['steps'], 'draft', 'synthetic-author', iso(T0),
             'caller_supplied_synthetic', True))
        events = store.list_events(TENANT_A)
        self.assertEqual(set(events), EVENT_LIST_KEYS)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(
            (event['event_id'], event['tenant_id'], event['runbook_id'],
             event['action'], event['actor'], event['at'], event['detail']),
            (1, TENANT_A, created['runbook_id'], 'created',
             'synthetic-author', iso(T0), {
                 'version': 1, 'status': 'draft', 'step_count': 3,
                 'category_label': 'Synthetic Operations'}))

        second = store.create_runbook(
            TENANT_A, **valid_args(
                runbook_label='Synthetic Close Runbook',
                category_label='Synthetic Finance',
                steps=['Synthetic Step A', 'Synthetic Step B'],
                actor=SECRET_ASSIGNMENT, at=T0 + SECOND))
        self.assertEqual(all_trimmed(second), True)
        self.assertEqual(second['created_by'], rb.REDACTED)
        self.assertEqual(store.list_events(
            TENANT_A, runbook_id=second['runbook_id'])['items'][0]['actor'],
            rb.REDACTED)
        other = store.create_runbook(
            TENANT_B, **valid_args(
                runbook_label='Synthetic Opening Runbook',
                category_label='Synthetic Operations',
                steps=['Synthetic Step One: Verify label']),
            runbook_id=created['runbook_id'])
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(
            store.create_runbook(
                TENANT_B, **valid_args(
                    runbook_label='Synthetic Empty Steps', steps=()))
            ['steps'], [])
        self.assertEqual(
            store.create_runbook(
                TENANT_B, **valid_args(
                    runbook_label='Synthetic Max Steps',
                    steps=[f'Synthetic Step {n}' for n in range(100)]))
            ['step_count'], 100)

        # Validation and secret/PII/hygiene checks write nothing and never echo.
        before_count = len(store.list_revisions(TENANT_A)['items'])
        before_events = store.list_events(TENANT_A)['count']
        for tenant in ('', ' ten', 'ten ant', 123, None,
                       'x' * (rb.MAX_TENANT_ID_LENGTH + 1),
                       SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                       URL_FIXTURE):
            self.assert_safe_error(
                lambda value=tenant: store.create_runbook(
                    value, **valid_args()),
                rb.RunbookValidationError, status=422)
        for key in ('runbook_label', 'category_label'):
            for bad in (None, 123, '', '   ', 'bad\nlabel', 'bad\x00label',
                        'x' * (rb.MAX_LABEL_CHARS + 1),
                        SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                        URL_FIXTURE, '\ud800'):
                args = valid_args()
                args[key] = bad
                self.assert_safe_error(
                    lambda values=args: store.create_runbook(
                        TENANT_A, **values),
                    rb.RunbookValidationError, status=422)
        for bad_steps in (
                None, 'Synthetic not-a-list', {'step': 'x'},
                [123], ['   '], ['bad\nstep'], ['bad\x00step'],
                ['x' * (rb.MAX_LABEL_CHARS + 1)],
                [SECRET_ASSIGNMENT], [EMAIL_FIXTURE], [PHONE_FIXTURE],
                [URL_FIXTURE], ['\ud800'],
                ['Synthetic Step'] * (rb.MAX_STEPS_PER_RUNBOOK + 1)):
            self.assert_safe_error(
                lambda value=bad_steps: store.create_runbook(
                    TENANT_A, **valid_args(steps=value)),
                rb.RunbookValidationError, status=422)
        for bad_actor in (123, '', '   ', 'bad\nactor',
                          'a' * (rb.MAX_ACTOR_CHARS + 1)):
            self.assert_safe_error(
                lambda value=bad_actor: store.create_runbook(
                    TENANT_A, **valid_args(actor=value)),
                rb.RunbookValidationError, status=422)
        for bad_id in ('', 'rbk_1', 'RBK_' + 'a' * 24, 'x' * 30, 123, True):
            self.assert_safe_error(
                lambda value=bad_id: store.create_runbook(
                    TENANT_A, **valid_args(), runbook_id=value),
                rb.RunbookValidationError, status=422)
        for bad_at in (True, 'bad', '2026-12-22T00:00:00',
                       datetime(2026, 12, 22), math.nan, math.inf):
            self.assert_safe_error(
                lambda value=bad_at: store.create_runbook(
                    TENANT_A, **valid_args(), at=value),
                rb.RunbookValidationError, status=422)
        for extra in (
                {'customer': 'x'}, {'contact': 'x'},
                {'email': EMAIL_FIXTURE}, {'phone': PHONE_FIXTURE},
                {'price': 10}, {'cost': 1}, {'currency': 'AUD'},
                {'licence': 'x'}, {'secret': 'x'},
                {'body': 'procedure body'}, {'notes': 'free text'},
                {'url': URL_FIXTURE}):
            self.assert_safe_error(
                lambda values=extra: store.create_runbook(
                    TENANT_A, **{**valid_args(), **values}),
                rb.RunbookValidationError, status=422)
        self.assertEqual(len(store.list_revisions(TENANT_A)['items']),
                         before_count)
        self.assertEqual(store.list_events(TENANT_A)['count'], before_events)
        # Explicit id conflict in same tenant; same id legal in another tenant.
        fixed = 'rbk_' + 'f' * 24
        store.create_runbook(
            TENANT_A, **valid_args(runbook_label='Synthetic Fixed ID One'),
            runbook_id=fixed)
        self.assert_safe_error(
            lambda: store.create_runbook(
                TENANT_A, **valid_args(
                    runbook_label='Synthetic Fixed ID Duplicate'),
                runbook_id=fixed),
            rb.RunbookConflictError, status=409)
        self.assertEqual(store.get_runbook(
            TENANT_A, fixed)['runbook_label'], 'Synthetic Fixed ID One')
        self.assertEqual(store.list_events(
            TENANT_A, runbook_id=fixed)['count'], 1)
        # Per-tenant cap is atomic and independent per tenant.
        limited = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds(),
            max_runbooks_per_tenant=2)
        self.create(limited, runbook_label='Synthetic Cap One')
        self.create(limited, runbook_label='Synthetic Cap Two')
        events_before = limited.list_events(TENANT_A)['count']
        self.assert_safe_error(
            lambda: self.create(limited, runbook_label='Synthetic Cap Three'),
            rb.RunbookLimitError, status=409)
        self.assertEqual(limited.list_runbooks(TENANT_A)['total'], 2)
        self.assertEqual(limited.list_events(TENANT_A)['count'], events_before)
        self.assertEqual(
            limited.create_runbook(
                TENANT_B, **valid_args(
                    runbook_label='Synthetic Tenant B Cap'))['tenant_id'],
            TENANT_B)
        bad_gen = self.make_store(
            now=FakeClock([T0]), max_runbooks_per_tenant=5,
            id_generator=lambda prefix: (_ for _ in ()).throw(
                RuntimeError('gen failed ' + SECRET_MARKER)))
        self.assert_safe_error(
            lambda: self.create(bad_gen),
            rb.RunbookValidationError, status=422)
        self.assertEqual(bad_gen.list_runbooks(TENANT_A)['total'], 0)
        bad_gen2 = self.make_store(
            now=FakeClock([T0]), id_generator=lambda prefix: 'wrong_' + 'a' * 24)
        self.assert_safe_error(
            lambda: self.create(bad_gen2),
            rb.RunbookValidationError, status=422)
        exhausted = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: prefix + 'a' * 24)
        self.create(exhausted)
        self.assert_safe_error(
            lambda: self.create(exhausted, runbook_label='Synthetic Collision'),
            rb.RunbookStorageError, status=503)
        self.assertEqual(exhausted.list_runbooks(TENANT_A)['total'], 1)


def all_trimmed(record):
    return all(step == step.strip() and step for step in record['steps'])


class RevisionLifecycleTests(RunbookBase):
    def test_versions_append_only_history_and_draft_only_edits(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        created = store.create_runbook(TENANT_A, **valid_args())
        rid = created['runbook_id']
        revised = store.revise_runbook(
            TENANT_A, rid,
            runbook_label='  Synthetic Opening Runbook v2  ',
            category_label='  Synthetic Operations Revised  ',
            steps=['  Synthetic Revised Step B  ', 'Synthetic Revised Step A'],
            actor='synthetic-editor', at=T0 + SECOND)
        self.assertEqual(revised['version'], 2)
        self.assertEqual(revised['runbook_label'],
                         'Synthetic Opening Runbook v2')
        self.assertEqual(revised['category_label'],
                         'Synthetic Operations Revised')
        self.assertEqual(revised['steps'], [
            'Synthetic Revised Step B', 'Synthetic Revised Step A'])
        self.assertEqual(revised['created_at'], iso(T0))
        self.assertEqual(revised['updated_at'], iso(T0 + SECOND))
        self.assertEqual(revised['updated_by'], 'synthetic-editor')
        self.assertEqual(revised['status'], 'draft')
        revised3 = store.revise_runbook(
            TENANT_A, rid, category_label='Synthetic Operations Final',
            at=T0 + 2 * SECOND)
        self.assertEqual(revised3['version'], 3)
        self.assertEqual(revised3['steps'], revised['steps'])
        self.assertEqual(revised3['updated_by'], 'system')
        revisions = store.list_revisions(TENANT_A, rid)
        self.assertEqual(revisions['total'], 3)
        self.assertEqual(
            [(item['version'], item['action'], item['runbook_label'],
              item['category_label'], item['steps'], item['status'],
              item['actor'], item['at']) for item in revisions['items']],
            [(1, 'created', 'Synthetic Opening Runbook',
              'Synthetic Operations', created['steps'], 'draft',
              'synthetic-author', iso(T0)),
             (2, 'revised', 'Synthetic Opening Runbook v2',
              'Synthetic Operations Revised', revised['steps'], 'draft',
              'synthetic-editor', iso(T0 + SECOND)),
             (3, 'revised', 'Synthetic Opening Runbook v2',
              'Synthetic Operations Final', revised['steps'], 'draft',
              'system', iso(T0 + 2 * SECOND))])
        self.assertEqual(store.revision_history(TENANT_A, rid), revisions)
        self.assertEqual(store.get_revision(
            TENANT_A, revisions['items'][0]['history_id'])['version'], 1)
        self.assertIsNone(store.get_revision(TENANT_B,
                                             revisions['items'][0]['history_id']))
        self.assertIsNone(store.get_revision(TENANT_A, 999))
        events = store.list_events(TENANT_A, runbook_id=rid)
        self.assertEqual([item['action'] for item in events['items']],
                         ['created', 'revised', 'revised'])
        self.assertEqual(events['items'][2]['detail'], {
            'version': 3, 'status': 'draft', 'step_count': 2,
            'category_label': 'Synthetic Operations Final'})

        for kwargs in ({}, {'steps': None, 'runbook_label': None}):
            self.assert_safe_error(
                lambda values=kwargs: store.revise_runbook(
                    TENANT_A, rid, **values),
                rb.RunbookValidationError, status=422)
        self.assert_safe_error(
            lambda: store.revise_runbook(
                TENANT_A, rid, runbook_label='Synthetic Earlier',
                at=T0 + SECOND),
            rb.RunbookValidationError, status=422)
        self.assert_safe_error(
            lambda: store.revise_runbook(
                TENANT_B, rid, runbook_label='Synthetic Foreign'),
            rb.RunbookNotFoundError, status=404)
        self.assertEqual(store.get_runbook(TENANT_A, rid), revised3)
        # Approved/archived content is locked against revision.
        approved = store.approve_runbook(
            TENANT_A, rid, actor='synthetic-approver', at=T0 + 3 * SECOND)
        self.assertEqual((approved['status'], approved['version'],
                          approved['approved_at'], approved['approved_by']),
                         ('approved', 3, iso(T0 + 3 * SECOND),
                          'synthetic-approver'))
        self.assert_safe_error(
            lambda: store.revise_runbook(
                TENANT_A, rid, runbook_label='Synthetic Locked',
                at=T0 + 4 * SECOND),
            rb.RunbookStateError, status=409)
        self.assertEqual(store.list_revisions(TENANT_A, rid)['total'], 3)
        archived = store.archive_runbook(
            TENANT_A, rid, actor='synthetic-archiver',
            at=T0 + 4 * SECOND)
        self.assertEqual((archived['status'], archived['archived_at'],
                          archived['archived_by'], archived['approved_at']),
                         ('archived', iso(T0 + 4 * SECOND),
                          'synthetic-archiver', iso(T0 + 3 * SECOND)))
        self.assert_safe_error(
            lambda: store.revise_runbook(
                TENANT_A, rid, steps=['Synthetic After Archive'],
                at=T0 + 5 * SECOND),
            rb.RunbookStateError, status=409)
        self.assertEqual(store.list_revisions(TENANT_A, rid)['total'], 3)

    def test_lifecycle_transitions_idempotence_events_errors_and_direct_paths(self):
        store = self.make_store(now=FakeClock([T0]))
        first = self.create(store, runbook_label='Synthetic Lifecycle One')
        rid = first['runbook_id']
        draft_same = store.set_status(
            TENANT_A, rid, 'draft', actor='ignored', at=T0 + 10 * SECOND)
        self.assertEqual(draft_same, first)
        self.assertEqual(store.list_events(TENANT_A, runbook_id=rid)['count'], 1)
        approved = store.approve_runbook(
            TENANT_A, rid, actor='approver-one', at=T0 + SECOND)
        self.assertEqual((approved['status'], approved['version'],
                          approved['status_changed_at'], approved['updated_at'],
                          approved['updated_by'], approved['approved_at']),
                         ('approved', 1, iso(T0 + SECOND), iso(T0 + SECOND),
                          'approver-one', iso(T0 + SECOND)))
        events_before = store.list_events(TENANT_A, runbook_id=rid)
        replay = store.approve_runbook(
            TENANT_A, rid, actor='ignored', at=T0 + 5 * SECOND)
        self.assertEqual(replay, approved)
        self.assertEqual(store.list_events(TENANT_A, runbook_id=rid),
                         events_before)
        archived = store.archive_runbook(
            TENANT_A, rid, actor='archiver-one', at=T0 + 3 * SECOND)
        self.assertEqual((archived['status'], archived['archived_at'],
                          archived['archived_by'], archived['approved_at'],
                          archived['version']),
                         ('archived', iso(T0 + 3 * SECOND), 'archiver-one',
                          iso(T0 + SECOND), 1))
        replay_archive = store.archive_runbook(
            TENANT_A, rid, actor='ignored', at=T0 + 6 * SECOND)
        self.assertEqual(replay_archive, archived)
        for target in ('draft', 'approved'):
            self.assert_safe_error(
                lambda value=target: store.set_status(
                    TENANT_A, rid, value, at=T0 + 7 * SECOND),
                rb.RunbookStateError, status=409)
        self.assertEqual(store.list_events(
            TENANT_A, runbook_id=rid)['count'], 3)
        self.assertEqual(
            [item['action'] for item in store.list_events(
                TENANT_A, runbook_id=rid)['items']],
            ['created', 'approved', 'archived'])
        second = self.create(
            store, runbook_label='Synthetic Direct Archive', at=T0 + SECOND)
        direct = store.archive_runbook(
            TENANT_A, second['runbook_id'], actor='direct-archiver',
            at=T0 + 2 * SECOND)
        self.assertEqual((direct['status'], direct['approved_at'],
                          direct['archived_at']),
                         ('archived', None, iso(T0 + 2 * SECOND)))
        self.assert_safe_error(
            lambda: store.approve_runbook(
                TENANT_A, second['runbook_id'], at=T0 + 3 * SECOND),
            rb.RunbookStateError, status=409)
        self.assert_safe_error(
            lambda: store.approve_runbook(
                TENANT_A, 'rbk_' + 'f' * 24, at=T0 + 3 * SECOND),
            rb.RunbookNotFoundError, status=404)
        self.assert_safe_error(
            lambda: store.set_status(
                TENANT_A, rid, 'unknown', at=T0 + 3 * SECOND),
            rb.RunbookValidationError, status=422)
        third = self.create(
            store, runbook_label='Synthetic Bad Time', at=T0 + SECOND)
        self.assert_safe_error(
            lambda: store.approve_runbook(
                TENANT_A, third['runbook_id'], at=T0),
            rb.RunbookValidationError, status=422)
        self.assertEqual(store.get_runbook(
            TENANT_A, third['runbook_id'])['status'], 'draft')
        for extra in ({'customer': 'x'}, {'price': 1}):
            self.assert_safe_error(
                lambda values=extra: store.set_status(
                    TENANT_A, third['runbook_id'], 'approved', **values),
                rb.RunbookValidationError, status=422)
        # Tenant B with same runbook id is untouched by A lifecycle.
        other = store.create_runbook(
            TENANT_B, **valid_args(runbook_label='Synthetic Tenant B'),
            runbook_id=first['runbook_id'])
        self.assertEqual(other['status'], 'draft')
        store.archive_runbook(TENANT_B, other['runbook_id'],
                              at=T0 + 2 * SECOND)
        self.assertEqual(store.get_runbook(
            TENANT_B, other['runbook_id'])['status'], 'archived')
        self.assertEqual(store.get_runbook(
            TENANT_A, first['runbook_id'])['status'], 'archived')
        self.assertEqual(store.get_runbook(TENANT_A, other['runbook_id']),
                         archived)


class SearchAndListingTests(RunbookBase):
    def test_deterministic_search_category_keyword_filters_pagination_and_isolation(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        r1 = store.create_runbook(
            TENANT_A, **valid_args(
                runbook_label='Synthetic Morning Startup',
                category_label='Synthetic Operations',
                steps=['Synthetic Check Fuel Labels',
                       'Synthetic Confirm Synthetic Fixture'],
                actor='author-one', at=T0))
        r2 = store.create_runbook(
            TENANT_A, **valid_args(
                runbook_label='Synthetic Night Shutdown',
                category_label='Synthetic Operations',
                steps=['Synthetic Stop Synthetic Pump', 'Synthetic Lockout Label'],
                actor='author-two', at=T0 + SECOND))
        r3 = store.create_runbook(
            TENANT_A, **valid_args(
                runbook_label='Synthetic Fuel Delivery Checklist',
                category_label='Synthetic Logistics',
                steps=['Synthetic Check Fuel Label',
                       'Synthetic Confirm Delivery Fixture'],
                actor='author-three', at=T0 + 2 * SECOND))
        r4 = store.create_runbook(
            TENANT_A, **valid_args(
                runbook_label='Synthetic Archived Fuel Note',
                category_label='Synthetic Logistics',
                steps=['Synthetic Archived Fuel Step'],
                actor='author-four', at=T0 + 3 * SECOND))
        store.archive_runbook(
            TENANT_A, r4['runbook_id'], at=T0 + 4 * SECOND)
        other = store.create_runbook(
            TENANT_B, **valid_args(
                runbook_label='Synthetic Alpha Fuel Secret',
                category_label='Synthetic Logistics',
                steps=['Synthetic Alpha Step']))
        store.approve_runbook(TENANT_B, other['runbook_id'], at=T0 + SECOND)

        all_a = store.search_runbooks(TENANT_A)
        self.assertEqual(set(all_a), SEARCH_KEYS)
        self.assertEqual(
            (all_a['count'], all_a['total'], all_a['query'],
             all_a['category_label'], all_a['status']),
            (4, 4, None, None, None))
        self.assertEqual(
            [item['runbook_id'] for item in all_a['items']],
            [r4['runbook_id'], r3['runbook_id'],
             r2['runbook_id'], r1['runbook_id']])
        fuel = store.search_runbooks(TENANT_A, query='  FUEL  ')
        self.assertEqual(fuel['query'], 'fuel')
        self.assertEqual(fuel['total'], 3)
        self.assertEqual(
            [item['runbook_id'] for item in fuel['items']],
            [r4['runbook_id'], r3['runbook_id'], r1['runbook_id']])
        # Keyword in category label and keyword in ordered step labels.
        self.assertEqual(
            [item['runbook_id'] for item in store.search_runbooks(
                TENANT_A, keyword='operations')['items']],
            [r2['runbook_id'], r1['runbook_id']])
        self.assertEqual(
            [item['runbook_id'] for item in store.search_runbooks(
                TENANT_A, query='lockout')['items']],
            [r2['runbook_id']])
        # All query tokens must match over combined labels.
        both = store.search_runbooks(TENANT_A, query='synthetic fuel')
        self.assertEqual([item['runbook_id'] for item in both['items']],
                         [r4['runbook_id'], r3['runbook_id'],
                          r1['runbook_id']])
        self.assertEqual(
            store.search_runbooks(
                TENANT_A, query='fuel lockout')['total'], 0)
        # Category filter, status filter, normalized labels, combined filters.
        by_cat = store.search_runbooks(
            TENANT_A, category_label='  synthetic   LOGISTICS  ')
        self.assertEqual(set(by_cat), SEARCH_KEYS)
        self.assertEqual(by_cat['category_label'], 'synthetic   LOGISTICS')
        self.assertEqual(by_cat['total'], 2)
        self.assertEqual(
            [item['runbook_id'] for item in by_cat['items']],
            [r4['runbook_id'], r3['runbook_id']])
        archived = store.search_runbooks(
            TENANT_A, status='archived', category_label='Synthetic Logistics')
        self.assertEqual([item['runbook_id'] for item in archived['items']],
                         [r4['runbook_id']])
        approved = store.search_runbooks(TENANT_A, status='approved')
        self.assertEqual((approved['total'], approved['items']), (0, []))
        draft_fuel = store.search_runbooks(
            TENANT_A, query='fuel', status='draft')
        self.assertEqual([item['runbook_id'] for item in draft_fuel['items']],
                         [r3['runbook_id'], r1['runbook_id']])
        self.assertEqual(
            store.search_runbooks(
                TENANT_A, query='fuel', category_label='Synthetic Operations'
            )['total'], 1)
        # Unicode NFKC + casefold + collapsed whitespace query/label matching.
        uni = store.create_runbook(
            TENANT_A, **valid_args(
                runbook_label='Synthetic Ｆｕｅｌ  Café',
                category_label='Synthetic Café',
                steps=['Synthetic Étape'], at=T0 + 5 * SECOND))
        self.assertEqual(
            [item['runbook_id'] for item in store.search_runbooks(
                TENANT_A, query='  fuel café  ')['items']],
            [uni['runbook_id']])
        self.assertEqual(
            [item['runbook_id'] for item in store.search_runbooks(
                TENANT_A, keyword='étape')['items']],
            [uni['runbook_id']])
        # Pagination is strict and deterministic.
        page = store.search_runbooks(TENANT_A, limit=2, offset=1)
        self.assertEqual((page['count'], page['total']), (2, 5))
        self.assertEqual(
            [item['runbook_id'] for item in page['items']],
            [r4['runbook_id'], r3['runbook_id']])
        self.assertEqual(
            store.search_runbooks(TENANT_A, limit=1, offset=100)['items'], [])
        # Tenant B search/list never sees tenant A records.
        b_all = store.search_runbooks(TENANT_B)
        self.assertEqual(b_all['total'], 1)
        self.assertEqual(b_all['items'][0]['runbook_id'],
                         other['runbook_id'])
        self.assertEqual(
            store.search_runbooks(TENANT_B, query='morning')['total'], 0)
        self.assertEqual(store.list_runbooks(TENANT_B)['total'], 1)
        self.assertEqual(
            [item['runbook_id'] for item in store.list_runbooks(
                TENANT_A, status='draft')['items']],
            [uni['runbook_id'], r3['runbook_id'], r2['runbook_id'],
             r1['runbook_id']])
        self.assertEqual(
            [item['runbook_id'] for item in store.list_runbooks(
                TENANT_A, category_label='synthetic operations')['items']],
            [r2['runbook_id'], r1['runbook_id']])
        list_page = store.list_runbooks(TENANT_A, limit=2, offset=2)
        self.assertEqual((list_page['count'], list_page['total']), (2, 5))
        self.assertEqual(
            [item['runbook_id'] for item in list_page['items']],
            [r3['runbook_id'], r2['runbook_id']])
        # Validation errors are fixed, secret-free and non-echoing.
        for kwargs in (
                {'query': 'secret=' + SECRET_MARKER},
                {'query': EMAIL_FIXTURE}, {'query': URL_FIXTURE},
                {'query': '   '}, {'query': 'x' * (rb.MAX_LABEL_CHARS + 1)},
                {'query': 123}, {'category_label': SECRET_ASSIGNMENT},
                {'status': 'unknown'}, {'status': 1},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'offset': -1}, {'offset': rb.MAX_LIST_OFFSET + 1}):
            self.assert_safe_error(
                lambda values=kwargs: store.search_runbooks(
                    TENANT_A, **values),
                rb.RunbookValidationError, status=422)
        self.assert_safe_error(
            lambda: store.search_runbooks(
                TENANT_A, query='fuel', keyword='fuel'),
            rb.RunbookValidationError, status=422)
        for kwargs in (
                {'status': 'bad'}, {'status': 1},
                {'category_label': EMAIL_FIXTURE},
                {'limit': 0}, {'offset': -1}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_runbooks(
                    TENANT_A, **values),
                rb.RunbookValidationError, status=422)

    def test_history_events_filters_pagination_aliases_and_invalid_queries(self):
        store = self.make_store(now=FakeClock([T0]))
        r1 = self.create(store, runbook_label='Synthetic History One')
        r2 = self.create(
            store, runbook_label='Synthetic History Two', at=T0 + SECOND)
        store.revise_runbook(
            TENANT_A, r1['runbook_id'], category_label='Synthetic Revised',
            at=T0 + 2 * SECOND)
        store.approve_runbook(
            TENANT_A, r2['runbook_id'], at=T0 + 3 * SECOND)
        store.archive_runbook(
            TENANT_A, r1['runbook_id'], at=T0 + 4 * SECOND)
        events = store.list_events(TENANT_A)
        self.assertEqual(set(events), EVENT_LIST_KEYS)
        self.assertEqual(events['count'], 5)
        self.assertEqual(
            [item['action'] for item in events['items']],
            ['created', 'created', 'revised', 'approved', 'archived'])
        self.assertEqual(
            [item['event_id'] for item in events['items']],
            [1, 2, 3, 4, 5])
        filtered = store.list_events(
            TENANT_A, runbook_id=r1['runbook_id'], action='revised')
        self.assertEqual(filtered['count'], 1)
        self.assertEqual(filtered['items'][0]['detail'], {
            'version': 2, 'status': 'draft', 'step_count': 3,
            'category_label': 'Synthetic Revised'})
        page = store.list_events(TENANT_A, limit=2, offset=1)
        self.assertEqual([item['event_id'] for item in page['items']], [2, 3])
        self.assertEqual(store.list_history(TENANT_A), events)
        self.assertEqual(store.list_audit(TENANT_A), events)
        revisions = store.list_revisions(TENANT_A)
        self.assertEqual(revisions['count'], 3)
        self.assertEqual(revisions['total'], 3)
        self.assertEqual(
            [item['history_id'] for item in revisions['items']],
            [1, 2, 3])
        self.assertEqual(
            store.list_revisions(
                TENANT_A, r1['runbook_id'])['total'], 2)
        rev_page = store.list_revisions(TENANT_A, limit=2, offset=1)
        self.assertEqual(
            [item['history_id'] for item in rev_page['items']], [2, 3])
        self.assertEqual(store.list_revisions(TENANT_A, limit=2)['count'], 2)
        self.assertEqual(store.list_revisions(TENANT_B)['total'], 0)
        self.assertEqual(store.list_revisions(
            TENANT_A, 'rbk_' + 'f' * 24)['total'], 0)
        for kwargs in (
                {'action': 'unknown'}, {'action': 1},
                {'runbook_id': 'bad'}, {'limit': 0}, {'limit': 501},
                {'offset': -1}, {'offset': rb.MAX_LIST_OFFSET + 1}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_events(
                    TENANT_A, **values),
                rb.RunbookValidationError, status=422)
        for kwargs in (
                {'limit': 0}, {'limit': True}, {'offset': -1},
                {'offset': rb.MAX_LIST_OFFSET + 1}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_revisions(
                    TENANT_A, **values),
                rb.RunbookValidationError, status=422)
        self.assert_safe_error(
            lambda: store.list_revisions(TENANT_A, 'bad'),
            rb.RunbookValidationError, status=422)
        for bad_history in (0, -1, True, '1', None):
            self.assert_safe_error(
                lambda value=bad_history: store.get_revision(
                    TENANT_A, value),
                rb.RunbookValidationError, status=422)


class PersistenceTriggerConcurrencyTests(RunbookBase):
    def test_persistence_triggers_tamper_determinism_ast_and_no_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'private' / 'runbooks.sqlite3'
            store = rb.PilotRunbookRegistry(
                path, now=FakeClock([T0]), id_generator=DeterministicIds())
            self.addCleanup(store.close)
            created = self.create(
                store, runbook_id='rbk_' + 'a' * 24,
                runbook_label='Synthetic Tamper Runbook',
                category_label='Synthetic Tamper Category',
                steps=['Synthetic Tamper Step One'])
            store.revise_runbook(
                TENANT_A, created['runbook_id'],
                steps=['Synthetic Tamper Step Two'], at=T0 + SECOND)
            store.approve_runbook(
                TENANT_A, created['runbook_id'], at=T0 + 2 * SECOND)
            store.archive_runbook(
                TENANT_A, created['runbook_id'], at=T0 + 3 * SECOND)
            tamper = (
                ('DELETE FROM pilot_runbooks WHERE tenant_id=?', (TENANT_A,)),
                ('UPDATE pilot_runbooks SET tenant_id=? WHERE runbook_id=?',
                 (TENANT_B, created['runbook_id'])),
                ('UPDATE pilot_runbooks SET runbook_label=? WHERE runbook_id=?',
                 ('tamper', created['runbook_id'])),
                ('UPDATE pilot_runbooks SET category_label=? WHERE runbook_id=?',
                 ('tamper', created['runbook_id'])),
                ('UPDATE pilot_runbooks SET steps=? WHERE runbook_id=?',
                 ('["tamper"]', created['runbook_id'])),
                ('UPDATE pilot_runbooks SET status=? WHERE runbook_id=?',
                 ('draft', created['runbook_id'])),
                ('UPDATE pilot_runbooks SET status=? WHERE runbook_id=?',
                 ('approved', created['runbook_id'])),
                ('UPDATE pilot_runbooks SET version=version+1 '
                 'WHERE runbook_id=?', (created['runbook_id'],)),
                ('UPDATE pilot_runbooks SET approved_at=NULL '
                 'WHERE runbook_id=?', (created['runbook_id'],)),
                ('UPDATE pilot_runbooks SET archived_at=NULL '
                 'WHERE runbook_id=?', (created['runbook_id'],)),
                ('UPDATE pilot_runbooks SET updated_at=? WHERE runbook_id=?',
                 (iso(T0), created['runbook_id'])),
                ('UPDATE pilot_runbook_revisions SET steps=? WHERE tenant_id=?',
                 ('[]', TENANT_A)),
                ('DELETE FROM pilot_runbook_revisions WHERE tenant_id=?',
                 (TENANT_A,)),
                ('UPDATE pilot_runbook_events SET actor=? WHERE tenant_id=?',
                 ('tamper', TENANT_A)),
                ('DELETE FROM pilot_runbook_events WHERE tenant_id=?',
                 (TENANT_A,)),
            )
            with sqlite3.connect(path) as db:
                for sql, params in tamper:
                    with self.assertRaises(sqlite3.DatabaseError, msg=sql):
                        db.execute(sql, params)
                db.rollback()
                row = db.execute(
                    'SELECT status, version FROM pilot_runbooks '
                    'WHERE runbook_id=?', (created['runbook_id'],)).fetchone()
                self.assertEqual(tuple(row), ('archived', 2))
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_runbook_revisions'
                ).fetchone()[0], 2)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_runbook_events'
                ).fetchone()[0], 4)
            self.assertNotIn(created['runbook_id'].encode() +
                             b'synthetic', path.read_bytes())
            self.assertNotIn(SECRET_MARKER.encode(), path.read_bytes())
            self.assert_safe_error(
                lambda: store.create_runbook(
                    TENANT_A, **valid_args(
                        runbook_label=SECRET_ASSIGNMENT)),
                rb.RunbookSensitiveError, status=422)
            self.assertNotIn(SECRET_MARKER.encode(), path.read_bytes())

        # Determinism and concurrency across two isolated memory stores.
        def build():
            st = self.make_store(
                now=FakeClock([T0]), id_generator=DeterministicIds())
            row = st.create_runbook(
                TENANT_A, **valid_args(), at=T0)
            row = st.revise_runbook(
                TENANT_A, row['runbook_id'],
                steps=['Synthetic Deterministic Step'], at=T0 + SECOND)
            row = st.approve_runbook(
                TENANT_A, row['runbook_id'], at=T0 + 2 * SECOND)
            return (row, st.list_revisions(TENANT_A),
                    st.list_events(TENANT_A), st.list_runbooks(TENANT_A),
                    st.search_runbooks(TENANT_A, query='synthetic'))

        first = build()
        second = build()
        self.assertEqual(first, second)
        concurrent = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        base = concurrent.create_runbook(
            TENANT_A, **valid_args(runbook_label='Synthetic Concurrent'),
            at=T0)
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(
                lambda index: concurrent.revise_runbook(
                    TENANT_A, base['runbook_id'],
                    steps=[f'Synthetic Concurrent Step {index}'],
                    at=T0 + timedelta(seconds=index + 1)),
                range(1, 5)))
        final = concurrent.get_runbook(TENANT_A, base['runbook_id'])
        self.assertEqual(final['version'], 5)
        self.assertEqual(
            [item['version'] for item in concurrent.list_revisions(
                TENANT_A, base['runbook_id'])['items']],
            [1, 2, 3, 4, 5])
        self.assertEqual(
            [item['action'] for item in concurrent.list_events(
                TENANT_A, runbook_id=base['runbook_id'])['items']],
            ['created', 'revised', 'revised', 'revised', 'revised'])

        source = Path(rb.__file__).read_text(encoding='utf-8')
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
            'secrets', 'sqlite3', 'threading', 'unicodedata', 'tenant_auth'})
        for forbidden in ('urllib', 'http', 'socket', 'ssl', 'smtplib',
                          'requests', 'subprocess', 'email'):
            self.assertNotIn(forbidden, imported)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = (func.id if isinstance(func, ast.Name)
                        else func.attr if isinstance(func, ast.Attribute)
                        else '')
                self.assertNotIn(name.lower(), {
                    'urlopen', 'request', 'getaddrinfo', 'create_connection',
                    'socket', 'sendmail', 'popen', 'system', 'run', 'eval',
                    'exec'})
        with patch('socket.socket', side_effect=AssertionError(
                'no network call')), patch('urllib.request.urlopen',
                side_effect=AssertionError('no provider call')):
            safe = self.make_store()
            item = self.create(safe, runbook_label='Synthetic Offline')
            safe.revise_runbook(
                TENANT_A, item['runbook_id'], runbook_label='Synthetic Offline 2',
                at=T0 + SECOND)
            safe.search_runbooks(TENANT_A, query='offline')


if __name__ == '__main__':
    unittest.main()
