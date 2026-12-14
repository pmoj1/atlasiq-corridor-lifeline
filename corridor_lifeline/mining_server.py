"""Isolated mining demo service. Does not start the desktop's live monitors."""
import argparse
import copy
import hashlib
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time
from urllib.parse import urlsplit, parse_qs, unquote
from datetime import datetime, timezone
from . import mining
from .mining_ai import configuration, investigate_with_ai

ASSETS = Path(__file__).parent / 'dashboard_assets'
MAX_BODY = 32768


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
    def __init__(self, data_dir, access_token='', public_origin=''):
        self.store = Store(Path(data_dir) / 'mining.sqlite3')
        self.access_token = access_token
        self.public_origin = public_origin.rstrip('/')
        self.csrf = secrets.token_urlsafe(32)
        self.sessions = {}
        self.lock = threading.Lock()
        self.limits = {}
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

    def handler(self):
        service = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(15)

            def log_message(self, *_args):
                pass  # No query strings, tokens, bodies or upstream errors in logs.

            def reply(self, value, status=200, mime='application/json', cookie=None):
                raw = json.dumps(value, allow_nan=False).encode() if mime == 'application/json' else value
                self.send_response(status)
                office = urlsplit(self.path).path == '/office' or urlsplit(self.path).path.startswith('/office/')
                policy = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self' https://tiles.openfreemap.org; worker-src 'self'; img-src 'self' data: https://tiles.openfreemap.org; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
                if office:
                    # Native room/sprite positioning uses React style attributes.
                    # Keep this exception inside the passive, self-hosted office.
                    policy = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'self'; form-action 'none'; object-src 'none'"
                for key, val in {'Content-Type': mime, 'Content-Length': str(len(raw)),
                                 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                                 'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'SAMEORIGIN' if office else 'DENY',
                                 'Content-Security-Policy': policy}.items():
                    self.send_header(key, val)
                if cookie:
                    self.send_header('Set-Cookie', cookie)
                self.end_headers()
                try:
                    self.wfile.write(raw)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def valid_host(self):
                hosts = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
                if service.public_origin:
                    hosts.add(urlsplit(service.public_origin).netloc)
                return self.headers.get('Host') in hosts

            def authenticated(self):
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
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Accel-Buffering', 'no')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                deadline = time.monotonic() + 25
                try:
                    self.wfile.write(b'retry: 3000\n\n')
                    self.wfile.flush()
                    while time.monotonic() < deadline and not service.workflows.closed:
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

            def do_GET(self):
                if not self.valid_host():
                    return self.reply({'error': 'Host not allowed'}, 403)
                path = urlsplit(self.path).path
                if path == '/api/health':
                    return self.reply({'service': 'AtlasIQ mining demo', 'status': 'ok', 'mode': 'synthetic'})
                if path in ('/', '/mining'):
                    html = (ASSETS / 'mining.html').read_text().replace('__MINING_TOKEN__', service.csrf)
                    return self.reply(html.encode(), mime='text/html; charset=utf-8')
                names = {'/assets/evidence-replays.js': 'text/javascript',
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

            def do_POST(self):
                origins = {f'http://127.0.0.1:{self.server.server_port}', f'http://localhost:{self.server.server_port}'}
                if service.public_origin:
                    origins.add(service.public_origin)
                if not self.valid_host() or self.headers.get('Origin') not in origins or not secrets.compare_digest(self.headers.get('X-AtlasIQ-Token', ''), service.csrf):
                    return self.reply({'error': 'Same-origin authorization required. Reload the page.'}, 403)
                if self.headers.get_content_type() != 'application/json' or self.headers.get('Transfer-Encoding'):
                    return self.reply({'error': 'Send a bounded JSON body'}, 400)
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size <= MAX_BODY:
                        raise ValueError('Request must be 1–32768 bytes')
                    body = json.loads(self.rfile.read(size), parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite JSON')))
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
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                    return self.reply({'error': 'Invalid request. Check numeric inputs, required fields and assessment selection.'}, 400)
                except (OSError, sqlite3.Error):
                    return self.reply({'error': 'Storage unavailable; no successful save confirmed'}, 503)
        return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8780)
    parser.add_argument('--monitor', action='store_true', help='Enable real point-weather checks every 15 minutes while this service runs')
    args = parser.parse_args()
    token = os.environ.get('ATLASIQ_ACCESS_TOKEN', '')
    origin = os.environ.get('ATLASIQ_PUBLIC_ORIGIN', '').rstrip('/')
    if args.host not in ('127.0.0.1', 'localhost'):
        parsed = urlsplit(origin)
        if len(token) < 32 or parsed.scheme != 'https' or not parsed.netloc or parsed.path or parsed.query or parsed.fragment or parsed.username:
            parser.error('Nonloopback requires a 32+ character ATLASIQ_ACCESS_TOKEN and HTTPS ATLASIQ_PUBLIC_ORIGIN; use a TLS reverse proxy.')
    from .mining_credentials import load_credentials
    load_credentials()
    service = MiningService(os.environ.get('ATLASIQ_DATA_DIR', 'output/mining'), token, origin)
    service.chief.start()
    service.live_agents.start()
    service.chief_monitor.start()
    with ThreadingHTTPServer((args.host, args.port), service.handler()) as server:
        if args.monitor:
            service.monitor.configure(True)
            service.global_intelligence.start()
            service.hazard_intelligence.start()
            service.open_operations.start()
            service.news_intelligence.start()
        print(f'AtlasIQ synthetic mining demo: http://{args.host}:{args.port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            service.close()


if __name__ == '__main__':
    main()
