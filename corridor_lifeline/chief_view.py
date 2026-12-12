"""Cached Chief projections; reading the Office never starts an executor."""
import copy
import json
from datetime import datetime, timezone
from .chief_of_staff import ROLES, ACTIVE


def public_case(case):
    result = copy.deepcopy({key: value for key, value in case.items() if key not in ('context', 'context_history')})
    result['context_history'] = [{'at': version.get('at'), 'captured_at': version.get('context', {}).get('captured_at'),
                                  'evidence_count': len(version.get('context', {}).get('evidence_ids', []))}
                                 for version in case.get('context_history', [])]
    context = case.get('context') or {}
    result['context'] = {key: context.get(key) for key in ('scope', 'geography', 'captured_at', 'notice')}
    assessment = context.get('assessment') or {}
    result['context'].update(assessment_id=assessment.get('assessment_id'), evidence_count=len(context.get('evidence_ids') or []))
    result['context'].update(origin_case_id=context.get('origin_case_id'), origin_input_revision=context.get('origin_input_revision'))
    from .chief_inputs import projection as input_projection
    result['human_input'] = input_projection(case)
    from .live_feed_evidence import url
    snapshot = context.get('snapshot') or {}
    rows = list((snapshot.get('feed_context') or {}).get('records') or []) + list((snapshot.get('source_context') or {}).get('evidence') or [])
    seen, sources = set(), []
    fields = ('id', 'name', 'title', 'source', 'status', 'observed_at', 'retrieved_at', 'valid_at', 'event_date', 'ingested_at', 'model_run_at', 'temporal_state', 'layer')
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('id'), str) or row['id'] in seen:
            continue
        seen.add(row['id'])
        record = {key: row[key][:2000] for key in fields if isinstance(row.get(key), str)}
        record['source_url'] = url(row.get('source_url') or row.get('url') or row.get('event_url'))
        sources.append(record)
        if len(sources) >= 64:
            break
    result['source_records'] = sources
    result['sources'] = sources
    result['source_records_notice'] = 'Up to 64 records from this case capture; retrieval time is not event time. Full recorded evidence remains in provenance.'
    result['brief_coverage'] = {'mode': 'bounded_source_and_scenario_review',
                               'notice': 'Completion refers to the listed acceptance questions. Unrestricted research coverage of the free-text brief is not established.'}
    latest_sentinel = next((task for task in reversed(case.get('tasks', [])) if task.get('role') == 'sentinel'), {})
    semantic = ((latest_sentinel.get('output') or {}).get('artifacts') or {}).get('chief_review')
    if semantic and (semantic.get('brief_answer', {}).get('question') != case.get('brief')
                     or context.get('review_origin') == 'human_requested_followup'
                     or (context.get('review_origin') == 'human_answers' and
                         ((latest_sentinel.get('output') or {}).get('artifacts') or {}).get('input_revision') != context.get('input_revision'))):
        semantic = None
    if semantic:
        result['brief_coverage'] = {'mode': 'model_assisted_evidence_bound_review',
                                   'original_question_status': semantic['brief_answer'].get('status'),
                                   'notice': 'The Chief and model Auditor reviewed the original brief against a bounded captured evidence set. Omitted sources, unavailable inputs and operational verification remain explicit limitations.'}
    if result.get('briefing'):
        limits = result['briefing'].setdefault('limitations', [])
        notice = result['brief_coverage']['notice']
        if notice not in limits:
            limits.append(notice)
    return result


def projection(service):
    # Read only an existing engine. The runtime starts it explicitly; creation
    # tests and telemetry must not lazily mutate a ledger or schedule work.
    engine = getattr(service, '__dict__', {}).get('_chief')
    roles = [{'id': key, **value, 'supported': True, 'execution_kind': value['kind'],
              'status': 'idle', 'detail': 'Implemented executor; no active assignment.'} for key, value in ROLES.items()]
    if engine is None:
        return {'cases': [], 'roles': roles, 'events': [], 'worker': {'state': 'not_started', 'alive': False}}
    listing = engine.list(30)
    events, active = [], []
    # Historical volume cannot hide an older executing investigation.
    with engine._db() as db:
        rows = db.execute("SELECT payload FROM chief_cases WHERE json_extract(payload,'$.state') IN ('queued','running','revision_requested','under_review','paused') ORDER BY rowid LIMIT 64").fetchall()
    active = [json.loads(row[0]) for row in rows]
    listed = {c['id'] for c in listing['items']}
    listing['items'] = [{k: c.get(k) for k in ('id', 'brief', 'state', 'created_at', 'updated_at', 'cycle', 'metrics', 'allow_paid')} for c in active if c['id'] not in listed] + listing['items']
    # Read the event ledger directly so an older paused case cannot hide a
    # newly completed case's handoff. The frontend baselines history and marks
    # new completed events as recorded handoffs, never current execution.
    with engine._db() as db:
        recent = db.execute('SELECT id,payload FROM chief_events ORDER BY id DESC LIMIT 100').fetchall()
    events = [{'id': row[0], **json.loads(row[1])} for row in recent]
    def leased(task):
        try:
            until = datetime.fromisoformat(task['lease_until'].replace('Z', '+00:00'))
            return bool(task.get('owner') and until.tzinfo and until > datetime.now(timezone.utc))
        except (ValueError, TypeError, KeyError, AttributeError):
            return False
    for row in roles:
        if row['id'] == 'chief-of-staff':
            review = next((case for case in active if case['state'] == 'under_review'), None)
            if review:
                row.update(status='under_review', detail='Review phase: checking specialist answers against the acceptance requirements.',
                           case_id=review['id'], task_state='under_review', execution_kind='deterministic')
            continue
        matches = [(case, task) for case in active for task in case['tasks'] if task['role'] == row['id']]
        if row['id'] == 'atlas-prime':
            running = next(((case, task) for case in active for task in case['tasks'] if task['state'] == 'running' and leased(task) and case['state'] != 'paused'), None)
        else:
            running = next(((case, task) for case, task in matches if task['state'] == 'running' and leased(task) and case['state'] != 'paused'), None)
        if running:
            case, task = running
            row.update(status='working', detail=task['objective'], activity='Executing ' + task['role'] + ' task',
                       case_id=case['id'], task_id=task['id'], task_state=task['state'], execution_kind=(task.get('output') or {}).get('execution_kind', 'deterministic'))
        elif matches:
            case, task = matches[-1]
            state = 'unknown' if task['state'] == 'running' else task['state']
            row.update(status='paused' if case['state'] == 'paused' else state if state not in ('completed', 'completed_with_limitations') else 'idle',
                       detail=(task.get('output') or {}).get('summary') or task['objective'], case_id=case['id'], task_id=task['id'], task_state=task['state'])
    events.sort(key=lambda event: event['id'])
    thread = engine._thread
    alive = bool(thread and thread.is_alive())
    monitor = getattr(service, '__dict__', {}).get('_chief_monitor')
    return {'cases': listing['items'], 'roles': roles, 'events': events[-100:],
            'automatic_review': monitor.status() if monitor is not None else {'state': 'not_started'},
            'worker': {'state': 'running' if alive else 'stopped', 'alive': alive,
                       'scope': 'Durable deterministic supervision and specialist tools; paid reasoning uses the existing shared model service.'}}
