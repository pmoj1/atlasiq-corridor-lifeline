"""A290: tenant-scoped customer feedback backend tests.

Synthetic data only (disposable temp SQLite, loopback server and test-only
.invalid accounts). Covers validation/length limits, status workflow,
pagination/filtering, per-tenant summary counts with no cross-tenant leakage,
write/read rate guards, storage quota, audit trail and OpenAPI-facing shapes.
"""
import json
import re
import tempfile
import threading
import unittest
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import feedback_loop
from corridor_lifeline.feedback_loop import (
    FEEDBACK_CATEGORIES, FEEDBACK_STATUSES, FeedbackInvalidTransition,
    FeedbackQuotaExceeded, FeedbackStore, validate_feedback_status,
    validate_feedback_submission)
from corridor_lifeline.mining_server import MiningService

TOKEN = 'f' * 32
PASSWORD_A = 'synthetic-feedback-A1'
PASSWORD_B = 'synthetic-feedback-B1'
EMAIL_A = 'feedback.a@example.invalid'
EMAIL_B = 'feedback.b@example.invalid'
REQUEST_ID = re.compile(r'^[0-9a-f]{32}$')
UNSET = object()
SECRET_MARKER = 'SECRET-FEEDBACK-BODY-9173'
ERROR_KEYS = {'error', 'request_id'}


class FeedbackValidationTests(unittest.TestCase):
    def test_valid_submission_normalizes_and_ignores_unknown_fields(self):
        normalized, errors = validate_feedback_submission({
            'category': 'bug',
            'message': '  Synthetic feedback line one\nline two\twith tab  ',
            'title': '  Synthetic title  ',
            'tenant_id': 'ten_other', 'actor': 'spoof@example.invalid',
            'status': 'closed', 'id': 'fb_spoof',
        })
        self.assertEqual(errors, [])
        self.assertEqual(normalized, {
            'category': 'bug',
            'title': 'Synthetic title',
            'message': 'Synthetic feedback line one\nline two\twith tab',
        })
        # Title is optional and defaults to an empty string.
        normalized, errors = validate_feedback_submission({
            'category': 'feature', 'message': 'Synthetic feature request'})
        self.assertEqual(errors, [])
        self.assertEqual(normalized['title'], '')
        normalized, errors = validate_feedback_submission({
            'category': 'other', 'message': 'Synthetic request', 'title': None})
        self.assertEqual(errors, [])
        self.assertEqual(normalized['title'], '')

    def test_invalid_shapes_and_values_reject_without_echoing_input(self):
        cases = [
            None, [], 'text',
            {},
            {'category': 'bug'},
            {'message': 'Synthetic feedback'},
            {'category': 'BUG', 'message': 'Synthetic feedback'},
            {'category': 'unknown', 'message': 'Synthetic feedback'},
            {'category': 3, 'message': 'Synthetic feedback'},
            {'category': 'bug', 'message': 3},
            {'category': 'bug', 'message': '   \n\t  '},
            {'category': 'bug', 'message': 'Synthetic feedback', 'title': 3},
            {'category': 'bug', 'message': 'Synthetic feedback', 'title': ['x']},
            {'category': 'bug', 'message': 'Synthetic\x00feedback'},
            {'category': 'bug', 'message': 'Synthetic\x0bfeedback'},
            {'category': 'bug', 'message': 'Synthetic feedback', 'title': 'bad\ntitle'},
            {'category': 'bug', 'message': SECRET_MARKER * 300},
            {'category': 'bug', 'message': 'Synthetic feedback', 'title': 't' * 201},
        ]
        for body in cases:
            with self.subTest(body=body):
                normalized, errors = validate_feedback_submission(body)
                self.assertIsNone(normalized)
                self.assertTrue(errors)
                for error in errors:
                    self.assertIsInstance(error, str)
                    self.assertNotIn(SECRET_MARKER, error)
                    self.assertNotIn('\x00', error)

    def test_length_limits_accept_exact_max_and_reject_one_over(self):
        normalized, errors = validate_feedback_submission({
            'category': 'improvement',
            'message': 'm' * feedback_loop.MAX_FEEDBACK_MESSAGE,
            'title': 't' * feedback_loop.MAX_FEEDBACK_TITLE})
        self.assertEqual(errors, [])
        self.assertEqual(len(normalized['message']), 4000)
        self.assertEqual(len(normalized['title']), 200)
        _, errors = validate_feedback_submission({
            'category': 'improvement', 'message': 'm' * 4001})
        self.assertIn('message must be 4000 characters or fewer', errors)
        _, errors = validate_feedback_submission({
            'category': 'improvement', 'message': 'ok', 'title': 't' * 201})
        self.assertIn('title must be 200 characters or fewer', errors)

    def test_status_values_and_workflow_transition_map(self):
        self.assertEqual(FEEDBACK_STATUSES, ('new', 'triaged', 'actioned', 'closed'))
        self.assertEqual(FEEDBACK_CATEGORIES,
                         ('bug', 'feature', 'improvement', 'question', 'other'))
        for status in FEEDBACK_STATUSES:
            self.assertIsNone(validate_feedback_status(status))
        for bad in (None, '', 'open', 'NEW', 1, []):
            self.assertIsNotNone(validate_feedback_status(bad))
        self.assertEqual(set(feedback_loop.FEEDBACK_TRANSITIONS['new']),
                         {'triaged', 'closed'})
        self.assertEqual(set(feedback_loop.FEEDBACK_TRANSITIONS['triaged']),
                         {'actioned', 'closed'})
        self.assertEqual(set(feedback_loop.FEEDBACK_TRANSITIONS['actioned']),
                         {'closed'})
        self.assertEqual(set(feedback_loop.FEEDBACK_TRANSITIONS['closed']), set())


class FeedbackStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = FeedbackStore(':memory:')

    def tearDown(self):
        self.store.close()

    def add(self, tenant='ten_a', category='bug', message='Synthetic feedback',
            actor='a@example.invalid', title='Synthetic title'):
        return self.store.create_feedback(
            tenant, {'category': category, 'title': title, 'message': message},
            actor=actor)

    def test_create_list_filters_pagination_and_summary_for_one_tenant(self):
        first = self.add(message='Synthetic first')
        second = self.add(category='feature', message='Synthetic second')
        third = self.add(category='bug', message='Synthetic third')
        self.assertTrue(first['id'].startswith('fb_'))
        self.assertEqual(first['status'], 'new')
        self.assertEqual(first['tenant_id'], 'ten_a')
        self.assertEqual(first['actor'], 'a@example.invalid')
        self.assertEqual(first['updated_by'], 'a@example.invalid')
        self.assertIsNotNone(datetime.fromisoformat(first['created_at']).tzinfo)

        items = self.store.list_feedback('ten_a')
        self.assertEqual([item['id'] for item in items],
                         [third['id'], second['id'], first['id']])
        self.assertEqual([item['id'] for item in
                          self.store.list_feedback('ten_a', limit=1, offset=1)],
                         [second['id']])
        self.assertEqual([item['id'] for item in
                          self.store.list_feedback('ten_a', category='bug')],
                         [third['id'], first['id']])
        self.assertEqual(len(self.store.list_feedback('ten_a', status='triaged')), 0)
        self.assertEqual(self.store.list_feedback('other_tenant'), [])

        self.store.update_feedback_status('ten_a', second['id'], 'triaged',
                                           actor='ops@example.invalid')
        self.assertEqual([item['id'] for item in
                          self.store.list_feedback('ten_a', status='triaged')],
                         [second['id']])
        summary = self.store.summary('ten_a')
        self.assertEqual(summary['total'], 3)
        self.assertEqual(summary['by_status'],
                         {'new': 2, 'triaged': 1, 'actioned': 0, 'closed': 0})
        self.assertEqual(summary['by_category'],
                         {'bug': 2, 'feature': 1, 'improvement': 0,
                          'question': 0, 'other': 0})
        self.assertNotIn('ten_a', json.dumps(summary))
        self.assertNotIn('Synthetic', json.dumps(summary))

    def test_summary_empty_and_tenant_isolation(self):
        empty = self.store.summary('ten_empty')
        self.assertEqual(empty['total'], 0)
        self.assertEqual(set(empty['by_status']), set(FEEDBACK_STATUSES))
        self.assertEqual(set(empty['by_category']), set(FEEDBACK_CATEGORIES))
        self.assertTrue(all(value == 0 for value in empty['by_status'].values()))
        self.assertTrue(all(value == 0 for value in empty['by_category'].values()))

        own = self.add(tenant='ten_a', category='question')
        other = self.add(tenant='ten_b', category='bug')
        self.assertEqual(self.store.summary('ten_a')['total'], 1)
        self.assertEqual(self.store.summary('ten_a')['by_category']['question'], 1)
        self.assertEqual(self.store.summary('ten_a')['by_category']['bug'], 0)
        self.assertEqual(self.store.summary('ten_b')['total'], 1)
        self.assertEqual(self.store.list_feedback('ten_a')[0]['id'], own['id'])
        self.assertIsNone(self.store.get_feedback('ten_a', other['id']))
        self.assertIsNone(self.store.update_feedback_status(
            'ten_a', other['id'], 'triaged', actor='a@example.invalid'))
        self.assertEqual(self.store.get_feedback('ten_b', other['id'])['status'], 'new')

    def test_status_workflow_allows_only_forward_transitions(self):
        item = self.add()
        for next_status in ('triaged', 'actioned', 'closed'):
            updated = self.store.update_feedback_status(
                'ten_a', item['id'], next_status, actor='ops@example.invalid')
            self.assertEqual(updated['status'], next_status)
            self.assertEqual(updated['updated_by'], 'ops@example.invalid')
        with self.assertRaises(FeedbackInvalidTransition) as raised:
            self.store.update_feedback_status(
                'ten_a', item['id'], 'triaged', actor='ops@example.invalid')
        self.assertEqual((raised.exception.current, raised.exception.requested),
                         ('closed', 'triaged'))
        self.assertEqual(self.store.get_feedback('ten_a', item['id'])['status'], 'closed')

        skipped = self.add(message='Synthetic skip attempt')
        with self.assertRaises(FeedbackInvalidTransition):
            self.store.update_feedback_status(
                'ten_a', skipped['id'], 'actioned', actor='ops@example.invalid')
        self.assertEqual(self.store.get_feedback('ten_a', skipped['id'])['status'], 'new')
        # Closing directly from new/triaged is allowed; closed stays terminal.
        closed_direct = self.store.update_feedback_status(
            'ten_a', skipped['id'], 'closed', actor='ops@example.invalid')
        self.assertEqual(closed_direct['status'], 'closed')
        with self.assertRaises(ValueError):
            self.store.update_feedback_status(
                'ten_a', skipped['id'], 'bogus', actor='ops@example.invalid')

    def test_row_and_byte_quota_caps_reject_without_writing(self):
        capped = FeedbackStore(':memory:', max_feedback_per_tenant=1)
        try:
            capped.create_feedback('ten_a', {
                'category': 'bug', 'title': '', 'message': 'Synthetic one'},
                actor='a@example.invalid')
            with self.assertRaises(FeedbackQuotaExceeded):
                capped.create_feedback('ten_a', {
                    'category': 'bug', 'title': '', 'message': 'Synthetic two'},
                    actor='a@example.invalid')
            self.assertEqual(capped.summary('ten_a')['total'], 1)
            # A different tenant still has its own quota bucket.
            capped.create_feedback('ten_b', {
                'category': 'bug', 'title': '', 'message': 'Synthetic other'},
                actor='b@example.invalid')
        finally:
            capped.close()
        byte_capped = FeedbackStore(':memory:', max_bytes_per_tenant=5)
        try:
            with self.assertRaises(FeedbackQuotaExceeded):
                byte_capped.create_feedback('ten_a', {
                    'category': 'bug', 'title': '', 'message': 'too long'},
                    actor='a@example.invalid')
            self.assertEqual(byte_capped.summary('ten_a')['total'], 0)
        finally:
            byte_capped.close()

    def test_file_store_persists_across_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'pilot.sqlite3'
            first = FeedbackStore(path)
            try:
                item = first.create_feedback('ten_a', {
                    'category': 'other', 'title': '', 'message': 'Synthetic persisted'},
                    actor='a@example.invalid')
            finally:
                first.close()
            reopened = FeedbackStore(path)
            try:
                self.assertEqual(reopened.get_feedback('ten_a', item['id'])['message'],
                                 'Synthetic persisted')
            finally:
                reopened.close()


class FeedbackHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.cookie = ''
        self.tenant_a = self.service.auth.create_tenant('Synthetic Operator A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic Operator B')
        self.user_a = self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.user_b = self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'member')

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, method, path, *, body=None, raw=None, cookie=UNSET,
                csrf=True, origin=True, headers=None, content_type=None):
        h = {}
        if origin:
            h['Origin'] = self.base
        if csrf:
            h['X-AtlasIQ-Token'] = self.service.csrf
        if cookie is UNSET:
            cookie = self.cookie
        if cookie:
            h['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
            if content_type:
                h['Content-Type'] = content_type
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            h['Content-Type'] = content_type or 'application/json'
        h.update(headers or {})
        req = Request(self.base + path, data=data, headers=h, method=method)
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw_resp = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        payload = (json.loads(raw_resp)
                   if 'json' in ctype and raw_resp else raw_resp)
        return resp.status, payload, resp.headers

    def login(self, email=EMAIL_A, password=PASSWORD_A):
        status, payload, headers = self.request(
            'POST', '/api/pilot/login', body={'email': email, 'password': password},
            cookie='')
        self.assertEqual(status, 200, payload)
        self.cookie = headers['Set-Cookie'].split(';', 1)[0]
        return payload, headers

    def shared_login(self):
        status, _, headers = self.request(
            'POST', '/api/login', body={'token': TOKEN}, cookie='')
        self.assertEqual(status, 200)
        return headers['Set-Cookie'].split(';', 1)[0]

    def create(self, category='bug', message='Synthetic feedback message',
               title='Synthetic title', cookie=UNSET, **extra):
        body = {'category': category, 'message': message, 'title': title}
        body.update(extra)
        return self.request('POST', '/api/pilot/feedback', body=body, cookie=cookie)

    def update_status(self, feedback_id, status, cookie=UNSET, **extra):
        body = {'feedback_id': feedback_id, 'status': status}
        body.update(extra)
        return self.request('POST', '/api/pilot/feedback/status', body=body,
                            cookie=cookie)

    def assert_error_envelope(self, response, status, error=None,
                              keys=ERROR_KEYS):
        got, payload, headers = response
        self.assertEqual(got, status, payload)
        self.assertIsInstance(payload, dict, payload)
        self.assertTrue(payload['error'])
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertRegex(payload['request_id'], REQUEST_ID)
        self.assertEqual(set(payload), set(keys), payload)
        if error is not None:
            self.assertEqual(payload['error'], error)
        return payload

    def test_auth_and_origin_csrf_matrix_rejects_without_writing(self):
        self.login()
        shared = self.shared_login()
        routes = [
            ('GET', '/api/pilot/feedback', None),
            ('GET', '/api/pilot/feedback/summary', None),
            ('POST', '/api/pilot/feedback',
             {'category': 'bug', 'message': 'Synthetic auth probe'}),
            ('POST', '/api/pilot/feedback/status',
             {'feedback_id': 'fb_missing', 'status': 'triaged'}),
        ]
        for identity, cookie in (('missing', ''),
                                 ('invalid', 'atlasiq_pilot_session=invalid'),
                                 ('shared-token', shared)):
            for method, path, body in routes:
                with self.subTest(identity=identity, method=method, path=path):
                    response = self.request(method, path, body=body, cookie=cookie)
                    self.assert_error_envelope(
                        response, 401, 'Sign in with a pilot account to continue.')
        bad_headers = [
            {'Host': 'evil.test'},
            {'Origin': 'https://evil.test'},
            {'Origin': ''},
            {'X-AtlasIQ-Token': ''},
            {'X-AtlasIQ-Token': 'wrong'},
            {'X-AtlasIQ-Token': 'é'},
        ]
        for name, path, body in (
                ('create', '/api/pilot/feedback',
                 {'category': 'bug', 'message': 'Synthetic csrf probe'}),
                ('status', '/api/pilot/feedback/status',
                 {'feedback_id': 'fb_missing', 'status': 'triaged'})):
            for extra in bad_headers:
                with self.subTest(route=name, headers=extra):
                    response = self.request('POST', path, body=body,
                                            headers=extra)
                    expected_error = (
                        'Host not allowed' if 'Host' in extra
                        else 'Same-origin authorization required. Reload the page.')
                    self.assert_error_envelope(response, 403, expected_error)
        for path in ('/api/pilot/feedback', '/api/pilot/feedback/summary'):
            self.assert_error_envelope(
                self.request('GET', path, headers={'Host': 'evil.test'}),
                403, 'Host not allowed')
        # No rejected request wrote feedback for either tenant.
        self.login()
        status, payload, _ = self.request('GET', '/api/pilot/feedback')
        self.assertEqual(status, 200)
        self.assertEqual(payload['count'], 0)
        self.login(EMAIL_B, PASSWORD_B)
        self.assertEqual(self.request('GET', '/api/pilot/feedback')[1]['count'], 0)

    def test_submission_validation_spoofed_identity_and_limits(self):
        self.login()
        status, payload, headers = self.create(
            category='bug',
            message='  Synthetic submitted feedback  ',
            title='  Synthetic submitted title  ',
            tenant_id=self.tenant_b, actor='spoof@example.invalid',
            status='closed', id='fb_spoofed', source='spoof')
        self.assertEqual(status, 201, payload)
        self.assertEqual(set(payload), {'feedback'})
        self.assertNotIn('request_id', payload)
        self.assertRegex(headers.get('X-Request-ID', ''), REQUEST_ID)
        feedback = payload['feedback']
        self.assertEqual(set(feedback), {
            'id', 'tenant_id', 'category', 'title', 'message', 'status',
            'created_at', 'updated_at', 'actor', 'updated_by'})
        self.assertTrue(feedback['id'].startswith('fb_'))
        self.assertNotEqual(feedback['id'], 'fb_spoofed')
        self.assertEqual(feedback['tenant_id'], self.tenant_a)
        self.assertEqual(feedback['actor'], EMAIL_A)
        self.assertEqual(feedback['updated_by'], EMAIL_A)
        self.assertEqual(feedback['status'], 'new')
        self.assertEqual(feedback['category'], 'bug')
        self.assertEqual(feedback['title'], 'Synthetic submitted title')
        self.assertEqual(feedback['message'], 'Synthetic submitted feedback')
        self.assertEqual(feedback['created_at'], feedback['updated_at'])
        self.assertIsNotNone(datetime.fromisoformat(
            feedback['created_at'].replace('Z', '+00:00')).tzinfo)

        invalid_bodies = [
            {'category': 'bug'},
            {'category': 'BUG', 'message': SECRET_MARKER},
            {'category': 'unknown', 'message': SECRET_MARKER},
            {'category': 'bug', 'message': '   '},
            {'category': 'bug', 'message': 5},
            {'category': 'bug', 'message': SECRET_MARKER, 'title': 5},
            {'category': 'bug', 'message': 'm' * 4001},
            {'category': 'bug', 'message': SECRET_MARKER, 'title': 't' * 201},
            {'category': 'bug', 'message': SECRET_MARKER + '\x00'},
            {'category': 'bug', 'message': SECRET_MARKER, 'title': 'line\nbreak'},
        ]
        for body in invalid_bodies:
            with self.subTest(body=body):
                response = self.request('POST', '/api/pilot/feedback', body=body)
                error_payload = self.assert_error_envelope(
                    response, 422, 'Feedback validation failed',
                    keys={'error', 'errors', 'request_id'})
                self.assertIsInstance(error_payload['errors'], list)
                self.assertTrue(error_payload['errors'])
                blob = json.dumps(error_payload)
                self.assertNotIn(SECRET_MARKER, blob)
                self.assertNotIn('m' * 100, blob)
        # Malformed/oversized/non-object/duplicate-key JSON is a generic 400.
        for kwargs in (
                {'raw': b'not-json', 'content_type': 'application/json'},
                {'raw': b'{"category":"bug","category":"feature","message":"x"}',
                 'content_type': 'application/json'},
                {'raw': b'["not","object"]', 'content_type': 'application/json'},
                {'raw': b'{"category":"bug","message":"' + b'x' * 33000 + b'"}',
                 'content_type': 'application/json'},
                {'body': {'category': 'bug', 'message': 'Synthetic'},
                 'content_type': 'text/plain'}):
            with self.subTest(kwargs=kwargs):
                response = self.request('POST', '/api/pilot/feedback', **kwargs)
                self.assertEqual(response[0], 400, response[1])
                self.assertIn('error', response[1])
        # Only the one valid submission exists.
        self.assertEqual(self.request('GET', '/api/pilot/feedback')[1]['count'], 1)
        self.assertEqual(
            self.service.feedback_store.get_feedback(
                self.tenant_a, feedback['id'])['message'],
            'Synthetic submitted feedback')
        self.assertIsNone(self.service.feedback_store.get_feedback(
            self.tenant_b, feedback['id']))

    def test_list_filters_pagination_and_query_validation(self):
        self.login()
        created = []
        for category, message in (('bug', 'Synthetic one'),
                                  ('feature', 'Synthetic two'),
                                  ('bug', 'Synthetic three')):
            status, payload, _ = self.create(category=category, message=message)
            self.assertEqual(status, 201, payload)
            created.append(payload['feedback'])
        status, payload, _ = self.update_status(created[1]['id'], 'triaged')
        self.assertEqual(status, 200, payload)

        status, listing, _ = self.request('GET', '/api/pilot/feedback')
        self.assertEqual(status, 200)
        self.assertEqual(set(listing), {'items', 'count'})
        self.assertEqual(listing['count'], 3)
        self.assertEqual([item['id'] for item in listing['items']],
                         [created[2]['id'], created[1]['id'], created[0]['id']])
        status, listing, _ = self.request(
            'GET', '/api/pilot/feedback?limit=1&offset=1')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in listing['items']],
                         [created[1]['id']])
        status, listing, _ = self.request(
            'GET', '/api/pilot/feedback?category=bug')
        self.assertEqual(status, 200)
        self.assertEqual({item['id'] for item in listing['items']},
                         {created[0]['id'], created[2]['id']})
        status, listing, _ = self.request(
            'GET', '/api/pilot/feedback?status=triaged')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in listing['items']],
                         [created[1]['id']])
        status, listing, _ = self.request(
            'GET', '/api/pilot/feedback?status=triaged&category=bug')
        self.assertEqual(status, 200)
        self.assertEqual(listing, {'items': [], 'count': 0})

        bad_queries = [
            ('limit=0', 'Invalid limit; use an integer from 1 to 500'),
            ('limit=-1', 'Invalid limit; use an integer from 1 to 500'),
            ('limit=501', 'Invalid limit; use an integer from 1 to 500'),
            ('limit=abc', 'Invalid limit; use an integer from 1 to 500'),
            ('limit=1&limit=2', 'Invalid limit; use an integer from 1 to 500'),
            ('offset=-1', 'Invalid offset; use an integer from 0 to 100000'),
            ('offset=100001', 'Invalid offset; use an integer from 0 to 100000'),
            ('offset=abc', 'Invalid offset; use an integer from 0 to 100000'),
            ('status=unknown',
             'Invalid status filter; use new, triaged, actioned or closed'),
            ('status=', 'Invalid status filter; use new, triaged, actioned or closed'),
            ('status=new&status=closed',
             'Invalid status filter; use new, triaged, actioned or closed'),
            ('category=unknown',
             'Invalid category filter; use bug, feature, improvement, question or other'),
            ('category=',
             'Invalid category filter; use bug, feature, improvement, question or other'),
            ('category=bug&category=other',
             'Invalid category filter; use bug, feature, improvement, question or other'),
        ]
        for query, error in bad_queries:
            with self.subTest(query=query):
                self.assert_error_envelope(
                    self.request('GET', '/api/pilot/feedback?' + query),
                    422, error)
        # Another tenant sees none of tenant A's items.
        self.login(EMAIL_B, PASSWORD_B)
        status, other, _ = self.request('GET', '/api/pilot/feedback')
        self.assertEqual(status, 200)
        self.assertEqual(other, {'items': [], 'count': 0})

    def test_status_workflow_and_cross_tenant_denial(self):
        self.login()
        status, payload, _ = self.create(message='Synthetic workflow item')
        self.assertEqual(status, 201, payload)
        feedback_id = payload['feedback']['id']
        statuses = []
        for next_status in ('triaged', 'actioned', 'closed'):
            status, updated, _ = self.update_status(feedback_id, next_status)
            self.assertEqual(status, 200, updated)
            self.assertEqual(set(updated), {'feedback'})
            self.assertEqual(updated['feedback']['status'], next_status)
            self.assertEqual(updated['feedback']['updated_by'], EMAIL_A)
            self.assertEqual(updated['feedback']['tenant_id'], self.tenant_a)
            statuses.append(updated['feedback']['status'])
        self.assertEqual(statuses, ['triaged', 'actioned', 'closed'])

        for invalid in ('triaged', 'actioned', 'new', 'closed'):
            with self.subTest(invalid=invalid):
                status, payload, _ = self.update_status(feedback_id, invalid)
                self.assertEqual(status, 422, payload)
                self.assertEqual(payload['error'],
                                 'Invalid feedback status transition')
                self.assertEqual(set(payload),
                                 {'error', 'errors', 'request_id'})
                self.assertIsInstance(payload['errors'], list)
        self.assertEqual(
            self.service.feedback_store.get_feedback(self.tenant_a, feedback_id)['status'],
            'closed')

        status, second, _ = self.create(message='Synthetic skip item')
        self.assertEqual(status, 201, second)
        second_id = second['feedback']['id']
        status, payload, _ = self.update_status(second_id, 'actioned')
        self.assertEqual(status, 422, payload)
        self.assertEqual(payload['error'], 'Invalid feedback status transition')
        self.assertEqual(
            self.service.feedback_store.get_feedback(self.tenant_a, second_id)['status'],
            'new')
        # Direct close from new is allowed.
        status, payload, _ = self.update_status(second_id, 'closed')
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['feedback']['status'], 'closed')

        # Missing and foreign IDs are indistinguishable 404s; foreign unchanged.
        self.login(EMAIL_B, PASSWORD_B)
        status, other_payload, _ = self.create(message='Synthetic tenant B item')
        self.assertEqual(status, 201, other_payload)
        other_id = other_payload['feedback']['id']
        for target in (feedback_id, 'fb_does_not_exist'):
            with self.subTest(target=target):
                self.assert_error_envelope(
                    self.update_status(target, 'triaged'), 404,
                    'Feedback not found')
        status, b_list, _ = self.request('GET', '/api/pilot/feedback')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in b_list['items']], [other_id])
        self.login()
        self.assertEqual(
            self.service.feedback_store.get_feedback(self.tenant_a, feedback_id)['status'],
            'closed')
        self.assertEqual(
            self.service.feedback_store.get_feedback(self.tenant_b, other_id)['status'],
            'new')

        # Status field validation (missing/wrong types/unknown values).
        for body in (
                {},
                {'feedback_id': feedback_id},
                {'status': 'triaged'},
                {'feedback_id': '', 'status': 'triaged'},
                {'feedback_id': 3, 'status': 'triaged'},
                {'feedback_id': 'f' * 129, 'status': 'triaged'},
                {'feedback_id': 'fb_x\x01', 'status': 'triaged'},
                {'feedback_id': feedback_id, 'status': 'unknown'},
                {'feedback_id': feedback_id, 'status': 3}):
            with self.subTest(body=body):
                payload = self.assert_error_envelope(
                    self.request('POST', '/api/pilot/feedback/status', body=body),
                    422, 'Feedback validation failed',
                    keys={'error', 'errors', 'request_id'})
                self.assertTrue(payload['errors'])

    def test_summary_counts_by_status_category_without_cross_tenant_leak(self):
        self.login()
        status, empty, _ = self.request('GET', '/api/pilot/feedback/summary')
        self.assertEqual(status, 200)
        self.assertEqual(set(empty), {'total', 'by_status', 'by_category'})
        self.assertEqual(empty['total'], 0)
        self.assertEqual(set(empty['by_status']), set(FEEDBACK_STATUSES))
        self.assertEqual(set(empty['by_category']), set(FEEDBACK_CATEGORIES))
        self.assertTrue(all(v == 0 for v in empty['by_status'].values()))
        self.assertTrue(all(v == 0 for v in empty['by_category'].values()))

        created = {}
        for key, category, message in (
                ('a1', 'bug', 'Synthetic A one'),
                ('a2', 'bug', 'Synthetic A two'),
                ('a3', 'feature', 'Synthetic A three'),
                ('b1', 'bug', 'Synthetic B one')):
            tenant_cookie = None
            if key == 'b1':
                self.login(EMAIL_B, PASSWORD_B)
            elif not created:
                tenant_cookie = self.cookie
            status, payload, _ = self.create(category=category, message=message)
            self.assertEqual(status, 201, payload)
            created[key] = payload['feedback']
        # A1 triaged, A2 triaged->actioned, A3 closed; B1 remains new.
        self.login()
        self.assertEqual(self.update_status(created['a1']['id'], 'triaged')[0], 200)
        self.assertEqual(self.update_status(created['a3']['id'], 'closed')[0], 200)
        status, summary, headers = self.request(
            'GET', '/api/pilot/feedback/summary')
        self.assertEqual(status, 200)
        self.assertEqual(summary['total'], 3)
        self.assertEqual(summary['by_status'],
                         {'new': 1, 'triaged': 1, 'actioned': 0, 'closed': 1})
        self.assertEqual(summary['by_category'],
                         {'bug': 2, 'feature': 1, 'improvement': 0,
                          'question': 0, 'other': 0})
        blob = json.dumps(summary) + json.dumps(dict(headers))
        self.assertNotIn('Synthetic', blob)
        self.assertNotIn(created['a1']['id'], blob)
        self.assertNotIn(self.tenant_b, blob)
        self.assertNotIn(self.tenant_a, json.dumps(summary))

        self.login(EMAIL_B, PASSWORD_B)
        status, summary_b, _ = self.request('GET', '/api/pilot/feedback/summary')
        self.assertEqual(status, 200)
        self.assertEqual(summary_b['total'], 1)
        self.assertEqual(summary_b['by_status'],
                         {'new': 1, 'triaged': 0, 'actioned': 0, 'closed': 0})
        self.assertEqual(summary_b['by_category'],
                         {'bug': 1, 'feature': 0, 'improvement': 0,
                          'question': 0, 'other': 0})

    def test_write_and_read_rate_guards_and_storage_quota(self):
        self.login()
        self.service.pilot_write_limit = 1
        status, payload, _ = self.create(message='Synthetic rate one')
        self.assertEqual(status, 201, payload)
        self.assert_error_envelope(
            self.create(message='Synthetic rate two'), 429,
            'Too many pilot write requests; wait one minute')
        self.assert_error_envelope(
            self.update_status(payload['feedback']['id'], 'triaged'), 429,
            'Too many pilot write requests; wait one minute')
        self.assertEqual(self.request('GET', '/api/pilot/feedback')[1]['count'], 1)
        # The rejected write did not move the status and a fresh tenant bucket works.
        self.login(EMAIL_B, PASSWORD_B)
        status, b_payload, _ = self.create(message='Synthetic B rate one')
        self.assertEqual(status, 201, b_payload)

    def test_read_rate_limit_and_storage_quota_guards(self):
        self.login()
        self.service.feedback_store.max_feedback_per_tenant = 1
        status, payload, _ = self.create(message='Synthetic quota one')
        self.assertEqual(status, 201, payload)
        self.assert_error_envelope(
            self.create(message='Synthetic quota two'), 429,
            'Feedback storage quota reached; no feedback saved')
        self.assertEqual(self.request('GET', '/api/pilot/feedback')[1]['count'], 1)

        self.service.pilot_read_limit = 1
        # GET list above already consumed the one read allowed in this minute.
        self.assert_error_envelope(
            self.request('GET', '/api/pilot/feedback/summary'), 429,
            'Too many pilot read requests; wait one minute')

    def test_audit_entries_chain_and_no_message_text_leak(self):
        self.login()
        status, payload, _ = self.create(
            category='feature', message=SECRET_MARKER, title=SECRET_MARKER)
        self.assertEqual(status, 201, payload)
        feedback_id = payload['feedback']['id']
        status, _, _ = self.update_status(feedback_id, 'triaged')
        self.assertEqual(status, 200)
        status, _, _ = self.update_status(feedback_id, 'triaged')
        self.assertEqual(status, 422)
        status, audit, _ = self.request('GET', '/api/pilot/audit')
        self.assertEqual(status, 200)
        actions = [item['action'] for item in audit['items']]
        self.assertIn('feedback_created', actions)
        self.assertIn('feedback_status_changed', actions)
        self.assertIn('feedback_status_rejected', actions)
        created = next(item for item in audit['items']
                       if item['action'] == 'feedback_created')
        self.assertEqual(created['tenant_id'], self.tenant_a)
        self.assertEqual(created['actor'], EMAIL_A)
        self.assertEqual(created['entity_id'], feedback_id)
        self.assertEqual(created['detail'],
                         {'category': 'feature', 'status': 'new'})
        changed = next(item for item in audit['items']
                       if item['action'] == 'feedback_status_changed')
        self.assertEqual(changed['detail'], {'status': 'triaged'})
        blob = json.dumps(audit)
        self.assertNotIn(SECRET_MARKER, blob)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

        self.login(EMAIL_B, PASSWORD_B)
        status, other_audit, _ = self.request('GET', '/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assertNotIn('feedback_created',
                         [item['action'] for item in other_audit['items']])


if __name__ == '__main__':
    unittest.main()
