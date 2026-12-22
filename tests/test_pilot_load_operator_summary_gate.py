"""A548 pilot-gate load recheck: load harness + agent/operator summary surfaces.

Synthetic temp SQLite and local loopback HTTP only; no real/customer data,
contacts, secrets, network/provider/LLM/email/deployment calls. **NOT YET
READY FOR PILOTS** retained.

Audit first (read-only; no production/shared-test edits):
- ``scripts/load_check.py`` runs the existing stdlib-only local loopback load
  harness with one disposable synthetic tenant/account, pilot-only server,
  fixed 6-operation workload (health, pilot_login, pilot_session, runway,
  csv_import, csv_export), bounded concurrency/rounds and safe counts/percentile
  output only.
- Existing ``tests/test_load_check.py`` covers unit aggregation/hermetic env
  and one CLI run; ``tests/test_pilot_operator_summary_http.py`` covers
  ``GET /api/pilot/agents`` / ``GET /api/pilot/operator-summary`` route
  contracts. This gate adds bounded-volume load recheck alongside those newer
  read surfaces without editing either module/test.
- Actual HTTP route behavior audited before writing tests: runway response
  carries own ``site_id``/``tenant_id``/``runway`` and options with
  ``status='modelled'``/``unavailable_*`` entries (no invented ``read_only``
  key on runway); agent summary carries ``read_only``/``synthetic_only``/
  ``not_yet_ready_for_pilots``/``labels.preserved``; operator summary carries
  labels ``['synthetic_only','modelled','read_only']``, ``pilot_ready=False``,
  ``not_yet_ready_for_pilots=True``, ``mutation_performed=False``, nested
  facade/health/mirror sections. Assertions below use only these actual fields.
- Own-tenant read workload (sites/readings/runway/agents/operator-summary)
  leaves every file SHA-256 and SQLite table row unchanged; existing foreign-id
  404 denial probes append only documented ``auth_audit``
  ``tenant_access_denied`` evidence, which is asserted separately and not
  claimed as zero mutation.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_closure_predictor as predictor
from corridor_lifeline import pilot_decision_briefs as briefs
from corridor_lifeline import pilot_signal_watcher as watcher
from corridor_lifeline import pilot_supplier_chaser as chaser
from corridor_lifeline import pilot_tenant_audit_mirror as mirror
from corridor_lifeline.mining_server import MiningService

REPO_ROOT = Path(__file__).resolve().parents[1]
LOAD_SCRIPT = REPO_ROOT / 'scripts' / 'load_check.py'
T0 = datetime(2026, 12, 23, 2, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a548_alpha'
TENANT_B = 'ten_a548_bravo'
EMAIL_A = 'synthetic.a548.alpha@example.invalid'
EMAIL_B = 'synthetic.a548.bravo@example.invalid'
PASSWORD_A = 'synthetic-a548-alpha-password-1'
PASSWORD_B = 'synthetic-a548-bravo-password-2'
SITES_A = ('a548-alpha-site-1', 'a548-alpha-site-2')
SITES_B = ('b548-bravo-site-1', 'b548-bravo-site-2')
READINGS_PER_SITE_A = 8
READINGS_PER_SITE_B = 5
READINGS_TOTAL_A = len(SITES_A) * READINGS_PER_SITE_A
READINGS_TOTAL_B = len(SITES_B) * READINGS_PER_SITE_B
MARKERS_A = (TENANT_A, EMAIL_A, *SITES_A, 'RAW-A548-ALPHA')
MARKERS_B = (TENANT_B, EMAIL_B, *SITES_B, 'RAW-A548-BRAVO')
LOAD_CHECK_BOUND_SECONDS = 180.0
SURFACE_READ_BOUND_SECONDS = 180.0


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class DeterministicIds:
    def __init__(self):
        self._counts = {}

    def __call__(self, prefix):
        count = self._counts.get(prefix, 0) + 1
        self._counts[prefix] = count
        return prefix + format(count, '024x')


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec='seconds')


def directory_snapshot(directory):
    directory = Path(directory)
    return {
        str(path.relative_to(directory)): hashlib.sha256(
            path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob('*')) if path.is_file()
    }


def database_rows(path):
    uri = Path(path).resolve().as_uri() + '?mode=ro'
    connection = sqlite3.connect(uri, uri=True)
    try:
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {
            table: [tuple(row) for row in connection.execute(
                'SELECT * FROM "' + table.replace('"', '""') + '" ORDER BY 1')]
            for table in tables
        }
    finally:
        connection.close()


def mrwa_payload(source_id, road):
    return {
        'id': source_id,
        'road': road,
        'location': 'Synthetic locality near Example',
        'incident_type': 'Road closure',
        'closure_type': 'Closed in both directions',
        'status': 'Active',
        'traffic_impact': 'Heavy',
        'updated_at': '23/12/2026 08:30:00',
        'detail': 'Synthetic fixture only; not a real road closure.',
    }


def brief_inputs(prefix):
    return {
        'signal': {
            'code': 'low_fuel_reserve',
            'label': prefix + ' synthetic reserve signal',
            'site_id': prefix + '-site-001',
            'observed_at': T0 - timedelta(minutes=15),
            'severity': 'high',
            'source_label': 'synthetic',
        },
        'forecast': {
            'model_label': 'synthetic_runway_model_v1',
            'p50_hours': 8.0,
            'p80_hours': 12.0,
        },
        'runway': {
            'measured_at': T0 - timedelta(hours=2),
            'hours_to_reserve': 10.0,
            'safety_buffer_hours': 2.0,
        },
        'moves': [{
            'code': 'bring_forward',
            'label': prefix + ' bring delivery forward',
            'modelled_cost': 420.5,
            'modelled_lead_time_hours': 3.0,
            'modelled_hours_gained': 6.5,
            'cost_unit_label': 'synthetic_aud',
        }],
    }


def chase_args(prefix):
    return {
        'supplier_id': 'sup_' + ('a' if prefix == 'a' else 'b') * 24,
        'supplier_label': 'Synthetic Supplier ' + prefix.upper(),
        'docket_reference': 'SYN-A548-DOCKET-' + prefix.upper(),
        'subject_label': 'Synthetic Load A548-' + prefix.upper(),
        'chase_due_at': T0 + timedelta(hours=2),
        'escalation_due_at': T0 + timedelta(hours=6),
        'eta_at': T0 + timedelta(hours=10),
        'actor': 'synthetic-a548-' + prefix,
    }


def reading_row(site_id, minute, level):
    measured = datetime(2000, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=minute)
    return {
        'site_id': site_id,
        'measured_at': measured.isoformat(timespec='seconds'),
        'tank_capacity_l': 500000,
        'fuel_level_l': level,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


def seed_bounded_volume(data_dir):
    """Seed exact synthetic tenant/site/reading counts plus agent stores."""
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, mode=0o700)
    pilot_path = str(data_dir / 'pilot.sqlite3')
    service = MiningService(str(data_dir), '', auth_iterations=1000)
    try:
        tenant_a = service.auth.create_tenant('Synthetic A548 Alpha')
        tenant_b = service.auth.create_tenant('Synthetic A548 Bravo')
        service.auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        service.auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'member')
        service.auth.authenticate(EMAIL_A, PASSWORD_A)
        service.auth.authenticate(EMAIL_B, PASSWORD_B)
        for tenant, sites, per_site, base_minute in (
                (tenant_a, SITES_A, READINGS_PER_SITE_A, 0),
                (tenant_b, SITES_B, READINGS_PER_SITE_B, 60)):
            for site_index, site_id in enumerate(sites):
                rows = [
                    reading_row(site_id, base_minute + site_index * 20 + index,
                                185000 - index * 500)
                    for index in range(per_site)
                ]
                service.pilot_store.insert_readings(
                    tenant, rows,
                    actor=EMAIL_A if tenant == tenant_a else EMAIL_B,
                    source='manual')
    finally:
        service.close()

    reg = watcher.PilotSignalWatcherRegistry(
        pilot_path, now=lambda: T0.timestamp(), id_generator=DeterministicIds())
    try:
        reg.ingest_deterministic(
            TENANT_A, 'main_roads_wa_closure',
            mrwa_payload('MRWA-A548-A', 'RAW-A548-ALPHA-CORRIDOR'),
            source_label='Synthetic A source', licence_label='Synthetic licence A',
            actor='synthetic-a548-a', at=T0)
        reg.ingest_deterministic(
            TENANT_B, 'main_roads_wa_closure',
            mrwa_payload('MRWA-A548-B', 'RAW-A548-BRAVO-CORRIDOR'),
            source_label='Synthetic B source', licence_label='Synthetic licence B',
            actor='synthetic-a548-b', at=T0)
    finally:
        reg.close()

    access_store = access.PilotAccessAgent(
        pilot_path, now=FakeClock(T0), id_generator=DeterministicIds())
    try:
        access_store.create_rule(
            TENANT_A, rule_label='RAW-A548-ALPHA-RULE',
            vehicle_combination='Synthetic A548 combination A',
            route_label='Synthetic A548 route A', effect='allow',
            conditions={'escort_required': False})
        access_store.create_rule(
            TENANT_B, rule_label='RAW-A548-BRAVO-RULE',
            vehicle_combination='Synthetic A548 combination B',
            route_label='Synthetic A548 route B', effect='allow',
            conditions={})
    finally:
        access_store.close()

    briefs_store = briefs.PilotDecisionBriefsRegistry(
        pilot_path, now=lambda: T0, id_generator=DeterministicIds())
    try:
        for tenant, prefix in ((TENANT_A, 'a'), (TENANT_B, 'b')):
            briefs_store.propose_decision(
                tenant, actor='synthetic-a548-' + prefix, at=T0,
                **brief_inputs(prefix))
    finally:
        briefs_store.close()

    predictor_store = predictor.PilotClosurePredictorStore(
        pilot_path, now=FakeClock(T0))
    try:
        predictor_store.create_historical_event(
            TENANT_A, corridor_label='RAW-A548-ALPHA-CORRIDOR',
            duration_hours=4)
        predictor_store.create_historical_event(
            TENANT_B, corridor_label='RAW-A548-BRAVO-CORRIDOR',
            duration_hours=8)
    finally:
        predictor_store.close()

    chase_store = chaser.PilotSupplierChaserStore(
        pilot_path, now=FakeClock(T0), id_generator=DeterministicIds())
    try:
        chase_store.create_chase(TENANT_A, **chase_args('a'))
        chase_store.create_chase(TENANT_B, **chase_args('b'))
    finally:
        chase_store.close()

    audit_mirror = mirror.PilotTenantAuditMirror(
        pilot_path, now=FakeClock(T0))
    try:
        for tenant, tag in ((TENANT_A, 'alpha'), (TENANT_B, 'bravo')):
            audit_mirror.append_event(
                tenant, source_module='pilot_signal_watcher',
                source_event_id='1', action='state_changed',
                actor='synthetic-a548-' + tag, at=T0,
                detail={'from_state': 'detected', 'to_state': 'active'})
    finally:
        audit_mirror.close()

    connection = sqlite3.connect(pilot_path)
    try:
        for table in ('pilot_agent_runs', 'pilot_agent_events',
                      'pilot_agent_approvals'):
            connection.execute(f'CREATE TABLE IF NOT EXISTS {table} (id INTEGER)')
        connection.commit()
    finally:
        connection.close()
    return tenant_a, tenant_b


def http_request(port, method, path, *, headers=None, body=None, timeout=15.0):
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        raw = response.read()
        response_headers = {
            key.lower(): value for key, value in response.getheaders()}
        return response.status, response_headers, raw
    finally:
        connection.close()


def request_json(port, method, path, *, cookie=None, csrf=None, origin=None,
                 body=None, extra_headers=None, timeout=15.0):
    headers = {}
    if cookie:
        headers['Cookie'] = cookie
    if csrf:
        headers['X-AtlasIQ-Token'] = csrf
    if origin:
        headers['Origin'] = origin
    if extra_headers:
        headers.update(extra_headers)
    data = None
    if body is not None:
        data = json.dumps(body).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    status, response_headers, raw = http_request(
        port, method, path, headers=headers, body=data, timeout=timeout)
    payload = json.loads(raw.decode('utf-8')) if raw else None
    return status, response_headers, payload, raw.decode('utf-8')


class LoadOperatorSummaryGateTests(unittest.TestCase):
    def test_existing_load_check_harness_passes_under_generous_measured_bound(self):
        env = dict(os.environ)
        env.update({
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '',
            'OPENAI_MODEL': '',
        })
        started = time.monotonic()
        result = subprocess.run(
            [sys.executable, str(LOAD_SCRIPT),
             '--concurrency', '2', '--rounds', '1', '--timeout', '60'],
            capture_output=True, text=True, timeout=LOAD_CHECK_BOUND_SECONDS,
            cwd=str(REPO_ROOT), env=env)
        measured = time.monotonic() - started
        self.assertLessEqual(measured, LOAD_CHECK_BOUND_SECONDS)
        self.assertEqual(result.returncode, 0,
                         result.stdout[:1500] + result.stderr[:500])
        report = json.loads(result.stdout)
        self.assertTrue(report['ok'])
        self.assertEqual(report['check'], 'atlasiq-local-loopback-load-check')
        self.assertTrue(report['synthetic_data_only'])
        self.assertTrue(report['loopback_only'])
        self.assertTrue(report['pilot_only'])
        self.assertEqual(report['concurrency'], 2)
        self.assertEqual(report['rounds'], 1)
        expected = {
            'health': 2, 'pilot_login': 2, 'pilot_session': 2,
            'runway': 2, 'csv_import': 2, 'csv_export': 2,
        }
        self.assertEqual(set(report['operations']), set(expected))
        for name, count in expected.items():
            operation = report['operations'][name]
            self.assertEqual(operation['requests'], count, name)
            self.assertEqual(operation['errors'], 0, name)
            self.assertEqual(operation['error_classes'], {}, name)
            self.assertEqual(set(operation['latency_ms']),
                             {'p50', 'p95', 'p99', 'max'}, name)
            for value in operation['latency_ms'].values():
                self.assertIsInstance(value, (int, float), name)
                self.assertGreaterEqual(value, 0.0, name)
        self.assertEqual(report['totals']['requests'], 12)
        self.assertEqual(report['totals']['errors'], 0)
        self.assertEqual(report['totals']['error_classes'], {})
        output = (result.stdout + result.stderr).lower()
        for forbidden in ('password', 'cookie', 'token', 'secret', 'csrf',
                          'request_id', 'load-site', '500000', '185000',
                          '4200', '50000', 'atlasiq_pilot_session',
                          'set-cookie', 'example.invalid'):
            self.assertNotIn(forbidden, output, forbidden)

    def test_surface_reads_tenant_scoped_labelled_no_mutation_under_volume(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / 'pilot-data'
            tenant_id_a, tenant_id_b = seed_bounded_volume(data_dir)
            markers_a = (tenant_id_a, EMAIL_A, *SITES_A, 'RAW-A548-ALPHA')
            markers_b = (tenant_id_b, EMAIL_B, *SITES_B, 'RAW-A548-BRAVO')
            service = MiningService(str(data_dir), '', auth_iterations=1000)
            server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            port = server.server_port
            origin = 'http://127.0.0.1:%d' % port
            try:
                self.assertEqual(
                    database_rows_summary_count(
                        data_dir / 'pilot.sqlite3',
                        'SELECT COUNT(*) FROM pilot_readings'),
                    READINGS_TOTAL_A + READINGS_TOTAL_B)
                def login(email, password):
                    status, headers, payload, raw = request_json(
                        port, 'POST', '/api/pilot/login',
                        csrf=service.csrf, origin=origin,
                        body={'email': email, 'password': password})
                    self.assertEqual(status, 200, raw[:500])
                    self.assertEqual(payload['status'], 'authenticated')
                    set_cookie = headers.get('set-cookie', '')
                    cookie = set_cookie.split(';', 1)[0].strip()
                    self.assertTrue(cookie.startswith('atlasiq_pilot_session='))
                    return cookie

                cookie_a = login(EMAIL_A, PASSWORD_A)
                cookie_b = login(EMAIL_B, PASSWORD_B)
                pilots = {
                    TENANT_A: {
                        'cookie': cookie_a, 'sites': SITES_A,
                        'readings': READINGS_TOTAL_A, 'email': EMAIL_A,
                        'tenant_id': tenant_id_a,
                        'other_markers': markers_b},
                    TENANT_B: {
                        'cookie': cookie_b, 'sites': SITES_B,
                        'readings': READINGS_TOTAL_B, 'email': EMAIL_B,
                        'tenant_id': tenant_id_b,
                        'other_markers': markers_a},
                }
                # Read-only snapshot after login sessions exist.
                before_dir = directory_snapshot(data_dir)
                before_rows = database_rows(data_dir / 'pilot.sqlite3')

                def job(tenant):
                    info = pilots[tenant]
                    cookie = info['cookie']
                    own_site = info['sites'][0]
                    checks = []
                    status, headers, payload, raw = request_json(
                        port, 'GET', '/api/pilot/sites', cookie=cookie)
                    checks.append((status, raw, payload, 'sites'))
                    status, headers, payload, raw = request_json(
                        port, 'GET', '/api/pilot/readings?limit=500',
                        cookie=cookie)
                    checks.append((status, raw, payload, 'readings'))
                    status, headers, payload, raw = request_json(
                        port, 'GET',
                        '/api/pilot/sites/' + own_site + '/runway',
                        cookie=cookie)
                    checks.append((status, raw, payload, 'runway'))
                    status, headers, payload, raw = request_json(
                        port, 'GET', '/api/pilot/agents', cookie=cookie)
                    checks.append((status, raw, payload, 'agents'))
                    status, headers, payload, raw = request_json(
                        port, 'GET', '/api/pilot/operator-summary',
                        cookie=cookie)
                    checks.append((status, raw, payload, 'operator'))
                    return tenant, checks

                started = time.monotonic()
                with ThreadPoolExecutor(max_workers=4) as pool:
                    results = list(pool.map(
                        job,
                        [TENANT_A, TENANT_B, TENANT_A, TENANT_B]))
                measured = time.monotonic() - started
                self.assertLessEqual(measured, SURFACE_READ_BOUND_SECONDS)
                self.assertEqual(len(results), 4)

                for tenant, checks in results:
                    info = pilots[tenant]
                    self.assertEqual(len(checks), 5)
                    for status, raw, payload, kind in checks:
                        self.assertEqual(status, 200, (tenant, kind, raw[:300]))
                        for marker in info['other_markers']:
                            self.assertNotIn(marker, raw, (tenant, kind))
                        self.assertNotIn('Traceback', raw)
                        self.assertNotIn('sqlite3', raw)
                        if kind == 'sites':
                            items = payload['items']
                            self.assertEqual(
                                [item['site_id'] for item in items],
                                sorted(info['sites']))
                            self.assertEqual(len(items), 2)
                        elif kind == 'readings':
                            items = payload['items']
                            self.assertEqual(len(items), info['readings'])
                            if 'total' in payload:
                                self.assertEqual(payload['total'],
                                                 info['readings'])
                            self.assertEqual(
                                {item['site_id'] for item in items},
                                set(info['sites']))
                            for item in items:
                                self.assertEqual(item['tenant_id'], info['tenant_id'])
                        elif kind == 'runway':
                            self.assertEqual(payload['tenant_id'], info['tenant_id'])
                            self.assertEqual(payload['site_id'],
                                             info['sites'][0])
                            runway = payload['runway']
                            for key in ('hours_to_reserve',
                                        'hours_to_empty',
                                        'already_below_reserve',
                                        'assumptions'):
                                self.assertIn(key, runway)
                            for key in ('hours_to_reserve', 'hours_to_empty'):
                                value = runway[key]
                                self.assertTrue(isinstance(value, (int, float))
                                                and math.isfinite(value))
                                self.assertGreaterEqual(value, 0.0)
                            self.assertIsInstance(payload['stale'], bool)
                            options = payload['options']
                            self.assertIsInstance(options['items'], list)
                            statuses = [item.get('status')
                                        for item in options['items']]
                            self.assertIn('modelled', statuses)
                            self.assertTrue(all(
                                isinstance(status, str) and
                                (status == 'modelled' or
                                 status.startswith('unavailable_'))
                                for status in statuses))
                            self.assertIn('modelled',
                                          options['cost_feasibility_note'])
                        elif kind == 'agents':
                            self.assertEqual(payload['tenant_id'], info['tenant_id'])
                            self.assertIs(payload['read_only'], True)
                            self.assertIs(payload['synthetic_only'], True)
                            self.assertIs(
                                payload['not_yet_ready_for_pilots'], True)
                            self.assertIs(payload['mutation_performed'], False)
                            self.assertIs(payload['network_used'], False)
                            self.assertIs(payload['llm_used'], False)
                            self.assertEqual(payload['external_calls'], 0)
                            self.assertIs(payload['labels']['preserved'], True)
                            self.assertIs(
                                payload['modelled_and_measured_labels_preserved'],
                                True)
                            self.assertEqual(payload['agent_count'], 5)
                            self.assertEqual(len(payload['agent_order']), 5)
                        elif kind == 'operator':
                            self.assertEqual(payload['tenant_id'], info['tenant_id'])
                            self.assertEqual(payload['labels'], [
                                'synthetic_only', 'modelled', 'read_only'])
                            self.assertIs(payload['read_only'], True)
                            self.assertIs(payload['synthetic_only'], True)
                            self.assertIs(payload['modelled_labels_preserved'],
                                          True)
                            self.assertIs(payload['pilot_ready'], False)
                            self.assertIs(
                                payload['not_yet_ready_for_pilots'], True)
                            self.assertIs(payload['mutation_performed'], False)
                            self.assertFalse(payload['network_used'])
                            self.assertFalse(payload['llm_used'])
                            self.assertEqual(payload['external_calls'], 0)
                            self.assertEqual(payload['counts']['sections_total'],
                                             3)
                            self.assertEqual(
                                list(payload['sections']),
                                ['agents', 'health', 'audit_integrity'])
                            for section in payload['sections'].values():
                                self.assertEqual(
                                    section['labels'],
                                    ['synthetic_only', 'modelled', 'read_only'])
                                self.assertIs(section['read_only'], True)
                                self.assertIs(section['synthetic_only'], True)
                                self.assertEqual(section['external_calls'], 0)
                            self.assertEqual(
                                payload['sections']['agents']['summary']
                                ['tenant_id'], info['tenant_id'])
                            self.assertEqual(
                                payload['sections']['health']['summary']
                                ['tenant_id'], info['tenant_id'])
                            self.assertEqual(
                                payload['sections']['audit_integrity']
                                ['tenant_id'], info['tenant_id'])
                            self.assertIs(
                                payload['sections']['audit_integrity']
                                ['local_hash_chain'], True)

                # Own-tenant read workload is strictly read-only: no file or
                # store row changes while composing runway/agents/operator.
                self.assertEqual(directory_snapshot(data_dir), before_dir)
                self.assertEqual(database_rows(data_dir / 'pilot.sqlite3'),
                                 before_rows)
                before_auth_rows = database_rows(data_dir / 'auth.sqlite3')

                # Cross-tenant foreign reads are fixed generic 404 and no leak.
                status_a, _headers, payload_a, _raw_a = request_json(
                    port, 'GET', '/api/pilot/readings?limit=500',
                    cookie=cookie_a)
                status_b, _headers, payload_b, _raw_b = request_json(
                    port, 'GET', '/api/pilot/readings?limit=500',
                    cookie=cookie_b)
                self.assertEqual((status_a, status_b), (200, 200))
                for tenant, cookie, foreign_id, foreign_site in (
                        (TENANT_A, cookie_a, payload_b['items'][0]['id'],
                         SITES_B[0]),
                        (TENANT_B, cookie_b, payload_a['items'][0]['id'],
                         SITES_A[0])):
                    info = pilots[tenant]
                    for path in (
                            '/api/pilot/readings/' + str(foreign_id),
                            '/api/pilot/sites/' + foreign_site + '/runway'):
                        status, _headers, payload, raw = request_json(
                            port, 'GET', path, cookie=cookie)
                        self.assertEqual(status, 404)
                        self.assertEqual(set(payload), {'error', 'request_id'})
                        for marker in info['other_markers']:
                            self.assertNotIn(marker, raw)

                # Existing documented security behavior: foreign-id denial
                # appends auth_audit tenant_access_denied evidence only; no
                # pilot/agent/reading rows or non-auth files mutate.
                after_rows = database_rows(data_dir / 'pilot.sqlite3')
                self.assertEqual(after_rows, before_rows)
                after_dir = directory_snapshot(data_dir)
                for name in before_dir:
                    if name != 'auth.sqlite3':
                        self.assertEqual(after_dir[name], before_dir[name], name)
                after_auth_rows = database_rows(data_dir / 'auth.sqlite3')
                for table in sorted(set(before_auth_rows) | set(after_auth_rows)):
                    if table == 'auth_audit':
                        self.assertEqual(
                            len(after_auth_rows[table]),
                            len(before_auth_rows[table]) + 2)
                        new_audit = after_auth_rows[table][
                            len(before_auth_rows[table]):]
                        self.assertEqual(
                            [row[2] for row in new_audit],
                            ['tenant_access_denied', 'tenant_access_denied'])
                    else:
                        self.assertEqual(after_auth_rows.get(table),
                                         before_auth_rows.get(table), table)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
                service.close()


def database_rows_summary_count(path, query):
    connection = sqlite3.connect(
        Path(path).resolve().as_uri() + '?mode=ro', uri=True)
    try:
        return connection.execute(query).fetchone()[0]
    finally:
        connection.close()


if __name__ == '__main__':
    unittest.main()
