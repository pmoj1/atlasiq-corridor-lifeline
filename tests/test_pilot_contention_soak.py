"""Local synthetic pilot contention/soak evidence (A36).

This is **local loopback synthetic evidence only**, not hosted Render/TLS/512 MB,
multi-instance or production capacity proof. It exercises the real pilot HTTP
routes and SQLite stores with multiple tenants under concurrent threads, plus
a second OS process writing to the same disposable synthetic `pilot.sqlite3`
at the store layer (not a supported multi-process deployment topology).

Assertions are deliberately strong and waits are generous/load-tolerant:
readiness is polled rather than assumed, HTTP timeouts are long, and no short
fixed deadline is used to decide pass/fail.

If any operation raises a real backend lock/corruption/leak error, the test
fails; this lane does not weaken assertions or patch production code.
"""
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import json
import math
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MiningService

REPO_ROOT = Path(__file__).resolve().parents[1]
PASSWORD = 'synthetic-contention-password-123'
HTTP_TIMEOUT = 60.0               # per-request; generous under host load
READY_WAIT_SECONDS = 60.0         # polling deadline for initial readiness
MAX_LATENCY_SECONDS = 45.0        # generous bounded-latency ceiling
WORKLOAD_JOIN_SECONDS = 120.0     # generous wait for worker/poller threads
CHILD_TIMEOUT = 120.0             # generous wait for second OS process
BASE_TIME = datetime(2024, 1, 1, tzinfo=timezone.utc)

CHILD_WRITER = r'''
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from corridor_lifeline.pilot_data import PilotStore

data_dir, tenant_id, actor, count = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
store = PilotStore(Path(data_dir) / 'pilot.sqlite3')
inserted = 0
errors = []
try:
    base = datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=50000)
    for index in range(count):
        reading = {
            'site_id': 'soak-process-site-a',
            'measured_at': (base + timedelta(seconds=index)).isoformat(),
            'tank_capacity_l': 500000,
            'fuel_level_l': 180000 + index,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }
        try:
            store.insert_readings(tenant_id, [reading], actor=actor, source='manual')
            inserted += 1
        except Exception as exc:
            errors.append(type(exc).__name__)
            break
finally:
    store.close()
print(json.dumps({'inserted': inserted, 'errors': errors}))
sys.exit(0 if not errors and inserted == count else 1)
'''


def _request(base, path, *, method='GET', body=None, raw=None, cookie='',
             csrf='', content_type=None, timeout=HTTP_TIMEOUT):
    started = time.perf_counter()
    headers = {'Origin': base}
    if csrf:
        headers['X-AtlasIQ-Token'] = csrf
    if cookie:
        headers['Cookie'] = cookie
    data = None
    if raw is not None:
        data = raw
        headers['Content-Type'] = content_type or 'text/csv; charset=utf-8'
    elif body is not None:
        data = json.dumps(body).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    request = Request(base + path, data=data, headers=headers,
                      method=method if data is None else ('POST' if method == 'GET' else method))
    try:
        response = urlopen(request, timeout=timeout)
    except HTTPError as exc:
        response = exc
    raw_response = response.read()
    response_headers = response.headers
    ctype = response_headers.get('Content-Type') or ''
    if 'json' in ctype:
        payload = json.loads(raw_response.decode('utf-8'))
    else:
        payload = raw_response
    elapsed = time.perf_counter() - started
    return response.status, payload, response_headers, elapsed


def _reading(site_id, measured_at, fuel_level_l):
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': fuel_level_l,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


def _csv_row(site_id, measured_at, fuel_level_l):
    header = ','.join(fuel_ingestion.TEMPLATE_HEADER)
    return (header + '\n'
            + f'{site_id},{measured_at},500000,{fuel_level_l},4200,50000,,,\n').encode('utf-8')


