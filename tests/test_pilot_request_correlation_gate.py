"""A490 pilot request-correlation and audit-traceability gate proof.

PILOT-GATE work, not another registry. Audit snapshot (2026-12-23):
existing request-id/error/audit coverage was read first and not duplicated:
- ``corridor_lifeline/pilot_error_envelope.py`` (A302 pure request-id
  validation/generation and fixed four-field structured error envelope) and
  ``tests/test_pilot_error_envelope.py``;
- ``corridor_lifeline/mining_server.py`` handler ``request_id`` property
  (``X-Request-ID`` safe client id preserved, unsafe replaced by 32-hex),
  ``security_headers`` echo, legacy error body ``request_id`` and opt-in
  structured envelope wiring, four-field structured error logs, covered by
  ``tests/test_pilot_security_error_contract_gate.py``,
  ``tests/test_security_headers_logging.py`` and
  ``tests/test_pilot_http_error_contract.py``;
- audit stores and integrity proof in ``tests/test_pilot_audit_trail_
  integrity_gate.py`` (A479), ``tests/test_pilot_audit_export_isolation.py``
  and ``tests/test_pilot_audit_immutability.py`` (append-only/tenant scope).

Proven real gap before backend edits: successful pilot reading writes
(``POST /api/pilot/readings`` and ``POST /api/pilot/readings/import``)
recorded ``reading_manual`` / ``reading_csv_import`` audit rows and echoed
``X-Request-ID`` on the response, but the persisted audit detail carried no
correlation id, so an auditor could not trace a write response/request back
to its audit row. Smallest backend fix: thread the already validated
``self.request_id`` through the two write routes in
``corridor_lifeline/mining_server.py`` into ``PilotStore`` reading insert
methods in ``corridor_lifeline/pilot_data.py`` and include the validated
``request_id`` in the per-reading audit detail only (existing exact
audit-detail contracts for other actions are preserved untouched).

This NEW gate test file proves at the HTTP boundary and service boundary:
each pilot request gets a stable correlation id echoed in the response
header and error body where supported; successful write audit entries carry
the same correlation id; client-supplied ids are validated/sanitised with
length/charset bounds before being echoed, logged or persisted (no log
injection, no secret/PII/tenant marker echo); other-tenant audit/data are
unaffected and no secrets or tenant data leak through correlation fields.

Synthetic loopback/temp SQLite only; no real email/SMS/network/provider
calls, frontend/UI/styles/templates, deployment, secrets, spending, signups,
package installs or buyer contact. **NOT YET READY FOR PILOTS** retained.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import pilot_error_envelope
from corridor_lifeline.mining_server import MiningService

TOKEN = 'q' * 32
ADMIN_A = 'synthetic.a490.alpha@example.invalid'
ADMIN_B = 'synthetic.a490.bravo@example.invalid'
PASSWORD_A = 'Synthetic-A490-Alpha-Password-1'
PASSWORD_B = 'Synthetic-A490-Bravo-Password-2'
TENANT_A_LABEL = 'Synthetic A490 Alpha Operator'
TENANT_B_LABEL = 'Synthetic A490 Bravo Operator'
SITE_A = 'synthetic-a490-alpha-site'
SITE_B = 'synthetic-a490-bravo-site'
SITE_A_CSV = 'synthetic-a490-alpha-csv-site'
SAFE_ID = 'A490-client.req:alpha-01_ok'
SAFE_CSV_ID = 'A490-client.csv:alpha-02'
SAFE_ERROR_ID = 'A490-error:write-422'
SAFE_B_ID = 'A490-bravo.write:01'
HEX32 = re.compile(r'^[0-9a-f]{32}$')
HEX32_LENGTH = 32
SAFE_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$')
LOG_KEYS = {'request_id', 'route', 'status', 'error_class'}
ENVELOPE_KEYS = {'error_code', 'message', 'request_id', 'status'}
CSV_HEADER = (
    'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,'
    'next_delivery_at,next_delivery_l,delivery_confirmed')


def reading_body(site_id, **overrides):
    body = {
        'site_id': site_id,
        'measured_at': (
            datetime.now(timezone.utc) - timedelta(hours=1)
        ).replace(microsecond=0).isoformat(),
        'tank_capacity_l': 500000,
        'fuel_level_l': 185000,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }
    body.update(overrides)
    return body


def csv_text(site_id):
    measured = (
        datetime.now(timezone.utc) - timedelta(hours=1)
    ).replace(microsecond=0).isoformat()
    row = ','.join(str(value) for value in (
        site_id, measured, 500000, 185000, 4200, 50000, '', '', ''))
    return (CSV_HEADER + '\n' + row + '\n').encode('utf-8')


class PilotRequestCorrelationGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(
            self.tmp.name, TOKEN, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=5)

        self.addCleanup(stop)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.log_chunks = []
        self.tenant_a = self.service.auth.create_tenant(TENANT_A_LABEL)
        self.tenant_b = self.service.auth.create_tenant(TENANT_B_LABEL)
        self.service.auth.create_user(
            self.tenant_a, ADMIN_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_b, ADMIN_B, PASSWORD_B, 'admin')
        self.cookie_a = self.login(ADMIN_A, PASSWORD_A)
        self.cookie_b = self.login(ADMIN_B, PASSWORD_B)

    def _request(self, method, path, *, body=None, raw=None, cookie='',
                 headers=None, content_type=None):
        request_headers = {
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            request_headers['Cookie'] = cookie
        request_headers.update(headers or {})
        data = None
        if raw is not None:
            data = raw
            request_headers['Content-Type'] = content_type or 'text/csv'
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            request_headers['Content-Type'] = 'application/json'
        elif method in ('POST', 'DELETE'):
            data = b''
        request = Request(self.base + path, data=data,
                          headers=request_headers, method=method)
        log = io.StringIO()
        with redirect_stderr(log):
            try:
                response = urlopen(request, timeout=15)
            except HTTPError as exc:
                response = exc
            raw_body = response.read()
        self.log_chunks.append(log.getvalue())
        content = response.headers.get('Content-Type') or ''
        if raw_body and 'json' in content:
            payload = json.loads(raw_body.decode('utf-8'))
        else:
            payload = raw_body
        return response.status, payload, response.headers, raw_body

    def login(self, email, password):
        status, payload, headers, raw = self._request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        self.assertNotIn(password.encode('utf-8'), raw)
        return headers['Set-Cookie'].split(';', 1)[0]

    def audit_items(self, cookie, status_code=200):
        status, payload, headers, raw = self._request(
            'GET', '/api/pilot/audit?limit=200', cookie=cookie)
        self.assertEqual(status, status_code, payload)
        self.assertRegex(headers.get('X-Request-ID') or '', HEX32)
        return payload, raw

    def assert_logs_have_correlation(self, expected_id, *, forbidden=()):
        logs = ''.join(self.log_chunks)
        self.assertNotIn('\\r', logs)
        self.assertNotIn('\\nX-', logs)
        for marker in forbidden:
            self.assertNotIn(marker, logs)
        matching = [
            json.loads(line) for line in logs.splitlines()
            if line.strip().startswith('{')
        ]
        self.assertTrue(matching, logs)
        for record in matching:
            self.assertEqual(set(record), LOG_KEYS)
            self.assertRegex(record['request_id'], SAFE_ID_RE)
            self.assertLessEqual(len(record['request_id']), 128)
            for marker in forbidden:
                self.assertNotIn(marker, json.dumps(record))
        ids = {record['request_id'] for record in matching}
        self.assertIn(expected_id, ids)
        return matching

    def assert_no_log_marker(self, marker):
        logs = ''.join(self.log_chunks)
        self.assertNotIn(marker, logs)
        for line in logs.splitlines():
            if line.strip().startswith('{'):
                record = json.loads(line)
                self.assertEqual(set(record), LOG_KEYS)
                self.assertNotIn(marker, json.dumps(record))

    def assert_audit_no_marker(self, marker):
        db_path = Path(self.service.pilot_store.path)
        with sqlite3.connect(db_path) as db:
            rows = db.execute(
                'SELECT detail FROM pilot_audit ORDER BY id').fetchall()
            tenant_rows = db.execute(
                'SELECT detail FROM tenant_audit_log ORDER BY id').fetchall()
        text = json.dumps([row[0] for row in rows] +
                          [row[0] for row in tenant_rows])
        self.assertNotIn(marker, text)

    def test_request_correlation_echo_shape_and_safe_id_bounds(self):
        # Safe client id is preserved in response header, legacy error body
        # and structured four-field envelope, and structured log record.
        status, payload, headers, _raw = self._request(
            'GET', '/api/pilot/session', headers={'X-Request-ID': SAFE_ID})
        self.assertEqual(status, 401, payload)
        self.assertEqual(headers.get('X-Request-ID'), SAFE_ID)
        self.assertEqual(payload['request_id'], SAFE_ID)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assert_logs_have_correlation(SAFE_ID)

        status, payload, headers, _raw = self._request(
            'POST', '/api/pilot/login',
            body={'email': ADMIN_A, 'password': 'wrong-password-marker'},
            headers={'X-Request-ID': SAFE_ID,
                     'X-AtlasIQ-Error-Envelope': 'structured'})
        self.assertEqual(status, 401, payload)
        self.assertEqual(headers.get('X-Request-ID'), SAFE_ID)
        self.assertEqual(set(payload), ENVELOPE_KEYS)
        self.assertEqual(payload['request_id'], SAFE_ID)
        self.assertEqual(payload['error_code'], 'authentication_required')
        self.assert_logs_have_correlation(
            SAFE_ID, forbidden=('wrong-password-marker', ADMIN_A))

        # Bounds: exactly 128 safe charset chars is preserved; 129 replaced.
        max_safe = 'A' * 128
        status, payload, headers, _raw = self._request(
            'GET', '/api/pilot/session',
            headers={'X-Request-ID': max_safe})
        self.assertEqual(status, 401)
        self.assertEqual(headers.get('X-Request-ID'), max_safe)
        self.assertEqual(payload['request_id'], max_safe)
        self.assert_logs_have_correlation(max_safe)

        too_long = 'A' * 129
        status, payload, headers, _raw = self._request(
            'GET', '/api/pilot/session',
            headers={'X-Request-ID': too_long})
        self.assertEqual(status, 401)
        self.assertRegex(headers.get('X-Request-ID'), HEX32)
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        self.assertNotEqual(headers.get('X-Request-ID'), too_long)
        self.assert_logs_have_correlation(headers['X-Request-ID'])

        # Unsafe charset/control values are replaced everywhere; no injection
        # payload appears in header, body, or structured logs.
        unsafe_values = (
            ('A490LEAKSPACE with space', 'A490LEAKSPACE'),
            ('../A490LEAKPATH/etc/passwd', 'A490LEAKPATH'),
            ('A490LEAKAT@example.invalid', 'A490LEAKAT'),
            ('A490LEAKSEMI;semi', 'A490LEAKSEMI'),
            ('A490LEAKBACKSLASH\\value', 'A490LEAKBACKSLASH'),
            ('"A490LEAKQUOTE"', 'A490LEAKQUOTE'),
            ('A490LEAKTAB\tvalue', 'A490LEAKTAB'),
            ('A490LEAKSLASH/value', 'A490LEAKSLASH'),
            ('A490LEAKUNICODE_é', 'A490LEAKUNICODE'),
        )
        for unsafe, marker in unsafe_values:
            with self.subTest(unsafe=unsafe):
                status, payload, headers, raw = self._request(
                    'GET', '/api/pilot/session',
                    headers={'X-Request-ID': unsafe})
                self.assertEqual(status, 401, payload)
                generated = headers.get('X-Request-ID')
                self.assertRegex(generated, HEX32)
                self.assertEqual(payload['request_id'], generated)
                self.assertNotEqual(generated, unsafe)
                # The unique leak marker must never be echoed by the server.
                self.assertNotIn(marker, generated)
                self.assertNotIn(marker, raw.decode('utf-8', errors='replace'))
                self.assert_logs_have_correlation(generated, forbidden=(marker,))

        # Direct helper validation rejects control/CRLF injection and replaces
        # it with a generated safe id, never echoing the header injection text.
        helper = pilot_error_envelope.resolve_request_id(
            'safe\r\nX-Injected: A490_HELPER_LEAK')
        self.assertRegex(helper, HEX32)
        self.assertNotIn('A490_HELPER_LEAK', helper)
        self.assertFalse(pilot_error_envelope.validate_request_id(
            'safe\r\nX-Injected: A490_HELPER_LEAK'))
        self.assertFalse(pilot_error_envelope.validate_request_id('a' * 129))
        self.assertTrue(pilot_error_envelope.validate_request_id('A' * 128))

        # Generated ids are unique per request and echoed in the header.
        status1, _p1, headers1, _r1 = self._request('GET', '/api/health')
        status2, _p2, headers2, _r2 = self._request('GET', '/api/health')
        self.assertEqual((status1, status2), (200, 200))
        first = headers1.get('X-Request-ID')
        second = headers2.get('X-Request-ID')
        self.assertRegex(first, HEX32)
        self.assertRegex(second, HEX32)
        self.assertNotEqual(first, second)
        self.assertEqual(len(first), HEX32_LENGTH)

    def test_unsafe_client_ids_sanitized_before_audit_persist_and_not_echoed(self):
        unsafe_values = (
            'A490_LEAK_SPACE value with space',
            'A490_LEAK_PATH/../private',
            'A490_LEAK_AT@example.invalid',
            'A490_LEAK_SEMI;charset',
            'A490_LEAK_LONG_' + 'x' * 140,
        )
        seen_ids = set()
        for index, unsafe in enumerate(unsafe_values):
            with self.subTest(unsafe=unsafe):
                marker = unsafe.split(' ', 1)[0].split('/', 1)[0].split(';', 1)[0]
                if '@' in marker:
                    marker = marker.split('@', 1)[0]
                if len(marker) > 80:
                    marker = marker[:80]
                status, payload, headers, raw = self._request(
                    'POST', '/api/pilot/readings',
                    body=reading_body(f'synthetic-a490-unsafe-{index}'),
                    cookie=self.cookie_a,
                    headers={'X-Request-ID': unsafe})
                self.assertEqual(status, 201, payload)
                generated = headers.get('X-Request-ID')
                self.assertRegex(generated, HEX32)
                self.assertNotEqual(generated, unsafe)
                self.assertNotIn(generated, seen_ids)
                seen_ids.add(generated)
                self.assertNotIn(marker, raw.decode('utf-8', errors='replace'))
                self.assertNotIn(marker, generated)
                self.assert_no_log_marker(marker)
                self.assert_audit_no_marker(marker)
                reading_id = payload['reading']['id']
                audit, audit_raw = self.audit_items(self.cookie_a)
                item = next(
                    row for row in audit['items']
                    if row['action'] == 'reading_manual'
                    and row['entity_id'] == reading_id)
                self.assertEqual(item['detail']['request_id'], generated)
                self.assertEqual(item['tenant_id'], self.tenant_a)
                self.assertNotIn(marker,
                                 audit_raw.decode('utf-8', errors='replace'))
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_write_audit_entries_carry_same_correlation_id(self):
        # Manual reading write with safe client id: response header and
        # persisted pilot_audit row carry the exact same correlation id.
        status, created, headers, raw = self._request(
            'POST', '/api/pilot/readings', body=reading_body(SITE_A),
            cookie=self.cookie_a, headers={'X-Request-ID': SAFE_ID})
        self.assertEqual(status, 201, created)
        self.assertEqual(headers.get('X-Request-ID'), SAFE_ID)
        self.assertNotIn(PASSWORD_A.encode('utf-8'), raw)
        reading_id = created['reading']['id']
        audit, audit_raw = self.audit_items(self.cookie_a)
        item = next(
            row for row in audit['items']
            if row['action'] == 'reading_manual'
            and row['entity_id'] == reading_id)
        self.assertEqual(item['detail']['request_id'], SAFE_ID)
        self.assertEqual(item['detail']['reading_id'], reading_id)
        self.assertEqual(item['actor'], ADMIN_A)
        self.assertEqual(item['tenant_id'], self.tenant_a)
        # Same audit read again is stable and correlation id unchanged.
        audit_again, _ = self.audit_items(self.cookie_a)
        item_again = next(
            row for row in audit_again['items']
            if row['action'] == 'reading_manual'
            and row['entity_id'] == reading_id)
        self.assertEqual(item_again['detail']['request_id'], SAFE_ID)

        # Server-generated correlation id is also persisted on the write.
        status, created2, headers2, _raw2 = self._request(
            'POST', '/api/pilot/readings',
            body=reading_body('synthetic-a490-alpha-generated'),
            cookie=self.cookie_a)
        self.assertEqual(status, 201, created2)
        generated = headers2.get('X-Request-ID')
        self.assertRegex(generated, HEX32)
        audit2, _ = self.audit_items(self.cookie_a)
        item2 = next(
            row for row in audit2['items']
            if row['action'] == 'reading_manual'
            and row['entity_id'] == created2['reading']['id'])
        self.assertEqual(item2['detail']['request_id'], generated)
        self.assertNotEqual(generated, SAFE_ID)

        # CSV import write carries the same header correlation id on every
        # imported per-reading audit row and no duplicate summary noise here.
        status, imported, headers3, _raw3 = self._request(
            'POST', '/api/pilot/readings/import',
            raw=csv_text(SITE_A_CSV), cookie=self.cookie_a,
            headers={'X-Request-ID': SAFE_CSV_ID})
        self.assertEqual(status, 201, imported)
        self.assertEqual(imported['imported'], 1)
        self.assertEqual(headers3.get('X-Request-ID'), SAFE_CSV_ID)
        imported_id = imported['readings'][0]['id']
        audit3, audit3_raw = self.audit_items(self.cookie_a)
        csv_item = next(
            row for row in audit3['items']
            if row['action'] == 'reading_csv_import'
            and row['entity_id'] == imported_id)
        self.assertEqual(csv_item['detail']['request_id'], SAFE_CSV_ID)
        self.assertEqual(csv_item['detail']['reading_id'], imported_id)
        self.assertNotIn(PASSWORD_A.encode('utf-8'), audit3_raw)
        self.assertNotIn(self.service.csrf.encode('utf-8'), audit3_raw)
        self.assertNotIn(self.cookie_a.split('=', 1)[1].encode('utf-8'),
                         audit3_raw)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

        # Service-level defensive sanitisation: an unsafe direct request_id
        # never reaches stored audit detail even when bypassing HTTP.
        principal_a = self.service.pilot_principal(self.cookie_a)
        direct_marker = 'A490_DIRECT_LEAK'
        direct_body = reading_body('synthetic-a490-alpha-direct')
        result, code = self.service.pilot_add_reading(
            principal_a, direct_body,
            request_id=direct_marker + ' with space')
        self.assertEqual(code, 201, result)
        audit4, audit4_raw = self.audit_items(self.cookie_a)
        direct_item = next(
            row for row in audit4['items']
            if row['action'] == 'reading_manual'
            and row['entity_id'] == result['reading']['id'])
        direct_id = direct_item['detail']['request_id']
        self.assertRegex(direct_id, HEX32)
        self.assertNotIn(direct_marker, direct_id)
        self.assertNotIn(direct_marker,
                         audit4_raw.decode('utf-8', errors='replace'))
        self.assert_audit_no_marker(direct_marker)

    def test_error_correlation_shapes_and_no_secret_leak_or_false_audit_write(self):
        # Rejected write echoes safe correlation id in error header/body but
        # stores no reading and no secret marker in audit/logs.
        secret_site = 'A490_SECRET_SITE_MARKER@example.invalid'
        status, payload, headers, raw = self._request(
            'POST', '/api/pilot/readings',
            body=reading_body(secret_site, fuel_level_l=-99),
            cookie=self.cookie_a,
            headers={'X-Request-ID': SAFE_ERROR_ID})
        self.assertEqual(status, 422, payload)
        self.assertEqual(headers.get('X-Request-ID'), SAFE_ERROR_ID)
        self.assertEqual(payload['request_id'], SAFE_ERROR_ID)
        self.assertEqual(payload['error'], 'Reading validation failed')
        self.assertNotIn('A490_SECRET_SITE_MARKER',
                         raw.decode('utf-8', errors='replace'))
        self.assert_logs_have_correlation(
            SAFE_ERROR_ID, forbidden=('A490_SECRET_SITE_MARKER',))
        self.assert_audit_no_marker('A490_SECRET_SITE_MARKER')
        self.assertEqual(self.service.pilot_store.export_readings(
            self.tenant_a), [])
        audit, _ = self.audit_items(self.cookie_a)
        rejections = [item for item in audit['items']
                      if item['action'] == 'reading_rejected']
        self.assertEqual(len(rejections), 1)
        self.assertNotIn('request_id', rejections[0]['detail'])

        # Unauthenticated error with unsafe client id is replaced in header,
        # structured envelope and logs; no marker leaks or false audit write.
        unsafe = 'A490_LOGIN_LEAK with space'
        status, payload, headers, raw = self._request(
            'POST', '/api/pilot/readings', body=reading_body(SITE_A),
            headers={'X-Request-ID': unsafe,
                     'X-AtlasIQ-Error-Envelope': 'structured'})
        self.assertEqual(status, 401, payload)
        generated = headers.get('X-Request-ID')
        self.assertRegex(generated, HEX32)
        self.assertEqual(set(payload), ENVELOPE_KEYS)
        self.assertEqual(payload['request_id'], generated)
        self.assertEqual(payload['error_code'], 'authentication_required')
        self.assertNotIn('A490_LOGIN_LEAK',
                         raw.decode('utf-8', errors='replace'))
        self.assert_logs_have_correlation(
            generated, forbidden=('A490_LOGIN_LEAK',))
        self.assert_audit_no_marker('A490_LOGIN_LEAK')

        # Unknown-route error also echoes header/body request_id and logs the
        # same correlation id without query/secret content.
        status, payload, headers, _raw = self._request(
            'GET', '/api/pilot/no-such-route?token=A490_SECRET_QUERY',
            cookie=self.cookie_a, headers={'X-Request-ID': SAFE_ERROR_ID})
        self.assertEqual(status, 404, payload)
        self.assertEqual(headers.get('X-Request-ID'), SAFE_ERROR_ID)
        self.assertEqual(payload['request_id'], SAFE_ERROR_ID)
        self.assert_logs_have_correlation(
            SAFE_ERROR_ID, forbidden=('A490_SECRET_QUERY',))

    def test_tenant_isolation_and_no_secret_or_tenant_leak_via_correlation(self):
        status, created_a, headers_a, _raw_a = self._request(
            'POST', '/api/pilot/readings', body=reading_body(SITE_A),
            cookie=self.cookie_a, headers={'X-Request-ID': SAFE_ID})
        self.assertEqual(status, 201, created_a)
        status, created_b, headers_b, _raw_b = self._request(
            'POST', '/api/pilot/readings', body=reading_body(SITE_B),
            cookie=self.cookie_b, headers={'X-Request-ID': SAFE_B_ID})
        self.assertEqual(status, 201, created_b)
        self.assertEqual(headers_a.get('X-Request-ID'), SAFE_ID)
        self.assertEqual(headers_b.get('X-Request-ID'), SAFE_B_ID)

        audit_a, raw_a = self.audit_items(self.cookie_a)
        audit_b, raw_b = self.audit_items(self.cookie_b)
        item_a = next(
            row for row in audit_a['items']
            if row['action'] == 'reading_manual'
            and row['entity_id'] == created_a['reading']['id'])
        item_b = next(
            row for row in audit_b['items']
            if row['action'] == 'reading_manual'
            and row['entity_id'] == created_b['reading']['id'])
        self.assertEqual(item_a['detail']['request_id'], SAFE_ID)
        self.assertEqual(item_b['detail']['request_id'], SAFE_B_ID)
        # Correlation values never contain tenant/email/password/CSRF/token
        # data; each tenant's audit response excludes the other's data.
        for text in (json.dumps(audit_a), raw_a.decode('utf-8'),
                     json.dumps(audit_b), raw_b.decode('utf-8')):
            for marker in (PASSWORD_A, PASSWORD_B, self.service.csrf,
                           'atlasiq_pilot_session=', 'Session'):
                self.assertNotIn(marker, text)
        for marker in (self.tenant_b, ADMIN_B, SITE_B, SAFE_B_ID,
                       created_b['reading']['id'], PASSWORD_B):
            self.assertNotIn(marker, raw_a.decode('utf-8'))
        for marker in (self.tenant_a, ADMIN_A, SITE_A, SAFE_ID,
                       created_a['reading']['id'], PASSWORD_A):
            self.assertNotIn(marker, raw_b.decode('utf-8'))
        self.assertNotIn(self.tenant_a, SAFE_ID)
        self.assertNotIn(self.tenant_b, SAFE_B_ID)
        # Generated correlation ids also contain no tenant/email markers.
        status, _created, headers, _raw = self._request(
            'POST', '/api/pilot/readings',
            body=reading_body('synthetic-a490-alpha-gen2'),
            cookie=self.cookie_a)
        self.assertEqual(status, 201)
        generated = headers.get('X-Request-ID')
        self.assertRegex(generated, HEX32)
        for marker in (self.tenant_a, ADMIN_A, self.service.csrf,
                       PASSWORD_A):
            self.assertNotIn(marker, generated)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()
