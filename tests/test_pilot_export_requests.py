"""A330 deterministic synthetic tests for the export-request registry backend.

Disposable temp SQLite files, injected deterministic clock/id generator and
synthetic tenant/actor identifiers only. No real export data is produced, no
manifest/export files are generated, no network/provider/deployment/email
calls are made, and no real secrets or credentials are used.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline.pilot_export_requests import (
    EVENTS_TABLE,
    EXPORT_DATASETS,
    LIFECYCLE_STATES,
    MANIFEST_PLAN_FORMAT,
    MANIFEST_PLAN_VERSION,
    MAX_REQUEST_DURATION_SECONDS,
    REQUESTS_TABLE,
    REQUEST_ID_PATTERN,
    ExportRequestError,
    ExportRequestNotFoundError,
    ExportRequestStateError,
    ExportRequestStorageError,
    ExportRequestValidationError,
    PilotExportRequestRegistry,
    build_manifest_plan,
)

T0 = 1_800_000_000.0
TENANT_A = 'ten_a330_alpha'
TENANT_B = 'ten_a330_bravo'
REQUEST_ID_ONE = 'exp_' + '0' * 23 + '1'
SECRET_SENTINEL = 'SYNTHETIC-A330-EXPORT-SECRET-7c41'
REQUEST_RE = re.compile(REQUEST_ID_PATTERN)


class ExportRequestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'export_requests.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id():
            self._sequence += 1
            return 'exp_%024x' % self._sequence

        self.registry = PilotExportRequestRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def request_export(self, tenant=TENANT_A, *, datasets=('readings', 'audit'),
                       duration=3600, requested_by='tenant-admin-requester'):
        return self.registry.request_export(
            tenant, requested_by=requested_by, datasets=list(datasets),
            duration_seconds=duration)

    def approve(self, request_id, *, tenant=TENANT_A, approver='tenant-admin-approver'):
        return self.registry.approve_request(
            tenant, request_id, approver=approver)

    def mark_ready(self, request_id, *, tenant=TENANT_A, actor='tenant-admin-exporter'):
        return self.registry.mark_ready(tenant, request_id, actor=actor)

    def cancel(self, request_id, *, tenant=TENANT_A, actor='tenant-admin-canceller'):
        return self.registry.cancel_request(tenant, request_id, actor=actor)


class LifecycleAndManifestTests(ExportRequestBase):
    def test_request_lifecycle_approve_ready_expiry_boundaries_and_status_filters(self):
        requested = self.request_export(
            datasets=('readings', 'audit'), duration=3600,
            requested_by='tenant-admin-requester')
        self.assertRegex(requested['request_id'], REQUEST_RE)
        self.assertEqual(requested['request_id'], REQUEST_ID_ONE)
        self.assertEqual(
            set(requested),
            {'request_id', 'tenant_id', 'status', 'is_expired', 'is_terminal',
             'datasets', 'duration_seconds', 'requested_by', 'requested_at',
             'approved_by', 'approved_at', 'expires_at', 'ready_by',
             'ready_at', 'manifest_plan', 'manifest_plan_sha256',
             'cancelled_by', 'cancelled_at'})
        self.assertEqual(requested['tenant_id'], TENANT_A)
        self.assertEqual(requested['status'], 'requested')
        self.assertIs(requested['is_expired'], False)
        self.assertIs(requested['is_terminal'], False)
        self.assertEqual(requested['datasets'], ['audit', 'readings'])
        self.assertEqual(requested['duration_seconds'], 3600)
        self.assertEqual(requested['requested_by'], 'tenant-admin-requester')
        self.assertEqual(requested['requested_at'], T0)
        for field in ('approved_by', 'approved_at', 'expires_at', 'ready_by',
                      'ready_at', 'manifest_plan', 'manifest_plan_sha256',
                      'cancelled_by', 'cancelled_at'):
            self.assertIsNone(requested[field], field)
        # Registry storage is the only file; no manifest/export artifacts.
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'export_requests.sqlite3'})

        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        self.assertEqual(events['items'][0]['action'], 'requested')
        self.assertEqual(events['items'][0]['tenant_id'], TENANT_A)
        self.assertEqual(events['items'][0]['request_id'], REQUEST_ID_ONE)
        self.assertEqual(events['items'][0]['actor'], 'tenant-admin-requester')
        self.assertEqual(events['items'][0]['at'], T0)
        self.assertEqual(events['items'][0]['detail'],
                         {'datasets': ['audit', 'readings'],
                          'duration_seconds': 3600})

        with self.assertRaises(ExportRequestStateError) as caught:
            self.mark_ready(requested['request_id'])
        self.assertEqual(str(caught.exception),
                         'Export request is not approved for readiness')
        with self.assertRaises(ExportRequestStateError) as caught:
            self.approve(requested['request_id'],
                         approver='tenant-admin-requester')
        self.assertEqual(str(caught.exception),
                         'Export request must be approved by a different actor')
        self.assertEqual(
            self.registry.get_request(TENANT_A, requested['request_id'])['status'],
            'requested')
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)

        self.advance(100)
        approved = self.approve(requested['request_id'])
        self.assertEqual(approved['status'], 'approved')
        self.assertIs(approved['is_expired'], False)
        self.assertIs(approved['is_terminal'], False)
        self.assertEqual(approved['approved_by'], 'tenant-admin-approver')
        self.assertEqual(approved['approved_at'], T0 + 100)
        self.assertEqual(approved['expires_at'], T0 + 100 + 3600)
        self.assertEqual(approved['ready_at'], None)
        self.assertEqual(approved['manifest_plan'], None)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        with self.assertRaises(ExportRequestStateError):
            self.approve(requested['request_id'])

        self.advance(50)
        ready = self.mark_ready(requested['request_id'])
        self.assertEqual(ready['status'], 'ready')
        self.assertIs(ready['is_expired'], False)
        self.assertIs(ready['is_terminal'], False)
        self.assertEqual(ready['ready_by'], 'tenant-admin-exporter')
        self.assertEqual(ready['ready_at'], T0 + 150)
        self.assertEqual(ready['expires_at'], T0 + 3700)
        self.assertEqual(ready['approved_at'], T0 + 100)
        self.assertEqual(ready['requested_at'], T0)
        self.assertEqual(ready['manifest_plan_sha256'],
                         ready['manifest_plan']['manifest_sha256'])
        self.assertRegex(ready['manifest_plan_sha256'], r'^[0-9a-f]{64}$')
        plan = ready['manifest_plan']
        self.assertEqual(plan['format'], MANIFEST_PLAN_FORMAT)
        self.assertEqual(plan['version'], MANIFEST_PLAN_VERSION)
        self.assertEqual(plan['tenant_id'], TENANT_A)
        self.assertEqual(plan['request_id'], REQUEST_ID_ONE)
        self.assertEqual(plan['datasets'], ['audit', 'readings'])
        self.assertEqual(plan['entry_count'], 2)
        self.assertEqual(plan['planned_entries'], [
            {'dataset': 'audit', 'planned_filename': 'audit.csv',
             'content_included': False,
             'checksum_status': 'not_computed_metadata_only'},
            {'dataset': 'readings', 'planned_filename': 'readings.csv',
             'content_included': False,
             'checksum_status': 'not_computed_metadata_only'},
        ])
        self.assertEqual(plan['checksum_algorithm'], 'sha256')
        self.assertEqual(plan['checksum_scope'], 'planning_metadata_only')
        self.assertIsNone(plan['content_checksums'])
        self.assertIs(plan['actual_export_performed'], False)
        self.assertIs(plan['files_generated'], False)
        self.assertNotIn('readings.csv', {
            path.name for path in self.root.iterdir()})
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'export_requests.sqlite3'})

        expected_plan = build_manifest_plan(
            TENANT_A, REQUEST_ID_ONE, datasets=['audit', 'readings'],
            requested_at=T0, approved_at=T0 + 100,
            expires_at=T0 + 3700, ready_at=T0 + 150)
        self.assertEqual(plan, expected_plan)
        body = dict(plan)
        digest = body.pop('manifest_sha256')
        self.assertEqual(digest, hashlib.sha256(
            json.dumps(body, sort_keys=True, separators=(',', ':'),
                       allow_nan=False).encode('utf-8')).hexdigest())
        self.assertEqual(ready['manifest_plan_sha256'], digest)

        events = self.registry.list_events(TENANT_A)
        self.assertEqual([item['action'] for item in events['items']],
                         ['requested', 'approved', 'ready'])
        ready_event = events['items'][2]
        self.assertEqual(ready_event['actor'], 'tenant-admin-exporter')
        self.assertEqual(ready_event['at'], T0 + 150)
        self.assertEqual(ready_event['detail'], {
            'datasets': ['audit', 'readings'],
            'manifest_plan_format': MANIFEST_PLAN_FORMAT,
            'manifest_plan_version': MANIFEST_PLAN_VERSION,
            'manifest_plan_sha256': digest,
            'actual_export_performed': False,
            'files_generated': False,
        })
        with self.assertRaises(ExportRequestStateError):
            self.mark_ready(requested['request_id'])

        # One millisecond before expiry stays ready/active; exact boundary expires.
        self.clock[0] = ready['expires_at'] - 0.001
        active = self.registry.get_request(TENANT_A, REQUEST_ID_ONE)
        self.assertEqual(active['status'], 'ready')
        self.assertIs(active['is_expired'], False)
        self.assertEqual(
            self.registry.list_requests(TENANT_A, status='ready')['count'], 1)
        self.clock[0] = ready['expires_at']
        expired = self.registry.get_request(TENANT_A, REQUEST_ID_ONE)
        self.assertEqual(expired['status'], 'expired')
        self.assertIs(expired['is_expired'], True)
        self.assertIs(expired['is_terminal'], True)
        self.assertEqual(expired['manifest_plan_sha256'], digest)
        self.assertEqual(expired['manifest_plan'], plan)
        self.assertEqual(
            self.registry.list_requests(TENANT_A, status='expired')['count'], 1)
        self.assertEqual(
            self.registry.list_requests(TENANT_A, status='ready')['count'], 0)
        with self.assertRaises(ExportRequestStateError) as caught:
            self.mark_ready(REQUEST_ID_ONE)
        self.assertEqual(str(caught.exception), 'Export request has expired')
        with self.assertRaises(ExportRequestStateError) as caught:
            self.cancel(REQUEST_ID_ONE)
        self.assertEqual(str(caught.exception), 'Export request has expired')
        with self.assertRaises(ExportRequestStateError) as caught:
            self.approve(REQUEST_ID_ONE)
        self.assertEqual(str(caught.exception),
                         'Export request is not awaiting approval')
        # Expiry is computed, not a synthetic audit event.
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 3)

    def test_cancel_requested_approved_ready_idempotent_and_expiry_terminality(self):
        requested = self.request_export(datasets=('readings',), duration=60)
        cancelled_requested = self.cancel(requested['request_id'])
        self.assertEqual(cancelled_requested['status'], 'cancelled')
        self.assertIs(cancelled_requested['is_terminal'], True)
        self.assertIs(cancelled_requested['is_expired'], False)
        self.assertEqual(cancelled_requested['cancelled_by'],
                         'tenant-admin-canceller')
        self.assertEqual(cancelled_requested['cancelled_at'], T0)
        self.assertIsNone(cancelled_requested['expires_at'])
        self.assertEqual(
            self.cancel(requested['request_id'], actor='different-canceller'),
            cancelled_requested)
        self.assertEqual(
            self.cancel(requested['request_id'], actor='different-canceller'),
            cancelled_requested)
        req_events = [item for item in self.registry.list_events(TENANT_A)['items']
                      if item['request_id'] == requested['request_id']]
        self.assertEqual([item['action'] for item in req_events],
                         ['requested', 'cancelled'])
        self.assertEqual(req_events[-1]['detail'], {
            'datasets': ['readings'],
            'previous_status': 'requested',
            'previous_manifest_plan_sha256': None,
        })
        with self.assertRaises(ExportRequestStateError) as caught:
            self.approve(requested['request_id'])
        self.assertEqual(str(caught.exception),
                         'Export request is not awaiting approval')
        with self.assertRaises(ExportRequestStateError) as caught:
            self.mark_ready(requested['request_id'])
        self.assertEqual(str(caught.exception),
                         'Export request is not approved for readiness')

        self.advance(10)
        approved_then_cancelled = self.request_export(
            datasets=('feedback',), duration=60)
        approved = self.approve(approved_then_cancelled['request_id'])
        self.assertEqual(approved['expires_at'], T0 + 10 + 60)
        self.advance(1)
        cancelled_approved = self.cancel(approved_then_cancelled['request_id'],
                                         actor='canceller-approved')
        self.assertEqual(cancelled_approved['status'], 'cancelled')
        self.assertEqual(cancelled_approved['cancelled_at'], T0 + 11)
        self.assertEqual(cancelled_approved['expires_at'], T0 + 70)
        self.assertEqual(cancelled_approved['approved_by'],
                         'tenant-admin-approver')
        approved_events = [
            item for item in self.registry.list_events(TENANT_A)['items']
            if item['request_id'] == approved_then_cancelled['request_id']]
        self.assertEqual([item['action'] for item in approved_events],
                         ['requested', 'approved', 'cancelled'])
        self.assertEqual(approved_events[-1]['detail']['previous_status'],
                         'approved')
        self.assertIsNone(
            approved_events[-1]['detail']['previous_manifest_plan_sha256'])

        # Even after the original approval expiry instant, cancelled wins.
        self.advance(100)
        after_expiry = self.registry.get_request(
            TENANT_A, approved_then_cancelled['request_id'])
        self.assertEqual(after_expiry['status'], 'cancelled')
        self.assertIs(after_expiry['is_expired'], False)
        self.assertIs(after_expiry['is_terminal'], True)
        self.assertEqual(
            self.cancel(approved_then_cancelled['request_id'],
                        actor='different-canceller'),
            cancelled_approved)

        ready_then_cancelled = self.request_export(
            datasets=('audit',), duration=60)
        self.approve(ready_then_cancelled['request_id'])
        self.advance(1)
        ready = self.mark_ready(ready_then_cancelled['request_id'])
        self.advance(1)
        cancelled_ready = self.cancel(ready_then_cancelled['request_id'],
                                      actor='canceller-ready')
        self.assertEqual(cancelled_ready['status'], 'cancelled')
        self.assertEqual(cancelled_ready['manifest_plan_sha256'],
                         ready['manifest_plan_sha256'])
        self.assertEqual(cancelled_ready['ready_at'], ready['ready_at'])
        ready_events = [
            item for item in self.registry.list_events(TENANT_A)['items']
            if item['request_id'] == ready_then_cancelled['request_id']]
        self.assertEqual([item['action'] for item in ready_events],
                         ['requested', 'approved', 'ready', 'cancelled'])
        self.assertEqual(ready_events[-1]['detail']['previous_status'], 'ready')
        self.assertEqual(
            ready_events[-1]['detail']['previous_manifest_plan_sha256'],
            ready['manifest_plan_sha256'])
        self.advance(100)
        self.assertEqual(
            self.registry.get_request(
                TENANT_A, ready_then_cancelled['request_id'])['status'],
            'cancelled')
        self.assertEqual(
            self.cancel(ready_then_cancelled['request_id'],
                        actor='different-canceller'),
            cancelled_ready)

        expired = self.request_export(datasets=('documents',), duration=30)
        approved_expired = self.approve(expired['request_id'])
        self.advance(30)
        self.assertEqual(
            self.registry.get_request(TENANT_A, expired['request_id'])['status'],
            'expired')
        with self.assertRaises(ExportRequestStateError) as caught:
            self.cancel(expired['request_id'])
        self.assertEqual(str(caught.exception), 'Export request has expired')
        with self.assertRaises(ExportRequestStateError) as caught:
            self.mark_ready(expired['request_id'])
        self.assertEqual(str(caught.exception), 'Export request has expired')
        with self.assertRaises(ExportRequestStateError) as caught:
            self.approve(expired['request_id'])
        self.assertEqual(str(caught.exception),
                         'Export request is not awaiting approval')
        expired_events = [
            item for item in self.registry.list_events(TENANT_A)['items']
            if item['request_id'] == expired['request_id']]
        self.assertEqual([item['action'] for item in expired_events],
                         ['requested', 'approved'])
        self.assertIsInstance(approved_expired, dict)

        # Failed self-approval never changes state or appends an event.
        self.advance(1)
        pending = self.request_export(datasets=('readings',), duration=60)
        before_events = self.registry.list_events(TENANT_A)['count']
        with self.assertRaises(ExportRequestStateError) as caught:
            self.approve(pending['request_id'],
                         approver='tenant-admin-requester')
        self.assertEqual(str(caught.exception),
                         'Export request must be approved by a different actor')
        self.assertEqual(
            self.registry.get_request(TENANT_A, pending['request_id'])['status'],
            'requested')
        self.assertEqual(self.registry.list_events(TENANT_A)['count'],
                         before_events)

    def test_deterministic_manifest_plan_pure_function_and_checksum(self):
        kwargs = dict(
            tenant_id=TENANT_A, request_id=REQUEST_ID_ONE,
            datasets=['readings', 'audit'], requested_at=T0,
            approved_at=T0 + 1, expires_at=T0 + 61, ready_at=T0 + 2)
        plan = build_manifest_plan(**kwargs)
        self.assertEqual(plan, build_manifest_plan(**kwargs))
        self.assertEqual(
            plan, build_manifest_plan(
                tenant_id=TENANT_A, request_id=REQUEST_ID_ONE,
                datasets=('audit', 'readings'), requested_at=T0,
                approved_at=T0 + 1, expires_at=T0 + 61, ready_at=T0 + 2))
        self.assertEqual(plan['datasets'], ['audit', 'readings'])
        self.assertEqual(plan['entry_count'], 2)
        self.assertEqual(plan['format'], MANIFEST_PLAN_FORMAT)
        self.assertEqual(plan['version'], MANIFEST_PLAN_VERSION)
        self.assertEqual(plan['checksum_algorithm'], 'sha256')
        self.assertEqual(plan['checksum_scope'], 'planning_metadata_only')
        self.assertIsNone(plan['content_checksums'])
        self.assertIs(plan['actual_export_performed'], False)
        self.assertIs(plan['files_generated'], False)
        self.assertEqual(plan['requested_at'], T0)
        self.assertEqual(plan['approved_at'], T0 + 1)
        self.assertEqual(plan['expires_at'], T0 + 61)
        self.assertEqual(plan['ready_at'], T0 + 2)
        self.assertTrue(all(
            entry['content_included'] is False
            and entry['checksum_status'] == 'not_computed_metadata_only'
            and entry['planned_filename'] == entry['dataset'] + '.csv'
            for entry in plan['planned_entries']))
        body = dict(plan)
        digest = body.pop('manifest_sha256')
        self.assertRegex(digest, r'^[0-9a-f]{64}$')
        self.assertEqual(digest, hashlib.sha256(
            json.dumps(body, sort_keys=True, separators=(',', ':'),
                       allow_nan=False).encode('utf-8')).hexdigest())
        self.assertEqual(plan['manifest_sha256'], digest)
        serialized = json.dumps(plan, sort_keys=True)
        for forbidden in ('SECRET', 'password', 'token', 'cookie',
                          'credential', 'row_content', 'file_content'):
            self.assertNotIn(forbidden.lower(), serialized.lower())

        variants = [
            dict(kwargs, tenant_id=TENANT_B),
            dict(kwargs, request_id='exp_' + '1' * 24),
            dict(kwargs, datasets=['readings']),
            dict(kwargs, datasets=['readings', 'feedback']),
            dict(kwargs, requested_at=T0 + 1),
            dict(kwargs, approved_at=T0 + 2),
            dict(kwargs, expires_at=T0 + 62),
            dict(kwargs, ready_at=T0 + 3),
        ]
        for variant in variants:
            other = build_manifest_plan(**variant)
            self.assertNotEqual(other['manifest_sha256'], digest, variant)

        before = {path.name for path in self.root.iterdir()}
        bad_calls = [
            dict(kwargs, tenant_id=None),
            dict(kwargs, tenant_id='bad tenant ' + SECRET_SENTINEL),
            dict(kwargs, request_id=SECRET_SENTINEL),
            dict(kwargs, request_id='BAD_' + '0' * 24),
            dict(kwargs, datasets=[]),
            dict(kwargs, datasets='readings'),
            dict(kwargs, datasets=['admin']),
            dict(kwargs, datasets=['readings', 'readings']),
            dict(kwargs, datasets=['readings', SECRET_SENTINEL]),
            dict(kwargs, requested_at=None),
            dict(kwargs, requested_at=True),
            dict(kwargs, requested_at=SECRET_SENTINEL),
            dict(kwargs, approved_at=float('inf')),
            dict(kwargs, expires_at=float('nan')),
            dict(kwargs, ready_at=SECRET_SENTINEL),
        ]
        for bad in bad_calls:
            call_kwargs = dict(bad)
            tenant = call_kwargs.pop('tenant_id')
            request_id = call_kwargs.pop('request_id')
            with self.assertRaises(ExportRequestError) as caught:
                build_manifest_plan(tenant, request_id, **call_kwargs)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual({path.name for path in self.root.iterdir()}, before)


class IsolationValidationAndDurabilityTests(ExportRequestBase):
    def test_list_filters_pagination_ordering_and_events_window(self):
        first = self.request_export(datasets=('readings',), duration=60)
        self.advance(1)
        second = self.request_export(datasets=('feedback', 'readings'),
                                     duration=60)
        self.approve(second['request_id'])
        self.mark_ready(second['request_id'])
        self.advance(1)
        third = self.request_export(datasets=('audit',), duration=60)
        self.approve(third['request_id'])
        self.advance(1)
        fourth = self.request_export(datasets=('documents',), duration=60)
        self.cancel(fourth['request_id'])
        self.advance(2)

        active_page = self.registry.list_requests(TENANT_A)
        self.assertEqual(active_page['count'], 4)
        self.assertEqual([item['request_id'] for item in active_page['items']],
                         [fourth['request_id'], third['request_id'],
                          second['request_id'], first['request_id']])
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A, status='requested')['items']],
            [first['request_id']])
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A, status='approved')['items']],
            [third['request_id']])
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A, status='ready')['items']],
            [second['request_id']])
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A, status='cancelled')['items']],
            [fourth['request_id']])
        self.assertEqual(
            self.registry.list_requests(TENANT_A, status='expired')['count'], 0)
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A, dataset='readings')['items']],
            [second['request_id'], first['request_id']])
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A, dataset='audit')['items']],
            [third['request_id']])
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A, dataset='documents')['items']],
            [fourth['request_id']])
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A, dataset='feedback')['items']],
            [second['request_id']])
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A, status='ready', dataset='readings')['items']],
            [second['request_id']])
        self.assertEqual(
            self.registry.list_requests(
                TENANT_A, status='ready', dataset='audit')['count'], 0)
        page = self.registry.list_requests(TENANT_A, limit=2, offset=1)
        self.assertEqual(page['count'], 2)
        self.assertEqual([item['request_id'] for item in page['items']],
                         [third['request_id'], second['request_id']])
        tail = self.registry.list_requests(TENANT_A, limit=1, offset=3)
        self.assertEqual(tail['count'], 1)
        self.assertEqual(tail['items'][0]['request_id'], first['request_id'])
        self.assertEqual(
            self.registry.list_requests(TENANT_A, offset=10)['count'], 0)
        self.assertEqual(
            self.registry.list_requests(TENANT_A, limit=500)['count'], 4)

        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 8)
        self.assertEqual([item['action'] for item in events['items']],
                         ['requested', 'requested', 'approved', 'ready',
                          'requested', 'approved', 'requested', 'cancelled'])
        window = self.registry.list_events(TENANT_A, limit=3, offset=2)
        self.assertEqual(window['count'], 3)
        self.assertEqual([item['action'] for item in window['items']],
                         ['approved', 'ready', 'requested'])
        self.assertEqual([item['request_id'] for item in window['items']],
                         [second['request_id'], second['request_id'],
                          third['request_id']])
        tail_events = self.registry.list_events(TENANT_A, limit=2, offset=7)
        self.assertEqual(tail_events['count'], 1)
        self.assertEqual(tail_events['items'][0]['action'], 'cancelled')
        self.assertEqual(tail_events['items'][0]['request_id'],
                         fourth['request_id'])
        self.assertEqual(
            self.registry.list_events(TENANT_A, offset=100)['count'], 0)

        # Expiry transitions at exact boundaries and filters update accordingly.
        self.clock[0] = T0 + 61
        self.assertEqual(
            self.registry.get_request(TENANT_A, second['request_id'])['status'],
            'expired')
        self.assertEqual(
            self.registry.get_request(TENANT_A, third['request_id'])['status'],
            'approved')
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A, status='expired')['items']],
            [second['request_id']])
        self.assertEqual(
            self.registry.list_requests(TENANT_A, status='ready')['count'], 0)
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A, status='approved')['items']],
            [third['request_id']])
        self.clock[0] = T0 + 62
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A, status='expired')['items']],
            [third['request_id'], second['request_id']])
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A, status='expired', dataset='readings')['items']],
            [second['request_id']])
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A, status='cancelled')['items']],
            [fourth['request_id']])
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 8)

        for bad in (
                {'status': 'unknown'}, {'status': SECRET_SENTINEL},
                {'status': True}, {'status': 123}, {'dataset': 'admin'},
                {'dataset': SECRET_SENTINEL}, {'dataset': True}, {'limit': 0},
                {'limit': 501}, {'limit': True}, {'limit': '1'},
                {'offset': -1}, {'offset': 100001}, {'offset': False}):
            with self.assertRaises(ExportRequestValidationError) as caught:
                self.registry.list_requests(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ({'limit': 0}, {'limit': 501}, {'limit': True},
                    {'limit': '1'}, {'offset': -1}, {'offset': 100001},
                    {'offset': False}):
            with self.assertRaises(ExportRequestValidationError) as caught:
                self.registry.list_events(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(set(LIFECYCLE_STATES),
                         {'requested', 'approved', 'ready', 'expired',
                          'cancelled'})
        self.assertEqual(set(EXPORT_DATASETS),
                         {'readings', 'feedback', 'documents', 'audit'})

    def test_tenant_isolation_foreign_missing_same_ids_and_audit_events(self):
        request_a = self.request_export(TENANT_A, datasets=('readings',),
                                        duration=120)
        request_b = self.request_export(TENANT_B, datasets=('feedback',),
                                        duration=60)
        approved_a = self.approve(request_a['request_id'], tenant=TENANT_A,
                                  approver='a-approver')
        ready_a = self.mark_ready(request_a['request_id'], tenant=TENANT_A,
                                  actor='a-exporter')
        cancelled_b = self.cancel(request_b['request_id'], tenant=TENANT_B,
                                  actor='b-canceller')
        self.assertEqual(ready_a['status'], 'ready')
        self.assertEqual(cancelled_b['status'], 'cancelled')
        self.assertEqual(approved_a['approved_by'], 'a-approver')

        missing = 'exp_' + 'f' * 24
        self.assertIsNone(self.registry.get_request(TENANT_B,
                                                     request_a['request_id']))
        self.assertIsNone(self.registry.get_request(TENANT_A,
                                                     request_b['request_id']))
        self.assertIsNone(self.registry.get_request(TENANT_A, missing))
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_A)['items']], [request_a['request_id']])
        self.assertEqual(
            [item['request_id'] for item in self.registry.list_requests(
                TENANT_B)['items']], [request_b['request_id']])
        events_a = self.registry.list_events(TENANT_A)
        events_b = self.registry.list_events(TENANT_B)
        self.assertEqual([item['action'] for item in events_a['items']],
                         ['requested', 'approved', 'ready'])
        self.assertEqual([item['action'] for item in events_b['items']],
                         ['requested', 'cancelled'])
        self.assertTrue(all(item['tenant_id'] == TENANT_A
                            for item in events_a['items']))
        self.assertTrue(all(item['tenant_id'] == TENANT_B
                            for item in events_b['items']))

        operations = [
            lambda: self.registry.approve_request(
                TENANT_B, request_a['request_id'], approver='b-approver'),
            lambda: self.registry.mark_ready(
                TENANT_B, request_a['request_id'], actor='b-exporter'),
            lambda: self.registry.cancel_request(
                TENANT_B, request_a['request_id'], actor='b-canceller'),
            lambda: self.registry.approve_request(
                TENANT_B, missing, approver='b-approver'),
            lambda: self.registry.mark_ready(
                TENANT_B, missing, actor='b-exporter'),
            lambda: self.registry.cancel_request(
                TENANT_B, missing, actor='b-canceller'),
            lambda: self.registry.approve_request(
                TENANT_A, missing, approver='a-approver-2'),
            lambda: self.registry.mark_ready(
                TENANT_A, missing, actor='a-exporter-2'),
            lambda: self.registry.cancel_request(
                TENANT_A, missing, actor='a-canceller-2'),
        ]
        for operation in operations:
            with self.assertRaises(ExportRequestNotFoundError) as caught:
                operation()
            message = str(caught.exception)
            self.assertEqual(message, 'Export request not found')
            for forbidden in (request_a['request_id'], missing, TENANT_A,
                              TENANT_B, 'approver', 'exporter', 'canceller'):
                self.assertNotIn(forbidden, message)
        self.assertEqual(
            self.registry.get_request(TENANT_A, request_a['request_id']),
            ready_a)
        self.assertEqual(
            self.registry.get_request(TENANT_B, request_b['request_id']),
            cancelled_b)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 3)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 2)

        # Same request_id may exist independently per tenant (composite key).
        fixed_id = 'exp_' + 'c' * 24
        shared = PilotExportRequestRegistry(
            self.path, now=lambda: self.clock[0], id_generator=lambda: fixed_id)
        self.addCleanup(shared.close)
        shared_a = shared.request_export(
            TENANT_A, requested_by='a-requester-2', datasets=('documents',),
            duration_seconds=30)
        shared_b = shared.request_export(
            TENANT_B, requested_by='b-requester-2', datasets=('audit',),
            duration_seconds=30)
        self.assertEqual(shared_a['request_id'], fixed_id)
        self.assertEqual(shared_b['request_id'], fixed_id)
        shared.approve_request(TENANT_A, fixed_id, approver='a-approver-2')
        self.assertEqual(shared.get_request(TENANT_A, fixed_id)['status'],
                         'approved')
        self.assertEqual(shared.get_request(TENANT_A, fixed_id)['datasets'],
                         ['documents'])
        self.assertEqual(shared.get_request(TENANT_B, fixed_id)['status'],
                         'requested')
        self.assertEqual(shared.get_request(TENANT_B, fixed_id)['datasets'],
                         ['audit'])
        shared.cancel_request(TENANT_B, fixed_id, actor='b-canceller-2')
        self.assertEqual(shared.get_request(TENANT_B, fixed_id)['status'],
                         'cancelled')
        self.assertEqual(shared.get_request(TENANT_A, fixed_id)['status'],
                         'approved')
        shared_events_a = shared.list_events(TENANT_A)['items']
        shared_events_b = shared.list_events(TENANT_B)['items']
        self.assertTrue(all(item['tenant_id'] == TENANT_A
                            for item in shared_events_a))
        self.assertTrue(all(item['tenant_id'] == TENANT_B
                            for item in shared_events_b))
        self.assertEqual(
            [item['action'] for item in shared_events_a
             if item['request_id'] == fixed_id], ['requested', 'approved'])
        self.assertEqual(
            [item['action'] for item in shared_events_b
             if item['request_id'] == fixed_id], ['requested', 'cancelled'])
        self.assertEqual(shared.get_request(TENANT_A, request_a['request_id']),
                         ready_a)
        self.assertEqual(shared.get_request(TENANT_B, request_b['request_id']),
                         cancelled_b)

    def test_validation_clear_errors_never_echo_secret_like_values_or_store_secrets(self):
        bad_requests = [
            {'tenant_id': None}, {'tenant_id': ''}, {'tenant_id': 123},
            {'tenant_id': 'bad tenant ' + SECRET_SENTINEL},
            {'tenant_id': SECRET_SENTINEL + ' '},
            {'tenant_id': 'x' * 201},
            {'tenant_id': 'bad\t' + SECRET_SENTINEL},
            {'requested_by': ''}, {'requested_by': '   '},
            {'requested_by': 123},
            {'requested_by': 'bad\n' + SECRET_SENTINEL},
            {'requested_by': 'y' * 255},
            {'datasets': []}, {'datasets': None}, {'datasets': 'readings'},
            {'datasets': ('readings', 'readings')},
            {'datasets': ['admin']},
            {'datasets': ['readings', SECRET_SENTINEL]},
            {'datasets': [SECRET_SENTINEL]}, {'datasets': [123]},
            {'datasets': {'readings'}},
            {'duration_seconds': 0}, {'duration_seconds': -5},
            {'duration_seconds': True}, {'duration_seconds': 1.5},
            {'duration_seconds': '60'},
            {'duration_seconds': MAX_REQUEST_DURATION_SECONDS + 1},
        ]
        for overrides in bad_requests:
            arguments = {'requested_by': 'req', 'datasets': ['readings'],
                         'duration_seconds': 60}
            arguments.update(overrides)
            tenant = arguments.pop('tenant_id', TENANT_A)
            with self.assertRaises(ExportRequestValidationError) as caught:
                self.registry.request_export(tenant, **arguments)
            message = str(caught.exception)
            self.assertNotIn(SECRET_SENTINEL, message)
            self.assertNotIn('SECRET', message)
            self.assertLess(len(message), 160)
        self.assertEqual(self.registry.list_requests(TENANT_A)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 0)

        grant = self.request_export(datasets=('readings',), duration=60)
        valid_id = grant['request_id']
        bad_ids = (
            'bad', 'EXP_' + '0' * 24, 'exp_' + 'g' * 24, 'exp_' + '0' * 23,
            'exp_' + '0' * 25, SECRET_SENTINEL, 'exp_' + SECRET_SENTINEL,
            None, 123,
        )
        for bad_id in bad_ids:
            with self.assertRaises(ExportRequestValidationError) as caught:
                self.registry.get_request(TENANT_A, bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            self.assertEqual(str(caught.exception), 'request_id is invalid')
            for operation in (
                    lambda value=bad_id: self.registry.approve_request(
                        TENANT_A, value, approver='approver'),
                    lambda value=bad_id: self.registry.mark_ready(
                        TENANT_A, value, actor='actor'),
                    lambda value=bad_id: self.registry.cancel_request(
                        TENANT_A, value, actor='actor')):
                with self.assertRaises(ExportRequestValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'request_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_actors = ('', '   ', 123, 'bad\n' + SECRET_SENTINEL,
                      'z' * 255, SECRET_SENTINEL + ' ')
        for bad_actor in bad_actors:
            with self.assertRaises(ExportRequestValidationError) as caught:
                self.registry.approve_request(
                    TENANT_A, valid_id, approver=bad_actor)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            self.assertEqual(str(caught.exception), 'approver is invalid')
            with self.assertRaises(ExportRequestValidationError) as caught:
                self.registry.mark_ready(TENANT_A, valid_id, actor=bad_actor)
            self.assertEqual(str(caught.exception), 'actor is invalid')
            with self.assertRaises(ExportRequestValidationError) as caught:
                self.registry.cancel_request(
                    TENANT_A, valid_id, actor=bad_actor)
            self.assertEqual(str(caught.exception), 'actor is invalid')

        for bad_tenant in (None, '', 123, 'bad tenant ' + SECRET_SENTINEL,
                           SECRET_SENTINEL + ' ', 'x' * 201):
            for operation in (
                    lambda: self.registry.list_requests(bad_tenant),
                    lambda: self.registry.list_events(bad_tenant),
                    lambda: self.registry.request_export(
                        bad_tenant, requested_by='req',
                        datasets=['readings'], duration_seconds=60)):
                with self.assertRaises(ExportRequestValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception), 'tenant_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        with self.assertRaises(TypeError):
            self.registry.request_export(
                TENANT_A, requested_by='req', datasets=['readings'],
                duration_seconds=60, secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.approve_request(
                TENANT_A, valid_id, approver='approver', secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.mark_ready(
                TENANT_A, valid_id, actor='actor', secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.cancel_request(
                TENANT_A, valid_id, actor='actor', secret=SECRET_SENTINEL)

        with sqlite3.connect(self.path) as db:
            request_columns = [row[1] for row in db.execute(
                'PRAGMA table_info(' + REQUESTS_TABLE + ')')]
            event_columns = [row[1] for row in db.execute(
                'PRAGMA table_info(' + EVENTS_TABLE + ')')]
            request_rows = db.execute(
                'SELECT * FROM ' + REQUESTS_TABLE).fetchall()
            event_rows = db.execute(
                'SELECT * FROM ' + EVENTS_TABLE).fetchall()
        for forbidden in ('secret', 'password', 'token', 'cookie',
                          'credential', 'api_key', 'apikey'):
            self.assertFalse(any(forbidden in column.lower()
                                 for column in request_columns))
            self.assertFalse(any(forbidden in column.lower()
                                 for column in event_columns))
        raw = (json.dumps(request_rows) + json.dumps(event_rows)).lower()
        for marker in (SECRET_SENTINEL.lower(), 'password', 'token', 'cookie',
                       'credential'):
            self.assertNotIn(marker, raw)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)

    def test_bad_clock_id_generator_duplicate_id_closed_memory_and_storage(self):
        with self.assertRaises(ExportRequestValidationError) as caught:
            PilotExportRequestRegistry(self.path, now='not-callable')
        self.assertEqual(str(caught.exception), 'now must be callable')
        with self.assertRaises(ExportRequestValidationError) as caught:
            PilotExportRequestRegistry(self.path, id_generator='not-callable')
        self.assertEqual(str(caught.exception), 'id_generator must be callable')

        for bad_now in (None, True, '0', float('inf'), float('nan')):
            store = PilotExportRequestRegistry(
                self.path, now=lambda value=bad_now: value)
            self.addCleanup(store.close)
            for operation in (
                    lambda: store.list_requests(TENANT_A),
                    lambda: store.request_export(
                        TENANT_A, requested_by='req',
                        datasets=['readings'], duration_seconds=60)):
                with self.assertRaises(ExportRequestError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'Export request clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_clock():
            raise RuntimeError(SECRET_SENTINEL)

        raising_store = PilotExportRequestRegistry(self.path, now=raising_clock)
        self.addCleanup(raising_store.close)
        with self.assertRaises(ExportRequestError) as caught:
            raising_store.request_export(
                TENANT_A, requested_by='req', datasets=['readings'],
                duration_seconds=60)
        self.assertEqual(str(caught.exception),
                         'Export request clock is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_requests(TENANT_A)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 0)

        bad_generators = [
            lambda: SECRET_SENTINEL,
            lambda: 123,
            lambda: 'exp_short',
            lambda: 'EXP_' + 'a' * 24,
            lambda: 'exp_' + 'g' * 24,
        ]
        for generator in bad_generators:
            store = PilotExportRequestRegistry(
                self.path, now=lambda: T0, id_generator=generator)
            self.addCleanup(store.close)
            with self.assertRaises(ExportRequestError) as caught:
                store.request_export(
                    TENANT_A, requested_by='req', datasets=['readings'],
                    duration_seconds=60)
            self.assertEqual(str(caught.exception),
                             'Export request id generator is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_generator():
            raise RuntimeError(SECRET_SENTINEL)

        raising_gen_store = PilotExportRequestRegistry(
            self.path, now=lambda: T0, id_generator=raising_generator)
        self.addCleanup(raising_gen_store.close)
        with self.assertRaises(ExportRequestError) as caught:
            raising_gen_store.request_export(
                TENANT_A, requested_by='req', datasets=['readings'],
                duration_seconds=60)
        self.assertEqual(str(caught.exception),
                         'Export request id generator is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        duplicate_path = self.root / 'duplicate.sqlite3'
        duplicate = PilotExportRequestRegistry(
            duplicate_path, now=lambda: self.clock[0],
            id_generator=lambda: 'exp_' + 'a' * 24)
        self.addCleanup(duplicate.close)
        created = duplicate.request_export(
            TENANT_A, requested_by='req', datasets=['readings'],
            duration_seconds=60)
        self.assertEqual(created['request_id'], 'exp_' + 'a' * 24)
        with self.assertRaises(ExportRequestStorageError) as caught:
            duplicate.request_export(
                TENANT_A, requested_by='req', datasets=['readings'],
                duration_seconds=60)
        self.assertEqual(str(caught.exception),
                         'Could not allocate export request id')
        self.assertEqual(duplicate.list_requests(TENANT_A)['count'], 1)
        self.assertEqual(duplicate.list_events(TENANT_A)['count'], 1)

        closed = PilotExportRequestRegistry(
            self.root / 'closed.sqlite3', now=lambda: self.clock[0])
        closed.close()
        for operation in (
                lambda: closed.list_requests(TENANT_A),
                lambda: closed.list_events(TENANT_A),
                lambda: closed.get_request(TENANT_A, created['request_id']),
                lambda: closed.request_export(
                    TENANT_A, requested_by='req', datasets=['readings'],
                    duration_seconds=60),
                lambda: closed.approve_request(
                    TENANT_A, created['request_id'], approver='approver'),
                lambda: closed.mark_ready(
                    TENANT_A, created['request_id'], actor='actor'),
                lambda: closed.cancel_request(
                    TENANT_A, created['request_id'], actor='actor')):
            with self.assertRaises(ExportRequestStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Export request storage unavailable')

        with PilotExportRequestRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda: 'exp_' + 'b' * 24) as memory_store:
            memory_record = memory_store.request_export(
                TENANT_A, requested_by='mem-requester',
                datasets=['audit'], duration_seconds=10)
            self.assertEqual(memory_record['status'], 'requested')
            self.assertEqual(memory_record['request_id'], 'exp_' + 'b' * 24)
            self.assertEqual(
                memory_store.get_request(TENANT_A, memory_record['request_id']),
                memory_record)
            self.assertEqual(memory_store.list_requests(TENANT_A)['count'], 1)
            self.assertEqual(memory_store.list_events(TENANT_A)['count'], 1)
            self.assertEqual(set(EXPORT_DATASETS),
                             {'readings', 'feedback', 'documents', 'audit'})
        with self.assertRaises(ExportRequestStorageError):
            memory_store.list_requests(TENANT_A)

    def test_persistence_reopen_permissions_trigger_and_post_restart_isolation(self):
        created = self.request_export(datasets=('readings', 'audit'),
                                      duration=120)
        self.approve(created['request_id'])
        ready = self.mark_ready(created['request_id'])
        before_events = self.registry.list_events(TENANT_A)
        self.assertEqual(before_events['count'], 3)
        self.registry.close()

        self.advance(120)
        reopened = PilotExportRequestRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=lambda: 'exp_' + 'b' * 24)
        self.addCleanup(reopened.close)
        persisted = reopened.get_request(TENANT_A, created['request_id'])
        self.assertEqual(persisted['status'], 'expired')
        self.assertIs(persisted['is_expired'], True)
        self.assertIs(persisted['is_terminal'], True)
        self.assertEqual(persisted['manifest_plan'], ready['manifest_plan'])
        self.assertEqual(persisted['manifest_plan_sha256'],
                         ready['manifest_plan_sha256'])
        self.assertEqual(persisted['ready_at'], ready['ready_at'])
        self.assertEqual(persisted['expires_at'], T0 + 120)
        self.assertIsNone(reopened.get_request(TENANT_B, created['request_id']))
        self.assertEqual(
            reopened.list_requests(TENANT_A, status='expired')['count'], 1)
        self.assertEqual(reopened.list_requests(TENANT_B)['count'], 0)
        self.assertEqual(reopened.list_events(TENANT_B)['count'], 0)
        self.assertEqual(reopened.list_events(TENANT_A), before_events)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode) & 0o077, 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode) & 0o077, 0)

        fresh = reopened.request_export(
            TENANT_A, requested_by='fresh-requester',
            datasets=['feedback'], duration_seconds=30)
        self.assertEqual(fresh['request_id'], 'exp_' + 'b' * 24)
        self.assertEqual(fresh['status'], 'requested')
        self.assertEqual(reopened.list_requests(TENANT_A)['count'], 2)
        self.assertEqual(reopened.list_events(TENANT_A)['count'], 4)
        after_fresh_events = reopened.list_events(TENANT_A)
        with sqlite3.connect(self.path) as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute("UPDATE " + EVENTS_TABLE + " SET actor='tamper'")
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + EVENTS_TABLE)
        self.assertEqual(reopened.list_events(TENANT_A), after_fresh_events)
        reopened.close()
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'export_requests.sqlite3'})
        self.assertEqual(
            {item['action'] for item in after_fresh_events['items']},
            {'requested', 'approved', 'ready'})


if __name__ == '__main__':
    unittest.main()
