"""Durable, bounded Chief of Staff supervision over explicitly injected tools.

The supervisor and scheduler are deterministic. Model authority/budgets stay in
AtlasIQ's existing model bridge. An interrupted external operation is never
silently replayed. Opening telemetry does not execute work.
"""
import copy
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
import threading
import time

ROLES = {
    'chief-of-staff': {'name': 'Chief of Staff', 'kind': 'deterministic', 'role': 'Quality supervisor'},
    'atlas-prime': {'name': 'Atlas Prime', 'kind': 'deterministic', 'role': 'Task coordinator'},
    'sentinel': {'name': 'Sentinel', 'kind': 'tool', 'role': 'Environmental evidence'},
    'vanguard': {'name': 'Vanguard', 'kind': 'tool', 'role': 'News and geopolitical context'},
    'navigator': {'name': 'Navigator', 'kind': 'tool', 'role': 'Transport and route evidence'},
    'supply': {'name': 'Supply', 'kind': 'tool', 'role': 'Resource continuity'},
    'quant': {'name': 'Quant', 'kind': 'tool', 'role': 'Financial calculations'},
    'oracle': {'name': 'Oracle', 'kind': 'tool', 'role': 'Forecast and scenario assessment'},
    'resolve': {'name': 'Resolve', 'kind': 'tool', 'role': 'Contingency comparison'},
    'auditor': {'name': 'Auditor', 'kind': 'tool', 'role': 'Independent evidence review'},
}
SPECIALISTS = tuple(role for role in ROLES if role not in ('chief-of-staff', 'atlas-prime'))
TERMINAL = {'completed', 'completed_with_limitations', 'failed', 'cancelled'}
ACTIVE = {'queued', 'running', 'revision_requested', 'under_review'}
TASK_DONE = {'completed', 'completed_with_limitations'}
DEFAULT_LIMITS = {'max_cycles': 3, 'max_tasks': 32, 'max_attempts_per_task': 2,
                  'max_repeated_failures': 2, 'max_elapsed_seconds': 300,
                  'max_wait_seconds': 180, 'max_model_requests': 4, 'max_tokens': 32000}
LIMIT_MAX = {'max_cycles': 8, 'max_tasks': 64, 'max_attempts_per_task': 4,
             'max_repeated_failures': 4, 'max_elapsed_seconds': 3600,
             'max_wait_seconds': 1800, 'max_model_requests': 4, 'max_tokens': 128000}


def now():
    return datetime.now(timezone.utc).isoformat()


