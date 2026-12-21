"""Synthetic tests for tenant-scoped signed webhook delivery (A310).

Pure synthetic fixtures only: temp private SQLite outbox + attempt ledger,
shared fake clock, synthetic ``https://*.example.invalid`` endpoints and an
injected in-memory transport. Zero real network calls, recipients, secrets,
sleeps or wall-clock timing. Covers signed dispatch consuming A306 outbox
events, HMAC-SHA256 signing/verification with secrets never leaked, retry/
backoff transitions and dead-lettering, tenant isolation, append-only
tenant-scoped attempt records, endpoint rotation/filtering and validation.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import hmac
import hashlib
import io
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import threading
import unittest

from corridor_lifeline import pilot_webhook_delivery as webhook
from corridor_lifeline.pilot_event_outbox import (
    PilotEventOutbox,
    backoff_schedule,
)

TENANT_A = 'ten_a310_alpha'
TENANT_B = 'ten_a310_beta'
TENANT_C = 'ten_a310_gamma'
TENANT_D = 'ten_a310_delta'
URL_A = 'https://hooks.example.invalid/a310/alpha'
URL_B = 'https://hooks.example.invalid/a310/beta'
URL_C = 'https://hooks.example.invalid/a310/gamma'
URL_D = 'https://hooks.example.invalid/a310/delta'
SECRET_A = 'whsec_synthetic_a310_alpha_secret_0001'
SECRET_B = 'whsec_synthetic_a310_beta_secret_0002'
SECRET_C = 'whsec_synthetic_a310_gamma_secret_0003'
SECRET_D = 'whsec_synthetic_a310_delta_secret_0004'
SECRET_ROTATED = 'whsec_synthetic_a310_rotated_secret_0005'
TRANSPORT_SECRET_MARKER = 'SYNTHETIC_A310_TRANSPORT_EXCEPTION_SECRET'
REPR_SECRET_MARKER = 'SYNTHETIC_A310_REPR_SECRET_DO_NOT_ECHO'


def make_payload(site='site-a310', message='synthetic low fuel warning'):
    return {'site_id': site, 'message': message, 'level_l': 150000.0,
            'severity': 'warning'}


class RouterTransport:
    """Injected in-memory transport; queues responses/exceptions per endpoint."""

    def __init__(self):
        self.requests = []
        self.routes = {}

    def queue(self, endpoint_id, *items):
        self.routes.setdefault(endpoint_id, []).extend(items)

    def __call__(self, request):
        self.requests.append(request)
        queue = self.routes.get(request.endpoint_id)
        item = (queue.pop(0) if queue
                else webhook.WebhookResponse(204))
        if isinstance(item, BaseException):
            raise item
        return item


class WebhookDeliveryTests(unittest.TestCase):
    def make_stack(self, root, clock, transport, *, max_attempts=3):
        outbox = PilotEventOutbox(
            Path(root) / 'outbox.sqlite3', max_payload_bytes=512,
            max_attempts=max_attempts, base_backoff_seconds=60.0,
            backoff_multiplier=2.0, max_backoff_seconds=300.0,
            now=lambda: clock[0])
        self.addCleanup(outbox.close)
        delivery = webhook.PilotWebhookDelivery(
            outbox, Path(root) / 'attempts.sqlite3', transport=transport,
            now=lambda: clock[0])
        self.addCleanup(delivery.close)
        return outbox, delivery

    def temp_root(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return temp.name

    def test_signed_dispatch_consumes_outbox_event_and_records_attempt(self):
        root = self.temp_root()
        clock = [1000.0]
        transport = RouterTransport()
        outbox, delivery = self.make_stack(root, clock, transport)
        meta = delivery.register_endpoint(
            TENANT_A, 'crm-sync', URL_A, SECRET_A,
            event_types=('reading_alert', 'feedback_event'))
        self.assertEqual(meta, {
            'tenant_id': TENANT_A, 'endpoint_id': 'crm-sync', 'url': URL_A,
            'event_types': ('feedback_event', 'reading_alert'),
            'enabled': True})
        self.assertNotIn(SECRET_A, repr(meta))
        self.assertEqual(delivery.list_endpoints(TENANT_A), [meta])

        payload = make_payload()
        event = outbox.enqueue(
            TENANT_A, 'evt-key-1', 'reading_alert', payload)
        report = delivery.dispatch_due(TENANT_A)
        self.assertEqual(len(report), 1)
        item = report[0]
        self.assertEqual(item.event_id, event['id'])
        self.assertEqual(item.status, 'sent')
        self.assertEqual(item.endpoint_ids, ('crm-sync',))
        self.assertEqual(item.attempts_recorded, 1)
        self.assertIsNone(item.next_attempt_at)

        self.assertEqual(len(transport.requests), 1)
        request = transport.requests[0]
        self.assertEqual(request.method, 'POST')
        self.assertEqual(request.url, URL_A)
        self.assertEqual((request.event_id, request.event_type),
                         (event['id'], 'reading_alert'))
        self.assertEqual((request.tenant_id, request.endpoint_id,
                          request.attempt), (TENANT_A, 'crm-sync', 1))
        envelope = json.loads(request.body.decode('utf-8'))
        self.assertEqual(envelope, {
            'event_id': event['id'], 'event_type': 'reading_alert',
            'idempotency_key': 'evt-key-1', 'tenant_id': TENANT_A,
            'created_at': 1000.0, 'payload': payload})
        headers = request.headers
        self.assertEqual(headers['Content-Type'], 'application/json')
        self.assertEqual(headers['X-Atlasiq-Event-Id'], str(event['id']))
        self.assertEqual(headers['X-Atlasiq-Event-Type'], 'reading_alert')
        self.assertEqual(headers['X-Atlasiq-Delivery-Id'],
                         f"{event['id']}:crm-sync:1")
        self.assertEqual(headers['X-Atlasiq-Timestamp'], '1000')
        signature = headers['X-Atlasiq-Signature']
        self.assertRegex(signature, r'^sha256=[0-9a-f]{64}$')
        self.assertTrue(webhook.verify_signature(
            SECRET_A, 1000, request.body, signature))
        self.assertFalse(webhook.verify_signature(
            SECRET_B, 1000, request.body, signature))
        self.assertFalse(webhook.verify_signature(
            SECRET_A, 1001, request.body, signature))
        self.assertFalse(webhook.verify_signature(
            SECRET_A, 1000, request.body + b' ', signature))
        self.assertEqual(
            webhook.compute_signature(SECRET_A, 1000, request.body),
            signature)
        self.assertNotEqual(
            webhook.compute_signature(SECRET_ROTATED, 1000, request.body),
            signature)

        attempts = delivery.list_attempts(TENANT_A)
        self.assertEqual(len(attempts), 1)
        attempt = attempts[0]
        self.assertEqual(
            {key: attempt[key] for key in (
                'tenant_id', 'event_id', 'endpoint_id', 'attempt', 'outcome',
                'response_status', 'error_code', 'retryable', 'attempted_at',
                'next_attempt_at')},
            {'tenant_id': TENANT_A, 'event_id': event['id'],
             'endpoint_id': 'crm-sync', 'attempt': 1, 'outcome': 'succeeded',
             'response_status': 204, 'error_code': None, 'retryable': False,
             'attempted_at': 1000.0, 'next_attempt_at': None})
        sent = outbox.get_event(TENANT_A, event['id'])
        self.assertEqual(
            (sent['status'], sent['attempts'], sent['sent_at'],
             sent['next_attempt_at'], sent['last_error']),
            ('sent', 1, 1000.0, None, None))
        self.assertEqual(delivery.dispatch_due(TENANT_A), [])
        self.assertEqual(len(delivery.list_attempts(TENANT_A)), 1)

        # Storage is private (0600) and raw bytes never contain the secret.
        attempts_path = Path(root) / 'attempts.sqlite3'
        self.assertEqual(stat.S_IMODE(attempts_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(
            (Path(root) / 'outbox.sqlite3').stat().st_mode), 0o600)
        raw = (attempts_path.read_bytes()
               + (Path(root) / 'outbox.sqlite3').read_bytes()).decode(
                   'latin-1')
        self.assertNotIn(SECRET_A, raw)
        # Request headers/body, report, delivery and endpoint registry never
        # expose the endpoint secret either.
        combined = '\n'.join((
            repr(request), repr(request.headers), request.body.decode(),
            repr(report), repr(item), repr(delivery),
            repr(delivery.list_endpoints(TENANT_A)),
            repr(delivery._endpoints), json.dumps(attempt, sort_keys=True),
            json.dumps(sent, sort_keys=True)))
        for secret in (SECRET_A, SECRET_B, SECRET_ROTATED):
            self.assertNotIn(secret, combined)
        self.assertNotIn(SECRET_A, repr(delivery._endpoints.get(TENANT_A)))

    def test_retry_backoff_schedule_and_dead_letter_on_max_attempts(self):
        self.assertEqual(webhook.classify_response(200), (True, False, None))
        self.assertEqual(webhook.classify_response(204), (True, False, None))
        self.assertEqual(webhook.classify_response(299), (True, False, None))
        for status in (300, 301, 400, 401, 403, 404, 409, 422, 499):
            self.assertEqual(webhook.classify_response(status),
                             (False, False, f'http_{status}'))
        for status in (408, 425, 429, 500, 502, 503, 599):
            self.assertEqual(webhook.classify_response(status),
                             (False, True, f'http_{status}'))
        for bad in (99, 600, True, '200', None, 200.0):
            with self.assertRaises(webhook.WebhookValidationError):
                webhook.classify_response(bad)
            with self.assertRaises(webhook.WebhookValidationError):
                webhook.WebhookResponse(bad)

        root = self.temp_root()
        clock = [1000.0]
        transport = RouterTransport()
        outbox, delivery = self.make_stack(
            root, clock, transport, max_attempts=3)
        delivery.register_endpoint(TENANT_A, 'retry-hook', URL_A, SECRET_A)
        event = outbox.enqueue(
            TENANT_A, 'retry-key-1', 'reading_alert', make_payload())
        transport.queue('retry-hook',
                        webhook.WebhookResponse(503),
                        webhook.WebhookResponse(503),
                        webhook.WebhookResponse(503))
        self.assertEqual(
            backoff_schedule(3, base_seconds=60.0, multiplier=2.0,
                             max_seconds=300.0), (60.0, 120.0))

        first = delivery.dispatch_due(TENANT_A)[0]
        self.assertEqual((first.status, first.attempts_recorded,
                          first.next_attempt_at), ('failed', 1, 1060.0))
        failed1 = outbox.get_event(TENANT_A, event['id'])
        self.assertEqual(
            (failed1['status'], failed1['attempts'], failed1['last_error'],
             failed1['next_attempt_at']),
            ('failed', 1, 'http_503', 1060.0))
        self.assertEqual(outbox.list_due(TENANT_A), [])
        self.assertEqual(delivery.dispatch_due(TENANT_A), [])

        clock[0] = 1059.0
        self.assertEqual(delivery.dispatch_due(TENANT_A), [])
        clock[0] = 1060.0
        second = delivery.dispatch_due(TENANT_A)[0]
        self.assertEqual((second.status, second.attempts_recorded,
                          second.next_attempt_at), ('failed', 1, 1180.0))
        failed2 = outbox.get_event(TENANT_A, event['id'])
        self.assertEqual(
            (failed2['status'], failed2['attempts'], failed2['last_error'],
             failed2['next_attempt_at']),
            ('failed', 2, 'http_503', 1180.0))
        clock[0] = 1179.0
        self.assertEqual(delivery.dispatch_due(TENANT_A), [])
        clock[0] = 1180.0
        third = delivery.dispatch_due(TENANT_A)[0]
        self.assertEqual((third.status, third.attempts_recorded,
                          third.next_attempt_at), ('dead', 1, None))
        dead = outbox.get_event(TENANT_A, event['id'])
        self.assertEqual(
            (dead['status'], dead['attempts'], dead['dead_at'],
             dead['next_attempt_at'], dead['last_error']),
            ('dead', 3, 1180.0, None, 'http_503'))
        self.assertEqual(outbox.list_due(TENANT_A), [])
        clock[0] = 9999.0
        self.assertEqual(delivery.dispatch_due(TENANT_A), [])

        attempts = delivery.list_attempts(TENANT_A)
        self.assertEqual(
            [(row['attempt'], row['outcome'], row['response_status'],
              row['error_code'], row['retryable'], row['attempted_at'],
              row['next_attempt_at']) for row in attempts],
            [(1, 'failed', 503, 'http_503', True, 1000.0, 1060.0),
             (2, 'failed', 503, 'http_503', True, 1060.0, 1180.0),
             (3, 'failed', 503, 'http_503', True, 1180.0, None)])
        self.assertEqual(len(transport.requests), 3)
        self.assertEqual(
            [req.headers['X-Atlasiq-Timestamp'] for req in transport.requests],
            ['1000', '1060', '1180'])
        self.assertTrue(webhook.verify_signature(
            SECRET_A, 1180, transport.requests[-1].body,
            transport.requests[-1].headers['X-Atlasiq-Signature']))

    def test_non_retryable_transport_errors_filters_and_unmatched(self):
        root = self.temp_root()
        clock = [2000.0]
        transport = RouterTransport()
        outbox, delivery = self.make_stack(root, clock, transport)

        # 400 is permanent: one attempt, dead immediately, no retry scheduled.
        delivery.register_endpoint(TENANT_A, 'perm', URL_A, SECRET_A)
        transport.queue('perm', webhook.WebhookResponse(400))
        perm_event = outbox.enqueue(
            TENANT_A, 'perm-key', 'reading_alert', make_payload())
        report = delivery.dispatch_due(TENANT_A)[0]
        self.assertEqual((report.status, report.attempts_recorded,
                          report.next_attempt_at), ('dead', 1, None))
        perm = outbox.get_event(TENANT_A, perm_event['id'])
        self.assertEqual(
            (perm['status'], perm['attempts'], perm['last_error'],
             perm['dead_at'], perm['next_attempt_at']),
            ('dead', 1, 'http_400', 2000.0, None))
        row = delivery.list_attempts(TENANT_A)[0]
        self.assertEqual(
            (row['outcome'], row['response_status'], row['error_code'],
             row['retryable'], row['next_attempt_at']),
            ('failed', 400, 'http_400', False, None))

        # Transport exception message is never stored/returned/logged.
        delivery.register_endpoint(TENANT_B, 'throws', URL_B, SECRET_B)
        transport.queue(
            'throws', RuntimeError(
                'synthetic failure ' + TRANSPORT_SECRET_MARKER + ' ' + SECRET_B))
        throw_event = outbox.enqueue(
            TENANT_B, 'throw-key', 'reading_alert', make_payload('site-b'))
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            throw_report = delivery.dispatch_due(TENANT_B)[0]
        self.assertEqual(out.getvalue() + err.getvalue(), '')
        self.assertEqual((throw_report.status, throw_report.next_attempt_at),
                         ('failed', 2060.0))
        failed = outbox.get_event(TENANT_B, throw_event['id'])
        self.assertEqual((failed['status'], failed['attempts'],
                          failed['last_error'], failed['next_attempt_at']),
                         ('failed', 1, 'transport_error', 2060.0))
        throw_row = delivery.list_attempts(TENANT_B)[0]
        self.assertEqual(
            (throw_row['outcome'], throw_row['response_status'],
             throw_row['error_code'], throw_row['retryable'],
             throw_row['next_attempt_at']),
            ('failed', None, 'transport_error', True, 2060.0))
        throw_request = transport.requests[-1]
        throw_text = '\n'.join((
            repr(throw_request), repr(throw_request.headers),
            repr(throw_report), json.dumps(failed, sort_keys=True),
            json.dumps(throw_row, sort_keys=True)))
        self.assertNotIn(TRANSPORT_SECRET_MARKER, throw_text)
        self.assertNotIn(SECRET_B, throw_text)
        self.assertNotIn(TRANSPORT_SECRET_MARKER, repr(failed))

        # Invalid transport return type is permanent and never retried.
        delivery.register_endpoint(TENANT_C, 'invalid', URL_C, SECRET_C)
        transport.queue('invalid', {'not': 'a response'})
        invalid_event = outbox.enqueue(
            TENANT_C, 'invalid-key', 'reading_alert', make_payload('site-c'))
        invalid_report = delivery.dispatch_due(TENANT_C)[0]
        self.assertEqual((invalid_report.status,
                          invalid_report.next_attempt_at), ('dead', None))
        invalid = outbox.get_event(TENANT_C, invalid_event['id'])
        self.assertEqual((invalid['status'], invalid['attempts'],
                          invalid['last_error']),
                         ('dead', 1, 'invalid_response'))
        invalid_row = delivery.list_attempts(TENANT_C)[0]
        self.assertEqual(
            (invalid_row['outcome'], invalid_row['response_status'],
             invalid_row['error_code'], invalid_row['retryable'],
             invalid_row['next_attempt_at']),
            ('failed', None, 'invalid_response', False, None))

        # Disabled endpoints and non-matching event types are not dispatched;
        # unmatched events stay pending with no attempt records.
        delivery.register_endpoint(
            TENANT_D, 'disabled', URL_D, SECRET_D, enabled=False)
        disabled_event = outbox.enqueue(
            TENANT_D, 'disabled-key', 'reading_alert', make_payload('site-d'))
        before = len(transport.requests)
        skipped = delivery.dispatch_due(TENANT_D)
        self.assertEqual(len(skipped), 1)
        self.assertEqual(
            (skipped[0].event_id, skipped[0].status, skipped[0].endpoint_ids,
             skipped[0].attempts_recorded, skipped[0].next_attempt_at),
            (disabled_event['id'], 'unmatched', (), 0, None))
        self.assertEqual(len(transport.requests), before)
        self.assertEqual(delivery.list_attempts(TENANT_D), [])
        self.assertEqual(outbox.get_event(TENANT_D, disabled_event['id'])
                         ['status'], 'pending')

        delivery.register_endpoint(
            TENANT_A, 'perm', URL_A, SECRET_A,
            event_types=('reading_alert',))
        delivery.register_endpoint(
            TENANT_A, 'alerts-only', URL_A, SECRET_A,
            event_types=('reading_alert',))
        feedback_event = outbox.enqueue(
            TENANT_A, 'feedback-key', 'feedback_event',
            {'feedback_id': 'fb-a310', 'status': 'new'})
        skipped_type = delivery.dispatch_due(TENANT_A)
        self.assertEqual(len(skipped_type), 1)
        self.assertEqual((skipped_type[0].event_id, skipped_type[0].status),
                         (feedback_event['id'], 'unmatched'))
        self.assertEqual(outbox.get_event(TENANT_A, feedback_event['id'])
                         ['status'], 'pending')
        self.assertEqual(len(delivery.list_attempts(TENANT_A,
                                                    event_id=feedback_event['id'])), 0)

        # Event-type routing: only the matching endpoint receives the event.
        delivery.register_endpoint(
            TENANT_B, 'throws', URL_B, SECRET_B,
            event_types=('reading_alert',))
        delivery.register_endpoint(
            TENANT_B, 'feedback-hook', 'https://hooks.example.invalid/a310/fb',
            'whsec_synthetic_a310_feedback_secret_0006',
            event_types=('feedback_event',))
        feedback_b = outbox.enqueue(
            TENANT_B, 'feedback-b-key', 'feedback_event',
            {'feedback_id': 'fb-b310', 'status': 'new'})
        # Process only the newly enqueued feedback event: the earlier failed
        # event is still waiting for its retry time (2060), so it is not due.
        due_reports = delivery.dispatch_due(TENANT_B)
        self.assertEqual(len(due_reports), 1)
        self.assertEqual(
            (due_reports[0].event_id, due_reports[0].status,
             due_reports[0].endpoint_ids),
            (feedback_b['id'], 'sent', ('feedback-hook',)))
        self.assertEqual(outbox.get_by_idempotency_key(
            TENANT_B, 'feedback-b-key')['status'], 'sent')
        self.assertEqual(transport.requests[-1].endpoint_id, 'feedback-hook')
        self.assertEqual(outbox.get_event(TENANT_A, perm_event['id'])['status'],
                         'dead')

    def test_multi_endpoint_mixed_outcomes_rotation_and_tenant_isolation(self):
        root = self.temp_root()
        clock = [3000.0]
        transport = RouterTransport()
        outbox, delivery = self.make_stack(root, clock, transport)

        # Tenant A (two endpoints) and tenant B share idempotency keys/event
        # types; endpoints, attempts and dispatch remain tenant-scoped.
        delivery.register_endpoint(TENANT_A, 'a-flaky', URL_A, SECRET_A)
        delivery.register_endpoint(
            TENANT_A, 'a-good', 'https://hooks.example.invalid/a310/good',
            SECRET_C)
        delivery.register_endpoint(TENANT_B, 'b-only', URL_B, SECRET_B)
        clock[0] = 3000.0
        event_a = outbox.enqueue(
            TENANT_A, 'same-key', 'reading_alert', make_payload('site-shared'))
        event_b = outbox.enqueue(
            TENANT_B, 'same-key', 'reading_alert', make_payload('site-shared'))
        transport.queue('a-flaky', webhook.WebhookResponse(503),
                        webhook.WebhookResponse(204))

        first_a = delivery.dispatch_due(TENANT_A)[0]
        self.assertEqual(
            (first_a.event_id, first_a.status, first_a.endpoint_ids,
             first_a.attempts_recorded, first_a.next_attempt_at),
            (event_a['id'], 'failed', ('a-flaky', 'a-good'), 2, 3060.0))
        self.assertEqual(outbox.get_event(TENANT_A, event_a['id'])
                         ['status'], 'failed')
        # Tenant B's event was untouched by tenant A's dispatch.
        pending_b = outbox.get_event(TENANT_B, event_b['id'])
        self.assertEqual((pending_b['status'], pending_b['attempts']),
                         ('pending', 0))
        self.assertEqual([row['id'] for row in delivery.list_attempts(TENANT_A)],
                         [row['id'] for row in delivery.list_attempts(
                             TENANT_A, event_id=event_a['id'])])
        self.assertEqual(
            [(row['endpoint_id'], row['attempt'], row['outcome'],
              row['response_status'], row['error_code'], row['retryable'],
              row['next_attempt_at'])
             for row in delivery.list_attempts(TENANT_A)],
            [('a-flaky', 1, 'failed', 503, 'http_503', True, 3060.0),
             ('a-good', 1, 'succeeded', 204, None, False, None)])
        a_requests = [req for req in transport.requests
                      if req.tenant_id == TENANT_A]
        self.assertEqual([req.endpoint_id for req in a_requests],
                         ['a-flaky', 'a-good'])
        self.assertTrue(all(req.event_id == event_a['id'] for req in a_requests))
        self.assertTrue(webhook.verify_signature(
            SECRET_A, 3000, a_requests[0].body,
            a_requests[0].headers['X-Atlasiq-Signature']))
        self.assertFalse(webhook.verify_signature(
            SECRET_C, 3000, a_requests[0].body,
            a_requests[0].headers['X-Atlasiq-Signature']))

        # Tenant B dispatch uses only tenant B's endpoint and secret.
        report_b = delivery.dispatch_due(TENANT_B)[0]
        self.assertEqual(
            (report_b.event_id, report_b.status, report_b.endpoint_ids),
            (event_b['id'], 'sent', ('b-only',)))
        b_request = [req for req in transport.requests
                     if req.tenant_id == TENANT_B][0]
        self.assertEqual((b_request.url, b_request.event_id),
                         (URL_B, event_b['id']))
        self.assertTrue(webhook.verify_signature(
            SECRET_B, 3000, b_request.body,
            b_request.headers['X-Atlasiq-Signature']))
        self.assertFalse(webhook.verify_signature(
            SECRET_A, 3000, b_request.body,
            b_request.headers['X-Atlasiq-Signature']))
        self.assertEqual(
            [row['tenant_id'] for row in delivery.list_attempts(TENANT_B)],
            [TENANT_B])
        self.assertEqual(
            delivery.list_attempts(TENANT_A, event_id=event_b['id']), [])
        self.assertEqual(
            delivery.list_attempts(TENANT_B, event_id=event_a['id']), [])
        self.assertEqual(delivery.list_attempts('ten_missing'), [])
        self.assertEqual(
            [row['endpoint_id'] for row in delivery.list_endpoints(TENANT_A)],
            ['a-flaky', 'a-good'])
        self.assertEqual(
            [row['endpoint_id'] for row in delivery.list_endpoints(TENANT_B)],
            ['b-only'])

        # Retry round re-attempts both matched endpoints (at-least-once);
        # per-endpoint attempt counters advance and event completes sent.
        clock[0] = 3060.0
        second_a = delivery.dispatch_due(TENANT_A)[0]
        self.assertEqual(
            (second_a.status, second_a.attempts_recorded,
             second_a.next_attempt_at), ('sent', 2, None))
        self.assertEqual(outbox.get_event(TENANT_A, event_a['id'])
                         ['status'], 'sent')
        self.assertEqual(
            [(row['endpoint_id'], row['attempt'], row['outcome'],
              row['response_status'], row['next_attempt_at'])
             for row in delivery.list_attempts(
                 TENANT_A, event_id=event_a['id'])],
            [('a-flaky', 1, 'failed', 503, 3060.0),
             ('a-good', 1, 'succeeded', 204, None),
             ('a-flaky', 2, 'succeeded', 204, None),
             ('a-good', 2, 'succeeded', 204, None)])
        self.assertEqual(
            len(delivery.list_attempts(TENANT_A, endpoint_id='a-flaky')), 2)
        self.assertEqual(
            delivery.list_attempts(TENANT_A, limit='bad')[0]['endpoint_id'],
            'a-flaky')
        self.assertEqual(
            len(delivery.list_attempts(TENANT_A, limit=0, offset=-5)), 1)

        # Rotating an endpoint secret replaces metadata without exposing it and
        # new signatures verify with the rotated secret only.
        delivery.register_endpoint(TENANT_B, 'b-only', URL_B, SECRET_ROTATED)
        self.assertEqual(len(delivery.list_endpoints(TENANT_B)), 1)
        self.assertNotIn(SECRET_ROTATED, repr(delivery.list_endpoints(TENANT_B)))
        self.assertNotIn(SECRET_B, repr(delivery._endpoints))
        self.assertNotIn(SECRET_ROTATED, repr(delivery._endpoints))
        rotated_event = outbox.enqueue(
            TENANT_B, 'rotated-key', 'reading_alert', make_payload('site-rot'))
        rotated_report = delivery.dispatch_due(TENANT_B)[0]
        self.assertEqual((rotated_report.event_id, rotated_report.status),
                         (rotated_event['id'], 'sent'))
        rotated_request = transport.requests[-1]
        self.assertTrue(webhook.verify_signature(
            SECRET_ROTATED, 3060, rotated_request.body,
            rotated_request.headers['X-Atlasiq-Signature']))
        self.assertFalse(webhook.verify_signature(
            SECRET_B, 3060, rotated_request.body,
            rotated_request.headers['X-Atlasiq-Signature']))

        # Mixed success + permanent failure: event dead, both attempts recorded.
        delivery.register_endpoint(TENANT_C, 'c-ok', URL_C, SECRET_C)
        delivery.register_endpoint(
            TENANT_C, 'c-deny', 'https://hooks.example.invalid/a310/deny',
            SECRET_D)
        transport.queue('c-deny', webhook.WebhookResponse(401))
        mixed_event = outbox.enqueue(
            TENANT_C, 'mixed-key', 'reading_alert', make_payload('site-c'))
        mixed_report = delivery.dispatch_due(TENANT_C)[0]
        self.assertEqual(
            (mixed_report.status, mixed_report.attempts_recorded,
             mixed_report.next_attempt_at), ('dead', 2, None))
        mixed = outbox.get_event(TENANT_C, mixed_event['id'])
        self.assertEqual(
            (mixed['status'], mixed['attempts'], mixed['last_error']),
            ('dead', 1, 'http_401'))
        self.assertEqual(
            [(row['endpoint_id'], row['outcome'], row['response_status'],
              row['retryable'], row['next_attempt_at'])
             for row in delivery.list_attempts(TENANT_C)],
            [('c-deny', 'failed', 401, False, None),
             ('c-ok', 'succeeded', 204, False, None)])
        self.assertEqual(outbox.list_due(TENANT_C), [])

        # Attempt ledger is append-only (tamper rejected) and persists across
        # close/reopen; outbox state persists too.
        attempts_path = Path(root) / 'attempts.sqlite3'
        row_id = delivery.list_attempts(TENANT_A)[0]['id']
        for query in (
                f"UPDATE {webhook.TABLE} SET outcome='succeeded' WHERE id=?"):
            with self.assertRaises(sqlite3.DatabaseError):
                delivery._db.execute(query, (row_id,))
            delivery._db.rollback()
        with self.assertRaises(sqlite3.DatabaseError):
            delivery._db.execute(
                f'DELETE FROM {webhook.TABLE} WHERE id=?', (row_id,))
        delivery._db.rollback()
        self.assertEqual(len(delivery.list_attempts(TENANT_A)), 4)

        delivery.close()
        outbox.close()
        reopened_outbox = PilotEventOutbox(
            Path(root) / 'outbox.sqlite3', max_payload_bytes=512,
            max_attempts=3, base_backoff_seconds=60.0,
            backoff_multiplier=2.0, max_backoff_seconds=300.0,
            now=lambda: clock[0])
        self.addCleanup(reopened_outbox.close)
        reopened = webhook.PilotWebhookDelivery(
            reopened_outbox, attempts_path, transport=transport,
            now=lambda: clock[0])
        self.addCleanup(reopened.close)
        self.assertEqual(len(reopened.list_attempts(TENANT_A)), 4)
        self.assertEqual(len(reopened.list_attempts(TENANT_B)), 2)
        self.assertEqual(
            reopened_outbox.get_event(TENANT_A, event_a['id'])['status'],
            'sent')
        self.assertEqual(
            reopened_outbox.get_event(TENANT_C, mixed_event['id'])['status'],
            'dead')
        self.assertEqual(reopened.dispatch_due(TENANT_A), [])

    def test_determinism_signature_validation_secret_safety_and_bounds(self):
        def run_once():
            temp = tempfile.TemporaryDirectory()
            self.addCleanup(temp.cleanup)
            clock = [1234.75]
            transport = RouterTransport()
            outbox = PilotEventOutbox(
                Path(temp.name) / 'outbox.sqlite3', max_payload_bytes=512,
                max_attempts=3, base_backoff_seconds=60.0,
                backoff_multiplier=2.0, max_backoff_seconds=300.0,
                now=lambda: clock[0])
            delivery = webhook.PilotWebhookDelivery(
                outbox, Path(temp.name) / 'attempts.sqlite3',
                transport=transport, now=lambda: clock[0])
            try:
                delivery.register_endpoint(
                    TENANT_A, 'det', URL_A, SECRET_A)
                outbox.enqueue(
                    TENANT_A, 'det-key', 'reading_alert', make_payload())
                report = delivery.dispatch_due(TENANT_A)[0]
                request = transport.requests[0]
                return (
                    request.url, request.method, request.event_id,
                    request.event_type, request.tenant_id, request.endpoint_id,
                    request.attempt, request.body,
                    sorted(request.headers.items()),
                    (report.event_id, report.status, report.endpoint_ids,
                     report.attempts_recorded, report.next_attempt_at),
                    delivery.list_attempts(TENANT_A),
                )
            finally:
                delivery.close()
                outbox.close()

        first = run_once()
        second = run_once()
        self.assertEqual(first, second)
        self.assertEqual(first[7], json.dumps({
            'created_at': 1234.75, 'event_id': 1, 'event_type': 'reading_alert',
            'idempotency_key': 'det-key', 'payload': make_payload(),
            'tenant_id': TENANT_A}, sort_keys=True,
            separators=(',', ':')).encode('utf-8'))
        header_map = dict(first[8])
        self.assertEqual(header_map['X-Atlasiq-Timestamp'], '1234')
        self.assertTrue(webhook.verify_signature(
            SECRET_A, 1234, first[7], header_map['X-Atlasiq-Signature']))

        # Signature/timestamp/skew validation boundaries.
        body = b'{"synthetic":true}'
        sig = webhook.compute_signature(SECRET_A, 500, body)
        manual = 'sha256=' + hmac.new(
            SECRET_A.encode('utf-8'), b'500.' + body,
            hashlib.sha256).hexdigest()
        self.assertEqual(sig, manual)
        self.assertTrue(webhook.verify_signature(SECRET_A, 500, body, sig))
        self.assertTrue(webhook.verify_signature(
            SECRET_A, 500, body, sig, tolerance_seconds=30, now=530))
        self.assertTrue(webhook.verify_signature(
            SECRET_A, 500, body, sig, tolerance_seconds=30, now=470))
        self.assertFalse(webhook.verify_signature(
            SECRET_A, 500, body, sig, tolerance_seconds=30, now=531))
        self.assertFalse(webhook.verify_signature(
            SECRET_A, 500, body, sig, tolerance_seconds=30, now=469))
        self.assertTrue(webhook.verify_signature(
            SECRET_A, 500, bytearray(body), sig))
        for bad_sig in ('', 'sha256=', 'sha256=' + '0' * 64,
                        'SHA256=' + 'a' * 64, None, 123, []):
            self.assertFalse(webhook.verify_signature(
                SECRET_A, 500, body, bad_sig))
        for bad in (True, 500.0, '500', None):
            with self.assertRaises(webhook.WebhookValidationError):
                webhook.compute_signature(SECRET_A, bad, body)
            with self.assertRaises(webhook.WebhookValidationError):
                webhook.verify_signature(SECRET_A, bad, body, sig)
        with self.assertRaises(webhook.WebhookValidationError):
            webhook.compute_signature(SECRET_A, 500, 'not-bytes')
        for kwargs in (
                {'tolerance_seconds': -1, 'now': 500},
                {'tolerance_seconds': math.nan, 'now': 500},
                {'tolerance_seconds': True, 'now': 500},
                {'tolerance_seconds': 30, 'now': None},
                {'tolerance_seconds': 30, 'now': math.inf}):
            with self.assertRaises(webhook.WebhookValidationError):
                webhook.verify_signature(SECRET_A, 500, body, sig, **kwargs)

        # Invalid endpoint/url/secret inputs never echo secret or URL text.
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        clock = [4000.0]
        transport = RouterTransport()
        outbox, delivery = self.make_stack(
            temp.name, clock, transport, max_attempts=2)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            for bad_secret in (
                    'short', ' ' + SECRET_A, SECRET_A + ' ',
                    'SYNTHETIC_A310_BAD_SECRET\n', 'x' * 257, None, 42):
                with self.assertRaises(webhook.WebhookValidationError) as exc:
                    delivery.register_endpoint(
                        TENANT_A, 'ep', URL_A, bad_secret)
                self.assertEqual(str(exc.exception), 'endpoint secret is invalid')
                self.assertNotIn('SYNTHETIC_A310_BAD_SECRET',
                                 str(exc.exception))
            secret_url = ('https://hooks.example.invalid/x?token='
                          + REPR_SECRET_MARKER)
            for bad_url in (
                    'http://hooks.example.invalid/x',
                    'https://user:pass@hooks.example.invalid/x',
                    secret_url,
                    'https://hooks.example.invalid/x#frag',
                    'https://hooks.example.invalid/x?q=1',
                    'https://localhost/x',
                    'https://hooks.example.invalid\\x',
                    'https://hooks.example.invalid/x\n',
                    'ftp://hooks.example.invalid/x',
                    'https://hooks.example.invalid:99999/x',
                    'x' * 2049, None, []):
                with self.assertRaises(webhook.WebhookValidationError) as exc:
                    delivery.register_endpoint(
                        TENANT_A, 'ep', bad_url, SECRET_A)
                self.assertIn('endpoint url must be', str(exc.exception))
                self.assertNotIn(REPR_SECRET_MARKER, str(exc.exception))
                self.assertNotIn('token=', str(exc.exception))
            for bad_tenant in (None, '', ' ten', 'ten ', 'x' * 201,
                               'ten\n', 42, []):
                with self.assertRaises(webhook.WebhookValidationError):
                    delivery.register_endpoint(
                        bad_tenant, 'ep', URL_A, SECRET_A)
                with self.assertRaises(webhook.WebhookValidationError):
                    delivery.list_endpoints(bad_tenant)
                with self.assertRaises(webhook.WebhookValidationError):
                    delivery.dispatch_due(bad_tenant)
                with self.assertRaises(webhook.WebhookValidationError):
                    delivery.list_attempts(bad_tenant)
            for bad_endpoint in ('', ' ep', 'ep ', 'has space', 'x' * 65,
                                 None, 3, []):
                with self.assertRaises(webhook.WebhookValidationError):
                    delivery.register_endpoint(
                        TENANT_A, bad_endpoint, URL_A, SECRET_A)
                if bad_endpoint is not None:
                    with self.assertRaises(webhook.WebhookValidationError):
                        delivery.list_attempts(
                            TENANT_A, endpoint_id=bad_endpoint)
            for bad_types in ((), [], 'reading_alert', ['UPPER'], 'x' * 100,
                              ('reading_alert',) * 51, [3]):
                with self.assertRaises(webhook.WebhookValidationError):
                    delivery.register_endpoint(
                        TENANT_A, 'ep', URL_A, SECRET_A,
                        event_types=bad_types)
            with self.assertRaises(webhook.WebhookValidationError):
                delivery.register_endpoint(
                    TENANT_A, 'ep', URL_A, SECRET_A, enabled='yes')
            for bad_limit in (0, -1, 501, True, '1', None):
                with self.assertRaises(webhook.WebhookValidationError):
                    delivery.dispatch_due(TENANT_A, limit=bad_limit)
            for bad_event_id in (0, -1, True, '1', 1.5, []):
                with self.assertRaises(webhook.WebhookValidationError):
                    delivery.list_attempts(TENANT_A, event_id=bad_event_id)
            with self.assertRaises(webhook.WebhookValidationError):
                webhook.PilotWebhookDelivery(
                    outbox, ':memory:', transport='not-callable')
            with self.assertRaises(webhook.WebhookValidationError):
                webhook.PilotWebhookDelivery(
                    object(), ':memory:', transport=lambda req: None)
            with self.assertRaises(webhook.WebhookValidationError):
                webhook.PilotWebhookDelivery(
                    outbox, ':memory:', transport=lambda req: None,
                    now='not-callable')
            with self.assertRaises(webhook.WebhookValidationError) as exc:
                webhook.compute_signature(
                    'tiny', 1, b'body')
            self.assertEqual(str(exc.exception), 'endpoint secret is invalid')
        self.assertEqual(out.getvalue() + err.getvalue(), '')
        # Root HTTPS URL without a path is accepted; valid endpoint metadata
        # contains no secret.
        root_meta = delivery.register_endpoint(
            TENANT_D, 'root-hook', 'https://hooks.example.invalid',
            SECRET_D)
        self.assertEqual(root_meta['url'], 'https://hooks.example.invalid')
        self.assertNotIn(SECRET_D, repr(root_meta))
        self.assertNotIn(SECRET_D, repr(delivery._endpoints))

        # Invalid clock/storage path fails safely with fixed messages.
        bad_clock = webhook.PilotWebhookDelivery(
            outbox, ':memory:', transport=transport, now=lambda: math.nan)
        self.addCleanup(bad_clock.close)
        bad_clock.register_endpoint(TENANT_D, 'nan-hook', URL_D, SECRET_D)
        outbox.enqueue(
            TENANT_D, 'nan-clock-key', 'reading_alert', make_payload('site-nan'))
        with self.assertRaises(webhook.WebhookStorageError):
            bad_clock.dispatch_due(TENANT_D)
        with self.assertRaises(webhook.WebhookStorageError):
            closed = webhook.PilotWebhookDelivery(
                outbox, ':memory:', transport=transport, now=lambda: 1.0)
            closed.close()
            closed.list_attempts(TENANT_A)
        self.assertEqual(webhook.WebhookResponse(204).status_code, 204)

    def test_concurrent_dispatches_record_each_attempt_once(self):
        root = self.temp_root()
        clock = [5000.0]
        lock = threading.Lock()

        class LockedTransport(RouterTransport):
            def __call__(self, request):
                with lock:
                    return super().__call__(request)

        transport = LockedTransport()
        transport.queue('concurrent', webhook.WebhookResponse(204),
                        webhook.WebhookResponse(204))
        outbox, delivery = self.make_stack(
            root, clock, transport, max_attempts=3)
        delivery.register_endpoint(TENANT_A, 'concurrent', URL_A, SECRET_A)
        event = outbox.enqueue(
            TENANT_A, 'concurrent-key', 'reading_alert', make_payload())

        def worker(_index):
            return delivery.dispatch_due(TENANT_A)

        with ThreadPoolExecutor(max_workers=4) as pool:
            reports = list(pool.map(worker, range(4)))
        flat = [item for batch in reports for item in batch]
        # The delivery lock serializes dispatch: one worker processes the due
        # event; subsequent workers see it already sent and return no reports.
        self.assertEqual(len(flat), 1)
        self.assertEqual((flat[0].event_id, flat[0].status),
                         (event['id'], 'sent'))
        self.assertEqual(len(delivery.list_attempts(TENANT_A)), 1)
        self.assertEqual(outbox.get_event(TENANT_A, event['id'])['status'],
                         'sent')
        self.assertEqual(len(transport.requests), 1)


if __name__ == '__main__':
    unittest.main()
