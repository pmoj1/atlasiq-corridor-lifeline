"""Persistent single-worker, read-only mine investigation jobs.

Events describe completed or commencing real operations, never timed theatre.
SQLite records survive restarts; unfinished jobs are marked interrupted, not replayed.
"""
import copy
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime, timezone
import inspect
import json
import secrets
import threading
from . import mining
from .mining_ai import configuration, investigate_with_ai


def _stamp():
    return datetime.now(timezone.utc).isoformat()


class JobManager:
    def __init__(self, service, ai_fn=None, configuration_fn=None):
        self.service = service
        self.store = service.store
        self.ai_fn = ai_fn or investigate_with_ai
        self.configuration_fn = configuration_fn or configuration
        self.lock = threading.RLock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='atlasiq-investigation')
        self.closed = False
        self.futures = {}
        with self.store.connect() as db:
            db.executescript('CREATE TABLE IF NOT EXISTS mining_jobs (id TEXT PRIMARY KEY, payload TEXT NOT NULL);'
                             'CREATE TABLE IF NOT EXISTS mining_job_events (job_id TEXT NOT NULL, seq INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(job_id,seq));')
            interrupted = []
            for key, raw in db.execute('SELECT id,payload FROM mining_jobs'):
                job = json.loads(raw)
                if job['status'] in ('running', 'queued'):
                    job.update(status='interrupted', updated_at=_stamp())
                    interrupted.append((json.dumps(job), key))
            db.executemany('UPDATE mining_jobs SET payload=? WHERE id=?', interrupted)
        for _, key in interrupted:
            self._event(key, 'interrupted', 'orchestrator', 'job', 'interrupted',
                        'Service restarted before completion. Start a new investigation to retry.')

    def _load(self, key):
        with self.store.connect() as db:
            row = db.execute('SELECT payload FROM mining_jobs WHERE id=?', (key,)).fetchone()
        if not row:
            raise ValueError('Investigation job not found')
        return json.loads(row[0])

    def _save(self, job):
        with self.store.connect() as db:
            db.execute('INSERT OR REPLACE INTO mining_jobs VALUES (?,?)',
                       (job['id'], json.dumps(job, allow_nan=False)))

    def _event(self, key, stage, actor, tool, status, message, output=None):
        with self.lock:
            job = self._load(key)
            at = _stamp()
            with self.store.connect() as db:
                seq = db.execute('SELECT COALESCE(MAX(seq),0)+1 FROM mining_job_events WHERE job_id=?', (key,)).fetchone()[0]
                event = dict(id=seq, at=at, stage=stage, actor=actor, tool=tool, status=status, message=message)
                if output is not None:
                    event['output'] = output
                db.execute('INSERT INTO mining_job_events VALUES (?,?,?)', (key, seq, json.dumps(event, allow_nan=False)))
                job['updated_at'] = at
                db.execute('UPDATE mining_jobs SET payload=? WHERE id=?', (json.dumps(job, allow_nan=False), key))
            return event

    def _status(self, key, status, result=None):
        with self.lock:
            job = self._load(key)
            job.update(status=status, updated_at=_stamp())
            if result is not None:
                job['result'] = result
            self._save(job)

    def submit(self, assessment_id, use_ai=False, refresh_sources=False):
        if not isinstance(use_ai, bool) or not isinstance(refresh_sources, bool):
            raise ValueError('Job flags must be boolean')
        self.store.load(assessment_id)  # Validate before queuing.
        with self.lock:
            if self.closed:
                raise ValueError('Investigation worker is closed')
            active = [job for job in self.list() if job['status'] in ('queued', 'running')]
            if any(job['assessment_id'] == assessment_id for job in active):
                raise ValueError('This assessment already has an active investigation')
            if sum(job['status'] == 'queued' for job in active) >= 5 or len(active) >= 6:
                raise ValueError('Investigation queue is full; wait for a job to finish')
            key, at = secrets.token_hex(16), _stamp()
            job = dict(id=key, job_id=key, assessment_id=assessment_id, status='queued',
                       created_at=at, updated_at=at, use_ai=use_ai,
                       refresh_sources=refresh_sources, result=None)
            self._save(job)
            self._event(key, 'queued', 'orchestrator', 'job', 'queued', 'Investigation accepted by the background worker.')
            self.futures[key] = self.executor.submit(self._run, key)
            return self.get(key)

    def get(self, job_id):
        with self.lock:
            job = self._load(job_id)
            with self.store.connect() as db:
                job['events'] = [json.loads(row[0]) for row in db.execute(
                    'SELECT payload FROM mining_job_events WHERE job_id=? ORDER BY seq', (job_id,))]
            return job

    def list(self):
        with self.lock, self.store.connect() as db:
            jobs = [json.loads(row[0]) for row in db.execute('SELECT payload FROM mining_jobs')]
        return sorted(jobs, key=lambda job: job['created_at'], reverse=True)

    def _tool(self, key, name, callback, actor='deterministic_tool'):
        self._event(key, 'tool_started', actor, name, 'running', f'Started {name}.')
        result = callback()
        self._event(key, 'tool_completed', actor, name, 'completed', f'Completed {name}.')
        return result

    def _source_snapshot(self):
        with getattr(self.service, 'lock', nullcontext()):
            return copy.deepcopy(self.service.source_state)

    def _ai_event(self, key, event):
        if isinstance(event, dict):
            self._event(key, event.get('stage', 'tool_completed'), event.get('actor', 'ai_model'),
                        event.get('tool', 'ai_investigation'), event.get('status', 'running'),
                        event.get('message', 'AI activity.'), event.get('output'))

    def _run(self, key):
        try:
            with self.lock:
                if self.closed:
                    self._status(key, 'interrupted')
                    self._event(key, 'interrupted', 'orchestrator', 'job', 'interrupted', 'Worker stopped before investigation began; no tools called.')
                    return
                self._status(key, 'running')
            self._event(key, 'running', 'orchestrator', 'job', 'running', 'Background investigation started.')
            job = self._load(key)
            assessment = self._tool(key, 'load_assessment', lambda: self.store.load(job['assessment_id']))
            evidence, source_error = [], None
            if job['refresh_sources']:
                try:
                    state = self._tool(key, 'source_refresh', self.service.refresh_sources, 'source_connector')
                    evidence = copy.deepcopy(state.get('evidence', []))
                    if state.get('status') not in ('ok', 'current', 'complete') or state.get('error'):
                        source_error = 'Source connector reported incomplete or unavailable evidence.'
                except Exception:
                    source_error = 'Source refresh failed; no successful source check confirmed.'
                if source_error:
                    self._event(key, 'blocked', 'source_connector', 'source_refresh', 'blocked', source_error)
            else:
                self._event(key, 'skipped', 'source_connector', 'source_refresh', 'skipped',
                            'External source refresh was not requested. No network source check performed.')
                if hasattr(self.service, 'source_state'):
                    state = self._tool(key, 'read_source_snapshot', self._source_snapshot)
                    evidence = state.get('evidence', [])
                    if state.get('error'):
                        source_error = 'Stored source snapshot has a connector error; original evidence timestamps retained.'
            weather_context = None
            try:
                monitor = getattr(self.service, 'monitor', None)
                if monitor is not None:
                    weather_context = self._tool(key, 'read_weather_monitor', monitor.status, 'source_connector')
                else:
                    self._event(key, 'skipped', 'source_connector', 'read_weather_monitor', 'skipped',
                                'No weather monitor is attached; no weather snapshot inspected.')
            except Exception:
                self._event(key, 'blocked', 'source_connector', 'read_weather_monitor', 'blocked',
                            'Stored weather snapshot could not be read. No weather refresh was triggered.')
            scenario = assessment['scenario']
            self._tool(key, 'calculate_continuity', lambda: mining.calculate_continuity(scenario['inputs']))
            self._tool(key, 'compare_contingencies', lambda: mining.compare_contingencies(scenario['inputs'], scenario.get('options', [])))
            investigation = self._tool(key, 'check_source_freshness', lambda: mining.investigate(scenario, evidence))
            investigation['gaps'].append('No verified mine impact, road closure, weather disruption or supplier commitment supplied. Global context alone cannot establish these facts.')
            investigation['weather_context'] = copy.deepcopy(weather_context)
            if weather_context is None or not weather_context.get('weather'):
                investigation['gaps'].append('No stored weather forecast available; monitor read does not fetch external data.')
            else:
                weather = weather_context['weather']
                if not weather.get('model_run_at'):
                    investigation['gaps'].append('Model initialization time unavailable; forecast validity is separate from observations. Fetch time does not establish model freshness.')
                if weather_context.get('status') not in ('ok', 'partial'):
                    investigation['gaps'].append('Stored weather monitor is not current; retained forecasts cannot establish an all-clear.')
                if weather.get('status') == 'partial':
                    investigation['gaps'].append('Some weather forecast measurements are unavailable.')
            if source_error:
                investigation['gaps'].append(source_error)
            ai = {**self.configuration_fn(), 'status': 'not_requested', 'narrative': '', 'tool_trace': []}
            if job['use_ai']:
                if not ai.get('configured'):
                    ai.update(status='unconfigured', error='Configure OPENAI_API_KEY and OPENAI_MODEL on the server.')
                    self._event(key, 'blocked', 'ai_model', 'ai_investigation', 'blocked',
                                'AI model is not configured. Deterministic investigation remains available; no model call made.')
                else:
                    self._event(key, 'tool_started', 'ai_model', 'ai_investigation', 'running', 'Starting the configured read-only AI investigation.')
                    args = {}
                    if 'on_event' in inspect.signature(self.ai_fn).parameters:
                        args['on_event'] = lambda event: self._ai_event(key, event)
                    # AI sees this job's refreshed evidence/gaps, never an older assessment narrative.
                    current = copy.deepcopy(investigation)
                    current.update(assessment_id=job['assessment_id'], scenario=scenario)
                    try:
                        ai = self.ai_fn(current, investigation['evidence'], **args)
                        if not isinstance(ai, dict):
                            raise ValueError('Invalid AI response')
                    except Exception:
                        ai = {'status': 'error', 'narrative': '', 'tool_trace': [],
                              'error': 'AI interpretation unavailable; deterministic results retained.'}
                    status = ai.get('status', 'error')
                    self._event(key, 'tool_completed' if status == 'completed' else 'blocked', 'ai_model',
                                'ai_investigation', status, 'AI investigation completed.' if status == 'completed' else 'AI interpretation unavailable. Deterministic results retained.')
            else:
                self._event(key, 'skipped', 'ai_model', 'ai_investigation', 'skipped', 'AI interpretation was not requested. No model call made.')
            baseline = investigation['comparison']['baseline']
            reserve_text = ('Not reached within horizon' if baseline['hours_to_reserve'] is None
                            else f"{baseline['hours_to_reserve']:.1f} hours")
            brief = {'title': 'Mine continuity investigation brief', 'mode': scenario.get('mode', 'synthetic'),
                     'text': (f"Synthetic planning assessment: {reserve_text} to minimum reserve; "
                              f"{baseline['interruption_hours']:.1f} hours of modelled interruption; "
                              f"AUD {baseline['exposure_aud']:,.2f} illustrative exposure. "
                              'Review evidence gaps and alternative assumptions before any operational decision. Human approval required; nothing executed.'),
                     'evidence_gaps': investigation['gaps'], 'weather_context': copy.deepcopy(weather_context), 'ai_status': ai['status'],
                     'approval_status': 'pending_human_review', 'execution_status': 'not_executed'}
            record = {'assessment_id': job['assessment_id'], 'investigation': investigation,
                      'evidence': investigation['evidence'], 'ai': ai, 'brief': brief}
            record = self._tool(key, 'write_brief', lambda: self.store.save_investigation(record), 'orchestrator')
            self._status(key, 'completed', record)
            self._event(key, 'completed', 'orchestrator', 'job', 'completed',
                        'Investigation brief saved. No approval or operational action executed.')
        except Exception:
            self._status(key, 'error')
            self._event(key, 'error', 'orchestrator', 'job', 'error',
                        'Investigation failed. No successful final brief confirmed; no operational action executed.')

    def shutdown(self, wait=True):
        with self.lock:
            self.closed = True
            for key, future in self.futures.items():
                if future.cancel():
                    self._status(key, 'interrupted')
                    self._event(key, 'interrupted', 'orchestrator', 'job', 'interrupted',
                                'Queued investigation cancelled at shutdown. No tools or model calls started.')
        self.executor.shutdown(wait=wait, cancel_futures=True)
