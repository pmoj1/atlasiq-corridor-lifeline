"""Opt-in, bounded model analysis of changed cached real feed content.

This worker never collects data, evaluates fictional operating inputs, purchases,
communicates or dispatches. Monitoring and model access are configured separately.
"""
import copy
from contextlib import nullcontext
from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import os
import json
import math
import secrets
import sqlite3
import threading
from .mining_ai import configuration


def utcnow():
    return datetime.now(timezone.utc)


def _analysis(snapshot, on_event=None):
    if snapshot.get('chief_case'):
        from .chief_ai import analyze_chief_case
        return analyze_chief_case(snapshot, on_event=on_event)
    from .mining_ai import analyze_live_feed
    return analyze_live_feed(snapshot, on_event=on_event)


def content_fingerprint(snapshot):
    """Hash source facts, never passage-of-time health or transport metadata.

    A stale label still gates execution and remains visible in the immutable
    snapshot. It is not a new observation and must not spend another attempt.
    Provider status/action, original dates, geometry and forecast values remain
    factual inputs. Source-health receipts and coverage summaries are excluded.
    """
    ignored = {'fetched_at', 'retrieved_at', 'last_check_at', 'next_check_at', 'checked_at',
               'age_hours', 'age_seconds', 'fetched_at_basis', 'freshness_as_of', 'as_of',
               'status', 'health', 'retrieval_health', 'error', 'errors', 'gaps',
               'freshness_error', 'freshness_notice', 'freshness_basis', 'usable_current'}
    def clean(value):
        if isinstance(value, dict):
            return {key: clean(item) for key, item in sorted(value.items()) if key not in ignored}
        if isinstance(value, list):
            return [clean(item) for item in value]
        return value
    context = snapshot.get('weather_context') or {}
    weather = context.get('weather') or {}
    feed = snapshot.get('feed_context') or {}
    def records(values):
        cleaned = clean(values) if isinstance(values, list) else []
        return sorted(cleaned, key=lambda item: json.dumps(item, sort_keys=True, allow_nan=False))
    content = {'fingerprint_version': 2,
               'weather': clean({key: weather.get(key) for key in
                          ('model', 'model_run_at', 'source_url', 'request_url', 'sites')}),
               'source_evidence': records(snapshot.get('source_context', {}).get('evidence', [])),
               'feed_records': records(feed.get('records', [])),
               'selected_record_id': (feed.get('selection') or {}).get('record_id')}
    if snapshot.get('investigation_brief'):
        content['investigation_brief'] = snapshot['investigation_brief']
    if snapshot.get('chief_case'):
        # A changed operational assumption must not reuse an unrelated answer.
        chief = snapshot['chief_case']
        content['chief_case'] = clean({k: chief.get(k) for k in ('scope', 'deterministic_summary', 'accepted_ids', 'user_statements')})
    return hashlib.sha256(json.dumps(content, sort_keys=True, allow_nan=False).encode()).hexdigest()


