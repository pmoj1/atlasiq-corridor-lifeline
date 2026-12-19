"""Isolated mining demo service. Does not start the desktop's live monitors."""
import argparse
import copy
import hashlib
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import csv
import io
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import signal
import sqlite3
import sys
import threading
import time
from urllib.parse import urlsplit, parse_qs, unquote
from datetime import datetime, timezone
from . import fuel_ingestion, mining
from .mining_ai import configuration, investigate_with_ai
from .pilot_data import PilotStore, observation_cutoff, utc_instant
from .runtime_config import validate_public_origin
from .tenant_auth import AuthError, TenantAuthStore

ASSETS = Path(__file__).parent / 'dashboard_assets'
MAX_BODY = 32768
MAX_CSV_BODY = 1_000_000
REQUEST_TIMEOUT = 15
PILOT_COOKIE = 'atlasiq_pilot_session'
# Root scope lets the gateway deny legacy routes even in tokenless demo mode.
PILOT_COOKIE_PATH = '/'
PILOT_SESSION_SECONDS = 12 * 3600
PILOT_ONLY_BLOCKED_EXACT = frozenset({'/api/login', '/api/historical-replays', '/evidence-replays',
                                      '/sissingue-replay', '/reroute-demo'})
PERMISSIONS_POLICY = ("accelerometer=(), autoplay=(), camera=(), geolocation=(), gyroscope=(), "
                      "magnetometer=(), microphone=(), payment=(), usb=()")
HSTS_VALUE = 'max-age=31536000; includeSubDomains'
ERROR_CLASS_BY_STATUS = {
    400: 'BadRequest', 401: 'AuthenticationRequired', 403: 'Forbidden', 404: 'NotFound',
    405: 'MethodNotAllowed', 408: 'RequestTimeout', 409: 'Conflict', 422: 'ValidationError',
    429: 'RateLimited', 500: 'InternalServerError', 503: 'StorageUnavailable',
}


def route_for_log(path):
    """Route template for structured error logs; never query strings or IDs.

    Recognised routes keep fixed templates. Unrecognised paths collapse to a
    fixed placeholder instead of echoing caller-supplied path segments, which
    could contain customer site/reading IDs or other sensitive identifiers.
    """
    try:
        path = urlsplit(str(path or '')).path or '/'
    except (TypeError, ValueError):
        return '/{unmatched}'
    if path in {'/api/pilot/login', '/api/pilot/logout', '/api/pilot/session',
                '/api/pilot/sites', '/api/pilot/readings', '/api/pilot/audit',
                '/api/pilot/export.csv', '/api/pilot/readings/import'}:
        return path
    if path.startswith('/api/pilot/readings/'):
        rest = path[len('/api/pilot/readings/'):]
        if rest and '/' not in rest:
            return '/api/pilot/readings/{reading_id}'
        return '/api/pilot/readings/{unmatched}'
    if path.startswith('/api/pilot/sites/'):
        parts = path[len('/api/pilot/sites/'):].split('/')
        if len(parts) == 2 and parts[0] and parts[1] in ('runway', 'export.csv', 'readings'):
            return '/api/pilot/sites/{site_id}/' + parts[1]
        if len(parts) >= 2 and parts[0]:
            return '/api/pilot/sites/{site_id}/{unmatched}'
        return '/api/pilot/sites/{unmatched}'
    if path == '/api/pilot' or path.startswith('/api/pilot/'):
        return '/api/pilot/{unmatched}'
    prefix = '/api/v1/workflows/executions/'
    if path.startswith(prefix):
        parts = path[len(prefix):].split('/')
        if len(parts) == 2 and parts[0] and parts[1] in ('stream', 'approve', 'cancel'):
            return prefix + '{execution_id}/' + parts[1]
        if len(parts) >= 2 and parts[0]:
            return prefix + '{execution_id}/{unmatched}'
        return prefix + '{unmatched}'
    if path in {
        '/', '/mining', '/pilot', '/pilot/', '/office', '/office/',
        '/api/health', '/api/ready', '/api/login', '/api/historical-replays',
        '/api/v1', '/api/v1/', '/api/v1/sites', '/api/v1/health/ready',
        '/api/v1/operations/network', '/api/v1/sources/health',
        '/api/v1/intelligence/briefing', '/api/v1/ai/connection',
        '/api/v1/office/state', '/api/v1/continuity/scenarios',
        '/api/v1/workflows/registry', '/api/v1/workflows/executions',
        '/api/mining', '/api/mining/demo', '/api/mining/jobs',
        '/api/mining/monitor', '/api/mining/history', '/api/mining/network',
        '/api/mining/live-agents', '/api/mining/ai/connection',
        '/api/mining/calculate', '/api/mining/approval', '/api/mining/sources',
        '/api/mining/investigate', '/evidence-replays', '/sissingue-replay',
        '/reroute-demo',
    }:
        return path
    if path.startswith('/office/'):
        return '/office/{asset}'
    if path.startswith('/assets/'):
        return '/assets/{asset}'
    if path.startswith('/api/mining/jobs/') and path.count('/') == 4:
        return '/api/mining/jobs/{job_id}'
    if path.startswith('/api/mining/assessments/') and path.count('/') == 4:
        return '/api/mining/assessments/{assessment_id}'
    if path.startswith('/api/mining/incidents/'):
        parts = path[len('/api/mining/incidents/'):].split('/')
        if len(parts) == 2 and parts[0] and parts[1] == 'transition':
            return '/api/mining/incidents/{incident_id}/transition'
    if path.startswith('/api/mining/'):
        return '/api/mining/{unmatched}'
    if path.startswith('/api/v1/'):
        return '/api/v1/{unmatched}'
    if path.startswith('/api/'):
        return '/api/{unmatched}'
    return '/{unmatched}'


class BodyReadTimeout(Exception):
    """The bounded request-body read deadline expired."""


def parse_pilot_only(value):
    """Strict flag: only literal 'true' or 'false' is accepted.

    Misconfiguration must fail closed (raise) rather than silently exposing
    legacy demo/agent surfaces in a pilot deployment.
    """
    if value not in ('true', 'false'):
        raise ValueError('ATLASIQ_PILOT_ONLY must be true or false')
    return value == 'true'


def validate_local_config(host, token, origin):
    """Validate local/nonloopback startup config and return canonical origin.

    Loopback development may run tokenless with no public origin or with an
    exact public HTTPS origin. Any non-loopback bind requires a 32-1024 char
    printable shared token and a valid public HTTPS origin, matching the cloud
    origin rules. Raises ValueError before any service or listener is created.
    """
    if not isinstance(host, str) or not host or any(ord(c) < 33 for c in host):
        raise ValueError('Configure a valid bind host')
    if not isinstance(token, str):
        token = ''
    if not isinstance(origin, str):
        origin = ''
    if host in ('127.0.0.1', 'localhost'):
        return validate_public_origin(origin) if origin else ''
    if not 32 <= len(token) <= 1024 or any(ord(c) < 33 or ord(c) > 126 for c in token):
        raise ValueError('Nonloopback requires a 32-1024 character printable ATLASIQ_ACCESS_TOKEN')
    if not origin:
        raise ValueError('Nonloopback requires an exact HTTPS ATLASIQ_PUBLIC_ORIGIN')
    return validate_public_origin(origin)


class GracefulHTTPServer(ThreadingHTTPServer):
    """Thread-per-request server that waits for in-flight requests on close."""

    daemon_threads = False


def _required_tables(path, required):
    try:
        uri = Path(path).resolve().as_uri() + '?mode=ro'
        db = sqlite3.connect(uri, uri=True, timeout=2)
        try:
            db.execute('PRAGMA query_only=ON')
            names = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            db.close()
        return set(required) <= names
    except (OSError, ValueError, TypeError, sqlite3.Error):
        return False