class _PilotLoadBase(unittest.TestCase):
    def start_pilot_server(self, labels):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        service = MiningService(tmp.name, '', pilot_only=True, auth_iterations=1000)
        self.addCleanup(service.close)
        contexts = {}
        for label in labels:
            tenant = service.auth.create_tenant(f'Soak Operator {label}')
            email = f'soak-{label}@example.invalid'
            service.auth.create_user(tenant, email, PASSWORD, 'admin')
            contexts[label] = {
                'label': label,
                'tenant_id': tenant,
                'email': email,
                'sites': (f'soak-{label}-a', f'soak-{label}-b'),
            }
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=WORKLOAD_JOIN_SECONDS)

        self.addCleanup(stop)
        self.tmp = tmp
        self.service = service
        self.contexts = contexts
        self.base = f'http://127.0.0.1:{server.server_port}'
        self.csrf = service.csrf

    def wait_ready(self, timeout=READY_WAIT_SECONDS):
        """Poll /api/ready until ready; no short fixed startup sleep/deadline."""
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            try:
                status, payload, _headers, elapsed = _request(
                    self.base, '/api/ready', timeout=HTTP_TIMEOUT)
                if status == 200 and isinstance(payload, dict) and payload.get('status') == 'ready':
                    return payload, elapsed
                last = (status, payload)
            except (OSError, URLError, ValueError) as exc:
                last = type(exc).__name__
            time.sleep(0.05)
        self.fail(f'/api/ready did not become ready within {timeout}s (last={last!r})')

    def login(self, label):
        context = self.contexts[label]
        status, payload, headers, _elapsed = _request(
            self.base, '/api/pilot/login', method='POST',
            body={'email': context['email'], 'password': PASSWORD}, csrf=self.csrf)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload.get('status'), 'authenticated')
        cookie = (headers.get('Set-Cookie') or '').split(';', 1)[0]
        self.assertTrue(cookie.startswith('atlasiq_pilot_session='))
        context['cookie'] = cookie
        return cookie

    def seed_site(self, label, site_index, measured_at, fuel_level_l):
        context = self.contexts[label]
        site = context['sites'][site_index]
        status, payload, _headers, elapsed = _request(
            self.base, '/api/pilot/readings', method='POST',
            body=_reading(site, measured_at, fuel_level_l),
            cookie=context['cookie'], csrf=self.csrf)
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['reading']['tenant_id'], context['tenant_id'])
        self.assertEqual(payload['reading']['site_id'], site)
        return elapsed

    def assert_ready_payload(self, status, payload):
        self.assertEqual(status, 200, payload)
        self.assertIsInstance(payload, dict)
        self.assertEqual(payload.get('service'), 'AtlasIQ')
        self.assertEqual(payload.get('status'), 'ready')
        self.assertEqual(payload.get('mode'), 'pilot')
        checks = payload.get('checks')
        self.assertIsInstance(checks, dict)
        self.assertEqual(checks.get('auth_store'), 'ok')
        self.assertEqual(checks.get('pilot_store'), 'ok')
        self.assertEqual(checks.get('ledger'), 'not_checked')

    def pilot_sqlite_integrity(self):
        path = Path(self.tmp.name) / 'pilot.sqlite3'
        db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
        try:
            return [row[0] for row in db.execute('PRAGMA integrity_check').fetchall()]
        finally:
            db.close()


