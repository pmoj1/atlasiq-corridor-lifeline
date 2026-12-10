"""Background source workers with immediate, timestamped read snapshots.

Workers collect public source data; they are not language models or a verified
operational warning service. Opening an API snapshot never performs network IO.
"""
import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from threading import Condition, Lock, Thread
from time import monotonic
import uuid


INTERVALS = {'weather': 300, 'satellite': 60, 'context': 600}
NAMES = {'weather': 'Forecast collector', 'satellite': 'Satellite observer',
         'context': 'Official notice collector'}
MAX_ACTIVITY = 120
MAX_SAVED_BYTES = 250_000


def _stamp(value):
    return value.astimezone(timezone.utc).isoformat()


def _date(value):
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return result if result.tzinfo is not None else None
    except (ValueError, TypeError, AttributeError):
        return None


class Monitoring:
    """One scheduled, isolated worker per source; no overlapping source checks."""

    def __init__(self, out, forecast_fetcher=None, satellite_fetcher=None,
                 context_fetcher=None, clock=None):
        from .weather import forecast
        from .satellite import satellite
        from .context import fetch_all_context
        self._fetchers = {'weather': forecast_fetcher or forecast,
                          'satellite': satellite_fetcher or satellite,
                          'context': context_fetcher or fetch_all_context}
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._condition = Condition()
        self._persist_lock = Lock()
        self._thread = None
        self._workers = {}
        self._enabled = False
        self._closed = False
        self._session = str(uuid.uuid4())
        self._path = Path(out) / 'monitoring-state.json'
        self._activity = []
        self._sequence = 0
        self._storage_error = None
        self._heartbeat = None
        self._cycle_started = None
        self._cycle_completed = None
        self._agents = {}
        self._data = {}
        self._restore_activity()
        now = self._now()
        for key, interval in INTERVALS.items():
            self._agents[key] = {
                'id': key, 'name': NAMES[key], 'status': 'waiting',
                'interval_seconds': interval, 'started_at': None,
                'completed_at': None, 'last_success_at': None,
                'next_check_at': _stamp(now), 'duration_ms': None,
                'error': None, 'source_status': 'pending', 'check_count': 0,
            }

    def _now(self):
        now = self._clock()
        if not isinstance(now, datetime) or now.tzinfo is None:
            raise ValueError('Monitoring clock must return a timezone-aware datetime')
        return now.astimezone(timezone.utc)

    def _restore_activity(self):
        try:
            with self._path.open('rb') as stream:
                raw = stream.read(MAX_SAVED_BYTES + 1)
            if len(raw) > MAX_SAVED_BYTES:
                return
            saved = json.loads(raw)
            events = saved.get('activity', [])
            if isinstance(events, list):
                self._activity = [event for event in events[-MAX_ACTIVITY:]
                                  if isinstance(event, dict) and _date(event.get('at'))]
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def _event_locked(self, key, event, status, detail, now):
        self._sequence += 1
        self._activity.append({'id': self._session + ':' + str(self._sequence),
                               'session_id': self._session, 'at': _stamp(now),
                               'agent': key, 'event': event, 'status': status,
                               'detail': detail})
        self._activity = self._activity[-MAX_ACTIVITY:]

    def start(self):
        with self._condition:
            if self._closed or self._enabled:
                return False
            self._enabled = True
            now = self._now()
            self._event_locked('monitor', 'started', 'running',
                               'Background checks started. Keep this Mac awake and the service running.', now)
            self._thread = Thread(target=self._run, name='atlasiq-monitor', daemon=True)
            self._thread.start()
        return True

    def close(self):
        with self._condition:
            if self._closed:
                return
            self._enabled = False
            self._closed = True
            self._event_locked('monitor', 'stopped', 'stopped',
                               'Background monitoring stopped.', self._now())
            self._condition.notify_all()
            thread = self._thread
        if thread:
            thread.join(timeout=2)
        # Source adapters already have bounded timeouts. They remain daemon
        # threads; shutdown never waits for every remote server to respond.
        self._persist()

    def request_refresh(self):
        """Schedule idle sources immediately; busy sources remain single-flight."""
        with self._condition:
            if not self._enabled or self._closed:
                return False
            idle = [key for key, agent in self._agents.items()
                    if agent['status'] != 'running']
            if not idle:
                return False
            now = self._now()
            for key in idle:
                self._agents[key]['next_check_at'] = _stamp(now)
            self._event_locked('monitor', 'refresh_requested', 'queued',
                               'Manual check queued for ' + ', '.join(idle) + '.', now)
            self._condition.notify_all()
        return True

    def _run(self):
        while True:
            with self._condition:
                if self._closed:
                    return
                now = self._now()
                self._heartbeat = _stamp(now)
                due = [key for key, agent in self._agents.items()
                       if agent['status'] != 'running' and
                       (_date(agent['next_check_at']) or now) <= now]
                if due and not any(agent['status'] == 'running' for agent in self._agents.values()):
                    self._cycle_started = _stamp(now)
                for key in due:
                    agent = self._agents[key]
                    agent.update(status='running', started_at=_stamp(now), error=None)
                    self._event_locked(key, 'check_started', 'running',
                                       NAMES[key] + ' requested source data.', now)
                    worker = Thread(target=self._collect, args=(key,),
                                    name='atlasiq-source-' + key, daemon=True)
                    self._workers[key] = worker
                    worker.start()
                self._condition.wait(timeout=1)

    @staticmethod
    def _result_status(key, payload):
        if not isinstance(payload, dict):
            return 'error'
        if key == 'weather':
            if not isinstance(payload.get('sites'), list) or not payload['sites']:
                return 'error'
        elif key == 'satellite':
            if not isinstance(payload.get('frames'), list) or not payload['frames']:
                return 'error'
        else:
            sources = payload.get('sources')
            if not isinstance(payload.get('events'), list) or not isinstance(sources, list) or not sources:
                return 'error'
            statuses = [source.get('status', 'unknown') for source in sources if isinstance(source, dict)]
            if not any(status in ('ok', 'partial', 'stale') for status in statuses):
                return 'error'
            return 'ok' if statuses and all(status == 'ok' for status in statuses) else 'partial'
        status = payload.get('status', 'unknown')
        return status if status in ('ok', 'partial', 'stale') else 'error'

    def _collect(self, key):
        started = monotonic()
        result = None
        status = 'error'
        error = None
        try:
            result = self._fetchers[key]()
            status = self._result_status(key, result)
            if status == 'error':
                error = 'Source unavailable or returned no valid data.'
            else:
                # Validate serializability before publishing; never let a bad
                # adapter poison all API JSON responses.
                json.dumps(result, allow_nan=False)
        except Exception as exc:
            status = 'error'
            # Exception messages can contain credentials or request URLs.
            error = 'Source check failed (' + type(exc).__name__ + ').'
        now = self._now()
        with self._condition:
            if self._closed:
                return
            agent = self._agents[key]
            agent.update(status=status, completed_at=_stamp(now),
                         duration_ms=round((monotonic() - started) * 1000),
                         error=error, check_count=agent['check_count'] + 1)
            if status != 'error':
                self._data[key] = copy.deepcopy(result)
                agent['last_success_at'] = _stamp(now)
                agent['source_status'] = status
            else:
                agent['source_status'] = 'error'
            delay = min(INTERVALS[key], 60) if status == 'error' else INTERVALS[key]
            agent['next_check_at'] = _stamp(now + timedelta(seconds=delay))
            detail = self._detail(key, result, status)
            self._event_locked(key, 'check_failed' if error else 'check_completed', status, detail, now)
            if not any(item['status'] == 'running' for item in self._agents.values()):
                self._cycle_completed = _stamp(now)
            self._condition.notify_all()
        self._persist()

    @staticmethod
    def _detail(key, payload, status):
        if status == 'error':
            return 'Source check failed. Previous data, if any, is retained with an explicit gap.'
        if key == 'weather':
            sites = payload.get('sites', [])
            return f'Checked {len(sites)} forecast points and {sum(len(s.get("hours", [])) for s in sites)} hourly records. Source status: {status}.'
        if key == 'satellite':
            return f'Catalogue checked. Observation time: {payload["frames"][-1].get("observed_at", "unknown")}. Source status: {status}.'
        return f'Collected {len(payload.get("events", []))} notices across {len(payload.get("sources", []))} source records. Source status: {status}.'

    def _snapshot_locked(self, key, now):
        agent = self._agents[key]
        payload = copy.deepcopy(self._data.get(key))
        retained = payload is not None and agent['source_status'] == 'error'
        if payload is None:
            payload = {'status': 'pending' if agent['check_count'] == 0 else 'unavailable',
                       'fetched_at': None, 'error': agent['error']}
            payload.update({'sites': []} if key == 'weather' else
                           {'frames': []} if key == 'satellite' else
                           {'events': [], 'sources': [], 'limitations': []})
        if key == 'weather':
            stamp = _date(payload.get('fetched_at'))
            max_age = 3600
        elif key == 'satellite':
            stamp = _date((payload.get('frames') or [{}])[-1].get('observed_at'))
            max_age = 45 * 60
        else:
            stamp = _date(payload.get('fetched_at'))
            max_age = 20 * 60
            for source in payload.get('sources', []):
                generated = _date(source.get('generated_at'))
                source_age = (now - generated).total_seconds() if generated else None
                if retained:
                    source['status'] = 'stale'
                    source['error'] = 'Latest collection failed; this is a retained source record.'
                elif source.get('status') in ('ok', 'partial', 'stale'):
                    try:
                        limit = float(source.get('max_age_minutes', 30)) * 60
                    except (TypeError, ValueError):
                        limit = 0
                    if source_age is None or source_age < -300:
                        source['status'] = 'unknown'
                    elif source_age > limit:
                        source['status'] = 'stale'
        age = (now - stamp).total_seconds() if stamp else None
        freshness = ('unavailable' if key not in self._data else
                     'unknown' if age is None or age < -300 else
                     'stale' if age > max_age or retained or payload.get('status') == 'stale' else
                     'recent')
        if key in self._data and freshness in ('stale', 'unknown'):
            payload['status'] = 'stale' if freshness == 'stale' else 'unknown'
        if retained:
            payload['error'] = 'Latest source check failed. Showing previously received data.'
        payload['monitoring'] = {'last_attempt_at': agent['started_at'],
                                 'last_success_at': agent['last_success_at'],
                                 'last_error': agent['error'],
                                 'retained_previous': retained,
                                 'freshness': freshness,
                                 'age_seconds': round(age) if age is not None else None,
                                 'next_check_at': agent['next_check_at']}
        return payload

    def _snapshot(self, key):
        now = self._now()
        with self._condition:
            return self._snapshot_locked(key, now)

    def weather(self):
        return self._snapshot('weather')

    def satellite(self):
        return self._snapshot('satellite')

    def context(self):
        return self._snapshot('context')

    def status(self):
        now = self._now()
        with self._condition:
            agents = copy.deepcopy(list(self._agents.values()))
            sources = {key: self._snapshot_locked(key, now)['monitoring'] for key in self._agents}
            for agent in agents:
                freshness = sources[agent['id']]['freshness']
                if agent['status'] not in ('running', 'error', 'waiting') and freshness in ('stale', 'unknown'):
                    agent['status'] = freshness
            next_dates = [_date(agent['next_check_at']) for agent in agents
                          if agent['status'] != 'running']
            next_dates = [date for date in next_dates if date]
            return {'enabled': self._enabled, 'running': any(agent['status'] == 'running' for agent in agents),
                    'session_id': self._session, 'heartbeat_at': self._heartbeat,
                    'cycle_started_at': self._cycle_started, 'cycle_completed_at': self._cycle_completed,
                    'next_check_at': _stamp(min(next_dates)) if next_dates and self._enabled else None,
                    'interval_seconds': 60, 'agents': agents,
                    'activity': copy.deepcopy(list(reversed(self._activity))),
                    'sources': sources, 'storage_error': self._storage_error,
                    'mode': 'Scheduled public-source workers; not continuous sensor telemetry',
                    'runtime': 'This Mac must remain awake and the local service running.'}

    def _persist(self):
        try:
            with self._persist_lock:
                with self._condition:
                    saved = {'saved_at': _stamp(self._now()),
                             'activity': copy.deepcopy(self._activity)}
                self._path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self._path.with_suffix('.tmp')
                tmp.write_text(json.dumps(saved, allow_nan=False), encoding='utf-8')
                tmp.replace(self._path)
                with self._condition:
                    self._storage_error = None
        except (OSError, ValueError, TypeError):
            with self._condition:
                self._storage_error = 'Activity history could not be saved; monitoring continues in memory.'