def stamp():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('CREATE TABLE IF NOT EXISTS assessments (id TEXT PRIMARY KEY, payload TEXT NOT NULL); '
                             'CREATE TABLE IF NOT EXISTS approvals (id TEXT PRIMARY KEY, assessment_id TEXT NOT NULL, payload TEXT NOT NULL); '
                             'CREATE TABLE IF NOT EXISTS investigations (id TEXT PRIMARY KEY, assessment_id TEXT NOT NULL, payload TEXT NOT NULL);')

    def connect(self):
        return sqlite3.connect(self.path, timeout=5)

    def save(self, scenario):
        assessment = mining.investigate(scenario)
        assessment['scenario'] = copy.deepcopy(scenario)
        raw = json.dumps(assessment, sort_keys=True, allow_nan=False)
        key = hashlib.sha256(raw.encode()).hexdigest()
        assessment['assessment_id'] = key
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO assessments VALUES (?, ?)', (key, json.dumps(assessment)))
        return assessment

    def load(self, key):
        with self.connect() as db:
            row = db.execute('SELECT payload FROM assessments WHERE id=?', (key,)).fetchone()
        if not row:
            raise ValueError('Assessment not found. Calculate or load the demo first.')
        return json.loads(row[0])

    def approve(self, body):
        assessment = self.load(body.get('assessment_id', ''))
        option_id = body.get('option_id')
        if option_id not in {o['id'] for o in assessment['comparison']['options']}:
            raise ValueError('Choose an option from this exact assessment')
        if body.get('decision') not in ('approved', 'rejected'):
            raise ValueError('Decision must be approved or rejected')
        for field in ('reviewer', 'reason'):
            if not isinstance(body.get(field), str) or not 1 <= len(body[field].strip()) <= 1000:
                raise ValueError('Reviewer and reason are required (up to 1000 characters)')
        result = {k: body[k] for k in ('assessment_id', 'option_id', 'decision', 'reviewer', 'reason')}
        result.update(id=secrets.token_hex(16), recorded_at=stamp(), execution_status='not_executed',
                      notice='Demo review record only. Reviewer name is self-reported; no dispatch, purchase or operational instruction sent.')
        with self.connect() as db:
            db.execute('INSERT INTO approvals VALUES (?,?,?)', (result['id'], result['assessment_id'], json.dumps(result)))
        return result

    def save_investigation(self, result):
        result = copy.deepcopy(result)
        result['recorded_at'] = stamp()
        raw = json.dumps(result, sort_keys=True, allow_nan=False)
        result['investigation_id'] = hashlib.sha256(raw.encode()).hexdigest()
        with self.connect() as db:
            db.execute('INSERT INTO investigations VALUES (?,?,?)',
                       (result['investigation_id'], result['assessment_id'], json.dumps(result)))
        return result

    def history(self):
        with self.connect() as db:
            assessments = [json.loads(row[0]) for row in db.execute('SELECT payload FROM assessments ORDER BY rowid DESC LIMIT 50')]
            approvals = [json.loads(row[0]) for row in db.execute('SELECT payload FROM approvals ORDER BY rowid DESC LIMIT 50')]
            investigations = [json.loads(row[0]) for row in db.execute('SELECT payload FROM investigations ORDER BY rowid DESC LIMIT 50')]
        return {'assessments': [{k: row.get(k) for k in ('assessment_id', 'title', 'as_of', 'mode')} for row in assessments],
                'approvals': approvals,
                'investigations': [{'investigation_id': row['investigation_id'], 'assessment_id': row['assessment_id'],
                                    'recorded_at': row['recorded_at'], 'ai_status': row.get('ai', {}).get('status')} for row in investigations]}