def _date(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def _json(value):
    raw = json.dumps(value, allow_nan=False, separators=(',', ':'))
    if len(raw.encode()) > 1_000_000:
        raise ValueError('Chief of Staff record exceeds 1 MB')
    return raw


def _text(value, name, maximum=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f'{name} must be nonempty text up to {maximum} characters')
    return value.strip()


def _evidence_ids(value):
    if not isinstance(value, list) or len(value) > 512 or any(not isinstance(identity, str) or not identity or len(identity) > 512 for identity in value):
        raise ValueError('Evidence identifiers must be a bounded list of nonempty strings')
    return value


def _validate_output(value):
    if not isinstance(value, dict):
        raise ValueError('Specialist output must be an object')
    for key in ('evidence_ids', 'source_ids'):
        if key in value:
            _evidence_ids(value[key])
    for key in ('gaps', 'limitations'):
        if key in value and (not isinstance(value[key], list) or len(value[key]) > 100 or any(not isinstance(item, str) for item in value[key])):
            raise ValueError('Evidence gaps and limitations must be text lists')
    for key in ('answers', 'requirement_results', 'findings', 'issues', 'model_calls'):
        if key not in value:
            continue
        rows = value[key]
        if not isinstance(rows, list) or len(rows) > 200 or any(not isinstance(item, dict) for item in rows):
            raise ValueError('Specialist findings, review and receipt fields must be object lists')
        for item in rows:
            if 'evidence_ids' in item:
                _evidence_ids(item['evidence_ids'])
            if key == 'issues' and item.get('role') not in SPECIALISTS:
                raise ValueError('Review issues must target an implemented specialist role')
    _json(value)
    return value


class ChiefOfStaff:
    def __init__(self, service, executor=None, interval_seconds=1, lease_seconds=60):
        if type(interval_seconds) not in (int, float) or not 0 < interval_seconds <= 60:
            raise ValueError('Invalid Chief worker interval')
        if type(lease_seconds) not in (int, float) or not 1 <= lease_seconds <= 600:
            raise ValueError('Invalid Chief lease duration')
        self.service = service
        self.path = Path(service.store.path if hasattr(service, 'store') else service)
        self.executor = executor
        self.interval_seconds, self.lease_seconds = interval_seconds, lease_seconds
        self.owner = secrets.token_hex(16)
        self._stop = threading.Event()
        self._thread = None
        self._execution_lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript('CREATE TABLE IF NOT EXISTS chief_cases (id TEXT PRIMARY KEY,payload TEXT NOT NULL);'
                             'CREATE TABLE IF NOT EXISTS chief_events (id INTEGER PRIMARY KEY AUTOINCREMENT,case_id TEXT NOT NULL,payload TEXT NOT NULL);'
                             'CREATE INDEX IF NOT EXISTS chief_events_case ON chief_events(case_id,id);'
                             'CREATE TABLE IF NOT EXISTS chief_requests (request_key TEXT PRIMARY KEY,intent_hash TEXT NOT NULL,case_id TEXT NOT NULL);')
            db.execute('CREATE TABLE IF NOT EXISTS chief_input_requests (case_id TEXT NOT NULL,submission_id TEXT NOT NULL,intent_hash TEXT NOT NULL,PRIMARY KEY(case_id,submission_id))')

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

    def _load(self, db, case_id):
        row = db.execute('SELECT payload FROM chief_cases WHERE id=?', (case_id,)).fetchone()
        if not row:
            raise ValueError('Chief investigation not found')
        return json.loads(row[0])

    def _save(self, db, case):
        case['updated_at'] = now()
        db.execute('INSERT OR REPLACE INTO chief_cases VALUES (?,?)', (case['id'], _json(case)))

    def _event(self, db, case, event, actor, message, task=None, **metadata):
        value = {'event': event, 'stage': event, 'actor': actor, 'case_id': case['id'],
                 'at': now(), 'message': str(message)[:1500], **metadata}
        if task:
            value['task_id'], value['role'] = task['id'], task['role']
        cursor = db.execute('INSERT INTO chief_events(case_id,payload) VALUES (?,?)', (case['id'], _json(value)))
        return {'id': cursor.lastrowid, **value}

    def create(self, brief, roles=None, requirements=None, context=None, limits=None, allow_paid=False, idempotency_key=None):
        brief = _text(brief, 'Brief', 6000)
        if idempotency_key is not None and (not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key) <= 100 or idempotency_key != idempotency_key.strip()):
            raise ValueError('Idempotency key must contain 8 to 100 characters without surrounding whitespace')
        if type(allow_paid) is not bool:
            raise ValueError('allow_paid must be boolean')
        if roles is not None and not isinstance(roles, (list, tuple)):
            raise ValueError('Roles must be a list of specialist identifiers')
        selected = list(roles) if roles is not None else list(SPECIALISTS)
        if not selected or any(not isinstance(r, str) for r in selected) or len(selected) > len(SPECIALISTS) or len(set(selected)) != len(selected) or any(r not in SPECIALISTS for r in selected):
            raise ValueError('Choose distinct implemented specialist roles')
        # An independent review is always required, regardless of selected roles.
        selected = [r for r in selected if r != 'auditor'] + ['auditor']
        policy = copy.deepcopy(DEFAULT_LIMITS)
        if limits is not None:
            if not isinstance(limits, dict) or set(limits) - policy.keys():
                raise ValueError('Unknown Chief execution limit')
            for key, value in limits.items():
                if type(value) is not int or not 1 <= value <= LIMIT_MAX[key]:
                    raise ValueError('Invalid Chief execution limit')
                policy[key] = value
        if policy['max_tasks'] < len(selected):
            raise ValueError('Task allowance is smaller than the selected roster')
        reqs = requirements if requirements is not None else [
            {'id': role, 'question': f'Assess {ROLES[role]["role"].lower()} relevant to this brief.', 'role': role, 'requires_evidence': False}
            for role in selected]
        if not isinstance(reqs, list) or not 1 <= len(reqs) <= 32:
            raise ValueError('Provide 1 to 32 acceptance requirements')
        normalized = []
        for req in reqs:
            if not isinstance(req, dict) or set(req) - {'id', 'question', 'role', 'requires_evidence'}:
                raise ValueError('Invalid acceptance requirement')
            role = req.get('role')
            if role not in selected or type(req.get('requires_evidence', False)) is not bool:
                raise ValueError('Requirement must target a selected specialist')
            normalized.append({'id': _text(req.get('id'), 'Requirement ID', 64),
                               'question': _text(req.get('question'), 'Requirement question', 2000),
                               'role': role, 'requires_evidence': req.get('requires_evidence', False),
                               'status': 'pending', 'reason': 'No accepted output recorded.',
                               'requires_explicit_answer': requirements is not None})
        if len({r['id'] for r in normalized}) != len(normalized):
            raise ValueError('Requirement IDs must be unique')
        context = {} if context is None else copy.deepcopy(context)
        if not isinstance(context, dict):
            raise ValueError('Investigation context must be an object')
        if 'evidence_ids' in context:
            _evidence_ids(context['evidence_ids'])
        _json(context)
        case = {'id': secrets.token_hex(12), 'brief': brief, 'state': 'queued', 'created_at': now(),
                'updated_at': now(), 'cycle': 1, 'limits': policy, 'allow_paid': allow_paid,
                'context': context, 'requirements': normalized, 'tasks': [], 'reviews': [],
                'briefing': None, 'metrics': {'task_attempts': 0, 'model_requests': 0,
                                            'reported_tokens': 0, 'active_elapsed_seconds': 0},
                'supervisor': {'role': 'chief-of-staff', 'kind': 'deterministic'},
                'notice': 'Source-grounded tool workflow; no external operational action is executed.'}
        for role in selected:
            dependencies = [t['id'] for t in case['tasks']] if role == 'auditor' else []
            case['tasks'].append(self._task(case, role, dependencies))
        intent = {'brief': brief, 'roles': selected, 'requirements': normalized, 'limits': policy, 'allow_paid': allow_paid,
                  'scope': context.get('scope'),
                  # A generated default demo assessment is capture output, not
                  # caller intent. Explicit None means no saved ID was selected.
                  'assessment_id': context['requested_assessment_id'] if 'requested_assessment_id' in context else context.get('assessment_id') or (context['assessment'].get('assessment_id') if isinstance(context.get('assessment'), dict) else None),
                  'record_id': context.get('record_id')}
        intent_hash = hashlib.sha256(_json(intent).encode()).hexdigest()
        with self._db(True) as db:
            if idempotency_key is not None:
                existing = db.execute('SELECT intent_hash,case_id FROM chief_requests WHERE request_key=?', (idempotency_key,)).fetchone()
                if existing:
                    if existing[0] != intent_hash:
                        raise ValueError('Idempotency key is already bound to a different investigation intent')
                    return self.get(existing[1])
                db.execute('INSERT INTO chief_requests VALUES (?,?,?)', (idempotency_key, intent_hash, case['id']))
            active_count = db.execute("SELECT count(*) FROM chief_cases WHERE json_extract(payload,'$.state') IN ('queued','running','revision_requested','under_review')").fetchone()[0]
            if active_count >= 8:
                raise ValueError('Eight Chief investigations are already active; pause or finish one before adding more')
            self._save(db, case)
            self._event(db, case, 'investigation_created', 'chief-of-staff', 'Brief and acceptance requirements recorded.')
            self._event(db, case, 'plan_recorded', 'atlas-prime', 'Relevant specialist tasks and independent review scheduled.')
        return self.get(case['id'])

    def _task(self, case, role, dependencies=None, issue=None):
        reqs = [r for r in case['requirements'] if r['role'] == role]
        return {'id': secrets.token_hex(10), 'role': role,
                'objective': issue['defect'] if issue else f'{ROLES[role]["role"]}: {case["brief"]}',
                'acceptance_criteria': issue.get('expected_output') if issue else [r['question'] for r in reqs],
                'requirement_ids': [r['id'] for r in reqs], 'depends_on': dependencies or [],
                'state': 'queued', 'attempt': 0, 'revision': case['cycle'] - 1,
                'created_at': now(), 'started_at': None, 'finished_at': None,
                'lease_until': None, 'owner': None, 'output': None, 'error': None,
                'pending': False, 'polling': False, 'parent_review_id': issue.get('review_id') if issue else None}

    def list(self, limit=50):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Invalid investigation listing limit')
        with self._db() as db:
            rows = db.execute('SELECT payload FROM chief_cases ORDER BY rowid DESC LIMIT ?', (limit,)).fetchall()
        return {'items': [{key: c.get(key) for key in ('id', 'brief', 'state', 'created_at', 'updated_at', 'cycle', 'metrics', 'allow_paid')}
                          for c in (json.loads(row[0]) for row in rows)]}

    def get(self, case_id):
        with self._db() as db:
            case = self._load(db, case_id)
            rows = db.execute('SELECT id,payload FROM chief_events WHERE case_id=? ORDER BY id DESC LIMIT 200', (case_id,)).fetchall()
        case['events'] = [{'id': identity, **json.loads(payload)} for identity, payload in reversed(rows)]
        case['event_cursor'] = rows[0][0] if rows else 0
        return case

    def events(self, case_id, after=0, limit=200):
        if type(after) is not int or after < 0 or type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError('Invalid event cursor or limit')
        with self._db() as db:
            self._load(db, case_id)
            rows = db.execute('SELECT id,payload FROM chief_events WHERE case_id=? AND id>? ORDER BY id LIMIT ?',
                              (case_id, after, limit)).fetchall()
        return [{'id': identity, **json.loads(payload)} for identity, payload in rows]

    def control(self, case_id, action):
        if action not in ('pause', 'resume', 'cancel'):
            raise ValueError('Choose pause, resume or cancel')
        with self._db(True) as db:
            case = self._load(db, case_id)
            if case['state'] in TERMINAL:
                raise ValueError('A terminal investigation cannot be resumed or changed')
            if action == 'cancel':
                case['state'] = 'cancelled'
                for task in case['tasks']:
                    if task['state'] not in TASK_DONE:
                        task['state'], task['pending'], task['lease_until'] = 'cancelled', False, None
            elif action == 'pause':
                case['state'] = 'paused'
            else:
                if case.get('input_resume_blocker'):
                    raise ValueError(case['input_resume_blocker'])
                # Resume does not replay indeterminate external operations.
                if any(t.get('indeterminate') for t in case['tasks']):
                    raise ValueError('An interrupted external operation needs explicit evidence; automatic replay is blocked')
                if case['state'] not in ACTIVE:
                    active_count = db.execute("SELECT count(*) FROM chief_cases WHERE json_extract(payload,'$.state') IN ('queued','running','revision_requested','under_review')").fetchone()[0]
                    if active_count >= 8:
                        raise ValueError('Eight Chief investigations are already active; pause or finish one before resuming another')
                case['state'] = 'queued'
                for task in case['tasks']:
                    if case.get('input_task_ids') and task['id'] not in case['input_task_ids']:
                        continue
                    if task['state'] in ('waiting_for_evidence', 'needs_human_input', 'budget_blocked', 'blocked'):
                        task['state'] = 'waiting_for_evidence' if task.get('pending') else 'queued'
            self._save(db, case)
            self._event(db, case, action, 'chief-of-staff', f'Investigation {action} requested by the user.')
        return self.get(case_id)

    def provide_answers(self, case_id, answers, expected_revision, submission_id, resume=False):
        """Atomically save attributed answers and bounded targeted revisions.

        Retries bind to exact caller intent, including resume; a saved answer
        remains durable even when unchanged limits prevent further execution.
        """
        from .chief_inputs import projection, resume_blocker
        if type(expected_revision) is not int or expected_revision < 0 or type(resume) is not bool:
            raise ValueError('A valid answer revision and resume choice are required')
        _text(submission_id, 'Submission ID', 100)
        if len(submission_id) < 8:
            raise ValueError('Submission ID must contain 8 to 100 characters')
        if not isinstance(answers, list) or not 1 <= len(answers) <= 32:
            raise ValueError('Provide 1 to 32 answers')
        normalized = []
        for item in answers:
            if not isinstance(item, dict) or set(item) - {'question_id', 'answer', 'unknown'}:
                raise ValueError('Invalid answer fields')
            identity = _text(item.get('question_id'), 'Question ID', 64)
            unknown, answer = item.get('unknown', False), item.get('answer', '')
            if type(unknown) is not bool or not isinstance(answer, str) or len(answer) > 4000:
                raise ValueError('Invalid answer text or unknown choice')
            if (unknown and answer.strip()) or (not unknown and not answer.strip()):
                raise ValueError('Provide an answer or choose I do not know, not both')
            normalized.append({'question_id': identity, 'answer': answer.strip(), 'unknown': unknown})
        if len({a['question_id'] for a in normalized}) != len(normalized):
            raise ValueError('Each question may be answered once per submission')
        intent = hashlib.sha256(_json({'answers': normalized, 'revision': expected_revision, 'resume': resume}).encode()).hexdigest()
        with self._db(True) as db:
            case = self._load(db, case_id)
            prior = db.execute('SELECT intent_hash FROM chief_input_requests WHERE case_id=? AND submission_id=?', (case_id, submission_id)).fetchone()
            if prior:
                if prior[0] != intent:
                    raise ValueError('Submission ID is already bound to different answers')
                return self.get(case_id)
            if case['state'] in TERMINAL or case['state'] in ACTIVE:
                raise ValueError('Pause or wait for this investigation before answering; terminal cases cannot change')
            if expected_revision != case.get('input_revision', 0):
                raise ValueError('These answers changed elsewhere. Reload the investigation before saving')
            questions = {q['id']: q for q in projection(case)['questions']}
            if any(a['question_id'] not in questions for a in normalized):
                raise ValueError('Question does not belong to this investigation')
            previous = copy.deepcopy(case.get('human_answers') or case['context'].get('user_statements') or [])
            saved = {a['question_id']: a for a in previous}
            unchanged = all(item['question_id'] in saved and
                            all(item[key] == saved[item['question_id']].get(key) for key in ('answer', 'unknown'))
                            for item in normalized)
            if unchanged:
                if resume:
                    roles = {a['role'] for a in saved.values() if a.get('role') in SPECIALISTS}
                    if case.get('allow_paid') and any(t['role'] == 'sentinel' for t in case['tasks']):
                        roles.add('sentinel')
                    blocker = resume_blocker(case, roles)
                    if any(identity not in saved for identity in questions):
                        blocker = 'Some questions still need an answer or an explicit I do not know choice.'
                    active_count = db.execute("SELECT count(*) FROM chief_cases WHERE json_extract(payload,'$.state') IN ('queued','running','revision_requested','under_review')").fetchone()[0]
                    if active_count >= 8:
                        blocker = 'Eight investigations are active; answers remain saved. Finish or pause one before resuming.'
                    prepared = case.get('input_task_ids') or []
                    if not blocker and not (prepared and all(any(t['id'] == identity and t['state'] == 'queued' for t in case['tasks']) for identity in prepared)):
                        blocker = 'These answers have already been evaluated. Provide new information or start an explicit follow-up.'
                    case['input_resume_blocker'] = blocker
                    case['state'] = 'paused' if blocker else 'queued'
                    self._save(db, case)
                    self._event(db, case, 'resume' if not blocker else 'resume_blocked', 'human', blocker or 'Saved answers unchanged; existing prepared tasks resumed without another revision.')
                db.execute('INSERT INTO chief_input_requests VALUES (?,?,?)', (case_id, submission_id, intent))
                db.commit()
                return self.get(case_id)
            revision, at = expected_revision + 1, now()
            roles = set()
            for item in normalized:
                q = questions[item['question_id']]
                saved[item['question_id']] = {**item, **{k: q.get(k) for k in ('question', 'reason', 'requirement_id', 'role')},
                                             'revision': revision, 'at': at, 'actor': 'workspace_user', 'source': 'user_statement', 'verified': False}
                if q.get('role') in SPECIALISTS:
                    roles.add(q['role'])
            case.setdefault('human_answer_history', []).append({'revision': expected_revision, 'at': at, 'answers': previous})
            case['human_answers'], case['input_revision'] = list(saved.values()), revision
            case['context']['user_statements'] = copy.deepcopy(case['human_answers'])
            case['context']['input_revision'] = revision
            case['context']['review_origin'] = 'human_answers'
            roles.update(a['role'] for a in saved.values() if a.get('role') in SPECIALISTS)
            # A changed input must never inherit accepted semantic coverage from
            # a model run that did not see it. The existing bounded allowance is
            # retained and no old request is replayed.
            if case.get('allow_paid') and any(t['role'] == 'sentinel' for t in case['tasks']):
                roles.add('sentinel')
            for requirement in case['requirements']:
                if requirement['role'] in roles:
                    requirement.update(status='pending', reason='User answers changed; revised findings have not yet been accepted.')
            blocker = resume_blocker(case, roles)
            slot_blocker = ('Eight investigations are active. Answers are saved; finish or pause one before resuming.'
                            if resume and db.execute("SELECT count(*) FROM chief_cases WHERE json_extract(payload,'$.state') IN ('queued','running','revision_requested','under_review')").fetchone()[0] >= 8 else None)
            unanswered = [q for identity, q in questions.items() if identity not in saved]
            if unanswered:
                blocker = 'Some questions still need an answer or an explicit I do not know choice.'
            case['input_resume_blocker'] = blocker or slot_blocker
            case['state'] = 'paused'
            case['briefing'] = None
            if not blocker:
                # New task objects preserve original outputs and receipts. Only
                # roles affected by answers plus the independent Auditor rerun.
                issues = [{'role': role, 'defect': 'Review newly supplied user statements and remaining evidence gaps.',
                           'expected_output': 'Use the attributed case answers; do not treat them as verified source evidence.'} for role in roles]
                review = {'id': 'human-input-' + str(revision)}
                prepared = case.get('input_task_ids') or []
                reuse = (bool(prepared) and set(case.get('input_task_roles') or []) == roles
                         and all(any(t['id'] == identity and t['state'] == 'queued' for t in case['tasks']) for identity in prepared))
                if not reuse:
                    before = {t['id'] for t in case['tasks']}
                    self._schedule_revision(db, case, issues, review)
                    case['input_task_ids'] = [t['id'] for t in case['tasks'] if t['id'] not in before]
                    case['input_task_roles'] = sorted(roles)
                case['state'] = 'queued' if resume and not slot_blocker else 'paused'
                case.pop('blocker', None)
            self._save(db, case)
            self._event(db, case, 'answers_saved', 'human', 'User statements saved; ' + ('further work is blocked by the recorded limit or missing answer.' if blocker else 'affected tasks queued.' if resume else 'choose Resume to continue.'), input_revision=revision)
            db.execute('INSERT INTO chief_input_requests VALUES (?,?,?)', (case_id, submission_id, intent))
        return self.get(case_id)

    def followup(self, case_id, expected_revision, submission_id):
        """An explicit new bounded case, never a reset or replay of old work."""
        _text(submission_id, 'Submission ID', 100)
        if len(submission_id) < 8 or type(expected_revision) is not int:
            raise ValueError('A valid submission ID and saved-answer revision are required')
        case = self.get(case_id)
        if not case.get('human_answers') or expected_revision != case.get('input_revision', 0):
            raise ValueError('Save current answers and reload their revision before starting a follow-up')
        if case['state'] in ACTIVE:
            raise ValueError('Pause or finish the current investigation before starting its follow-up')
        context = copy.deepcopy(case['context'])
        context.update(origin_case_id=case_id, origin_input_revision=expected_revision,
                       review_origin='explicit_followup', user_statements=copy.deepcopy(case['human_answers']))
        requirements = [{k: req[k] for k in ('id', 'question', 'role', 'requires_evidence')} for req in case['requirements']]
        roles = list(dict.fromkeys(t['role'] for t in case['tasks']))
        key = 'answer-followup:' + hashlib.sha256((case_id + ':' + str(expected_revision) + ':' + submission_id).encode()).hexdigest()
        return self.create(case['brief'], roles=roles, requirements=requirements, context=context,
                           limits=case['limits'], allow_paid=case['allow_paid'], idempotency_key=key)

    def provide_input(self, case_id, context):
        if not isinstance(context, dict):
            raise ValueError('Additional context must be an object')
        if 'evidence_ids' in context:
            _evidence_ids(context['evidence_ids'])
        _json(context)
        with self._db(True) as db:
            case = self._load(db, case_id)
            if case['state'] in TERMINAL:
                raise ValueError('Cannot alter a terminal investigation')
            previous = copy.deepcopy(case['context'])
            updated = {**case['context'], **copy.deepcopy(context)}
            if 'evidence_ids' in context:
                updated['evidence_ids'] = list(dict.fromkeys((previous.get('evidence_ids') or []) + context['evidence_ids']))
            if updated != previous:
                case.setdefault('context_history', []).append({'at': now(), 'context': previous})
                case['context'] = updated
                if case['reviews'] and case['state'] in ('waiting_for_evidence', 'needs_human_input', 'budget_blocked', 'paused'):
                    issues = case['reviews'][-1]['issues']
                    if issues and not any(t.get('indeterminate') for t in case['tasks']):
                        self._schedule_revision(db, case, issues, case['reviews'][-1])
                        if case['state'] == 'revision_requested':
                            case['state'] = 'paused'
            self._save(db, case)
            self._event(db, case, 'input_supplied', 'human', 'Additional investigation context recorded; use Resume to continue. Prior evidence remains in context history.')
        return self.get(case_id)

    def _recover(self, db, case):
        changed = False
        for task in case['tasks']:
            if task['state'] != 'running' or not task.get('lease_until') or _date(task['lease_until']) > _date(now()):
                continue
            changed = True
            task['owner'], task['lease_until'] = None, None
            # Conservatively classify every started injected execution as an
            # external uncertainty. Its callback may have crossed a paid boundary.
            task['state'], task['indeterminate'], task['pending'] = 'blocked', True, False
            task['error'] = 'Worker lease expired after execution began. Outcome is indeterminate; automatic replay is blocked.'
            case['state'] = 'waiting_for_evidence'
            self._event(db, case, 'execution_indeterminate', 'chief-of-staff', task['error'], task)
        return changed

    def _claim(self, requested):
        with self._db(True) as db:
            if requested:
                cases = [self._load(db, requested)]
            else:
                cases = [json.loads(r[0]) for r in db.execute("SELECT payload FROM chief_cases WHERE json_extract(payload,'$.state') IN ('queued','running','revision_requested','under_review') ORDER BY rowid LIMIT 100").fetchall()]
            for case in cases:
                if self._recover(db, case):
                    self._save(db, case)
                if case['state'] not in ACTIVE:
                    continue
                if any(t['state'] == 'running' for t in case['tasks']):
                    continue
                if case['metrics']['active_elapsed_seconds'] >= case['limits']['max_elapsed_seconds']:
                    self._block(db, case, 'failed', 'Execution-time allowance exhausted.'); continue
                if case['state'] == 'under_review':
                    self._review(db, case); self._save(db, case); return {'reviewed': case['id']}
                settled = TASK_DONE | {'failed', 'budget_blocked', 'waiting_for_evidence', 'needs_human_input', 'blocked'}
                done = {t['id'] for t in case['tasks'] if t['state'] in settled and not t.get('pending')}
                ready = [t for t in case['tasks'] if t['state'] == 'queued' and set(t['depends_on']) <= done]
                pending = [t for t in case['tasks'] if t.get('pending') and t['state'] == 'waiting_for_evidence'
                           and (not t.get('next_poll_at') or _date(t['next_poll_at']) <= _date(now()))]
                task = ready[0] if ready else pending[0] if pending else None
                if not task:
                    if all(t['id'] in done for t in case['tasks']):
                        case['state'] = 'under_review'
                        self._event(db, case, 'review_started', 'chief-of-staff', 'All scheduled outputs are ready for acceptance review.')
                        self._save(db, case)
                        return {'reviewed': case['id']}
                    if any(t.get('pending') for t in case['tasks']):
                        continue
                    self._block(db, case, 'waiting_for_evidence', 'No executable task remains; inspect outstanding dependencies and evidence gaps.')
                    continue
                polling = task.get('pending') is True
                if polling and (_date(now()) - _date(task['started_at'])).total_seconds() > case['limits']['max_wait_seconds']:
                    task['pending'] = False
                    task['state'] = 'waiting_for_evidence'
                    self._block(db, case, 'waiting_for_evidence', 'External investigation did not finish within the wait allowance; no new request was made.', task)
                    continue
                if not polling and task['attempt'] >= case['limits']['max_attempts_per_task']:
                    self._block(db, case, 'failed', 'Task attempt allowance exhausted.', task); continue
                if self.executor is None:
                    self._block(db, case, 'failed', 'No specialist executor is connected.', task); continue
                task['polling'] = polling
                if not polling:
                    task['attempt'] += 1
                    case['metrics']['task_attempts'] += 1
                    task['started_at'] = now()
                task['state'], task['owner'] = 'running', self.owner
                task['lease_until'] = (_date(now()) + timedelta(seconds=self.lease_seconds)).isoformat()
                case['state'] = 'running'
                self._event(db, case, 'task_polled' if polling else 'task_started', task['role'],
                            'Checking the same external execution; no new model request.' if polling else task['objective'], task)
                self._save(db, case)
                return {'case': copy.deepcopy(case), 'task': copy.deepcopy(task)}
        return None

    def _block(self, db, case, state, message, task=None):
        case['state'], case['blocker'] = state, message
        if task and task['state'] == 'running':
            task['state'] = state
        self._build_briefing(case, message)
        self._event(db, case, 'blocked', 'chief-of-staff', message, task, status=state)
        self._save(db, case)

    def _alive(self, case_id, task_id):
        with self._db() as db:
            case = self._load(db, case_id)
        task = next((t for t in case['tasks'] if t['id'] == task_id), None)
        return case['state'] == 'running' and task and task['owner'] == self.owner and task['state'] == 'running'

    def _heartbeat(self, case_id, task_id, finished):
        while not finished.wait(max(.2, self.lease_seconds / 3)):
            try:
                with self._db(True) as db:
                    case = self._load(db, case_id)
                    task = next(t for t in case['tasks'] if t['id'] == task_id)
                    if task['owner'] != self.owner or task['state'] != 'running' or case['state'] == 'cancelled':
                        return
                    task['lease_until'] = (_date(now()) + timedelta(seconds=self.lease_seconds)).isoformat()
                    self._save(db, case)
            except (sqlite3.Error, ValueError):
                return  # Durable lease expiry is conservatively non-replayable.

    def _emit(self, case_id, task_id, event, message, **metadata):
        if event not in ('tool_started', 'tool_completed', 'model_started', 'model_completed', 'evidence_checked'):
            raise ValueError('Unsupported executor event')
        # Never permit arbitrary credentials/outputs to leak through telemetry.
        allowed = {key: value for key, value in metadata.items() if key in ('tool', 'source_ids', 'external_run_id', 'status')}
        with self._db(True) as db:
            case = self._load(db, case_id)
            task = next(t for t in case['tasks'] if t['id'] == task_id)
            if task['owner'] != self.owner or task['state'] != 'running' or case['state'] == 'cancelled':
                return
            self._event(db, case, event, task['role'], message, task, **allowed)

    def step(self, case_id=None):
        if not self._execution_lock.acquire(blocking=False):
            return None
        try:
            claimed = self._claim(case_id)
            if not claimed or 'reviewed' in claimed:
                return self.get(claimed['reviewed']) if claimed else None
            case, task = claimed['case'], claimed['task']
            stop_heartbeat = threading.Event()
            heartbeat = threading.Thread(target=self._heartbeat, args=(case['id'], task['id'], stop_heartbeat), daemon=True)
            heartbeat.start()
            started = time.monotonic()
            context = {'case_id': case['id'], 'brief': case['brief'], 'allow_paid': case['allow_paid'],
                       'context': copy.deepcopy(case['context']), 'requirements': copy.deepcopy(case['requirements']),
                       'limits': copy.deepcopy(case['limits']), 'metrics': copy.deepcopy(case['metrics']),
                       'model_budget_blocked': case.get('model_budget_blocked', False),
                       'task_results': {t['role']: copy.deepcopy(t['output']) for t in case['tasks'] if t['output']},
                       'review_issues': [copy.deepcopy(i) for r in case['reviews'] for i in r['issues']],
                       'is_cancelled': lambda: not self._alive(case['id'], task['id']),
                       'emit': lambda event, message, **meta: self._emit(case['id'], task['id'], event, message, **meta)}
            result_box = {}
            execution_finished = threading.Event()
            remaining = max(0, case['limits']['max_elapsed_seconds'] - case['metrics']['active_elapsed_seconds'])
            context['deadline_at'] = (_date(now()) + timedelta(seconds=remaining)).isoformat()
            def execute():
                try:
                    value = self.executor(task['role'], copy.deepcopy(task), context)
                    _validate_output(value)
                    result_box['output'] = value
                except Exception:
                    result_box['output'] = {'status': 'failed', 'summary': 'Specialist execution failed. No successful result is assumed.',
                                            'error_code': 'executor_error', 'retryable': False}
                finally:
                    execution_finished.set()
            threading.Thread(target=execute, daemon=True, name='atlasiq-specialist-operation').start()
            execution_finished.wait(remaining)
            if execution_finished.is_set():
                output = result_box['output']
            else:
                output = {'status': 'failed', 'summary': 'Execution-time allowance exhausted during an operation. Outcome is indeterminate; automatic replay is blocked.',
                          'error_code': 'time_budget', 'indeterminate': True, 'retryable': False}
            stop_heartbeat.set()
            heartbeat.join(timeout=1)
            return self._finish(case['id'], task['id'], output, time.monotonic() - started)
        finally:
            self._execution_lock.release()

    run_once = step

    def _finish(self, case_id, task_id, output, elapsed):
        with self._db(True) as db:
            case = self._load(db, case_id)
            task = next(t for t in case['tasks'] if t['id'] == task_id)
            if task['owner'] != self.owner or task['state'] != 'running':
                return self.get(case_id)
            task['owner'], task['lease_until'] = None, None
            case['metrics']['active_elapsed_seconds'] += round(elapsed, 6)
            status = output.get('status', 'completed')
            if status not in ('completed', 'completed_with_limitations', 'waiting_for_evidence', 'needs_human_input', 'budget_blocked', 'failed'):
                status = 'failed'
                output = {'status': 'failed', 'summary': 'Executor returned an unsupported state.', 'retryable': False}
            if not isinstance(output.get('summary'), str) or not output['summary'].strip():
                output = {'status': 'failed', 'summary': 'Executor returned no usable summary.', 'retryable': False}
                status = 'failed'
            task['output'] = copy.deepcopy(output)
            task['state'] = status
            task['pending'] = status == 'waiting_for_evidence' and output.get('pending') is True
            if task['pending']:
                external_id = output.get('external_run_id')
                if not isinstance(external_id, str) or not external_id:
                    task['pending'] = False
                    task['state'] = status = 'failed'
                    output['summary'] = 'Pending operation has no durable external execution identifier.'
                else:
                    delay = output.get('next_poll_seconds', 2)
                    delay = delay if type(delay) in (int, float) and 1 <= delay <= 60 else 2
                    task['next_poll_at'] = (_date(now()) + timedelta(seconds=delay)).isoformat()
            if not task['pending']:
                task['finished_at'] = now()
            calls = output.get('model_calls', [])
            if isinstance(calls, list):
                receipt_ids = case['metrics'].setdefault('receipt_ids', [])
                unique_calls = {c['response_id']: c for c in calls if isinstance(c, dict) and isinstance(c.get('response_id'), str)}
                fresh_calls = [c for identity, c in unique_calls.items() if identity not in receipt_ids]
                case['metrics']['model_requests'] += len(fresh_calls)
                for call in fresh_calls:
                    receipt_ids.append(call['response_id'])
                    usage = call.get('usage', {}) if isinstance(call, dict) else {}
                    tokens = usage.get('total_tokens') if isinstance(usage, dict) else None
                    if type(tokens) is int and tokens >= 0:
                        case['metrics']['reported_tokens'] += tokens
            self._event(db, case, 'task_waiting' if task['pending'] else 'task_completed' if status in TASK_DONE else 'task_blocked',
                        task['role'], output['summary'], task, status=status)
            if output.get('indeterminate') is True:
                task['indeterminate'] = True
                task['state'] = 'blocked'
                self._block(db, case, 'failed', output['summary'], task)
            elif case['state'] == 'paused':
                self._save(db, case)
            elif status in TASK_DONE or task['pending'] or status in ('budget_blocked', 'waiting_for_evidence', 'needs_human_input'):
                case['state'] = 'running'
                self._save(db, case)
            elif status == 'failed' and output.get('retryable') is True and task['attempt'] < case['limits']['max_attempts_per_task']:
                fingerprint = hashlib.sha256(_json({'role': task['role'], 'error': output.get('error_code'), 'summary': output['summary']}).encode()).hexdigest()
                failure_counts = case.setdefault('failure_counts', {})
                failures = failure_counts.get(fingerprint, 0) + 1
                failure_counts[fingerprint] = failures
                task['failure_fingerprint'] = fingerprint
                if failures >= case['limits']['max_repeated_failures']:
                    self._block(db, case, 'failed', 'Repeated identical specialist failure; automatic retry stopped.', task)
                else:
                    task['state'] = 'queued'
                    self._event(db, case, 'retry_scheduled', 'atlas-prime', 'A bounded retry of a replay-safe failed tool was scheduled.', task)
                    self._save(db, case)
            else:
                # A failed independent specialist does not suppress other safe
                # deterministic work; Chief review reports the resulting gap.
                case['state'] = 'running'
                self._save(db, case)
            if case['metrics']['model_requests'] > case['limits']['max_model_requests'] or case['metrics']['reported_tokens'] > case['limits']['max_tokens']:
                case['model_budget_blocked'] = True
                self._event(db, case, 'model_budget_blocked', 'chief-of-staff', 'Reported model allowance exceeded; further model requests are blocked while deterministic work may continue.')
                self._save(db, case)
        return self.get(case_id)

    def _review(self, db, case):
        latest = {t['role']: t for t in case['tasks'] if t.get('output') and not t.get('pending')}
        issues = []
        if case.get('model_budget_blocked'):
            issues.append({'role': 'sentinel', 'defect': 'Reported model request or token allowance exceeded.',
                           'expected_output': 'Review the recorded usage and explicitly configure a new bounded investigation if needed.', 'correctable': False})
        for req in case['requirements']:
            task = latest.get(req['role'])
            out = task['output'] if task else {}
            answer_rows = out.get('answers') or out.get('requirement_results') or []
            explicit = next((r for r in answer_rows if isinstance(r, dict) and (r.get('requirement_id') or r.get('id')) == req['id']), None)
            gaps = out.get('gaps') or []
            if task and task['state'] not in TASK_DONE:
                req['status'], req['reason'] = 'blocked', out.get('summary', 'Specialist did not complete this requirement.')
            elif explicit and explicit.get('status') in ('answered', 'partially_answered', 'blocked') and isinstance(explicit.get('answer', explicit.get('reason')), str) and explicit.get('answer', explicit.get('reason')).strip():
                req['status'], req['reason'] = explicit['status'], str(explicit.get('answer', explicit.get('reason')))[:2000]
            elif req.get('requires_explicit_answer'):
                req['status'], req['reason'] = 'blocked', 'No explicit answer was returned for this acceptance question.'
            elif not task:
                req['status'], req['reason'] = 'blocked', 'No completed specialist task.'
            elif gaps or task['state'] == 'completed_with_limitations':
                req['status'], req['reason'] = 'partially_answered', '; '.join(map(str, gaps))[:2000] or out['summary']
            else:
                req['status'], req['reason'] = 'answered', out.get('summary', '')[:2000]
            evidence = explicit['evidence_ids'] if explicit is not None and 'evidence_ids' in explicit else out.get('evidence_ids') or out.get('source_ids') or []
            if req['requires_evidence'] and (not isinstance(evidence, list) or not any(isinstance(x, str) and x for x in evidence)):
                req['status'], req['reason'] = 'blocked', 'Acceptance requires source evidence identifiers; none were returned.'
            if req['status'] != 'answered':
                issues.append({'role': req['role'], 'requirement_id': req['id'], 'defect': req['reason'],
                               'expected_output': req['question'], 'correctable': out.get('retryable', False) is True})
        allowed_ids = set(case.get('context', {}).get('evidence_ids') or [])
        for role, task in latest.items():
            out = task.get('output') or {}
            cited = list(out.get('evidence_ids') or out.get('source_ids') or [])
            for answer in out.get('answers') or out.get('requirement_results') or []:
                if isinstance(answer, dict):
                    cited.extend(answer.get('evidence_ids') or [])
            for finding in out.get('findings') or []:
                if isinstance(finding, dict):
                    cited.extend(finding.get('evidence_ids') or [])
            unknown = [identity for identity in cited if not isinstance(identity, str) or identity not in allowed_ids]
            if unknown:
                defect = 'Output references evidence identifiers outside the captured investigation evidence.'
                issues.append({'role': role, 'defect': defect,
                               'expected_output': 'Use only canonical evidence IDs from the recorded investigation context.',
                               'correctable': True})
                for req in case['requirements']:
                    if req['role'] == role:
                        req['status'], req['reason'] = 'blocked', defect
        auditor = (latest.get('auditor') or {}).get('output') or {}
        if not auditor or (latest.get('auditor') or {}).get('state') not in TASK_DONE or 'issues' not in auditor:
            issues.append({'role': 'auditor', 'defect': 'No explicit completed independent audit report was returned.',
                           'expected_output': 'Return an explicit issues list after reviewing all specialist outputs.',
                           'correctable': auditor.get('retryable', False) is True})
        for issue in auditor.get('issues', []):
            if not isinstance(issue, dict) or issue.get('role') not in SPECIALISTS:
                continue
            issue = {'role': issue['role'], 'defect': str(issue.get('defect', 'Auditor identified an unresolved issue.'))[:2000],
                     'expected_output': issue.get('expected_output', 'Resolve the recorded Auditor defect with source-linked findings.'),
                     'correctable': issue.get('correctable', True) is True,
                     'requirement_id': issue.get('requirement_id')}
            issues.append(issue)
            for req in case['requirements']:
                if req['role'] == issue['role'] and (not issue['requirement_id'] or req['id'] == issue['requirement_id']):
                    req['status'], req['reason'] = 'blocked', issue['defect']
        defect_counts = case.setdefault('review_defect_counts', {})
        for issue in issues:
            fingerprint = hashlib.sha256(_json({'role': issue['role'], 'defect': issue['defect'], 'requirement_id': issue.get('requirement_id')}).encode()).hexdigest()
            defect_counts[fingerprint] = defect_counts.get(fingerprint, 0) + 1
            if defect_counts[fingerprint] >= case['limits']['max_repeated_failures']:
                issue['correctable'] = False
                issue['stop_reason'] = 'Repeated identical defect reached the configured limit.'
        review = {'id': secrets.token_hex(8), 'cycle': case['cycle'], 'at': now(), 'actor': 'chief-of-staff',
                  'status': 'passed' if not issues else 'revision_required', 'issues': issues}
        case['reviews'].append(review)
        if not issues:
            case['state'] = 'completed_with_limitations' if any(t['output'].get('limitations') for t in latest.values()) else 'completed'
            case['finished_at'] = now()
            self._build_briefing(case, 'All recorded acceptance requirements passed deterministic Chief of Staff review.')
            self._event(db, case, 'completed', 'chief-of-staff', 'Acceptance review passed; detailed briefing and evidence are ready for human review.')
            return
        correctable = [i for i in issues if i['correctable']]
        if not correctable:
            state = 'budget_blocked' if case.get('model_budget_blocked') or any(t['state'] == 'budget_blocked' for t in case['tasks']) else 'needs_human_input' if any(t['state'] == 'needs_human_input' for t in case['tasks']) else 'waiting_for_evidence'
            self._block(db, case, state, 'Specific acceptance gaps remain; no meaningful automatic correction is available.')
            return
        self._schedule_revision(db, case, correctable, review)

    def _schedule_revision(self, db, case, correctable, review):
        if case['cycle'] >= case['limits']['max_cycles']:
            self._block(db, case, 'waiting_for_evidence', 'Review-cycle allowance exhausted; unresolved defects remain visible.')
            return
        roles = list(dict.fromkeys(i['role'] for i in correctable if i['role'] != 'auditor'))
        if not roles:
            roles = ['auditor']
        needed = len(roles) + (0 if roles == ['auditor'] else 1)
        if len(case['tasks']) + needed > case['limits']['max_tasks']:
            self._block(db, case, 'failed', 'Task allowance exhausted before another correction cycle.')
            return
        case['cycle'] += 1
        revised = []
        for role in roles:
            defects = [i for i in correctable if i['role'] == role]
            issue = {'defect': '; '.join(i['defect'] for i in defects),
                     'expected_output': [i['expected_output'] for i in defects], 'review_id': review['id']}
            task = self._task(case, role, issue=issue)
            case['tasks'].append(task); revised.append(task['id'])
            self._event(db, case, 'revision_requested', 'chief-of-staff', issue['defect'], task, expected_output=issue['expected_output'])
        if roles != ['auditor']:
            case['tasks'].append(self._task(case, 'auditor', revised, {'defect': 'Independently recheck revised specialist findings.', 'expected_output': 'Report remaining defects or explicit acceptance.', 'review_id': review['id']}))
        case['state'] = 'revision_requested'
        self._event(db, case, 'review_completed', 'chief-of-staff', 'Targeted correction tasks assigned; original findings and review history retained.')

    def _build_briefing(self, case, reason):
        latest = {t['role']: t for t in case['tasks'] if t.get('output')}
        answers = copy.deepcopy(case['requirements'])
        for answer in answers:
            if answer['status'] == 'pending':
                answer['status'], answer['reason'] = 'blocked', 'No accepted answer yet. ' + reason
        case['briefing'] = {
            'executive_finding': reason, 'brief': case['brief'], 'state': case['state'],
            'answers': answers, 'specialists': {role: t['output'] for role, t in latest.items()},
            'review_cycles': case['cycle'],
            'unresolved_gaps': [{'requirement_id': r['id'], 'reason': r['reason']} for r in answers if r['status'] != 'answered'],
            'audit_issues': copy.deepcopy(case['reviews'][-1]['issues']) if case['reviews'] else [],
            'limitations': [str(value) for t in latest.values() for value in t['output'].get('limitations', [])],
            'human_review_required': True,
            'notice': 'Source context and scenario assumptions retain their own limitations. No supplier order, payment or external operational action was executed.'}

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        if self._stop.is_set():
            raise ValueError('Closed Chief worker cannot restart')
        def work():
            while not self._stop.is_set():
                try:
                    self.step()
                except (sqlite3.Error, ValueError):
                    pass  # Existing claims remain durable and cannot be replayed silently.
                self._stop.wait(self.interval_seconds)
        self._thread = threading.Thread(target=work, daemon=True, name='atlasiq-chief-of-staff')
        self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