class PilotContentionSoakTests(_PilotLoadBase):
    TENANTS = ('alpha', 'beta', 'gamma')
    WORKERS_PER_TENANT = 3
    ROUNDS = 4

    def test_threaded_http_contention_ready_and_isolated_rows(self):
        labels = self.TENANTS
        self.start_pilot_server(labels)
        self.wait_ready()
        for label in labels:
            self.login(label)

        expected = {label: {} for label in labels}
        for tenant_index, label in enumerate(labels):
            context = self.contexts[label]
            seed_at = (BASE_TIME + timedelta(seconds=tenant_index * 10000)).isoformat()
            for site_index in range(2):
                self.seed_site(label, site_index, seed_at, 185000)
                expected[label][(context['sites'][site_index], seed_at)] = {
                    'tenant_id': context['tenant_id'], 'actor': context['email'],
                    'fuel_level_l': 185000.0, 'source': 'manual'}

        total_workers = len(labels) * self.WORKERS_PER_TENANT
        barrier = threading.Barrier(total_workers + 1)
        active_lock = threading.Lock()
        active_workers = [0]
        done_event = threading.Event()
        first_probe_done = threading.Event()
        probes = []
        probe_errors = []

        def active_count():
            with active_lock:
                return active_workers[0]

        def poll_ready():
            # Release with workers so the first /api/ready sample is taken while
            # the synthetic workload is actually in flight.
            barrier.wait(timeout=WORKLOAD_JOIN_SECONDS)
            first = True
            while not done_event.is_set():
                try:
                    status, payload, _headers, elapsed = _request(
                        self.base, '/api/ready', timeout=HTTP_TIMEOUT)
                    probes.append((status, payload, elapsed, active_count() > 0))
                except Exception as exc:
                    probe_errors.append(type(exc).__name__)
                finally:
                    if first:
                        first_probe_done.set()
                        first = False
                time.sleep(0.02)

        def tenant_worker(label, worker_index):
            context = self.contexts[label]
            samples = []
            with active_lock:
                active_workers[0] += 1
            try:
                barrier.wait(timeout=WORKLOAD_JOIN_SECONDS)
                # Keep every worker counted active until the first /api/ready
                # probe completes, not merely until the barrier releases.
                self.assertTrue(
                    first_probe_done.wait(timeout=WORKLOAD_JOIN_SECONDS),
                    'worker started before an overlapping /api/ready probe completed')
                tenant_index = labels.index(label)
                for round_index in range(self.ROUNDS):
                    offset = 10000 + tenant_index * 10000 + worker_index * 100 + round_index * 2
                    manual_at = (BASE_TIME + timedelta(seconds=offset)).isoformat()
                    csv_at = (BASE_TIME + timedelta(seconds=offset + 1)).isoformat()
                    manual_level = 170000 + worker_index * 1000 + round_index
                    csv_level = 160000 + worker_index * 1000 + round_index
                    site_a, site_b = context['sites']

                    status, payload, _headers, elapsed = _request(
                        self.base, '/api/pilot/readings', method='POST',
                        body=_reading(site_a, manual_at, manual_level),
                        cookie=context['cookie'], csrf=self.csrf)
                    samples.append(elapsed)
                    self.assertEqual(status, 201, payload)
                    reading = payload['reading']
                    self.assertEqual(reading['tenant_id'], context['tenant_id'])
                    self.assertEqual(reading['actor'], context['email'])
                    self.assertEqual(reading['site_id'], site_a)
                    self.assertEqual(reading['source'], 'manual')
                    expected[label][(site_a, manual_at)] = {
                        'tenant_id': context['tenant_id'], 'actor': context['email'],
                        'fuel_level_l': float(manual_level), 'source': 'manual'}

                    status, payload, _headers, elapsed = _request(
                        self.base, '/api/pilot/readings/import', method='POST',
                        raw=_csv_row(site_b, csv_at, csv_level),
                        cookie=context['cookie'], csrf=self.csrf)
                    samples.append(elapsed)
                    self.assertEqual(status, 201, payload)
                    self.assertEqual(payload.get('imported'), 1)
                    self.assertEqual(payload.get('row_errors'), [])
                    for row in payload.get('readings', []):
                        self.assertEqual(row['tenant_id'], context['tenant_id'])
                        self.assertEqual(row['actor'], context['email'])
                        self.assertEqual(row['site_id'], site_b)
                        self.assertEqual(row['source'], 'csv_import')
                    expected[label][(site_b, csv_at)] = {
                        'tenant_id': context['tenant_id'], 'actor': context['email'],
                        'fuel_level_l': float(csv_level), 'source': 'csv_import'}

                    status, payload, _headers, elapsed = _request(
                        self.base, f'/api/pilot/sites/{site_a}/runway',
                        cookie=context['cookie'])
                    samples.append(elapsed)
                    self.assertEqual(status, 200, payload)
                    self.assertEqual(payload.get('tenant_id'), context['tenant_id'])
                    self.assertEqual(payload.get('site_id'), site_a)
                    self.assertEqual(payload.get('measured_by'), context['email'])
                    self.assertIsInstance(payload.get('runway'), dict)
                    hours = payload['runway'].get('hours_to_reserve')
                    self.assertIsInstance(hours, (int, float))
                    self.assertTrue(math.isfinite(hours))

                    status, payload, _headers, elapsed = _request(
                        self.base, '/api/pilot/audit', cookie=context['cookie'])
                    samples.append(elapsed)
                    self.assertEqual(status, 200, payload)
                    self.assertTrue(payload.get('items'))
                    self.assertTrue(payload.get('auth_entries'))
                    for item in payload['items']:
                        self.assertEqual(item['tenant_id'], context['tenant_id'])
                        self.assertEqual(item['actor'], context['email'])
                    for entry in payload['auth_entries']:
                        self.assertEqual(entry['tenant_id'], context['tenant_id'])

                    status, raw_csv, headers, elapsed = _request(
                        self.base, '/api/pilot/export.csv', cookie=context['cookie'])
                    samples.append(elapsed)
                    self.assertEqual(status, 200)
                    self.assertIn('text/csv', headers.get('Content-Type', ''))
                    rows, row_errors = fuel_ingestion.parse_csv(raw_csv.decode('utf-8'))
                    self.assertEqual(row_errors, [])
                    own_sites = set(context['sites'])
                    foreign_sites = {site for other, ctx in self.contexts.items()
                                     if other != label for site in ctx['sites']}
                    exported_sites = {row['site_id'] for row in rows}
                    self.assertLessEqual(exported_sites, own_sites)
                    self.assertFalse(exported_sites & foreign_sites)
                return samples
            finally:
                with active_lock:
                    active_workers[0] -= 1

        poller = threading.Thread(target=poll_ready, daemon=True)
        poller.start()
        with ThreadPoolExecutor(max_workers=total_workers) as pool:
            futures = [
                pool.submit(tenant_worker, label, worker_index)
                for label in labels for worker_index in range(self.WORKERS_PER_TENANT)
            ]
            try:
                wait(futures, timeout=WORKLOAD_JOIN_SECONDS)
                self.assertTrue(all(future.done() for future in futures),
                                'worker requests did not finish within generous wait')
                worker_samples = []
                for future in futures:
                    worker_samples.extend(future.result())
            finally:
                done_event.set()
                poller.join(timeout=WORKLOAD_JOIN_SECONDS)
        self.assertFalse(poller.is_alive(), 'readiness poller did not finish')
        self.assertEqual(probe_errors, [])
        self.assertTrue(probes, 'no /api/ready probes were collected during load')
        self.assertTrue(any(active for _s, _p, _e, active in probes),
                        'no /api/ready probe observed while workers were active')
        for status, payload, elapsed, _active in probes:
            self.assert_ready_payload(status, payload)
            self.assertLess(elapsed, MAX_LATENCY_SECONDS)
        self.assertTrue(worker_samples)
        self.assertLess(max(worker_samples), MAX_LATENCY_SECONDS)
        self.assertLess(max(elapsed for _s, _p, elapsed, _a in probes), MAX_LATENCY_SECONDS)

        # Final readiness after the workload and exact row/tenancy/corruption checks.
        status, payload, _headers, elapsed = _request(self.base, '/api/ready')
        self.assert_ready_payload(status, payload)
        self.assertLess(elapsed, MAX_LATENCY_SECONDS)

        all_emails = {label: self.contexts[label]['email'] for label in labels}
        for label in labels:
            context = self.contexts[label]
            rows = self.service.pilot_store.export_readings(context['tenant_id'])
            row_keys = [(row['site_id'], row['measured_at']) for row in rows]
            self.assertEqual(len(row_keys), len(set(row_keys)))
            self.assertEqual(set(row_keys), set(expected[label]))
            by_key = {(row['site_id'], row['measured_at']): row for row in rows}
            for key, wanted in expected[label].items():
                row = by_key[key]
                self.assertEqual(row['tenant_id'], wanted['tenant_id'])
                self.assertEqual(row['actor'], wanted['actor'])
                self.assertEqual(row['source'], wanted['source'])
                self.assertEqual(row['fuel_level_l'], wanted['fuel_level_l'])
                self.assertEqual(row['tank_capacity_l'], 500000.0)
                self.assertEqual(row['burn_lph'], 4200.0)
                self.assertEqual(row['reserve_l'], 50000.0)
            # Cross-tenant read/leak checks through the product API.
            other = labels[(labels.index(label) + 1) % len(labels)]
            foreign_a = self.contexts[other]['sites'][0]
            status, payload, _headers, _elapsed = _request(
                self.base, f'/api/pilot/sites/{foreign_a}/runway',
                cookie=context['cookie'])
            self.assertEqual(status, 404, payload)
            self.assertEqual(payload.get('error'), 'No ingested readings for this site')
            # Final runway must reflect the exact newest measured_at row for own site.
            site_a = context['sites'][0]
            latest_at = max(measured_at for (site_id, measured_at) in expected[label]
                            if site_id == site_a)
            latest = expected[label][(site_a, latest_at)]
            expected_hours = round((latest['fuel_level_l'] - 50000) / 4200, 2)
            status, payload, _headers, _elapsed = _request(
                self.base, f'/api/pilot/sites/{site_a}/runway',
                cookie=context['cookie'])
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['measured_at'], latest_at)
            self.assertEqual(payload['tenant_id'], context['tenant_id'])
            self.assertEqual(payload['runway']['hours_to_reserve'], expected_hours)
            # Audit response must contain no other tenant's email/site or tenant id.
            status, audit_payload, _headers, _elapsed = _request(
                self.base, '/api/pilot/audit', cookie=context['cookie'])
            self.assertEqual(status, 200)
            audit_text = json.dumps(audit_payload, sort_keys=True)
            for other_label, other_email in all_emails.items():
                if other_label != label:
                    self.assertNotIn(other_email, audit_text)
                    self.assertNotIn(self.contexts[other_label]['tenant_id'], audit_text)
                    for foreign_site in self.contexts[other_label]['sites']:
                        self.assertNotIn(foreign_site, audit_text)
            actions = {item['action'] for item in audit_payload['items']}
            self.assertTrue({'reading_manual', 'reading_csv_import', 'data_export_all'} <= actions)
        self.assertEqual(self.pilot_sqlite_integrity(), ['ok'])

    def test_second_process_writer_contends_with_http_threads_and_ready(self):
        labels = ('alpha', 'beta')
        self.start_pilot_server(labels)
        self.wait_ready()
        for label in labels:
            self.login(label)

        expected = {label: {} for label in labels}
        for tenant_index, label in enumerate(labels):
            context = self.contexts[label]
            seed_at = (BASE_TIME + timedelta(seconds=tenant_index * 10000)).isoformat()
            for site_index in range(2):
                self.seed_site(label, site_index, seed_at, 185000)
                expected[label][(context['sites'][site_index], seed_at)] = {
                    'tenant_id': context['tenant_id'], 'actor': context['email'],
                    'fuel_level_l': 185000.0, 'source': 'manual'}

        child_rows = 30
        tenant_alpha = self.contexts['alpha']
        child_env = {
            'PYTHONDONTWRITEBYTECODE': '1',
            'PYTHONPATH': str(REPO_ROOT),
            'LANG': 'C.UTF-8',
        }
        child = subprocess.Popen(
            [sys.executable, '-c', CHILD_WRITER, str(self.tmp.name),
             tenant_alpha['tenant_id'], tenant_alpha['email'], str(child_rows)],
            cwd=str(REPO_ROOT), env=child_env, text=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(lambda: (child.poll() is None and (child.kill(), child.wait(timeout=10))))

        rounds = 3
        workers_per_tenant = 2
        total_workers = len(labels) * workers_per_tenant
        active_lock = threading.Lock()
        active_workers = [0]
        done_event = threading.Event()
        start_probes = threading.Event()
        first_probe_done = threading.Event()
        probes = []
        probe_errors = []

        def active_count():
            with active_lock:
                return active_workers[0]

        def poll_ready():
            start_probes.wait(timeout=WORKLOAD_JOIN_SECONDS)
            first = True
            while not done_event.is_set():
                try:
                    status, payload, _headers, elapsed = _request(
                        self.base, '/api/ready', timeout=HTTP_TIMEOUT)
                    child_running = child.poll() is None
                    probes.append((status, payload, elapsed,
                                   active_count() > 0 or child_running))
                except Exception as exc:
                    probe_errors.append(type(exc).__name__)
                finally:
                    if first:
                        first_probe_done.set()
                        first = False
                time.sleep(0.02)

        def worker(label, worker_index):
            context = self.contexts[label]
            samples = []
            with active_lock:
                active_workers[0] += 1
            try:
                # Keep workers active until one /api/ready probe has completed.
                self.assertTrue(
                    first_probe_done.wait(timeout=WORKLOAD_JOIN_SECONDS),
                    'worker started before an overlapping /api/ready probe completed')
                site_a, site_b = context['sites']
                for round_index in range(rounds):
                    offset = 20000 + worker_index * 100 + round_index * 2
                    manual_at = (BASE_TIME + timedelta(seconds=offset)).isoformat()
                    csv_at = (BASE_TIME + timedelta(seconds=offset + 1)).isoformat()
                    manual_level = 175000 + worker_index * 1000 + round_index
                    csv_level = 165000 + worker_index * 1000 + round_index
                    status, payload, _headers, elapsed = _request(
                        self.base, '/api/pilot/readings', method='POST',
                        body=_reading(site_a, manual_at, manual_level),
                        cookie=context['cookie'], csrf=self.csrf)
                    samples.append(elapsed)
                    self.assertEqual(status, 201, payload)
                    self.assertEqual(payload['reading']['tenant_id'], context['tenant_id'])
                    expected[label][(site_a, manual_at)] = {
                        'tenant_id': context['tenant_id'], 'actor': context['email'],
                        'fuel_level_l': float(manual_level), 'source': 'manual'}
                    status, payload, _headers, elapsed = _request(
                        self.base, '/api/pilot/readings/import', method='POST',
                        raw=_csv_row(site_b, csv_at, csv_level),
                        cookie=context['cookie'], csrf=self.csrf)
                    samples.append(elapsed)
                    self.assertEqual(status, 201, payload)
                    self.assertEqual(payload.get('imported'), 1)
                    expected[label][(site_b, csv_at)] = {
                        'tenant_id': context['tenant_id'], 'actor': context['email'],
                        'fuel_level_l': float(csv_level), 'source': 'csv_import'}
                    status, payload, _headers, elapsed = _request(
                        self.base, f'/api/pilot/sites/{site_a}/runway',
                        cookie=context['cookie'])
                    samples.append(elapsed)
                    self.assertEqual(status, 200, payload)
                    self.assertEqual(payload['tenant_id'], context['tenant_id'])
                    self.assertEqual(payload['site_id'], site_a)
                    status, payload, _headers, elapsed = _request(
                        self.base, '/api/pilot/audit', cookie=context['cookie'])
                    samples.append(elapsed)
                    self.assertEqual(status, 200, payload)
                    for item in payload['items']:
                        self.assertEqual(item['tenant_id'], context['tenant_id'])
                    for entry in payload['auth_entries']:
                        self.assertEqual(entry['tenant_id'], context['tenant_id'])
                return samples
            finally:
                with active_lock:
                    active_workers[0] -= 1

        poller = threading.Thread(target=poll_ready, daemon=True)
        poller.start()
        worker_samples = []
        try:
            with ThreadPoolExecutor(max_workers=total_workers) as pool:
                futures = [
                    pool.submit(worker, label, worker_index)
                    for label in labels for worker_index in range(workers_per_tenant)
                ]
                deadline = time.monotonic() + WORKLOAD_JOIN_SECONDS
                while active_count() < total_workers and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(active_count(), total_workers,
                                 'workers did not all become active before probing')
                # Workers wait on first_probe_done, so the first /api/ready probe
                # runs with the full worker pool active.
                start_probes.set()
                wait(futures, timeout=WORKLOAD_JOIN_SECONDS)
                self.assertTrue(all(future.done() for future in futures),
                                'worker requests did not finish within generous wait')
                for future in futures:
                    worker_samples.extend(future.result())
            stdout, stderr = child.communicate(timeout=CHILD_TIMEOUT)
        finally:
            done_event.set()
            poller.join(timeout=WORKLOAD_JOIN_SECONDS)
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)
        self.assertFalse(poller.is_alive(), 'readiness poller did not finish')
        self.assertEqual(child.returncode, 0,
                         f'second process failed: stdout={stdout[:400]!r} stderr={stderr[:400]!r}')
        child_result = json.loads(stdout.strip())
        self.assertEqual(child_result, {'inserted': child_rows, 'errors': []})
        self.assertEqual(probe_errors, [])
        self.assertTrue(probes, 'no /api/ready probes collected during two-process load')
        self.assertTrue(any(active for _s, _p, _e, active in probes),
                        'no /api/ready probe observed while a workload process was active')
        for status, payload, elapsed, _active in probes:
            self.assert_ready_payload(status, payload)
            self.assertLess(elapsed, MAX_LATENCY_SECONDS)
        self.assertTrue(worker_samples)
        self.assertLess(max(worker_samples), MAX_LATENCY_SECONDS)

        for index in range(child_rows):
            measured_at = (BASE_TIME + timedelta(seconds=50000 + index)).isoformat()
            expected['alpha'][('soak-process-site-a', measured_at)] = {
                'tenant_id': tenant_alpha['tenant_id'], 'actor': tenant_alpha['email'],
                'fuel_level_l': float(180000 + index), 'source': 'manual'}

        for label in labels:
            context = self.contexts[label]
            rows = self.service.pilot_store.export_readings(context['tenant_id'])
            keys = [(row['site_id'], row['measured_at']) for row in rows]
            self.assertEqual(len(keys), len(set(keys)))
            self.assertEqual(set(keys), set(expected[label]))
            by_key = {(row['site_id'], row['measured_at']): row for row in rows}
            for key, wanted in expected[label].items():
                row = by_key[key]
                self.assertEqual(row['tenant_id'], wanted['tenant_id'])
                self.assertEqual(row['actor'], wanted['actor'])
                self.assertEqual(row['fuel_level_l'], wanted['fuel_level_l'])
                self.assertEqual(row['source'], wanted['source'])
            # The other tenant must never see the child writer's site/rows.
            if label == 'beta':
                self.assertNotIn('soak-process-site-a', {row['site_id'] for row in rows})
                status, payload, _headers, _elapsed = _request(
                    self.base, '/api/pilot/sites/soak-process-site-a/runway',
                    cookie=context['cookie'])
                self.assertEqual(status, 404, payload)
                self.assertEqual(payload.get('error'), 'No ingested readings for this site')
                status, payload, _headers, _elapsed = _request(
                    self.base, '/api/pilot/sites/soak-alpha-a/runway',
                    cookie=context['cookie'])
                self.assertEqual(status, 404, payload)
                status, audit_payload, _headers, _elapsed = _request(
                    self.base, '/api/pilot/audit', cookie=context['cookie'])
                self.assertEqual(status, 200)
                self.assertNotIn(self.contexts['alpha']['tenant_id'],
                                 json.dumps(audit_payload, sort_keys=True))
                self.assertNotIn(self.contexts['alpha']['email'],
                                 json.dumps(audit_payload, sort_keys=True))
            else:
                status, raw_csv, _headers, _elapsed = _request(
                    self.base, '/api/pilot/export.csv', cookie=context['cookie'])
                self.assertEqual(status, 200)
                parsed, errors = fuel_ingestion.parse_csv(raw_csv.decode('utf-8'))
                self.assertEqual(errors, [])
                self.assertIn('soak-process-site-a', {row['site_id'] for row in parsed})
                self.assertNotIn('soak-beta-a', raw_csv.decode('utf-8'))
        self.assertEqual(self.pilot_sqlite_integrity(), ['ok'])


if __name__ == '__main__':
    unittest.main()