class MiningService:
    def __init__(self, data_dir, access_token='', public_origin='', pilot_only=False, auth_iterations=None):
        if not isinstance(pilot_only, bool):
            raise ValueError('pilot_only must be true or false')
        self.data_dir = Path(data_dir)
        self.store = Store(self.data_dir / 'mining.sqlite3')
        self.pilot_only = pilot_only
        auth_kwargs = {} if auth_iterations is None else {'iterations': int(auth_iterations)}
        self.auth = TenantAuthStore(str(self.data_dir / 'auth.sqlite3'), **auth_kwargs)
        self.pilot_store = PilotStore(self.data_dir / 'pilot.sqlite3')
        self.access_token = access_token
        self.public_origin = public_origin.rstrip('/')
        self.csrf = secrets.token_urlsafe(32)
        self.sessions = {}
        self.lock = threading.Lock()
        self.limits = {}
        self.closing = threading.Event()
        self.request_timeout = REQUEST_TIMEOUT
        self._closed = False
        self._close_lock = threading.Lock()
        self.source_state = {'status': 'not_fetched', 'evidence': [],
                             'error': None, 'notice': 'No real source check yet. The flood scenario remains synthetic.'}
        from .mining_jobs import JobManager
        self.jobs = JobManager(self)
        self._monitor = None
        self._live_agents = None
        self._typed_api = None
        self._workflows = None
        self._global_intelligence = None
        self._hazard_intelligence = None
        self._open_operations = None
        self._news_intelligence = None
        self._chief = None
        self._chief_monitor = None
        from .mining_domain import Domain
        self.domain = Domain(self.store)

    @property
    def monitor(self):
        with self.lock:
            if self._monitor is None:
                from .mining_monitor import Monitor
                self._monitor = Monitor(self.store.path.parent / 'weather-monitor.json')
            return self._monitor

    def close(self):
        self.closing.set()
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        if self._chief_monitor is not None:
            self._chief_monitor.close()
        if self._chief is not None:
            self._chief.close()
        if self._news_intelligence is not None:
            self._news_intelligence.close()
        if self._hazard_intelligence is not None:
            self._hazard_intelligence.close()
        if self._open_operations is not None:
            self._open_operations.close()
        if self._global_intelligence is not None:
            self._global_intelligence.close()
        if self._workflows is not None:
            self._workflows.close()
        if self._live_agents is not None:
            self._live_agents.stop()
        self.jobs.shutdown()
        if self._monitor is not None:
            self._monitor.stop()
        try:
            self.pilot_store.close()
        except sqlite3.Error:
            pass
        try:
            self.auth.close()
        except sqlite3.Error:
            pass

    def readiness_status(self):
        """Read-only readiness for the stores this process actually serves.

        Never creates or migrates a database, performs provider work or exposes
        filesystem paths. Pilot-only mode checks auth + pilot stores (the legacy
        ledger is not exposed there); demo mode also checks the ledger schema.
        """
        mode = 'pilot' if self.pilot_only else 'synthetic'
        checks = {'auth_store': 'failed', 'pilot_store': 'failed',
                  'ledger': 'not_checked' if self.pilot_only else 'failed'}
        if self.closing.is_set():
            return {'service': 'AtlasIQ', 'status': 'not_ready', 'mode': mode,
                    'checks': checks}, 503
        if _required_tables(self.data_dir / 'auth.sqlite3',
                            ('tenants', 'users', 'sessions', 'auth_audit')):
            checks['auth_store'] = 'ok'
        if _required_tables(self.data_dir / 'pilot.sqlite3',
                            ('pilot_readings', 'pilot_audit')):
            checks['pilot_store'] = 'ok'
        if not self.pilot_only:
            from .mining_schema import ledger_schema_status
            checks['ledger'] = 'ok' if ledger_schema_status(self.data_dir / 'mining.sqlite3')['ready'] else 'failed'
        required = ('auth_store', 'pilot_store') if self.pilot_only else ('auth_store', 'pilot_store', 'ledger')
        ready = all(checks[name] == 'ok' for name in required)
        return {'service': 'AtlasIQ', 'status': 'ready' if ready else 'not_ready',
                'mode': mode, 'checks': checks}, 200 if ready else 503

    @property
    def global_intelligence(self):
        with self.lock:
            if self._global_intelligence is None:
                from .global_intelligence import GlobalIntelligence
                self._global_intelligence = GlobalIntelligence(self.store.path.parent / 'global-intelligence.json')
            return self._global_intelligence

    @property
    def hazard_intelligence(self):
        with self.lock:
            if self._hazard_intelligence is None:
                from .hazard_intelligence import HazardIntelligence
                self._hazard_intelligence = HazardIntelligence(self.store.path.parent / 'hazard-intelligence.json')
            return self._hazard_intelligence

    @property
    def open_operations(self):
        with self.lock:
            if self._open_operations is None:
                from .open_operations import OpenOperations
                self._open_operations = OpenOperations(self.store.path.parent / 'open-operations.json')
            return self._open_operations

    @property
    def news_intelligence(self):
        with self.lock:
            if self._news_intelligence is None:
                from .news_intelligence import NewsIntelligence
                self._news_intelligence = NewsIntelligence(self.store.path.parent / 'news-intelligence.json')
            return self._news_intelligence

    @property
    def chief_monitor(self):
        with self.lock:
            if self._chief_monitor is None:
                from .chief_monitor import ChiefMonitor
                self._chief_monitor = ChiefMonitor(self)
            return self._chief_monitor

    @property
    def chief(self):
        with self.lock:
            if self._chief is None:
                from .chief_of_staff import ChiefOfStaff
                from .chief_tools import ChiefExecutor
                self._chief = ChiefOfStaff(self, executor=ChiefExecutor(self))
            return self._chief

    @property
    def workflows(self):
        with self.lock:
            if self._workflows is None:
                from .workflow_engine import WorkflowEngine
                self._workflows = WorkflowEngine(self)
            return self._workflows

    def typed_request(self, method, path, headers, body=None):
        try:
            from .api_v1 import create_app, dispatch
        except ImportError:
            return {'error': 'Typed API dependencies unavailable. Use the documented project environment.'}, 503
        with self.lock:
            if self._typed_api is None:
                self._typed_api = create_app(self)
            app = self._typed_api
        raw = json.dumps(body, allow_nan=False).encode() if body is not None else b''
        return dispatch(app, method, path, headers, raw)

    def _source_public(self):
        # Cached sources are aged at read time; this performs no collection.
        return self.live_agents.snapshot()['source_context']

    @property
    def live_agents(self):
        with self.lock:
            if self._live_agents is None:
                from .mining_live_agents import LiveAgents
                self._live_agents = LiveAgents(self)
                self._live_agents.start()
            return self._live_agents

    def limited(self, key, limit=10):
        with self.lock:
            now = time.monotonic()
            self.limits = {k: v for k, v in self.limits.items() if now - v[0] < 60}
            since, count = self.limits.get(key, (now, 0))
            self.limits[key] = (since, count + 1)
            return count >= limit

    def refresh_sources(self):
        # Reuse the existing, tested bounded USGS parser; never fetch caller URLs.
        from .context import fetch_context
        context = fetch_context()
        source = context['sources'][0]
        evidence = [{'id': 'usgs-feed', 'title': source['name'], 'url': source['url'],
                     'observed_at': source.get('generated_at'), 'retrieved_at': source['fetched_at'],
                     'max_age_hours': .5, 'summary': 'Earthquake catalogue context only. Does not establish a flood, road closure, or impact on the synthetic mine.'}]
        for event in sorted(context['events'], key=lambda event: event['observed_at'], reverse=True)[:20]:
            evidence.append({'id': event['id'], 'title': event['title'], 'url': event['url'],
                             'observed_at': event['observed_at'], 'retrieved_at': source['fetched_at'],
                             'max_age_hours': 168, 'summary': 'USGS earthquake report; no mine impact or supply disruption verified.',
                             'lat': event['lat'], 'lon': event['lon'], 'magnitude': event['magnitude']})
        state = {'status': source['status'], 'fetched_at': source['fetched_at'],
                 'error': source.get('error'), 'evidence': evidence,
                 'selection': 'Up to 20 most recent global earthquake reports; no mine-proximity or impact determination.',
                 'limitations': context['limitations']}
        with self.lock:
            self.source_state = state
        return state

    # ---- Pilot per-user sessions and tenant-scoped fuel ingestion (P0-8/9) ----
    def pilot_only_blocked(self, path):
        """Server-side pilot-only gate: legacy demo surfaces fail closed (404)."""
        if not self.pilot_only:
            return False
        if path == '/office' or path.startswith('/office/'):
            return True
        if path == '/api/mining' or path.startswith('/api/mining/'):
            return True
        if path == '/api/v1' or path.startswith('/api/v1/'):
            return True
        if path.startswith(('/assets/evidence-replays', '/assets/sissingue-', '/assets/reroute-demo')):
            return True
        return path in PILOT_ONLY_BLOCKED_EXACT

    def pilot_cookie(self, token, clear=False):
        secure = '; Secure' if self.public_origin.startswith('https://') else ''
        value = '' if clear else token
        age = 0 if clear else PILOT_SESSION_SECONDS
        return f'{PILOT_COOKIE}={value}; HttpOnly; SameSite=Strict; Path={PILOT_COOKIE_PATH}; Max-Age={age}{secure}'

    def pilot_token(self, cookie_header):
        try:
            cookie = SimpleCookie(cookie_header or '')
            morsel = cookie.get(PILOT_COOKIE)
            return morsel.value if morsel else None
        except Exception:
            return None

    def pilot_principal(self, cookie_header):
        token = self.pilot_token(cookie_header)
        if not token:
            return None
        try:
            return self.auth.resolve_session(token)
        except (AuthError, sqlite3.Error):
            return None

    def pilot_logout(self, cookie_header):
        token = self.pilot_token(cookie_header)
        if token:
            self.auth.revoke_session(token)

    def pilot_login(self, email, password):
        return self.auth.authenticate(email, password)

    @staticmethod
    def _normalise_manual_reading(body):
        allowed = set(fuel_ingestion.TEMPLATE_HEADER)
        row = {}
        for key in allowed:
            value = body.get(key)
            if value is None:
                row[key] = ''
            elif key == 'delivery_confirmed' and isinstance(value, bool):
                row[key] = 'yes' if value else 'no'
            elif isinstance(value, str):
                row[key] = value
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                row[key] = str(value)
            else:
                row[key] = str(value)
        return row

    def pilot_add_reading(self, principal, body):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        for key in fuel_ingestion.TEMPLATE_HEADER:
            value = body.get(key)
            if value is not None and (not isinstance(value, (str, int, float, bool))
                                      or isinstance(value, bool) and key != 'delivery_confirmed'):
                return {'error': 'Reading validation failed',
                        'errors': [f'{key} must be a scalar reading value']}, 422
        reading, errors = fuel_ingestion.validate_reading(self._normalise_manual_reading(body if isinstance(body, dict) else {}))
        if errors:
            return {'error': 'Reading validation failed', 'errors': errors}, 422
        if utc_instant(reading['measured_at']) > observation_cutoff():
            return {'error': 'Reading validation failed',
                    'errors': ['measured_at cannot be more than 5 minutes in the future']}, 422
        stored = self.pilot_store.insert_readings(principal['tenant_id'], [reading],
                                                  actor=principal['email'], source='manual')
        return {'reading': stored[0]['reading'], 'audit': stored[0]['audit']}, 201

    def pilot_import_csv(self, principal, text):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        readings, row_errors = fuel_ingestion.parse_csv(text)
        if row_errors:
            return {'error': 'CSV contains row errors; no rows imported',
                    'row_errors': row_errors, 'imported': 0}, 422
        # Preserve physical row starts, including blank/multiline CSV records.
        reader = csv.reader(io.StringIO(text.lstrip('\ufeff'), newline=''), strict=True)
        next(reader)
        row_starts = []
        while True:
            start = reader.line_num + 1
            raw = next(reader, None)
            if raw is None:
                break
            if any(value.strip() for value in raw):
                row_starts.append(start)
        cutoff = observation_cutoff()
        future_errors = [
            {'row': row_starts[index],
             'errors': ['measured_at cannot be more than 5 minutes in the future']}
            for index, reading in enumerate(readings)
            if utc_instant(reading['measured_at']) > cutoff]
        if future_errors:
            return {'error': 'CSV contains row errors; no rows imported',
                    'row_errors': future_errors, 'imported': 0}, 422
        stored = self.pilot_store.insert_readings(principal['tenant_id'], readings,
                                                  actor=principal['email'], source='csv_import')
        return {'imported': len(stored),
                'sites': sorted({item['reading']['site_id'] for item in stored}),
                'readings': [item['reading'] for item in stored], 'row_errors': []}, 201

    def pilot_list_readings(self, principal, site_id=None, limit=100):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        items = self.pilot_store.list_readings(principal['tenant_id'], site_id, limit)
        return {'items': items, 'count': len(items)}, 200

    def pilot_list_sites(self, principal):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        items = self.pilot_store.list_sites(principal['tenant_id'])
        return {'items': items, 'count': len(items)}, 200

    def pilot_get_reading(self, principal, record_id):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        record = self.pilot_store.get_reading(record_id)
        try:
            # Missing and foreign IDs have identical caller-visible denial logs.
            self.auth.require_tenant(principal, record.get('tenant_id') if record else None)
        except AuthError:
            return {'error': 'Reading not found'}, 404
        return record, 200

    def pilot_runway(self, principal, site_id):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        record = self.pilot_store.latest_reading(principal['tenant_id'], site_id)
        if not record:
            return {'error': 'No ingested readings for this site'}, 404
        try:
            self.auth.require_tenant(principal, record.get('tenant_id'))
        except AuthError:
            return {'error': 'No ingested readings for this site'}, 404
        measured = record.get('measured_at')
        stale = True
        future = False
        try:
            measured_dt = datetime.fromisoformat(str(measured).replace('Z', '+00:00'))
            if measured_dt.tzinfo is not None:
                age = (datetime.now(timezone.utc) - measured_dt).total_seconds()
                future = age < 0
                stale = future or age > 24 * 3600
        except (TypeError, ValueError):
            stale = True
        return {'site_id': site_id, 'tenant_id': record['tenant_id'],
                'reading_id': record.get('id'), 'measured_at': measured,
                'imported_at': record.get('imported_at'), 'measured_by': record.get('actor'),
                'source': record.get('source'), 'stale': stale,
                'future_clock_skew': future, 'as_of': stamp(),
                'runway': fuel_ingestion.runway(record)}, 200

    def pilot_export(self, principal, site_id=None):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        readings = self.pilot_store.export_readings(principal['tenant_id'], site_id)
        if not readings:
            return {'error': 'No ingested readings found for export'}, 404
        for record in readings:
            try:
                self.auth.require_tenant(principal, record.get('tenant_id'))
            except AuthError:
                return {'error': 'No ingested readings found for export'}, 404
        csv_text = fuel_ingestion.export_csv(readings)
        action = 'data_export' if site_id is not None else 'data_export_all'
        self.pilot_store.add_audit(principal['tenant_id'], principal['email'], action,
                                   entity_id=site_id or 'all',
                                   detail={'format': 'csv', 'row_count': len(readings), 'site_id': site_id})
        safe = re.sub(r'[^A-Za-z0-9._-]+', '-', site_id).strip('-')[:60] if site_id else 'all-sites'
        return {'csv': csv_text, 'filename': f'atlasiq-{safe}-readings.csv'}, 200

    def pilot_delete_site_readings(self, principal, site_id):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        deleted = self.pilot_store.delete_site_readings(
            principal['tenant_id'], site_id, actor=principal['email'])
        if not deleted:
            return {'error': 'No ingested readings for this site'}, 404
        return {'status': 'deleted', 'site_id': site_id,
                'deleted_count': deleted}, 200

    def pilot_audit(self, principal, limit=200):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        tenant_id = principal['tenant_id']
        return {'items': self.pilot_store.list_audit(tenant_id, limit),
                'auth_entries': self.auth.audit_for_tenant(tenant_id, 100)}, 200

    def handler(self):
        service = self

        class Handler(BaseHTTPRequestHandler):
            # Never advertise the interpreter or stdlib handler version.
            server_version = 'AtlasIQ'
            sys_version = ''

            def version_string(self):
                return self.server_version

            def setup(self):
                super().setup()
                self._request_id = None
                self.connection.settimeout(service.request_timeout)

            def read_body(self, size):
                """Read exactly size bytes under one total per-request deadline."""
                if size < 0:
                    raise ValueError('Invalid body size')
                deadline = time.monotonic() + service.request_timeout
                chunks = []
                remaining = size
                try:
                    while remaining > 0:
                        left = deadline - time.monotonic()
                        if left <= 0:
                            raise BodyReadTimeout()
                        self.connection.settimeout(left)
                        try:
                            chunk = self.rfile.read1(min(remaining, 65536))
                        except TimeoutError:
                            raise BodyReadTimeout() from None
                        if not chunk:
                            raise ValueError('Incomplete body')
                        chunks.append(chunk)
                        remaining -= len(chunk)
                finally:
                    try:
                        self.connection.settimeout(service.request_timeout)
                    except OSError:
                        pass
                return b''.join(chunks)

            def discard_body(self, size, cap=2 * MAX_CSV_BODY):
                """Bounded drain of a rejected body so clients can read the 400 (A28).

                Only bodies no larger than the cap are drained, under a short
                deadline; larger declared bodies close the connection instead
                of tying up a handler thread.
                """
                try:
                    if size <= 0 or size > cap:
                        self.close_connection = True
                        return
                    deadline = time.monotonic() + min(service.request_timeout, 2.0)
                    remaining = size
                    while remaining > 0:
                        left = deadline - time.monotonic()
                        if left <= 0:
                            self.close_connection = True
                            return
                        self.connection.settimeout(left)
                        try:
                            chunk = self.rfile.read1(min(remaining, 65536))
                        except (TimeoutError, OSError):
                            self.close_connection = True
                            return
                        if not chunk:
                            self.close_connection = True
                            return
                        remaining -= len(chunk)
                except Exception:
                    self.close_connection = True
                finally:
                    try:
                        self.connection.settimeout(service.request_timeout)
                    except OSError:
                        pass

            def handle_one_request(self):
                self._request_id = None
                super().handle_one_request()

            @property
            def request_id(self):
                if not self._request_id:
                    self._request_id = secrets.token_hex(16)
                return self._request_id

            def log_message(self, *_args):
                pass  # No query strings, tokens, bodies or upstream errors in logs.

            def security_headers(self, path):
                office = path == '/office' or path.startswith('/office/')
                policy = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self' https://tiles.openfreemap.org; worker-src 'self'; img-src 'self' data: https://tiles.openfreemap.org; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
                if office:
                    # Native room/sprite positioning uses React style attributes.
                    # Keep this exception inside the passive, self-hosted office.
                    policy = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'self'; form-action 'none'; object-src 'none'"
                headers = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                           'Referrer-Policy': 'no-referrer', 'Permissions-Policy': PERMISSIONS_POLICY,
                           'X-Frame-Options': 'SAMEORIGIN' if office else 'DENY',
                           'Content-Security-Policy': policy, 'X-Request-ID': self.request_id}
                # HSTS only when an HTTPS public origin is configured (deployment shape);
                # plain-HTTP/no-origin local development never receives it.
                if service.public_origin.startswith('https://'):
                    headers['Strict-Transport-Security'] = HSTS_VALUE
                return headers

            def log_structured_error(self, status, error_class=None):
                # Exactly these four fields; no query, headers, cookies, tokens,
                # bodies, IDs or customer data ever enter the log line.
                record = {'request_id': self.request_id,
                          'route': route_for_log(urlsplit(getattr(self, 'path', '') or '').path),
                          'status': int(status),
                          'error_class': error_class or ERROR_CLASS_BY_STATUS.get(int(status), 'HTTPError')}
                try:
                    print(json.dumps(record, sort_keys=True), file=sys.stderr, flush=True)
                except Exception:
                    pass

            def send_error(self, code, message=None, explain=None):
                # Protocol-level errors use fixed messages: stdlib parse errors
                # can include the raw request line, which must never be echoed.
                try:
                    try:
                        code = int(code)
                    except (TypeError, ValueError):
                        code = 500
                    if not getattr(self, 'request_version', None) or self.request_version == 'HTTP/0.9':
                        self.request_version = self.protocol_version
                    if not hasattr(self, 'path') or self.path is None:
                        self.path = ''
                    fixed = {400: 'Bad request', 404: 'Not found', 408: 'Request timed out',
                             414: 'Request URI too long', 431: 'Request headers too large',
                             501: 'Method not allowed', 505: 'HTTP version not supported'}
                    self.reply({'error': fixed.get(code, 'Request error')}, code,
                               error_class='UnsupportedMethod' if code == 501 else None)
                except Exception:
                    try:
                        super().send_error(code, 'Request error', 'Request could not be parsed.')
                    except Exception:
                        pass

            def reply(self, value, status=200, mime='application/json', cookie=None, headers=None, error_class=None):
                path = urlsplit(getattr(self, 'path', '') or '').path
                if status >= 400 and mime == 'application/json' and isinstance(value, dict):
                    value = {**value, 'request_id': self.request_id}
                raw = json.dumps(value, allow_nan=False).encode() if mime == 'application/json' else value
                self.send_response(status)
                for key, val in {'Content-Type': mime, 'Content-Length': str(len(raw)),
                                 **self.security_headers(path)}.items():
                    self.send_header(key, val)
                for key, val in (headers or {}).items():
                    self.send_header(key, val)
                if cookie:
                    self.send_header('Set-Cookie', cookie)
                self.end_headers()
                if status >= 400:
                    self.log_structured_error(status, error_class)
                try:
                    self.wfile.write(raw)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def _serve(self, action):
                try:
                    action()
                except BodyReadTimeout:
                    self.close_connection = True
                    try:
                        self.reply({'error': 'Request timed out'}, 408)
                    except Exception:
                        pass
                except (BrokenPipeError, ConnectionResetError):
                    pass
                except Exception as exc:
                    try:
                        self.reply({'error': 'Internal server error'}, 500, error_class=type(exc).__name__)
                    except Exception:
                        pass

            def valid_host(self):
                hosts = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
                if service.public_origin:
                    hosts.add(urlsplit(service.public_origin).netloc)
                return self.headers.get('Host') in hosts

            def authenticated(self):
                # Never downgrade a pilot browser to the shared/tokenless demo.
                # Cookie presence (not validity) fails closed, including mixed
                # shared + pilot cookies and expired pilot sessions.
                if self.has_pilot_cookie():
                    return False
                if not service.access_token:
                    return True
                try:
                    cookie = SimpleCookie(self.headers.get('Cookie', ''))
                    session = cookie.get('atlasiq_session')
                    if not session:
                        return False
                    with service.lock:
                        return service.sessions.get(session.value, 0) > time.time()
                except Exception:
                    return False

            def has_pilot_cookie(self):
                return any(part.strip().split('=', 1)[0] == PILOT_COOKIE
                           for part in self.headers.get('Cookie', '').split(';'))

            def workflow_stream(self, path):
                # A real, bounded SSE connection. Durable event IDs permit replay
                # after disconnect; the same demo gateway auth applies on every
                # reconnection. This is not a multi-tenant permission boundary.
                execution_id = path.split('/')[-2]
                query = parse_qs(urlsplit(self.path).query)
                raw_cursor = self.headers.get('Last-Event-ID') or query.get('after', ['0'])[0]
                try:
                    cursor = int(raw_cursor)
                    if not 0 <= cursor <= 9223372036854775807:
                        raise ValueError
                except ValueError:
                    return self.reply({'error': 'Invalid event cursor'}, 422)
                try:
                    service.workflows.events(execution_id, cursor)
                except ValueError:
                    return self.reply({'error': 'Execution not found'}, 404)
                if service.limited(('workflow-stream', self.client_address[0]), 12):
                    return self.reply({'error': 'Too many stream connections; retry later'}, 429)
                self.send_response(200)
                for key, val in {'Content-Type': 'text/event-stream', 'X-Accel-Buffering': 'no',
                                 **self.security_headers(path)}.items():
                    self.send_header(key, val)
                self.end_headers()
                deadline = time.monotonic() + 25
                closing = getattr(service, 'closing', None)
                try:
                    self.wfile.write(b'retry: 3000\n\n')
                    self.wfile.flush()
                    while (time.monotonic() < deadline
                           and (closing is None or not closing.is_set())
                           and not service.workflows.closed):
                        if not self.authenticated():
                            break
                        for event in service.workflows.events(execution_id, cursor):
                            cursor = event['id']
                            self.wfile.write(f'id: {cursor}\ndata: {json.dumps(event, allow_nan=False)}\n\n'.encode())
                        self.wfile.write(b': heartbeat\n\n')
                        self.wfile.flush()
                        time.sleep(.5)
                except (OSError, ValueError, sqlite3.Error):
                    pass  # Disconnect preserves the authoritative durable cursor.

            def pilot_get(self, path):
                principal = service.pilot_principal(self.headers.get('Cookie', ''))
                if not principal:
                    return self.reply({'error': 'Sign in with a pilot account to continue.'}, 401)
                if path == '/api/pilot/session':
                    return self.reply({'principal': principal})
                if path == '/api/pilot/sites':
                    result, status = service.pilot_list_sites(principal)
                    return self.reply(result, status)
                if path == '/api/pilot/readings':
                    query = parse_qs(urlsplit(self.path).query)
                    try:
                        limit = int(query.get('limit', ['100'])[0])
                        if not 1 <= limit <= 500:
                            raise ValueError
                    except (TypeError, ValueError):
                        return self.reply({'error': 'Invalid limit; use an integer from 1 to 500'}, 422)
                    site_id = query.get('site_id', [None])[0]
                    if site_id is not None and (len(site_id) > 128 or any(ord(c) < 32 for c in site_id)):
                        return self.reply({'error': 'Site not found'}, 404)
                    result, status = service.pilot_list_readings(principal, site_id, limit)
                    return self.reply(result, status)
                if path.startswith('/api/pilot/readings/'):
                    record_id = unquote(path[len('/api/pilot/readings/'):])
                    if not record_id or '/' in record_id or len(record_id) > 128:
                        return self.reply({'error': 'Reading not found'}, 404)
                    result, status = service.pilot_get_reading(principal, record_id)
                    return self.reply(result, status)
                if path == '/api/pilot/audit':
                    result, status = service.pilot_audit(principal)
                    return self.reply(result, status)
                if path == '/api/pilot/export.csv':
                    result, status = service.pilot_export(principal, None)
                    if status != 200:
                        return self.reply(result, status)
                    return self.reply(result['csv'].encode('utf-8'), 200, mime='text/csv; charset=utf-8',
                                      headers={'Content-Disposition': f"attachment; filename=\"{result['filename']}\""})
                if path.startswith('/api/pilot/sites/'):
                    rest = path[len('/api/pilot/sites/'):]
                    parts = rest.split('/')
                    if len(parts) == 2 and parts[0] and parts[1] in ('runway', 'export.csv'):
                        site_id = unquote(parts[0])
                        if len(site_id) > 128 or any(ord(c) < 32 for c in site_id):
                            return self.reply({'error': 'No ingested readings for this site'}, 404)
                        if parts[1] == 'runway':
                            result, status = service.pilot_runway(principal, site_id)
                            return self.reply(result, status)
                        result, status = service.pilot_export(principal, site_id)
                        if status != 200:
                            return self.reply(result, status)
                        return self.reply(result['csv'].encode('utf-8'), 200, mime='text/csv; charset=utf-8',
                                          headers={'Content-Disposition': f"attachment; filename=\"{result['filename']}\""})
                return self.reply({'error': 'Not found'}, 404)

            def do_GET(self):
                self._serve(self._handle_get)

            def do_POST(self):
                self._serve(self._handle_post)

            def _handle_get(self):
                if not self.valid_host():
                    return self.reply({'error': 'Host not allowed'}, 403)
                path = urlsplit(self.path).path
                if service.pilot_only and service.pilot_only_blocked(path):
                    return self.reply({'error': 'Not found'}, 404)
                if path == '/api/health':
                    return self.reply({'service': 'AtlasIQ mining demo', 'status': 'ok', 'mode': 'synthetic'})
                if path == '/api/ready':
                    result, status = service.readiness_status()
                    return self.reply(result, status)
                if path in ('/', '/mining'):
                    html = (ASSETS / 'mining.html').read_text().replace('__MINING_TOKEN__', service.csrf)
                    return self.reply(html.encode(), mime='text/html; charset=utf-8')
                if path in ('/pilot', '/pilot/'):
                    html = (ASSETS / 'pilot.html').read_text().replace('__MINING_TOKEN__', service.csrf)
                    return self.reply(html.encode(), mime='text/html; charset=utf-8')
                names = {'/assets/pilot.js': 'text/javascript',
                         '/assets/pilot.css': 'text/css',
                         '/assets/evidence-replays.js': 'text/javascript',
                         '/assets/evidence-replays.css': 'text/css',
                         '/assets/mining.js': 'text/javascript',
                         '/assets/reroute-demo.js': 'text/javascript',
                         '/assets/reroute-demo.css': 'text/css',
                         '/assets/sissingue-replay.js': 'text/javascript',
                         '/assets/sissingue-regional.js': 'text/javascript',
                         '/assets/sissingue-value.js': 'text/javascript',
                         '/assets/sissingue-replay.css': 'text/css',
                         '/assets/workspace.js': 'application/javascript',
                         '/assets/formatters.js': 'application/javascript',
                         '/assets/planning.js': 'application/javascript',
                         '/assets/mining-map.mjs': 'text/javascript',
                         '/assets/vendor/maplibre-gl.mjs': 'text/javascript',
                         '/assets/vendor/maplibre-gl-shared.mjs': 'text/javascript',
                         '/assets/vendor/maplibre-gl-worker.mjs': 'text/javascript',
                         '/assets/vendor/maplibre-gl.css': 'text/css',
                         '/assets/vendor/deck-gl9.4.2.mjs': 'text/javascript',
                         '/assets/vendor/deck-LICENSES.txt': 'text/plain',
                         '/assets/vendor/maplibre-LICENSE.txt': 'text/plain', '/assets/mining.css': 'text/css',
                         '/assets/live-agents.js': 'text/javascript',
                         '/assets/agent-dashboard.css': 'text/css',
                         '/assets/atlas-glass.css': 'text/css',
                         '/assets/atlas-operations.css': 'text/css',
                         '/assets/atlas-navigation.js': 'text/javascript',
                         '/assets/workflows.js': 'text/javascript',
                         '/assets/workflows.css': 'text/css',
                         '/assets/map-controls.js': 'text/javascript',
                         '/assets/map-controls.css': 'text/css',
                         '/assets/mining-world.geojson': 'application/geo+json',
                         '/assets/mining-brand.svg': 'image/svg+xml',
                         '/assets/mining-font.ttf': 'font/ttf',
                         '/assets/mining-font-LICENSE.txt': 'text/plain'}
                if path in names:
                    folder = ASSETS / 'vendor' if path.startswith('/assets/vendor/') else ASSETS
                    return self.reply((folder / Path(path).name).read_bytes(), mime=names[path])
                if path.startswith('/api/pilot/'):
                    try:
                        return self.pilot_get(path)
                    except AuthError:
                        return self.reply({'error': 'Not authorised'}, 403)
                    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                        return self.reply({'error': 'Invalid request'}, 400)
                    except (OSError, sqlite3.Error):
                        return self.reply({'error': 'Storage unavailable'}, 503)
                if not self.authenticated():
                    return self.reply({'error': 'Enter the demo access token'}, 401)
                if path == '/evidence-replays':
                    return self.reply((ASSETS / 'evidence-replays.html').read_bytes(), mime='text/html; charset=utf-8')
                if path == '/api/historical-replays':
                    from .historical_replays import replay_cases
                    try:
                        return self.reply(replay_cases())
                    except (OSError, ValueError, KeyError, TypeError):
                        return self.reply({'error': 'Historical evidence could not be loaded. No result is assumed.'}, 503)
                if path == '/sissingue-replay':
                    return self.reply((ASSETS / 'sissingue-replay.html').read_bytes(), mime='text/html; charset=utf-8')
                if path == '/reroute-demo':
                    return self.reply((ASSETS / 'reroute-demo.html').read_bytes(), mime='text/html; charset=utf-8')
                if path == '/office' or path.startswith('/office/'):
                    root = (ASSETS / 'office').resolve()
                    relative = unquote(path.removeprefix('/office')).lstrip('/') or 'index.html'
                    target = (root / relative).resolve()
                    if not target.is_relative_to(root) or not target.is_file():
                        return self.reply({'error': 'Office asset not found'}, 404)
                    allowed = {'.html', '.js', '.css', '.png', '.jpg', '.webp', '.svg', '.json', '.ttf', '.woff2', '.txt'}
                    if target.suffix not in allowed and target.name not in {'LICENSE', 'NOTICE.md'}:
                        return self.reply({'error': 'Office asset not found'}, 404)
                    mime = mimetypes.guess_type(str(target))[0] or 'application/octet-stream'
                    raw = target.read_bytes()
                    if target.name == 'index.html':
                        raw = raw.replace(b'__MINING_TOKEN__', service.csrf.encode())
                    return self.reply(raw, mime=mime)
                if path.startswith('/api/v1/workflows/executions/') and path.endswith('/stream'):
                    return self.workflow_stream(path)
                if path.startswith('/api/v1/'):
                    result, status = service.typed_request('GET', self.path, self.headers)
                    return self.reply(result, status)
                if path == '/api/mining/demo':
                    result = service.store.save(mining.demo_scenario())
                    result['ai'] = configuration()
                    return self.reply(result)
                if path == '/api/mining/jobs':
                    return self.reply({'jobs': self.jobs_public()})
                if path.startswith('/api/mining/jobs/'):
                    try:
                        return self.reply(service.jobs.get(path.rsplit('/', 1)[-1]))
                    except ValueError:
                        return self.reply({'error': 'Investigation not found'}, 404)
                if path == '/api/mining/monitor':
                    return self.reply(service.monitor.status())
                if path == '/api/mining/history':
                    return self.reply(service.store.history())
                if path == '/api/mining/ai/connection':
                    return self.reply({**service.live_agents.connection_status(),
                                       'local_setup_allowed': not bool(service.public_origin)})
                if path == '/api/mining/live-agents':
                    return self.reply(service.live_agents.status(include_snapshots=False))
                if path == '/api/mining/network':
                    return self.reply(service.domain.network())
                if path.startswith('/api/mining/assessments/'):
                    try:
                        result = service.store.load(path.rsplit('/', 1)[-1])
                        result['ai'] = configuration()
                        return self.reply(result)
                    except ValueError:
                        return self.reply({'error': 'Assessment not found'}, 404)
                return self.reply({'error': 'Not found'}, 404)

            def jobs_public(self):
                # Full event/artifact snapshots live behind their explicit job route.
                return [{k: v for k, v in job.items() if k != 'result'} for job in service.jobs.list()[:50]]

            def _handle_post(self):
                origins = {f'http://127.0.0.1:{self.server.server_port}', f'http://localhost:{self.server.server_port}'}
                if service.public_origin:
                    origins.add(service.public_origin)
                csrf = self.headers.get('X-AtlasIQ-Token', '')
                path = urlsplit(self.path).path
                if not self.valid_host():
                    return self.reply({'error': 'Host not allowed'}, 403)
                if service.pilot_only and service.pilot_only_blocked(path):
                    return self.reply({'error': 'Not found'}, 404)
                if (self.headers.get('Origin') not in origins
                        or not csrf.isascii() or len(csrf) != len(service.csrf)
                        or not secrets.compare_digest(csrf, service.csrf)):
                    return self.reply({'error': 'Same-origin authorization required. Reload the page.'}, 403)
                if not path.startswith('/api/pilot/') and self.has_pilot_cookie():
                    return self.reply({'error': 'Pilot sessions cannot access demo APIs'}, 401)
                if path == '/api/pilot/logout':
                    # Logout is idempotent and body-optional (A28 P1-5): a bare or
                    # empty POST signs out; a supplied body must still be one
                    # bounded JSON object, with the same Host/Origin/CSRF gate.
                    if self.headers.get('Transfer-Encoding'):
                        return self.reply({'error': 'Send a bounded JSON body'}, 400)
                    try:
                        size = int(self.headers.get('Content-Length', '0'))
                    except (TypeError, ValueError):
                        return self.reply({'error': 'Send a bounded JSON body'}, 400)
                    if size < 0:
                        return self.reply({'error': 'Send a bounded JSON body'}, 400)
                    if size > MAX_BODY:
                        self.discard_body(size)
                        return self.reply({'error': 'Invalid request. Check required fields and send one bounded JSON object.'}, 400)
                    if size:
                        if self.headers.get_content_type() != 'application/json':
                            self.discard_body(size)
                            return self.reply({'error': 'Send a bounded JSON body'}, 400)
                        try:
                            raw = self.read_body(size)
                            if len(raw) != size:
                                raise ValueError('Incomplete body')
                            def unique_logout_object(pairs):
                                result = {}
                                for key, value in pairs:
                                    if key in result:
                                        raise ValueError('Duplicate JSON field')
                                    result[key] = value
                                return result
                            body = json.loads(
                                raw, object_pairs_hook=unique_logout_object,
                                parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite JSON')))
                            if not isinstance(body, dict):
                                raise ValueError('Expected an object')
                        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                            return self.reply({'error': 'Invalid request. Check required fields and send one bounded JSON object.'}, 400)
                        except BodyReadTimeout:
                            raise
                    try:
                        service.pilot_logout(self.headers.get('Cookie', ''))
                    except (OSError, sqlite3.Error):
                        return self.reply({'error': 'Storage unavailable; no successful save confirmed'}, 503)
                    return self.reply({'status': 'signed_out'}, cookie=service.pilot_cookie('', clear=True))
                if path == '/api/pilot/readings/import':
                    principal = service.pilot_principal(self.headers.get('Cookie', ''))
                    if not principal:
                        return self.reply({'error': 'Sign in with a pilot account to continue.'}, 401)
                    if self.headers.get_content_type() not in ('text/csv', 'application/csv') or self.headers.get('Transfer-Encoding'):
                        return self.reply({'error': 'Send a UTF-8 CSV body (Content-Type: text/csv)'}, 400)
                    try:
                        size = int(self.headers.get('Content-Length', '0'))
                        if not 0 < size <= MAX_CSV_BODY:
                            self.discard_body(size)
                            return self.reply({'error': 'CSV must be 1–1000000 bytes'}, 400)
                        raw = self.read_body(size)
                        if len(raw) != size:
                            raise ValueError('Incomplete body')
                        try:
                            text = raw.decode('utf-8-sig')
                        except UnicodeDecodeError:
                            return self.reply({'error': 'CSV must be valid UTF-8'}, 400)
                        result, status = service.pilot_import_csv(principal, text)
                        return self.reply(result, status)
                    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, csv.Error):
                        return self.reply({'error': 'Invalid CSV request'}, 400)
                    except sqlite3.Error:
                        return self.reply({'error': 'Storage unavailable; no successful import confirmed'}, 503)
                if self.headers.get_content_type() != 'application/json' or self.headers.get('Transfer-Encoding'):
                    return self.reply({'error': 'Send a bounded JSON body'}, 400)
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size <= MAX_BODY:
                        self.discard_body(size)
                        raise ValueError('Request must be 1–32768 bytes')
                    raw = self.read_body(size)
                    if len(raw) != size:
                        raise ValueError('Incomplete body')
                    def unique_object(pairs):
                        result = {}
                        for key, value in pairs:
                            if key in result:
                                raise ValueError('Duplicate JSON field')
                            result[key] = value
                        return result
                    body = json.loads(raw, object_pairs_hook=unique_object,
                                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite JSON')))
                    if not isinstance(body, dict):
                        raise ValueError('Expected an object')
                    if self.path == '/api/login':
                        if service.limited('login', 10):
                            return self.reply({'error': 'Too many attempts; wait one minute'}, 429)
                        supplied = body.get('token', '')
                        if not isinstance(supplied, str) or not service.access_token or not secrets.compare_digest(supplied, service.access_token):
                            return self.reply({'error': 'Access token not accepted'}, 401)
                        session = secrets.token_urlsafe(32)
                        with service.lock:
                            service.sessions = {s: expiry for s, expiry in service.sessions.items() if expiry > time.time()}
                            service.sessions[session] = time.time() + 28800
                        secure = '; Secure' if service.public_origin.startswith('https://') else ''
                        return self.reply({'status': 'authenticated'}, cookie=f'atlasiq_session={session}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800{secure}')
                    if path == '/api/pilot/login':
                        if service.limited(('pilot-login', self.client_address[0]), 20):
                            return self.reply({'error': 'Too many sign-in attempts; wait one minute'}, 429)
                        email, password = body.get('email'), body.get('password')
                        if not isinstance(email, str) or not isinstance(password, str):
                            raise ValueError('Email and password are required')
                        try:
                            token, principal = service.pilot_login(email, password)
                        except AuthError:
                            return self.reply({'error': 'Invalid email or password'}, 401)
                        return self.reply({'status': 'authenticated', 'principal': principal},
                                          cookie=service.pilot_cookie(token))
                    if path == '/api/pilot/logout':
                        service.pilot_logout(self.headers.get('Cookie', ''))
                        return self.reply({'status': 'signed_out'}, cookie=service.pilot_cookie('', clear=True))
                    if path.startswith('/api/pilot/'):
                        principal = service.pilot_principal(self.headers.get('Cookie', ''))
                        if not principal:
                            return self.reply({'error': 'Sign in with a pilot account to continue.'}, 401)
                        if path == '/api/pilot/readings':
                            result, status = service.pilot_add_reading(principal, body)
                            return self.reply(result, status)
                        return self.reply({'error': 'Not found'}, 404)
                    if not self.authenticated():
                        return self.reply({'error': 'Enter the demo access token'}, 401)
                    if self.path.startswith('/api/v1/'):
                        result, status = service.typed_request('POST', self.path, self.headers, body)
                        return self.reply(result, status)
                    if self.path == '/api/mining/ai/connection':
                        if service.public_origin or self.client_address[0] != '127.0.0.1':
                            return self.reply({'error': 'Configure cloud credentials through the host secret manager. Local setup is loopback-only.'}, 403)
                        from .mining_credentials import save_credentials
                        key, model = body.get('key'), body.get('model')
                        saved = save_credentials(key, model)
                        if service._live_agents is not None:
                            service._live_agents.configure(False)
                        os.environ['OPENAI_API_KEY'], os.environ['OPENAI_MODEL'] = key, model
                        if service._live_agents is not None:
                            service._live_agents.invalidate_connection()
                        return self.reply({**saved, 'verified': False, 'notice': 'Saved privately on this Mac. No model call made yet. Enable live agents to validate on live data.'})
                    if self.path == '/api/mining/live-agents':
                        if not isinstance(body.get('enabled'), bool):
                            raise ValueError('Provide boolean enabled')
                        return self.reply(service.live_agents.configure(body['enabled'], body.get('max_runs_per_day')))
                    if self.path == '/api/mining/jobs':
                        if service.limited('jobs', 6):
                            return self.reply({'error': 'Investigation queue limited to six requests per minute'}, 429)
                        use_ai, refresh = body.get('use_ai', False), body.get('refresh_sources', False)
                        if not isinstance(use_ai, bool) or not isinstance(refresh, bool):
                            raise ValueError('Job flags must be boolean')
                        if use_ai and service.limited('ai', 3):
                            return self.reply({'error': 'AI limited to three investigations per minute'}, 429)
                        if refresh and service.limited('sources', 3):
                            return self.reply({'error': 'Source refresh limited to three per minute'}, 429)
                        return self.reply(service.jobs.submit(body.get('assessment_id', ''), use_ai=use_ai, refresh_sources=refresh), 202)
                    if self.path == '/api/mining/monitor':
                        if set(body) != {'enabled'} or not isinstance(body['enabled'], bool):
                            raise ValueError('Provide a boolean enabled flag')
                        service.monitor.configure(body['enabled'])
                        return self.reply(service.monitor.status())
                    if self.path == '/api/mining/calculate':
                        scenario = mining.demo_scenario()
                        scenario['inputs'] = body['inputs']
                        scenario['options'] = body.get('options', scenario['options'])
                        if not isinstance(scenario['inputs'], dict) or not isinstance(scenario['options'], list) or len(scenario['options']) > 10:
                            raise ValueError('Expected inputs object and at most ten options')
                        result = service.store.save(scenario)
                        result['ai'] = configuration()
                        return self.reply(result)
                    if self.path.startswith('/api/mining/incidents/') and self.path.endswith('/transition'):
                        return self.reply(service.domain.transition(self.path.split('/')[-2], body))
                    if self.path == '/api/mining/approval':
                        return self.reply(service.store.approve(body), 201)
                    if self.path == '/api/mining/sources':
                        if service.limited('sources', 3):
                            return self.reply({'error': 'Source refresh limited to three per minute'}, 429)
                        return self.reply(service.refresh_sources())
                    if self.path == '/api/mining/investigate':
                        assessment = service.store.load(body.get('assessment_id', ''))
                        with service.lock:
                            evidence = copy.deepcopy(service.source_state['evidence'])
                        result = mining.investigate(assessment['scenario'], evidence)
                        result['gaps'].append('No verified weather disruption, road closure, mine impact or supplier delivery commitment has been supplied. USGS context cannot establish these facts.')
                        ai = {**configuration(), 'status': 'not_requested', 'narrative': '', 'tool_trace': []}
                        if body.get('use_ai') is True:
                            if service.limited('ai', 3):
                                return self.reply({'error': 'AI limited to three investigations per minute'}, 429)
                            ai = investigate_with_ai(assessment, result['evidence'])
                        record = service.store.save_investigation({'assessment_id': assessment['assessment_id'],
                            'investigation': result, 'evidence': result['evidence'], 'ai': ai})
                        return self.reply(record)
                    return self.reply({'error': 'Not found'}, 404)
                except AuthError:
                    return self.reply({'error': 'Not authorised'}, 403)
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                    message = ('Invalid request. Check required fields and send one bounded JSON object.'
                               if path.startswith('/api/pilot/') else
                               'Invalid request. Check numeric inputs, required fields and assessment selection.')
                    return self.reply({'error': message}, 400)
                except (OSError, sqlite3.Error):
                    return self.reply({'error': 'Storage unavailable; no successful save confirmed'}, 503)

            def do_DELETE(self):
                origins = {f'http://127.0.0.1:{self.server.server_port}', f'http://localhost:{self.server.server_port}'}
                if service.public_origin:
                    origins.add(service.public_origin)
                csrf = self.headers.get('X-AtlasIQ-Token', '')
                if (not self.valid_host() or self.headers.get('Origin') not in origins
                        or not csrf.isascii() or len(csrf) != len(service.csrf)
                        or not secrets.compare_digest(csrf, service.csrf)):
                    return self.reply({'error': 'Same-origin authorization required. Reload the page.'}, 403)
                path = urlsplit(self.path).path
                if service.pilot_only and service.pilot_only_blocked(path):
                    return self.reply({'error': 'Not found'}, 404)
                if not path.startswith('/api/pilot/'):
                    return self.reply({'error': 'Not found'}, 404)
                principal = service.pilot_principal(self.headers.get('Cookie', ''))
                if not principal:
                    return self.reply({'error': 'Sign in with a pilot account to continue.'}, 401)
                parts = (path[len('/api/pilot/sites/'):].split('/')
                         if path.startswith('/api/pilot/sites/') else [])
                if len(parts) != 2 or not parts[0] or parts[1] != 'readings':
                    return self.reply({'error': 'Not found'}, 404)
                site_id = unquote(parts[0])
                if not site_id or len(site_id) > 128 or any(ord(c) < 32 for c in site_id):
                    return self.reply({'error': 'No ingested readings for this site'}, 404)
                if self.headers.get('Transfer-Encoding'):
                    return self.reply({'error': 'Send a bounded JSON body'}, 400)
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if size < 0 or size > MAX_BODY:
                        self.discard_body(size)
                        raise ValueError('Request must be 1–32768 bytes')
                    raw = self.read_body(size) if size else b''
                    if len(raw) != size:
                        raise ValueError('Incomplete body')
                    if raw and self.headers.get_content_type() != 'application/json':
                        return self.reply({'error': 'Send a bounded JSON body'}, 400)
                    if not raw:
                        body = {}
                    else:
                        def unique_object(pairs):
                            result = {}
                            for key, value in pairs:
                                if key in result:
                                    raise ValueError('Duplicate JSON field')
                                result[key] = value
                            return result
                        body = json.loads(raw, object_pairs_hook=unique_object,
                                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite JSON')))
                    if not isinstance(body, dict):
                        raise ValueError('Expected an object')
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                    return self.reply({'error': 'Invalid request'}, 400)
                confirm = body.get('confirm')
                if not isinstance(confirm, str) or confirm != site_id:
                    return self.reply({
                        'error': 'Deletion confirmation required',
                        'detail': 'Send JSON {"confirm":"<site_id>"} with the exact site id from the URL; nothing was deleted.'}, 422)
                try:
                    result, status = service.pilot_delete_site_readings(principal, site_id)
                    return self.reply(result, status)
                except AuthError:
                    return self.reply({'error': 'Not authorised'}, 403)
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                    return self.reply({'error': 'Invalid request'}, 400)
                except (OSError, sqlite3.Error):
                    return self.reply({'error': 'Storage unavailable; deletion was not confirmed'}, 503)
        return Handler


def run_local_service(service, host, port, monitor=False, stop_event=None, server_factory=None):
    """Run the local HTTP server with cooperative shutdown and cleanup.

    Returns 0 after a requested/signal shutdown, or 1 if the HTTP loop exits
    unexpectedly. The service is always closed exactly once (idempotently).
    """
    if server_factory is None:
        class LocalServer(ThreadingHTTPServer):
            daemon_threads = False
        server_factory = LocalServer
    stop = stop_event or threading.Event()
    server = None
    thread = None
    failure = []
    try:
        server = server_factory((host, port), service.handler())
        if monitor:
            service.monitor.configure(True)
            service.global_intelligence.start()
            service.hazard_intelligence.start()
            service.open_operations.start()
            service.news_intelligence.start()
        print(f'AtlasIQ synthetic mining demo: http://{host}:{port}', flush=True)

        def serve():
            try:
                server.serve_forever(poll_interval=.2)
                if not stop.is_set():
                    failure.append('http')
            except Exception:
                failure.append('http')
            finally:
                stop.set()

        thread = threading.Thread(target=serve, name='AtlasIQ-local-http', daemon=True)
        thread.start()
        while not stop.wait(.2):
            if not thread.is_alive():
                break
        return 1 if failure else 0
    finally:
        stop.set()
        if getattr(service, 'closing', None) is not None:
            service.closing.set()
        if server is not None:
            if thread is not None and thread.is_alive():
                server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=10)
        service.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8780)
    parser.add_argument('--monitor', action='store_true', help='Enable real point-weather checks every 15 minutes while this service runs')
    args = parser.parse_args()
    token = os.environ.get('ATLASIQ_ACCESS_TOKEN', '')
    raw_origin = os.environ.get('ATLASIQ_PUBLIC_ORIGIN', '')
    try:
        pilot_only = parse_pilot_only(os.environ.get('ATLASIQ_PILOT_ONLY', 'false'))
        origin = validate_local_config(args.host, token, raw_origin)
    except ValueError as exc:
        parser.error(str(exc))
    stop = threading.Event()

    def halt(_signum, _frame):
        stop.set()

    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, halt)
    from .mining_credentials import load_credentials
    load_credentials()
    service = None
    try:
        service = MiningService(os.environ.get('ATLASIQ_DATA_DIR', 'output/mining'), token, origin, pilot_only=pilot_only)
        service.chief.start()
        service.live_agents.start()
        service.chief_monitor.start()
        return run_local_service(service, args.host, args.port, args.monitor, stop)
    except (OSError, sqlite3.Error, ValueError):
        print('AtlasIQ local service could not start; check configuration and data directory permissions.', flush=True)
        return 2
    finally:
        if service is not None:
            service.close()


if __name__ == '__main__':
    raise SystemExit(main())
