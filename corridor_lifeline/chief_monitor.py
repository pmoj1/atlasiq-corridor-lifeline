"""Bounded, durable post-run Chief review of existing live-agent history.

Observes the already initialized LiveAgents singleton. Never starts a source
collector, requests a model, or refreshes a snapshot. Review is explicitly
post-hoc and is not pre-run operational approval.
"""
import copy
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import secrets
import sqlite3
import threading
from .chief_tools import plan_requirements
from .mining_intelligence import source_records

TERMINAL_RUNS = ('completed', 'error', 'failed', 'cancelled', 'interrupted', 'indeterminate')
ACTIVE_CASES = ('queued', 'running', 'revision_requested', 'under_review')
MAX_ACTIVE_CASES = 8
MAX_NEW_PER_CHECK = 4


def now():
    return datetime.now(timezone.utc).isoformat()


class ChiefMonitor:
    def __init__(self, service, interval_seconds=5):
        if type(interval_seconds) not in (int, float) or not 0 < interval_seconds <= 300:
            raise ValueError('Invalid Chief post-run monitor interval')
        self.service, self.interval_seconds = service, interval_seconds
        self.path = service.store.path
        self.owner = secrets.token_hex(16)
        self._stop = threading.Event()
        self._thread = None
        self._checking = threading.Lock()
        self._status_lock = threading.Lock()
        self._error = None
        self._state = {}
        with self._db() as db:
            db.executescript('CREATE TABLE IF NOT EXISTS chief_monitor_state (id TEXT PRIMARY KEY,payload TEXT NOT NULL);'
                             'CREATE TABLE IF NOT EXISTS chief_monitor_seen (run_id TEXT PRIMARY KEY,disposition TEXT NOT NULL,case_id TEXT,observed_at TEXT NOT NULL);'
                             'CREATE TABLE IF NOT EXISTS chief_monitor_lease (id TEXT PRIMARY KEY,owner TEXT NOT NULL,expires_at TEXT NOT NULL);')
            self._state = self._load(db)

    @contextmanager
    def _db(self, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _load(db):
        row = db.execute("SELECT payload FROM chief_monitor_state WHERE id='default'").fetchone()
        if row:
            return json.loads(row[0])
        return {'initialized': False, 'status': 'not_checked', 'last_check_at': None,
                'baseline_latest_run_id': None, 'baseline_older_marked_seen': 0,
                'reviewed_count': 0, 'backlog_count': None, 'last_case_id': None,
                'last_reviewed_run_id': None, 'watermark': None, 'error': None}

    def _save(self, db, state):
        db.execute('INSERT OR REPLACE INTO chief_monitor_state VALUES (?,?)', ('default', json.dumps(state, allow_nan=False)))
        with self._status_lock:
            self._state = copy.deepcopy(state)

    def _lease(self):
        with self._db(True) as db:
            row = db.execute("SELECT owner,expires_at FROM chief_monitor_lease WHERE id='observer'").fetchone()
            current = now()
            if row and row[0] != self.owner and row[1] > current:
                return False
            expiry = (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat()
            db.execute('INSERT OR REPLACE INTO chief_monitor_lease VALUES (?,?,?)', ('observer', self.owner, expiry))
        return True

    def _release(self):
        with self._db(True) as db:
            db.execute("DELETE FROM chief_monitor_lease WHERE id='observer' AND owner=?", (self.owner,))

    @staticmethod
    def _terminal_placeholders():
        return ','.join('?' for _ in TERMINAL_RUNS)

    def _initialize(self):
        with self._db(True) as db:
            state = self._load(db)
            if state['initialized']:
                return state
            marks = self._terminal_placeholders()
            latest = db.execute(f'SELECT id FROM live_agent_runs WHERE status IN ({marks}) ORDER BY started_at DESC,id DESC LIMIT 1', TERMINAL_RUNS).fetchone()
            latest_id = latest[0] if latest else None
            before = db.total_changes
            # Explicitly classify the pre-existing terminal history. A run that
            # was still running at startup is not skipped when it later finishes.
            db.execute(f'INSERT OR IGNORE INTO chief_monitor_seen(run_id,disposition,case_id,observed_at) '
                       f'SELECT id,?,NULL,? FROM live_agent_runs WHERE status IN ({marks}) AND id!=?',
                       ('baseline_older', now(), *TERMINAL_RUNS, latest_id or ''))
            state.update(initialized=True, baseline_at=now(), baseline_latest_run_id=latest_id,
                         baseline_older_marked_seen=db.total_changes - before,
                         status='ready', error=None)
            self._save(db, state)
        return state

    def _backlog(self, db):
        marks = self._terminal_placeholders()
        return db.execute(f'SELECT count(*) FROM live_agent_runs r LEFT JOIN chief_monitor_seen s ON r.id=s.run_id '
                          f'WHERE s.run_id IS NULL AND r.status IN ({marks})', TERMINAL_RUNS).fetchone()[0]

    def _active(self, db):
        marks = ','.join('?' for _ in ACTIVE_CASES)
        return db.execute(f"SELECT count(*) FROM chief_cases WHERE json_extract(payload,'$.state') IN ({marks})", ACTIVE_CASES).fetchone()[0]

    def _pending(self):
        with self._db() as db:
            marks = self._terminal_placeholders()
            rows = db.execute(f'SELECT r.id,r.started_at FROM live_agent_runs r LEFT JOIN chief_monitor_seen s ON r.id=s.run_id '
                              f'WHERE s.run_id IS NULL AND r.status IN ({marks}) ORDER BY r.started_at,r.id LIMIT ?',
                              (*TERMINAL_RUNS, MAX_NEW_PER_CHECK)).fetchall()
        return rows

    def _existing_case(self, request_key, run_id):
        with self._db() as db:
            row = db.execute('SELECT q.case_id,c.payload FROM chief_requests q LEFT JOIN chief_cases c ON c.id=q.case_id WHERE q.request_key=?', (request_key,)).fetchone()
            if not row:
                return None
            case = json.loads(row[1]) if row[1] else {}
            context = case.get('context') or {}
            if case.get('allow_paid') is not False or context.get('linked_model_run_id') != run_id or context.get('model_review') is not True:
                raise ValueError('Reserved post-run idempotency identity conflicts with an unrelated case')
            return row[0]

    def _created(self, run_id, case_id, started_at):
        with self._db(True) as db:
            cursor = db.execute('INSERT OR IGNORE INTO chief_monitor_seen VALUES (?,?,?,?)',
                                (run_id, 'review_created', case_id, now()))
            state = self._load(db)
            if cursor.rowcount:
                state['reviewed_count'] += 1
            state.update(last_case_id=case_id, last_reviewed_run_id=run_id,
                         watermark={'started_at': started_at, 'run_id': run_id}, error=None)
            self._save(db, state)

    def _record_status(self, status, error=None):
        with self._db(True) as db:
            state = self._load(db)
            state.update(status=status, last_check_at=now(), error=error)
            if state['initialized']:
                state['backlog_count'] = self._backlog(db)
            self._save(db, state)
        self._error = error

    def check_once(self):
        if not self._checking.acquire(blocking=False):
            return self.status()
        leased = False
        try:
            if self._stop.is_set():
                return self.status()
            # Peeking is intentional: a status monitor cannot construct a new
            # model manager, collector, executor or Chief worker.
            live = getattr(self.service, '__dict__', {}).get('_live_agents')
            chief = getattr(self.service, '__dict__', {}).get('_chief')
            if live is None:
                self._record_status('waiting_for_live_service')
                return self.status()
            if chief is None:
                self._record_status('waiting_for_chief_service')
                return self.status()
            leased = self._lease()
            if not leased:
                return self.status()
            state = self._initialize()
            status = 'idle'
            for run_id, started_at in self._pending():
                if self._stop.is_set():
                    break
                request_key = 'live-review:' + run_id
                # A crash may follow case commit but precede observer commit.
                # Recover that durable mapping even when the active queue is full.
                existing = self._existing_case(request_key, run_id)
                if existing:
                    self._created(run_id, existing, started_at)
                    status = 'review_queued'
                    continue
                with self._db() as db:
                    if self._active(db) >= MAX_ACTIVE_CASES:
                        status = 'waiting_for_capacity'
                        break
                run = live.get_run(run_id)
                if not isinstance(run, dict) or run.get('id') != run_id or run.get('status') not in TERMINAL_RUNS:
                    raise ValueError('Recorded terminal run changed or is unavailable')
                original = run.get('snapshot')
                snapshot = copy.deepcopy(original) if isinstance(original, dict) else {}
                records = source_records(snapshot)
                identifiers = sorted({record['id'] for record in records if isinstance(record, dict) and isinstance(record.get('id'), str)})
                historical = run_id == state.get('baseline_latest_run_id')
                context = {'linked_model_run_id': run_id, 'scope': 'global', 'geography': 'global',
                           'snapshot': snapshot, 'evidence_ids': identifiers,
                           'captured_at': snapshot.get('as_of'), 'model_review': True,
                           'review_origin': 'historical_startup_review' if historical else 'automatic_post_run_review',
                           'historical_review': True,
                           'recorded_snapshot_unavailable': not isinstance(original, dict),
                           'notice': 'Post-run review of an immutable recorded snapshot. This does not start a model request, refresh sources or establish pre-run approval.'}
                label = 'Historical startup review' if historical else 'Automatic post-run review'
                brief = (f'{label} of recorded live-feed investigation {run_id} ({run["status"]}). '
                         'Check original evidence, source times, unsupported claims and outstanding gaps. '
                         'This is historical analysis, not a fresh model execution or operational approval.')
                if self._stop.is_set():
                    break
                roles, requirements = plan_requirements('global', ['sentinel', 'vanguard', 'navigator', 'oracle', 'auditor'])
                try:
                    case = chief.create(brief, roles=roles, requirements=requirements,
                                        context=context, allow_paid=False, idempotency_key=request_key)
                except ValueError as error:
                    if 'already active' in str(error) or 'capacity' in str(error).lower():
                        status = 'waiting_for_capacity'
                        break
                    raise
                self._created(run_id, case['id'], started_at)
                status = 'review_queued'
            self._record_status(status)
        except (sqlite3.Error, ValueError, TypeError, KeyError):
            self._error = 'Stored post-run review state is unavailable; no model or source request was made. Pending runs remain unacknowledged.'
            try:
                self._record_status('error', self._error)
            except (sqlite3.Error, ValueError, TypeError):
                pass
        finally:
            if leased:
                try:
                    self._release()
                except sqlite3.Error:
                    pass
            self._checking.release()
        return self.status()

    def status(self):
        with self._status_lock:
            state = copy.deepcopy(self._state)
        return {**state, 'error': self._error or state.get('error'),
                'worker_alive': bool(self._thread and self._thread.is_alive()),
                'checking': self._checking.locked(), 'closed': self._stop.is_set(),
                'interval_seconds': self.interval_seconds, 'max_active_cases': MAX_ACTIVE_CASES,
                'max_new_per_check': MAX_NEW_PER_CHECK,
                'mode': 'post_run_review', 'makes_model_requests': False,
                'notice': 'Automatically queues bounded Chief reviews of recorded completed/failed live runs. Reviews are post-hoc, not pre-run operational approval.'}

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        if self._stop.is_set():
            raise ValueError('Closed Chief monitor cannot restart')
        def work():
            while not self._stop.is_set():
                self.check_once()
                self._stop.wait(self.interval_seconds)
        self._thread = threading.Thread(target=work, daemon=True, name='atlasiq-chief-post-run-monitor')
        self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
