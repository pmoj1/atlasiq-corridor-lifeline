"""Read-only human-question projection; user statements never become source evidence."""
import hashlib
import json
import re

# Only explicit requests for operational facts become answer fields. Source,
# validation and provider defects remain system diagnostics.
SYSTEM = re.compile(r'evidence identifiers?|canonical|source (?:evidence|coverage|urls?|ids?|citations?)|citations?|(?:retrieval|observation) (?:time|timestamp)|model (?:request|answer)|\btokens?\b|allowance|audit report|outside the captured|historical model|stale|provider|no explicit answer', re.I)
MISSING = re.compile(r'not (?:supplied|specified|provided|selected|known)|no (?:shipment|operating|receiving|route|mine|cargo)|missing|unavailable inputs|provide .*inputs|select an explicit', re.I)


def _identity(issue):
    value = [issue.get('role'), issue.get('requirement_id'), issue.get('defect')]
    return hashlib.sha256(json.dumps(value, separators=(',', ':')).encode()).hexdigest()[:24]


def _question(reason):
    text = reason.lower()
    if 'axle' in text or ('route' in text and ('date' in text or 'supplied' in text)):
        return 'What route will the shipment use, when will it leave, and what are the loaded axle weights?'
    if 'mineral' in text or 'packaging' in text or 'export arrangement' in text:
        return 'What mineral are you shipping, how is it packaged, and what export arrangements are in place?'
    if 'terminal' in text or 'delivery window' in text or 'charge terms' in text:
        return 'Which port or terminal will receive it, what is the delivery window, and who pays additional charges?'
    if 'assessment' in text:
        return 'What operating details are available for this question? Include the site, relevant resource or shipment, and any known quantities or costs.'
    return 'Please provide the missing details: ' + reason


def projection(case):
    issues = (case.get('reviews') or [{}])[-1].get('issues', [])
    questions, gaps = {}, []
    # Keep saved questions visible for editing even after a later review changes.
    for row in case.get('human_answers') or (case.get('context') or {}).get('user_statements') or []:
        questions[row['question_id']] = {key: row.get(key) for key in ('question', 'reason', 'role', 'requirement_id')}
        questions[row['question_id']].update(id=row['question_id'], answer=row.get('answer', ''), unknown=row.get('unknown', False))
    for issue in issues:
        reason = str(issue.get('defect') or '')[:2000]
        identity = _identity(issue)
        if MISSING.search(reason) and not SYSTEM.search(reason):
            questions.setdefault(identity, {'id': identity, 'question': _question(reason), 'reason': reason,
                                           'requirement_id': issue.get('requirement_id'), 'role': issue.get('role'),
                                           'answer': '', 'unknown': False})
        else:
            gaps.append({'id': identity, 'role': issue.get('role'), 'reason': reason})
    roles = {q['role'] for q in questions.values() if q.get('role')}
    if questions and case.get('allow_paid') and any(t['role'] == 'sentinel' for t in case['tasks']):
        roles.add('sentinel')
    blocker = case.get('input_resume_blocker') or (resume_blocker(case, roles) if questions else None)
    return {'revision': case.get('input_revision', 0), 'questions': list(questions.values()), 'system_gaps': gaps,
            'resume_blocker': blocker,
            'notice': 'Answers are user-provided statements, not independently verified source evidence. Unknown details may leave the assessment incomplete.'}


def resume_blocker(case, roles):
    prepared = case.get('input_task_ids') or []
    reuse = (bool(prepared) and set(case.get('input_task_roles') or []) == set(roles)
             and all(any(t['id'] == identity and t['state'] == 'queued' for t in case['tasks']) for identity in prepared))
    if any(t.get('indeterminate') or t.get('pending') or t.get('state') == 'running' for t in case['tasks']):
        return 'An existing or interrupted task must be resolved before revised work can run.'
    if not reuse and case['cycle'] >= case['limits']['max_cycles']:
        return 'This investigation has reached its review-cycle limit. Answers are saved; create a new investigation to request further bounded work.'
    needed = len(set(roles) - {'auditor'}) + 1
    if not reuse and len(case['tasks']) + needed > case['limits']['max_tasks']:
        return 'This investigation has reached its task allowance. Answers are saved; no tasks were replayed.'
    if case['metrics']['active_elapsed_seconds'] >= case['limits']['max_elapsed_seconds']:
        return 'This investigation has reached its execution-time allowance. Answers are saved.'
    if 'sentinel' in roles and case.get('allow_paid') and (case.get('model_budget_blocked') or case['metrics']['model_requests'] > 0):
        return 'The previous model analysis cannot be reused for changed answers, and this case cannot start another model pair. Answers are saved; create a new investigation for further model analysis within the daily allowance.'
    return None
