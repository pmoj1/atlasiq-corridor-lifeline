"""A157 focused proof: pilot runway stale-data honesty boundaries.

Audit summary (existing coverage cited, not duplicated):
- Server staleness calculation and response provenance are
  ``corridor_lifeline/mining_server.py:774-803`` (latest tenant+site reading;
  ``measured_at`` age >24 h or future -> stale; returns measured/imported/as_of/
  tenant/source/reading id/stale/future_clock_skew/runway/headline/options);
  options stale headline/notes/assumptions are
  ``corridor_lifeline/pilot_options.py:197-223,242-275,645-685``.
- Existing pure and HTTP freshness coverage is already extensive:
  exact 24 h threshold (+1 microsecond beyond), stale headline/options flags
  for all options, arithmetic from measured_at not current clock
  ``tests/test_pilot_runway_freshness.py:120-162``; future tolerance/cutoff/
  near-future future+stale flags and absent/future-only site behavior
  ``:164-229``; mixed fresh/stale/corrupt sites in one tenant isolated
  ``:231-295``; stale+unknown flags/no invented numbers
  ``tests/test_pilot_runway_unknown_data.py:229-241,383-391``; stale pure
  headline/notes ``tests/test_pilot_options.py:345-359,573-598`` and options
  invariants across stale/future ``tests/test_pilot_options_invariants.py:
  211-237,295-329``; basic stale/fresh HTTP flags
  ``tests/test_pilot_http.py:267-343``; all-options stale/future flag
  invariants with arbitrary parameters ``tests/test_pilot_options_invariants.py``.

Uncovered gap covered here only, over synthetic temp SQLite/loopback HTTP:
- same-named site across two tenants: tenant A latest is an old reading freshly
  imported now (imported_at recent but measured_at >24 h old) while tenant B
  same-named site is fresh; prove A stale flags/headline/options and B fresh
  flags stay independent with own reading IDs/tenant IDs/values;
- stale successful HTTP response explicitly carries measured_at/imported_at/
  as_of and per-option measured_at/stale assumptions + data-needed notes (also
  with non-default options query parameters), never claims stale:false/live;
- stale/fresh response and audit output contain no other-tenant
  id/email/reading id, password, stack trace or sqlite detail, and no
  Set-Cookie on GET.

Synthetic/local only; no production changes, secrets, deployment, provider
calls, package installs or buyer contact.
"""
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import json
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

TOKEN = 's' * 32
PASSWORD_A = 'correct-horse-A157-a'
PASSWORD_B = 'correct-horse-A157-b'
EMAIL_A = 'synthetic-a157-a@example.invalid'
EMAIL_B = 'synthetic-a157-b@example.invalid'
STALE_ASSUMPTION = ('Reading is stale (>24 h old); calculations use measured_at, '
                    'not the current clock')
STALE_NEEDED = ('Reading is stale (>24 h old): add a newer reading to confirm '
                'current stock')