class LiveAgents:
    def __init__(self, service, interval_seconds=30, ai_fn=None, configuration_fn=None):
        if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, (int, float)) or not math.isfinite(interval_seconds) or interval_seconds <= 0:
            raise ValueError('Live agent interval must be finite and positive')
        self.service = service
        self.store = service.store
        self.interval_seconds = interval_seconds
        self.ai_fn = ai_fn or _analysis
        self.configuration_fn = configuration_fn or configuration
        self.condition = threading.Condition(threading.RLock())
        self.thread = None
        self.closed = False
        self._verification_salt = secrets.token_bytes(32)
        self._verification = None
        self.enabled = False
        self.checking = False
        self.state = 'disabled'
        self.error = None
        self._pending_run = None
        self._settings_persistence_error = False
        self._manual_request = None
        self._cancel_generation = 0
        self._feed_coverage = None
        self.next_check_at = None
        self.max_runs_per_day = 4
        with self.store.connect() as db:
            db.executescript('CREATE TABLE IF NOT EXISTS live_agent_settings (id TEXT PRIMARY KEY,payload TEXT NOT NULL);'
                             'CREATE TABLE IF NOT EXISTS live_agent_runs (id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,status TEXT NOT NULL,started_at TEXT NOT NULL,payload TEXT NOT NULL);'
                             'CREATE TABLE IF NOT EXISTS live_agent_events (id INTEGER PRIMARY KEY AUTOINCREMENT,run_id TEXT,payload TEXT NOT NULL);')
            row = db.execute('SELECT payload FROM live_agent_settings WHERE id=?', ('default',)).fetchone()
            if row:
                limit = json.loads(row[0]).get('max_runs_per_day')
                if type(limit) is int and 1 <= limit <= 24:
                    self.max_runs_per_day = limit
            unfinished = []
            for key, raw in db.execute('SELECT id,payload FROM live_agent_runs WHERE status=?', ('running',)):
                run = json.loads(raw)
                status = 'indeterminate' if run.get('provider_attempted') else 'interrupted'
                run.update(status=status, finished_at=utcnow().isoformat(),
                           error='Service restarted before analysis completed. No successful model result confirmed.')
                unfinished.append((status, json.dumps(run), key))
            db.executemany('UPDATE live_agent_runs SET status=?,payload=? WHERE id=?', unfinished)
        self._save_settings()
        for status, _, key in unfinished:
            self._event(key, stage=status, status=status, actor='orchestrator',
                        tool='live_analysis', message='Service restarted. Previous run interrupted; live agents remain disabled.')

    def _credential_identity(self):
        # Private, randomly keyed per process. Never persisted or returned publicly.
        key, model = os.environ.get('OPENAI_API_KEY', ''), os.environ.get('OPENAI_MODEL', '').strip()
        if not key.strip() or not model:
            return None
        return hmac.digest(self._verification_salt, (key + '\0' + model).encode(), 'sha256')

    def invalidate_connection(self):
        with self.condition:
            self._verification = None

    def connection_status(self):
        with self.condition:
            config = configuration()
            identity = self._credential_identity()
            proof = self._verification
            matches = bool(identity and proof and hmac.compare_digest(identity, proof['identity']))
            state = ('unconfigured' if not config['configured'] else
                     proof['status'] if matches else
                     'credentials_changed' if proof else 'unverified_current_process')
            return {**config, 'verified': bool(matches and proof['status'] == 'verified_current_process'),
                    'verification_status': state,
                    'verified_at': proof.get('at') if matches and proof['status'] == 'verified_current_process' else None,
                    'verification_run_id': proof.get('run_id') if matches else None,
                    'verification_scope': 'Current process and exact configured credential/model only; no request is made by this status read.'}

    def _record_verification(self, identity, run, result, successful):
        if identity is None:
            return
        receipts = result.get('model_calls', []) if isinstance(result, dict) else []
        valid = (successful and isinstance(receipts, list) and bool(receipts) and all(
            isinstance(receipt, dict) and isinstance(receipt.get('response_id'), str) and bool(receipt['response_id'].strip()) and
            isinstance(receipt.get('model'), str) and bool(receipt['model'].strip()) for receipt in receipts))
        with self.condition:
            self._verification = {'identity': identity, 'run_id': run['id'], 'at': utcnow().isoformat(),
                                  'status': 'verified_current_process' if valid else
                                  'completed_without_verifiable_receipt' if successful else 'latest_attempt_failed'}

    def get_run(self, run_id):
        with self.store.connect() as db:
            row = db.execute('SELECT payload FROM live_agent_runs WHERE id=?', (run_id,)).fetchone()
            if not row:
                raise ValueError('Live analysis run not found')
            run = json.loads(row[0])
            events = []
            for key, raw in db.execute('SELECT id,payload FROM live_agent_events WHERE run_id=? ORDER BY id', (run_id,)):
                event = json.loads(raw)
                event['id'] = key
                events.append(event)
            run['events'] = events
            return run

    def _save_settings(self, db=None):
        def write(connection):
            connection.execute('INSERT OR REPLACE INTO live_agent_settings VALUES (?,?)', ('default', json.dumps(
                {'enabled': self.enabled, 'max_runs_per_day': self.max_runs_per_day,
                 'updated_at': utcnow().isoformat(), 'restart_policy': 'disabled_after_restart'})))
        if db is not None:
            write(db)
        else:
            with self.store.connect() as connection:
                write(connection)

    def _event(self, run_id=None, db=None, **event):
        payload = {key: event[key] for key in ('stage', 'status', 'actor', 'tool', 'message') if key in event}
        payload.setdefault('actor', 'orchestrator')
        payload.update(at=utcnow().isoformat(), run_id=run_id)
        def write(connection):
            cursor = connection.execute('INSERT INTO live_agent_events(run_id,payload) VALUES (?,?)', (run_id, json.dumps(payload)))
            payload['id'] = cursor.lastrowid
        if db is not None:
            write(db)
        else:
            with self.store.connect() as connection:
                write(connection)
        return payload

    def _block(self, message, state='blocked'):
        with self.condition:
            if self.state != state or self.error != message:
                self._event(stage='blocked', status=state, tool='live_analysis', message=message)
            self.state, self.error = state, message

    def _runs(self, limit=24):
        with self.store.connect() as db:
            return [json.loads(row[0]) for row in db.execute(
                'SELECT payload FROM live_agent_runs ORDER BY started_at DESC,id DESC LIMIT ?', (limit,))]

    def _used_today(self):
        day = utcnow().date().isoformat()
        with self.store.connect() as db:
            return db.execute('SELECT count(*) FROM live_agent_runs WHERE substr(started_at,1,10)=?', (day,)).fetchone()[0]

    def start(self):
        with self.condition:
            if self.closed:
                raise ValueError('Live agents are stopped')
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name='AtlasIQ-live-feed-agents', daemon=True)
                self.thread.start()
        return self.status()

    def configure(self, enabled, max_runs_per_day=None):
        if type(enabled) is not bool:
            raise ValueError('enabled must be boolean')
        limit = self.max_runs_per_day if max_runs_per_day is None else max_runs_per_day
        if type(limit) is not int or not 1 <= limit <= 24:
            raise ValueError('Daily model run cap must be an integer from 1 to 24')
        with self.condition:
            if self.closed:
                raise ValueError('Live agents are stopped')
            previous_limit = self.max_runs_per_day
            self.enabled, self.max_runs_per_day = enabled, limit
            if not enabled:
                self._cancel_generation += 1
                self._manual_request = None
            if not self.checking:
                self.state = 'waiting' if enabled else 'disabled'
                self.error = None
            try:
                with self.store.connect() as db:
                    self._save_settings(db=db)
                    self._event(db=db, stage='configured', status='enabled' if enabled else 'disabled', tool='live_analysis',
                                message=f'Live feed analysis {"enabled" if enabled else "disabled"}; daily cap {limit} attempts (UTC day).')
                self._settings_persistence_error = False
            except sqlite3.Error:
                self.enabled = False
                self.max_runs_per_day = previous_limit
                self._settings_persistence_error = True
                self._cancel_generation += 1
                self._manual_request = None
                self.state, self.error = 'storage_error', 'Live analysis settings could not be saved; prior limit retained. Successfully save configuration before further analysis.'
                self.condition.notify_all()
                raise ValueError(self.error) from None
            self.condition.notify_all()
        self.start()
        return self.status()

    def status(self, include_snapshots=True):
        with self.condition:
            try:
                runs = self._runs()
                if not include_snapshots:
                    runs = [{key: value for key, value in run.items() if key != 'snapshot'} for run in runs]
                with self.store.connect() as db:
                    events = []
                    for key, raw in db.execute('SELECT id,payload FROM live_agent_events ORDER BY id DESC LIMIT 100'):
                        event = json.loads(raw)
                        event['id'] = key
                        events.append(event)
                used_today = self._used_today()
            except sqlite3.Error:
                runs, events, used_today = [], [], None
                self.state, self.error = 'storage_error', 'Live analysis storage unavailable; stored history and attempt count are unknown.'
            alive = bool(self.thread and self.thread.is_alive())
            if self.enabled and self.thread is not None and not alive:
                self.state, self.error = 'worker_error', 'Live analysis scheduler is not running; explicitly re-enable after checking service health.'
            return {'enabled': self.enabled, 'status': self.state,
                    'feed_coverage': copy.deepcopy(self._feed_coverage),
                    'manual_request_pending': self._manual_request is not None, 'last_run': runs[0] if runs else None,
                    'runs': runs, 'events': list(reversed(events)), 'used_today': used_today, 'worker_alive': alive,
                    'persistence_pending': self._pending_run is not None,
                    'max_runs_per_day': self.max_runs_per_day, 'error': self.error,
                    'next_check_at': self.next_check_at, 'interval_seconds': self.interval_seconds,
                    'budget_basis': 'Attempts per UTC day, including failed and interrupted calls; not a monetary spending limit.',
                    'restart_policy': 'Disabled after service restart. Explicitly enable to allow model calls.',
                    'notice': 'Read-only model analysis of changed cached real feeds; no verified mine impact or autonomous operational action.'}

    def _snapshot(self, record_id=None):
        weather = copy.deepcopy(self.service.monitor.status())
        with getattr(self.service, 'lock', nullcontext()):
            sources = copy.deepcopy(getattr(self.service, 'source_state', {'status': 'not_fetched', 'evidence': []}))
        now = utcnow()
        gaps = list(sources.get('gaps', [])) if isinstance(sources.get('gaps'), list) else []
        evidence = sources.get('evidence', [])
        if not isinstance(evidence, list):
            evidence = []
            gaps.append('Stored external evidence list is malformed; no current evidence confirmed.')
        aged = []
        for entry in evidence:
            item = copy.deepcopy(entry) if isinstance(entry, dict) else {'summary': 'Malformed stored source record'}
            # Never carry a previous transport-time health label into a later analysis.
            item.pop('age_hours', None)
            item.pop('freshness_error', None)
            label = str(item.get('id') or item.get('title') or item.get('url') or 'unidentified source')
            try:
                observed = datetime.fromisoformat(item['observed_at'].replace('Z', '+00:00'))
                if observed.tzinfo is None:
                    raise ValueError('Observation timestamp requires timezone')
                max_age = item.get('max_age_hours')
                if isinstance(max_age, bool) or not isinstance(max_age, (int, float)) or not math.isfinite(max_age) or max_age <= 0:
                    raise ValueError('Source maximum age is missing or invalid')
                age = (now - observed).total_seconds() / 3600
                if age < -5 / 60:
                    raise ValueError('Observation timestamp is in the future')
                item['age_hours'] = age
                item['health'] = 'stale' if age > max_age else 'current'
                if item['health'] == 'stale':
                    gaps.append(f'Stale external source: {label}; original observation time retained.')
            except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                item['health'] = 'invalid'
                item['freshness_error'] = 'Observation time or maximum permitted age is missing, malformed or future-dated.'
                gaps.append(f'Invalid source freshness: {label}; not established as current evidence.')
            aged.append(item)
        sources['evidence'] = aged
        sources['gaps'] = gaps
        sources['freshness_as_of'] = now.isoformat()
        bad = sum(item['health'] != 'current' for item in aged)
        if bad:
            sources['status'] = 'stale' if bad == len(aged) else 'partial'
        elif sources.get('error') and aged:
            sources['status'] = 'partial'
        if not aged:
            sources['gaps'].append('No external event evidence is available; absence of records is not an all-clear.')
        from .live_feed_evidence import build_feed_context
        feed = build_feed_context(self.service, weather, sources, now, record_id)
        self._feed_coverage = copy.deepcopy(feed['coverage'])
        return {'feed_context': feed, 'mode': 'live_feed_analysis', 'as_of': now.isoformat(), 'weather_context': weather, 'source_context': sources,
                'scope': 'Bounded cached public hazards, road notices, news geocodes, aircraft samples, earthquakes and point forecasts; no fictional mine inventory or realized losses.',
                'limitations': ['Forecast validity times are not observed conditions.',
                               'Missing model initialization time cannot be replaced by fetch time.',
                               'No verified mine impact, road closure, supplier commitment or production outcome established.']}

    def snapshot(self, record_id=None):
        """Return a provenance-preserving, read-time-aged snapshot; never fetch."""
        return self._snapshot(record_id)

    def request_investigation(self, record_id=None, *, request_id=None, investigation_brief=None, token_budget=None, request_guard=None, evidence_ids=None, chief_case=None):
        """Queue one explicit run without enabling recurring model work."""
        if request_id is not None and (not isinstance(request_id, str) or len(request_id) != 32
                                       or any(c not in '0123456789abcdef' for c in request_id)):
            raise ValueError('Internal request identity must be 32 lowercase hexadecimal characters')
        if investigation_brief is not None:
            if not isinstance(investigation_brief, str) or not 1 <= len(investigation_brief.strip()) <= 2000:
                raise ValueError('Investigation brief must contain 1 to 2000 characters')
            investigation_brief = investigation_brief.strip()
        if token_budget is not None and (type(token_budget) is not int or not 1 <= token_budget <= 128000):
            raise ValueError('Invalid investigation token allowance')
        if request_guard is not None and not callable(request_guard):
            raise ValueError('Invalid internal request guard')
        if evidence_ids is not None and (request_id is None or not isinstance(evidence_ids, list) or not 1 <= len(evidence_ids) <= 200
                                        or any(not isinstance(i, str) or not 1 <= len(i) <= 200 for i in evidence_ids)):
            raise ValueError('Invalid internal evidence scope')
        if chief_case is not None:
            if (request_id is None or not isinstance(chief_case, dict)
                    or set(chief_case) - {'case_id', 'scope', 'deterministic_summary', 'accepted_ids', 'model_token_budget', 'user_statements'}
                    or len(json.dumps(chief_case, allow_nan=False).encode()) > 30000):
                raise ValueError('Invalid internal Chief context')
        with self.condition:
            if request_id is not None:
                # The Chief persists task identity before queueing paid work.
                # A repeated handoff inspects its original attempt; it cannot
                # replace a failed/running/completed run or spend again.
                with self.store.connect() as db:
                    existing = db.execute('SELECT status,payload FROM live_agent_runs WHERE id=?', (request_id,)).fetchone()
                if existing:
                    previous = json.loads(existing[1]).get('snapshot') or {}
                    if ((previous.get('feed_context') or {}).get('selection', {}).get('record_id') != record_id
                            or previous.get('investigation_brief') != investigation_brief
                            or previous.get('chief_case') != chief_case):
                        raise ValueError('Investigation identity is already bound to different evidence selection or brief')
                    return {'accepted': False, 'status': 'existing', 'run_id': request_id,
                            'execution_status': existing[0]}
                if self._manual_request and self._manual_request.get('id') == request_id:
                    if any(self._manual_request.get(key) != value for key, value in
                           (('record_id', record_id), ('investigation_brief', investigation_brief), ('chief_case', chief_case), ('evidence_ids', evidence_ids))):
                        raise ValueError('Queued investigation identity is already bound to different inputs')
                    return {'accepted': True, 'status': 'queued', 'run_id': request_id,
                            'request_id': request_id, 'automation_enabled': self.enabled}
            if self.closed or self.checking or self._manual_request is not None:
                raise ValueError('An investigation is active or agents are stopped')
            if self._settings_persistence_error:
                return {'accepted': False, 'status': 'storage_error', 'error': 'Save configuration successfully before further analysis.', 'run_id': None}
            if not self.configuration_fn().get('configured'):
                return {'accepted': False, 'status': 'blocked', 'error': 'OpenAI is not configured.', 'run_id': None}
            if self._used_today() >= self.max_runs_per_day:
                return {'accepted': False, 'status': 'budget_blocked', 'error': 'Daily model attempt cap reached.', 'run_id': None}
            snapshot = self._snapshot(record_id)
            self._focus_evidence(snapshot, evidence_ids)
            if investigation_brief:
                snapshot['investigation_brief'] = investigation_brief
            if token_budget is not None:
                snapshot['model_token_budget'] = token_budget
            if chief_case is not None:
                snapshot['chief_case'] = copy.deepcopy(chief_case)
            if not self._usable(snapshot):
                return {'accepted': False, 'status': 'blocked', 'error': 'No current usable evidence for this selection. Inspect source health.', 'run_id': None}
            fingerprint = content_fingerprint(snapshot)
            with self.store.connect() as db:
                seen = self._find_seen(db, snapshot, fingerprint)
            if seen:
                return {'accepted': False, 'status': 'unchanged', 'run_id': seen[0],
                        'error': 'This evidence was already investigated or has an indeterminate prior attempt. Inspect recorded history.'}
            request_id = request_id or secrets.token_hex(16)
            self._manual_request = {'record_id': record_id, 'id': request_id, 'investigation_brief': investigation_brief,
                                    'token_budget': token_budget, 'request_guard': request_guard, 'evidence_ids': evidence_ids, 'chief_case': chief_case}
            self.state, self.error = 'queued', None
            try:
                self._event(request_id, stage='queued', status='queued', tool='live_analysis',
                            message='Explicit read-only investigation queued against cached public feeds; no source refresh requested.')
            except sqlite3.Error:
                self._manual_request = None
                self.state, self.error = 'storage_error', 'Unable to persist investigation request; no model operation started.'
                raise ValueError(self.error) from None
            self.start()
            self.condition.notify_all()
            return {'accepted': True, 'status': 'queued', 'request_id': request_id,
                    'run_id': request_id, 'automation_enabled': self.enabled}

    @staticmethod
    def _focus_evidence(snapshot, evidence_ids):
        if evidence_ids is None:
            return
        allowed = set(evidence_ids)
        feed = snapshot.get('feed_context') or {}
        feed['records'] = [r for r in feed.get('records', []) if r.get('id') in allowed]
        feed['usable_current'] = any(r.get('status') in ('current', 'ok', 'partial', 'forecast') for r in feed['records'])
        feed['evidence_scope'] = 'Only canonical source IDs selected by the originating Chief investigation.'
        weather_names = {r.get('name') for r in feed['records'] if r.get('layer') == 'weather'}
        weather = snapshot.get('weather_context', {}).get('weather') or {}
        weather['sites'] = [site for site in weather.get('sites', []) if site.get('name') in weather_names]
        source = snapshot.get('source_context') or {}
        source['evidence'] = [r for r in source.get('evidence', []) if r.get('id') in allowed]

    @staticmethod
    def _usable(snapshot):
        chief = snapshot.get('chief_case') or {}
        scenario = chief.get('deterministic_summary') or {}
        if (chief.get('scope') == 'mine' and scenario.get('mode') == 'synthetic'
                and isinstance(scenario.get('assessment_id'), str)
                and scenario['assessment_id'] in chief.get('accepted_ids', [])
                and isinstance(scenario.get('baseline'), dict)):
            return True  # Explicit synthetic-calculation review, never live impact.
        feed = snapshot.get('feed_context') or {}
        if feed.get('selection', {}).get('record_id') is not None:
            return feed.get('usable_current') is True
        context = snapshot.get('weather_context') or {}
        weather = context.get('weather') or {}
        return feed.get('usable_current') is True or (context.get('status') in ('ok', 'partial') and
                weather.get('status') in ('ok', 'partial') and bool(weather.get('sites')))

    @staticmethod
    def _find_seen(db, snapshot, fingerprint):
        seen = db.execute("SELECT id,status FROM live_agent_runs WHERE fingerprint=? AND status IN ('completed','indeterminate') LIMIT 1", (fingerprint,)).fetchone()
        if seen:
            return seen
        # Compatibility for prior canonicalization versions. Recalculate only
        # bounded recent snapshots; keep old fingerprints/history untouched.
        for key, status, raw in db.execute("SELECT id,status,payload FROM live_agent_runs WHERE status IN ('completed','indeterminate') ORDER BY started_at DESC,id DESC LIMIT 24"):
            prior = json.loads(raw)
            previous_snapshot = prior.get('snapshot')
            if isinstance(previous_snapshot, dict) and content_fingerprint(previous_snapshot) == fingerprint:
                return key, status
        return None

    def _save_run(self, run):
        with self.store.connect() as db:
            db.execute('INSERT OR REPLACE INTO live_agent_runs VALUES (?,?,?,?,?)',
                       (run['id'], run['fingerprint'], run['status'], run['started_at'], json.dumps(run, allow_nan=False)))

    def _check(self, manual=False, record_id=None, request_id=None, investigation_brief=None, token_budget=None, request_guard=None, evidence_ids=None, chief_case=None):
        """One bounded poll, exposed for deterministic tests; does not collect feeds."""
        with self.condition:
            if self.closed or (not self.enabled and not manual) or self.checking:
                return
            if manual:
                self._manual_request = None
            self.checking = True
            cancellation = self._cancel_generation
        run = None
        provider_started = False
        credential_identity = None
        try:
            if request_guard is not None and not request_guard():
                self._block('The originating investigation no longer permits this model operation.', 'cancelled')
                return
            # Recover persistence first. Never repeat a model operation merely
            # because saving its result failed or its outcome is indeterminate.
            if self._pending_run is not None:
                self._save_run(self._pending_run)
                self._pending_run = None
            if self._settings_persistence_error:
                self._block('Settings persistence failed; successfully save configuration before further analysis.', 'storage_error')
                return
            if not self.configuration_fn().get('configured'):
                self._block('OpenAI is not configured. No live model calls made.')
                return
            if self._used_today() >= self.max_runs_per_day:
                self._block('Daily model attempt cap reached; no further calls until the next UTC day.', 'budget_blocked')
                return
            snapshot = self._snapshot(record_id)
            self._focus_evidence(snapshot, evidence_ids)
            if investigation_brief:
                snapshot['investigation_brief'] = investigation_brief
            if token_budget is not None:
                snapshot['model_token_budget'] = token_budget
            if chief_case is not None:
                snapshot['chief_case'] = copy.deepcopy(chief_case)
            if not self._usable(snapshot):
                self._block('Current usable public feed evidence is unavailable or stale. No model analysis or all-clear produced.')
                return
            fingerprint = content_fingerprint(snapshot)
            with self.store.connect() as db:
                seen = self._find_seen(db, snapshot, fingerprint)
                failed = db.execute("SELECT payload FROM live_agent_runs WHERE status IN ('error','interrupted') ORDER BY started_at DESC LIMIT 1").fetchone()
            if seen:
                with self.condition:
                    self.state = 'indeterminate' if seen[1] == 'indeterminate' else 'waiting_for_change'
                    self.error = ('A previous provider attempt has an indeterminate outcome; this content will not be automatically replayed.'
                                  if seen[1] == 'indeterminate' else None)
                return
            if failed:
                failed_run = json.loads(failed[0])
                last_failure = datetime.fromisoformat(failed_run.get('finished_at') or failed_run['started_at'])
                if (utcnow() - last_failure).total_seconds() < 60:
                    self._block('Previous analysis failed; retry backoff is at least 60 seconds.', 'backoff')
                    return
            with self.condition:
                if self.closed or (not manual and not self.enabled) or cancellation != self._cancel_generation:
                    return
                self.state, self.error = 'running', None
                run = {'id': request_id or secrets.token_hex(16), 'fingerprint': fingerprint, 'fingerprint_version': 2, 'status': 'running',
                       'started_at': utcnow().isoformat(), 'finished_at': None, 'snapshot': snapshot, 'result': None,
                       'analysis_type': 'real_model_live_feed_analysis', 'execution_status': 'not_executed',
                       'provider_attempted': False}
                self._save_run(run)  # Count before any possibly paid callback.
            self._event(run['id'], stage='started', status='running', tool='live_analysis',
                        message='Starting real model analysis of changed cached feed content.')
            def on_event(event):
                with self.condition:
                    if self.closed or (not manual and not self.enabled) or cancellation != self._cancel_generation:
                        raise ValueError('Live analysis cancelled before the next operation')
                if request_guard is not None and not request_guard():
                    raise ValueError('The originating Chief investigation stopped this operation')
                if isinstance(event, dict):
                    self._event(run['id'], **{key: event[key] for key in ('stage','status','actor','tool','message') if key in event})
            credential_identity = self._credential_identity()
            # Durable marker before crossing the provider boundary. A crash
            # after this write is conservatively indeterminate on restart.
            run['provider_attempted'] = True
            self._save_run(run)
            provider_started = True
            result = self.ai_fn(copy.deepcopy(snapshot), on_event=on_event)
            if isinstance(result, dict):
                run['result'] = result  # Retain partial receipts and validated provider errors on failure.
            if not isinstance(result, dict) or result.get('status') != 'completed':
                raise ValueError('Live model analysis did not complete')
            run.update(status='completed', finished_at=utcnow().isoformat(), result=result)
            self._save_run(run)
            self._record_verification(credential_identity, run, result, True)
            self._event(run['id'], stage='completed', status='completed', tool='live_analysis',
                        message='Live feed analyst artifact saved; no operational action executed.')
            with self.condition:
                self.state, self.error = ('waiting_for_change' if self.enabled else 'disabled'), None
        except sqlite3.Error:
            self._storage_failure(run, provider_started)
        except Exception:
            if run is not None:
                self._record_verification(credential_identity, run, run.get('result'), False)
                run.update(status='error', finished_at=utcnow().isoformat(), error='Live model analysis unavailable or failed validation; no successful artifact confirmed.')
                try:
                    self._save_run(run)
                    self._event(run['id'], stage='error', status='error', tool='live_analysis',
                                message='Live model analysis failed. No successful analyst artifact confirmed.')
                except sqlite3.Error:
                    self._storage_failure(run, provider_started)
                    return
            try:
                self._block('Live feed analysis could not complete. Source snapshot and any attempted run remain available.', 'error')
            except sqlite3.Error:
                self._storage_failure(run, provider_started)
        finally:
            with self.condition:
                self.checking = False
                self.condition.notify_all()

    def _storage_failure(self, run, provider_started):
        """Retain an unsaved result and halt paid work until it can be saved."""
        with self.condition:
            if run is not None:
                pending = copy.deepcopy(run)
                if pending.get('status') != 'completed':
                    pending.update(status='indeterminate' if provider_started else 'error',
                                   provider_attempted=provider_started, finished_at=utcnow().isoformat(),
                                   error='Persistence failed; provider outcome is indeterminate.' if provider_started
                                         else 'Persistence failed before any provider operation.')
                self._pending_run = pending
            self.state = 'storage_error'
            self.error = 'Live analysis storage unavailable. No further provider operations until pending state is saved.'

    def _run(self):
        while True:
            with self.condition:
                while not self.closed and not self.enabled and self._manual_request is None:
                    self.condition.wait()
                if self.closed:
                    return
                manual_request = self._manual_request
            try:
                if manual_request:
                    self._check(manual=True, record_id=manual_request['record_id'], request_id=manual_request['id'],
                                investigation_brief=manual_request.get('investigation_brief'), token_budget=manual_request.get('token_budget'),
                                request_guard=manual_request.get('request_guard'), evidence_ids=manual_request.get('evidence_ids'),
                                chief_case=manual_request.get('chief_case'))
                else:
                    self._check()
            except Exception:
                # Final containment: unexpected errors must never silently kill
                # an enabled scheduler or expose private storage/provider text.
                with self.condition:
                    self.enabled = False
                    self.state, self.error = 'worker_error', 'Live analysis worker stopped after an unexpected failure; explicitly re-enable after checking service health.'
            with self.condition:
                if self.closed:
                    return
                self.next_check_at = (utcnow() + timedelta(seconds=self.interval_seconds)).isoformat() if self.enabled else None
                self.condition.wait(self.interval_seconds)

    def stop(self):
        with self.condition:
            self.enabled = False
            self.closed = True
            self._manual_request = None
            self._cancel_generation += 1
            self.next_check_at = None
            if not self.checking:
                self.state = 'disabled'
            try:
                self._save_settings()
            except sqlite3.Error:
                self.state, self.error = 'storage_error', 'Live analysis stopped; disabled settings could not be saved.'
            self.condition.notify_all()
            thread = self.thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=1)