def stale_flag_values(value):
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key == 'stale':
                found.append(item)
            else:
                found.extend(stale_flag_values(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(stale_flag_values(item))
    return found


class PilotRunwayStaleDataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.stale_measured = (self.now - timedelta(hours=48)).isoformat()
        self.fresh_measured = (self.now - timedelta(hours=1)).isoformat()
        self.tenant_a = self.service.auth.create_tenant('Synthetic A157 Stale Tenant')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A157 Fresh Tenant')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        self.cookie_a = self.login(EMAIL_A, PASSWORD_A)
        self.cookie_b = self.login(EMAIL_B, PASSWORD_B)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None, cookie=''):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers,
                      method='POST' if data is not None else 'GET')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            return resp.status, json.loads(raw), resp.headers, raw
        return resp.status, raw, resp.headers, raw

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def add_reading(self, cookie, *, measured_at, level):
        status, payload, _headers, _raw = self.request(
            '/api/pilot/readings', cookie=cookie, body={
                'site_id': 'site-shared',
                'measured_at': measured_at,
                'tank_capacity_l': 500000,
                'fuel_level_l': level,
                'burn_lph': 4200,
                'reserve_l': 50000,
            })
        self.assertEqual(status, 201, payload)
        return payload['reading']

    def runway(self, cookie, query=''):
        suffix = ('?' + query) if query else ''
        return self.request(f'/api/pilot/sites/site-shared/runway{suffix}',
                            cookie=cookie)

    def assert_shared_keys_and_timestamps(self, payload, raw):
        status_ok = True
        self.assertTrue(status_ok)
        text = raw.decode('utf-8')
        for marker in ('Traceback', 'sqlite', 'File "', '<',
                       PASSWORD_A, PASSWORD_B):
            self.assertNotIn(marker, text)
        for key in ('site_id', 'tenant_id', 'reading_id', 'measured_at',
                    'imported_at', 'measured_by', 'source', 'stale',
                    'future_clock_skew', 'as_of', 'runway', 'headline',
                    'options'):
            self.assertIn(key, payload)
        measured = datetime.fromisoformat(
            payload['measured_at'].replace('Z', '+00:00'))
        imported = datetime.fromisoformat(
            payload['imported_at'].replace('Z', '+00:00'))
        as_of = datetime.fromisoformat(
            payload['as_of'].replace('Z', '+00:00'))
        self.assertIsNotNone(measured.tzinfo)
        self.assertIsNotNone(imported.tzinfo)
        self.assertIsNotNone(as_of.tzinfo)
        self.assertEqual(payload['runway']['assumptions']['measured_at'],
                         payload['measured_at'])
        self.assertEqual(payload['options']['reading']['measured_at'],
                         payload['measured_at'])
        self.assertEqual(payload['options']['reading']['stale'],
                         payload['stale'])
        self.assertEqual(payload['options']['reading']['future_clock_skew'],
                         payload['future_clock_skew'])
        return text

    def test_stale_vs_fresh_same_site_tenants_honest_flags_timestamps_assumptions_no_leak(self):
        stale = self.add_reading(
            self.cookie_a, measured_at=self.stale_measured, level=100000)
        fresh = self.add_reading(
            self.cookie_b, measured_at=self.fresh_measured, level=185000)
        self.assertEqual(stale['tenant_id'], self.tenant_a)
        self.assertEqual(fresh['tenant_id'], self.tenant_b)
        self.assertNotEqual(stale['id'], fresh['id'])
        # A's old reading was imported just now: staleness must follow
        # measured_at, not imported_at, and never look live/all-clear.
        stale_imported = datetime.fromisoformat(
            stale['imported_at'].replace('Z', '+00:00'))
        self.assertGreater(stale_imported,
                           datetime.fromisoformat(self.stale_measured))
        self.assertFalse(stale['runway']['already_below_reserve'])
        self.assertEqual(stale['runway']['hours_to_reserve'], 11.9)
        self.assertEqual(fresh['runway']['hours_to_reserve'], 32.14)

        stale_queries = (
            '',
            'topup_litres=10000&delivery_advance_hours=4'
            '&burn_reduction_pct=25&target_runway_hours=48',
        )
        a_default_payload = None
        for query in stale_queries:
            with self.subTest(query=query):
                status, a_payload, headers, raw = self.runway(
                    self.cookie_a, query)
                self.assertEqual(status, 200, a_payload)
                if query == '':
                    a_default_payload = a_payload
                self.assertIsNone(headers.get('Set-Cookie'))
                self.assertIn('application/json',
                              headers.get('Content-Type', ''))
                self.assertEqual(a_payload['tenant_id'], self.tenant_a)
                self.assertEqual(a_payload['reading_id'], stale['id'])
                self.assertEqual(a_payload['measured_at'], self.stale_measured)
                self.assertEqual(a_payload['measured_by'], EMAIL_A)
                self.assertEqual(a_payload['source'], 'manual')
                self.assertTrue(a_payload['stale'])
                self.assertFalse(a_payload['future_clock_skew'])
                self.assertEqual(set(stale_flag_values(a_payload)), {True})
                self.assertEqual(a_payload['runway']['hours_to_reserve'], 11.9)
                self.assertEqual(a_payload['runway']['hours_to_empty'], 23.81)
                self.assertEqual(a_payload['options']['baseline']
                                 ['hours_to_reserve'], 11.9)
                self.assertIn('11.9 hours of fuel left before reserve',
                              a_payload['headline'])
                self.assertIn(self.stale_measured, a_payload['headline'])
                self.assertIn(
                    'stale reading (>24 h old) — verify or add a newer reading',
                    a_payload['headline'])
                self.assertIn(STALE_ASSUMPTION,
                              a_payload['options']['items'][0]['assumptions'])
                self.assertEqual(len(a_payload['options']['items']), 5)
                for option in a_payload['options']['items']:
                    self.assertIn(
                        f"Measured stock 100000 L at {self.stale_measured}",
                        ' '.join(option['assumptions']))
                    self.assertIn(STALE_ASSUMPTION,
                                  option['assumptions'])
                    self.assertIn(STALE_NEEDED, option['data_still_needed'])
                    self.assertNotRegex(option['summary'].lower(), r'\blive\b')
                self.assertIn('stale', a_payload['headline'].lower())
                self.assertNotIn('all-clear', a_payload['headline'].lower())
                raw_text = self.assert_shared_keys_and_timestamps(
                    a_payload, raw)
                imported_at = datetime.fromisoformat(
                    a_payload['imported_at'].replace('Z', '+00:00'))
                self.assertGreater(
                    imported_at,
                    datetime.fromisoformat(a_payload['measured_at']))
                self.assertNotIn('"stale": false', raw_text)
                for marker in (EMAIL_B, self.tenant_b, fresh['id']):
                    self.assertNotIn(marker, raw_text)
                a_audit = json.dumps(self.service.pilot_store.list_audit(
                    self.tenant_a, limit=500))
                for marker in (EMAIL_B, self.tenant_b, fresh['id']):
                    self.assertNotIn(marker, a_audit)

        # Fresh tenant B same-named site stays explicitly fresh/not stale and
        # is unaffected by A's old reading.
        status, b_payload, headers, raw = self.runway(self.cookie_b)
        self.assertEqual(status, 200, b_payload)
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(b_payload['tenant_id'], self.tenant_b)
        self.assertEqual(b_payload['reading_id'], fresh['id'])
        self.assertEqual(b_payload['measured_at'], self.fresh_measured)
        self.assertEqual(b_payload['measured_by'], EMAIL_B)
        self.assertFalse(b_payload['stale'])
        self.assertFalse(b_payload['future_clock_skew'])
        self.assertEqual(set(stale_flag_values(b_payload)), {False})
        self.assertEqual(b_payload['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(b_payload['options']['baseline']
                         ['hours_to_reserve'], 32.14)
        self.assertNotIn('stale reading', b_payload['headline'].lower())
        self.assertEqual(len(b_payload['options']['items']), 5)
        for option in b_payload['options']['items']:
            self.assertNotIn('stale', ' '.join(option['assumptions']).lower())
            self.assertNotIn('stale', ' '.join(option['data_still_needed']).lower())
        b_text = self.assert_shared_keys_and_timestamps(b_payload, raw)
        for marker in (EMAIL_A, self.tenant_a, stale['id']):
            self.assertNotIn(marker, b_text)
        b_audit = json.dumps(self.service.pilot_store.list_audit(
            self.tenant_b, limit=500))
        for marker in (EMAIL_A, self.tenant_a, stale['id']):
            self.assertNotIn(marker, b_audit)

        # Re-check A after B's read: same stale truth, no cross-tenant mutation.
        status, a_again, _headers, _raw = self.runway(self.cookie_a)
        self.assertEqual(status, 200, a_again)
        self.assertEqual(
            {k: v for k, v in a_again.items() if k != 'as_of'},
            {k: v for k, v in a_default_payload.items() if k != 'as_of'})
        self.assertEqual(
            [item['id'] for item in
             self.service.pilot_store.export_readings(self.tenant_a)],
            [stale['id']])
        self.assertEqual(
            [item['id'] for item in
             self.service.pilot_store.export_readings(self.tenant_b)],
            [fresh['id']])


if __name__ == '__main__':
    unittest.main()
