"""Permission-bounded specialist tools over captured AtlasIQ evidence.

All specialists have executable tools; this does not make each tool a model.
Only the existing shared LiveAgents manager can issue paid requests.
"""
import copy
from datetime import datetime, timezone
import hashlib
import json
from . import mining
from .live_feed_evidence import url

TOOLS = {
    'sentinel': ('read_environmental_evidence', ('floods', 'fires', 'cyclones', 'events', 'weather')),
    'vanguard': ('read_news_context', ('news',)),
    'navigator': ('read_transport_evidence', ('roads', 'aircraft')),
    'supply': ('calculate_resource_continuity', ()),
    'quant': ('calculate_financial_exposure', ()),
    'oracle': ('assess_forecasts_and_sensitivity', ('weather',)),
    'resolve': ('compare_contingencies', ()),
    'auditor': ('audit_evidence_and_calculations', ()),
}
QUESTIONS = {
    'sentinel': 'Which environmental records are available, when do they apply, and what remains unknown?',
    'vanguard': 'Which news metadata is available and what can it establish within its source limitations?',
    'navigator': 'Which transport reports are available and which operating conditions remain unverified?',
    'supply': 'What do the selected inventory and delivery assumptions imply for resource continuity?',
    'quant': 'What is the reproducible scenario financial exposure and its stated cost basis?',
    'oracle': 'What do the available point forecasts and bounded sensitivity scenarios show?',
    'resolve': 'Which scenario contingencies are available, with what costs and verification requirements?',
    'auditor': 'Do the specialist outputs cite captured evidence and reproduce the authoritative calculations?',
}


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def _assessment_id(assessment):
    return 'assessment:' + str(assessment['assessment_id'])


def _duration(value):
    if value is None:
        return 'not reached within the scenario horizon'
    return format(value, ',.2f').rstrip('0').rstrip('.') + ' hours'


def capture_context(service, scope='global', assessment_id=None, record_id=None, brief=''):
    """Capture actual cached evidence on an explicit investigation write only."""
    if scope not in ('global', 'mine'):
        raise ValueError('Choose global or synthetic mine scope')
    snapshot = service.live_agents.snapshot(record_id)
    assessment = None
    if scope == 'mine':
        assessment = service.store.load(assessment_id) if assessment_id else service.store.save(mining.demo_scenario())
    elif assessment_id:
        raise ValueError('An assessment requires synthetic mine scope')
    records = snapshot.get('feed_context', {}).get('records', [])
    geography = 'global'
    lower = brief.lower()
    if scope == 'global' and any(term in lower for term in ('australia', 'perth', 'pilbara', 'western australian', 'western australia')):
        geography = 'australia'
        retained = []
        for record in records:
            geom = record.get('geometry') or {}
            point = geom.get('coordinates') if geom.get('type') == 'Point' else None
            bounds = geom.get('bbox')
            inside = bool(isinstance(point, list) and len(point) >= 2 and 110 <= point[0] <= 156 and -45 <= point[1] <= -9)
            intersects = bool(isinstance(bounds, list) and len(bounds) == 4 and bounds[0] <= 156 and bounds[2] >= 110 and bounds[1] <= -9 and bounds[3] >= -45)
            if inside or intersects or str(record.get('country_code', '')).upper() in ('AU', 'AUS'):
                retained.append(record)
        snapshot['feed_context']['records'] = retained
        snapshot['feed_context']['geographic_selection'] = {'region': geography, 'method': 'Reference bounding box and explicit country code; not authoritative exposure geometry.', 'included': len(retained), 'before_filter': len(records)}
    ids = [r['id'] for r in snapshot.get('feed_context', {}).get('records', []) if isinstance(r, dict) and isinstance(r.get('id'), str)]
    ids.extend(r['id'] for r in snapshot.get('source_context', {}).get('evidence', []) if isinstance(r, dict) and isinstance(r.get('id'), str))
    if assessment:
        ids.append(_assessment_id(assessment))
    return {'scope': scope, 'geography': geography, 'snapshot': snapshot, 'assessment': assessment,
            'requested_assessment_id': assessment_id,
            'evidence_ids': sorted(set(ids)), 'captured_at': utcnow(), 'record_id': record_id,
            'notice': 'Public evidence is source context. Mining operating inputs, where selected, are synthetic. No operational action is authorised.'}


def plan_requirements(scope='global', roles=None, brief=''):
    default = list(TOOLS) if scope == 'mine' else ['sentinel', 'vanguard', 'navigator', 'oracle', 'auditor']
    text = brief.lower()
    keywords = {
        'sentinel': ('weather', 'flood', 'fire', 'cyclone', 'earthquake', 'hazard', 'environment'),
        'vanguard': ('news', 'geopolitic', 'regulat', 'politic', 'conflict', 'security'),
        'navigator': ('road', 'route', 'transport', 'logistic', 'shipment', 'delivery', 'port', 'rail', 'aircraft', 'vessel'),
        'supply': ('fuel', 'diesel', 'inventory', 'resource', 'supplier', 'runway', 'replenish'),
        'quant': ('cost', 'financial', 'exposure', 'downtime', 'loss', 'margin'),
        'oracle': ('forecast', 'predict', 'outlook', 'sensitivity'),
        'resolve': ('contingenc', 'mitigat', 'alternative', 'response option'),
    }
    inferred = [role for role, words in keywords.items() if any(word in text for word in words)]
    if 'quant' in inferred or 'resolve' in inferred:
        inferred.append('supply')
    if inferred and scope == 'mine':
        inferred.append('sentinel')
    broad = any(word in text for word in ('everything', 'all sources', 'complete overview', 'full overview'))
    selected = roles or (list(dict.fromkeys(inferred)) if inferred and not broad else default)
    if not isinstance(selected, list) or any(r not in TOOLS for r in selected):
        raise ValueError('Unknown specialist role')
    if 'auditor' not in selected:
        selected = selected + ['auditor']
    return selected, [{'id': 'review-' + role, 'role': role, 'question': QUESTIONS[role],
                       'requires_evidence': role != 'auditor'} for role in selected]


def _record(row):
    keys = ('id', 'layer', 'name', 'title', 'source', 'status', 'observed_at', 'retrieved_at', 'valid_at', 'model_run_at',
            'event_date', 'ingested_at', 'geometry_role', 'temporal_state', 'provider_status', 'provider_action',
            'rain_mm', 'wind_kmh', 'temp_c', 'magnitude', 'closure_type')
    value = {key: copy.deepcopy(row[key]) for key in keys if key in row}
    value['source_url'] = url(row.get('source_url') or row.get('url') or row.get('event_url'))
    return value


def _result(summary, ids=(), findings=(), *, status='completed', gaps=(), limitations=(), **extra):
    return {'status': status, 'summary': summary, 'evidence_ids': list(dict.fromkeys(ids)),
            'findings': list(findings), 'gaps': list(gaps), 'limitations': list(limitations),
            'execution_kind': 'deterministic', 'retryable': False, 'artifacts': {}, 'next_actions': [], **extra}


class ChiefExecutor:
    def __init__(self, service):
        self.service = service

    def __call__(self, role, task, execution):
        if role not in TOOLS:
            raise ValueError('No executable specialist for that role')
        if execution.get('is_cancelled', lambda: False)():
            return _result('Investigation is paused or cancelled.', status='failed')
        tool = TOOLS[role][0]
        emit = execution.get('emit', lambda *_args, **_kwargs: None)
        emit('tool_started', 'Inspecting captured evidence with ' + tool, tool=tool, status='running', execution_kind='deterministic')
        result = self._execute(role, task, execution)
        statements = (execution.get('context') or {}).get('user_statements') or []
        if statements:
            result.setdefault('artifacts', {})['user_statements'] = copy.deepcopy(statements)
            result['artifacts']['input_revision'] = (execution.get('context') or {}).get('input_revision', 0)
            result.setdefault('limitations', []).append('User answers are attributed statements, not independently verified operating facts or source evidence.')
        result['tool'] = tool
        result['answers'] = [self._answer(req, role, result) for req in execution.get('requirements', []) if req.get('role') == role]
        emit('tool_completed', result['summary'], tool=tool, status=result['status'], execution_kind=result['execution_kind'])
        return result

    @staticmethod
    def _answer(req, role, result):
        # Custom questions cannot inherit completion from a generic role result.
        review = (result.get('artifacts') or {}).get('chief_review') or {}
        candidates = [review.get('brief_answer') or {}, *review.get('subquestions', [])]
        exact = next((answer for answer in candidates if answer.get('question') == req.get('question')), None)
        if exact:
            return {'requirement_id': req['id'], 'status': exact.get('status', 'blocked'),
                    'answer': exact.get('answer', ''), 'evidence_ids': exact.get('evidence_ids', [])}
        supported = req.get('question') == QUESTIONS[role] and not review
        complete = result['status'] == 'completed' and not result.get('gaps') and supported
        return {'requirement_id': req['id'], 'status': 'answered' if complete else 'partially_answered' if result.get('evidence_ids') else 'blocked',
                'answer': result['summary'] if supported else 'This custom question requires explicit human review; the role evidence below does not establish a complete answer.',
                'evidence_ids': result.get('evidence_ids', [])}

    def _execute(self, role, task, execution):
        context = execution.get('context') or {}
        snapshot = context.get('snapshot') or {}
        records = [r for r in snapshot.get('feed_context', {}).get('records', []) if isinstance(r, dict)]
        if role == 'sentinel' and execution.get('allow_paid'):
            return self._model_pair(task, execution)
        if role == 'sentinel' and context.get('linked_model_run_id') and not task.get('revision'):
            run_id = context['linked_model_run_id']
            try:
                run = self.service.live_agents.get_run(run_id)
            except ValueError:
                return _result('The linked historical model record is unavailable.', status='waiting_for_evidence', gaps=['The original model investigation must remain inspectable.'])
            result = self._recorded_pair(run, run_id, context)
            result['linked_model_receipts'] = result.pop('model_calls', [])
            result['execution_kind'] = 'historical_model_review'
            result['summary'] = 'Review of recorded investigation ' + run_id[:12] + ': ' + result['summary']
            if run.get('status') != 'completed':
                result.update(status='waiting_for_evidence', retryable=True,
                              gaps=['The original model attempt did not complete; perform a deterministic evidence recheck, without replaying that paid attempt.'])
            return result
        if role == 'auditor':
            return self._audit(execution)
        assessment = context.get('assessment')
        if role in ('supply', 'quant', 'resolve'):
            if not assessment:
                return _result('No operating assessment was selected; live inventory, costs and supplier commitments are unavailable.',
                               status='needs_human_input', gaps=['Select an explicit synthetic assessment or provide verified operational inputs through an approved integration.'])
            scenario = assessment['scenario']
            comparison = mining.compare_contingencies(scenario['inputs'], scenario.get('options', []))
            baseline = comparison['baseline']
            evidence = [_assessment_id(assessment)]
            limitations = ['Synthetic operating inputs; not a live tank reading, supplier commitment or realised loss.',
                           'Scenario feasibility and actual operating consequences require human assessment.']
            if role == 'supply':
                summary = f"Synthetic fuel {scenario['inputs']['fuel_l']:,.0f} L at {scenario['inputs']['consumption_lph']:,.0f} L/hour; reserve threshold {_duration(baseline['hours_to_reserve'])}; modelled interruption {_duration(baseline['interruption_hours'])}."
                artifacts = {'inputs': scenario['inputs'], 'continuity': baseline}
            elif role == 'quant':
                summary = f"Synthetic downtime exposure is AUD {baseline['exposure_aud']:,.2f}, using AUD {scenario['inputs']['downtime_cost_audph']:,.2f}/hour and {_duration(baseline['interruption_hours'])} modelled interruption."
                artifacts = {'inputs': scenario['inputs'], 'baseline': baseline, 'formula_version': 'existing-authoritative-continuity-engine', 'currency': 'AUD'}
            else:
                summary = f"Compared {len(comparison['options'])} synthetic contingencies against the saved baseline. Availability, route feasibility and cost exclusions remain explicit."
                artifacts = {'comparison': comparison, 'human_approval_required': True, 'execution_status': 'not_executed'}
            return _result(summary, evidence, [{'finding': summary, 'evidence_ids': evidence, 'kind': 'synthetic_calculation'}], limitations=limitations, artifacts=artifacts)
        if role == 'oracle' and assessment:
            from .mining_sensitivity import sensitivity
            grid = sensitivity(assessment, [-6, 0, 6], [.8, 1, 1.2])
            evidence = [_assessment_id(assessment)]
            return _result('Calculated nine explicit arrival/consumption sensitivity scenarios from the saved synthetic assessment; these are deterministic scenarios, not calibrated predictions.',
                           evidence, [{'finding': 'Sensitivity changes arrival by -6/0/+6 hours and consumption by 0.8/1/1.2.', 'evidence_ids': evidence, 'kind': 'synthetic_sensitivity'}], artifacts={'sensitivity': grid},
                           limitations=['No predictive accuracy or operational feasibility is established.'])
        relevant = [r for r in records if r.get('layer') in TOOLS[role][1]]
        inspected_at = context.get('captured_at')
        healthy = [r for r in relevant if r.get('status') in ('current', 'ok', 'partial', 'forecast')]
        chosen = healthy[:12] if healthy else relevant[:12]
        rows = [_record(r) for r in chosen]
        ids = [r['id'] for r in chosen]
        if not healthy:
            # A revision rechecks current authorised caches; it never fetches an arbitrary URL.
            if task.get('revision', 0) > 0 and not context.get('historical_review'):
                refreshed = self.service.live_agents.snapshot(context.get('record_id'))
                known = set(context.get('evidence_ids') or [])
                healthy = [r for r in refreshed.get('feed_context', {}).get('records', []) if r.get('id') in known and r.get('layer') in TOOLS[role][1] and r.get('status') in ('current', 'ok', 'partial', 'forecast')]
                if healthy:
                    chosen, rows, ids = healthy[:12], [_record(r) for r in healthy[:12]], [r['id'] for r in healthy[:12]]
                    inspected_at = refreshed.get('as_of') or utcnow()
            if not healthy:
                return _result('No current usable ' + role + ' evidence is available in this captured scope.', ids, status='waiting_for_evidence',
                               gaps=['Missing or stale source coverage; no all-clear or current operating conclusion follows.'],
                               artifacts={'records': rows}, retryable=task.get('revision', 0) == 0,
                               next_actions=['Chief of Staff should assign one targeted cached-evidence recheck, then wait for new source evidence.'])
        summary = f"Inspected {len(rows)} bounded {role} records from {context.get('geography', 'global')} evidence at {inspected_at}; {max(0, len(relevant)-len(rows))} additional records omitted from this role output."
        limitations = ['Source reports and forecast points do not establish mine impact, verified route status or supplier availability.',
                       'Missing observation time stays unknown; retrieval time is not occurrence time.']
        if role == 'vanguard':
            limitations.append('GDELT machine-coded metadata is not independently corroborated article text or a complete geopolitical assessment.')
        if role == 'navigator':
            limitations.append('Road coverage is provider-specific; Perth aircraft samples are not global tracking. Rail operating status and vessel tracking are not connected.')
        findings = [{'finding': str(r.get('name') or r.get('title') or r['id'])[:500], 'evidence_ids': [r['id']], 'kind': 'provider_record', 'record': _record(r)} for r in chosen]
        return _result(summary, ids, findings, limitations=limitations, artifacts={'records': rows, 'captured_at': inspected_at,
                       'original_case_captured_at': context.get('captured_at'), 'rechecked_at': inspected_at if inspected_at != context.get('captured_at') else None})

    def _model_pair(self, task, execution):
        live = self.service.live_agents
        case_context = execution['context']
        request_id = hashlib.sha256(('atlasiq-chief:' + execution['case_id']).encode()).hexdigest()[:32]
        prior = task.get('output') or {}
        run_id = prior.get('external_run_id') or request_id
        try:
            run = live.get_run(run_id)
        except ValueError:
            run = None
        if run is not None and (run.get('snapshot') or {}).get('chief_case'):
            original = run['snapshot']['chief_case']
            current_assessment = case_context.get('assessment')
            original_assessment = (original.get('deterministic_summary') or {}).get('assessment_id')
            current_identity = _assessment_id(current_assessment) if current_assessment else None
            original_selection = (run['snapshot'].get('feed_context') or {}).get('selection') or {}
            if (original.get('scope', 'global') != case_context.get('scope', 'global') or original_assessment != current_identity
                    or original_selection.get('record_id') != case_context.get('record_id')
                    or case_context.get('review_origin') == 'human_requested_followup'):
                return _result('The recorded model answer belongs to the previous evidence capture. Create a new investigation for model review of changed inputs.',
                               status='needs_human_input', gaps=['A historical model answer cannot verify revised scenario or source inputs.'],
                               linked_model_receipts=(run.get('result') or {}).get('model_calls', []),
                               execution_kind='historical_model_review', external_run_id=run_id)
        if run is None and task.get('polling'):
            return _result('Waiting for the original queued model request; it is not resubmitted after restart.', status='waiting_for_evidence', pending=True, external_run_id=run_id, next_poll_seconds=2, execution_kind='model_pair')
        if run is None:
            # Four is a request ceiling for the existing pair, not a new cap.
            limits, metrics = execution.get('limits') or {}, execution.get('metrics') or {}
            if execution.get('model_budget_blocked') or limits.get('max_model_requests', 4) < 4 or metrics.get('model_requests', 0) > 0:
                return _result('The case allowance cannot fit the bounded four-request analyst/auditor pair.', status='budget_blocked')
            if limits.get('max_tokens', 32000) < 32000:
                return _result('The configured case token allowance cannot fit the existing bounded model context; no model request started.', status='budget_blocked')
            public_ids = [identity for identity in case_context.get('evidence_ids', []) if not identity.startswith('assessment:')]
            if not public_ids and not case_context.get('assessment'):
                return _result('No captured public source evidence is available for model analysis.', status='waiting_for_evidence', gaps=['Capture permitted current source records before requesting model reasoning.'])
            try:
                assessment = case_context.get('assessment')
                summary = None
                if assessment:
                    scenario = assessment['scenario']
                    comparison = mining.compare_contingencies(scenario['inputs'], scenario.get('options', []))
                    summary = {'mode': 'synthetic', 'assessment_id': _assessment_id(assessment),
                               'inputs': scenario['inputs'], 'baseline': comparison['baseline'], 'options': comparison['options']}
                chief_case = {'case_id': execution['case_id'], 'scope': case_context.get('scope', 'global'),
                              'deterministic_summary': summary, 'accepted_ids': case_context.get('evidence_ids', []),
                              'user_statements': case_context.get('user_statements', []),
                              'model_token_budget': limits.get('max_tokens', 32000)}
                queued = live.request_investigation(case_context.get('record_id'), request_id=request_id, investigation_brief=execution['brief'][:2000],
                                                    token_budget=limits.get('max_tokens', 32000),
                                                    request_guard=lambda: self._request_allowed(execution['case_id']),
                                                    evidence_ids=public_ids or [_assessment_id(assessment)], chief_case=chief_case)
            except ValueError:
                return _result('The shared model service is busy or the correlated request cannot be queued safely.', status='waiting_for_evidence', gaps=['Shared model work must finish before this case can request a new bounded attempt.'])
            if queued.get('accepted') or queued.get('status') in ('existing', 'unchanged'):
                run_id = queued.get('run_id') or request_id
                return _result('Queued or linked the existing bounded Sentinel/Auditor investigation; no separate model service was created.', status='waiting_for_evidence', pending=True, external_run_id=run_id, next_poll_seconds=2, execution_kind='model_pair')
            return _result(queued.get('error') or 'Model execution is blocked.', status='budget_blocked' if queued.get('status') == 'budget_blocked' else 'waiting_for_evidence')
        output = self._recorded_pair(run, run_id, case_context)
        if run_id != request_id:
            output['linked_model_receipts'] = output.pop('model_calls', [])
            output['execution_kind'] = 'historical_model_review'
        return output

    def _request_allowed(self, case_id):
        engine = self.service.__dict__.get('_chief')
        if engine is None:
            return False
        try:
            case = engine.get(case_id)
            return case['state'] in ('queued', 'running', 'under_review', 'revision_requested') and not case.get('model_budget_blocked')
        except (ValueError, OSError):
            return False

    @staticmethod
    def _recorded_pair(run, run_id, case_context):
        result = run.get('result') or {}
        if run.get('status') == 'running':
            return _result('The correlated real model investigation is still running.', status='waiting_for_evidence', pending=True, external_run_id=run_id, next_poll_seconds=2, execution_kind='model_pair')
        if run.get('status') != 'completed':
            return _result('The correlated model attempt did not complete. Its recorded receipts are retained and no automatic paid replay is allowed.', status='failed',
                           model_calls=result.get('model_calls', []), external_run_id=run_id, execution_kind='model_pair', artifacts={'provenance_path': '/api/v1/live-agents/runs/' + run_id + '/provenance'})
        allowed = set(case_context.get('evidence_ids') or [])
        findings = []
        for agent in result.get('agents', []):
            for finding in agent.get('findings', []):
                identity = finding.get('source_id')
                if identity in allowed:
                    findings.append({'finding': finding.get('finding'), 'evidence_ids': [identity], 'kind': 'model_interpretation', 'agent': agent.get('agent')})
        ids = list(dict.fromkeys(i for finding in findings for i in finding['evidence_ids']))
        chief_review = result.get('chief_review')
        if isinstance(chief_review, dict):
            reviewed_ids = [identity for answer in [chief_review.get('brief_answer') or {}, *chief_review.get('subquestions', [])]
                            for identity in answer.get('evidence_ids', []) if identity in allowed]
            ids = list(dict.fromkeys(ids + reviewed_ids))
        return _result(result.get('narrative') or 'The recorded model pair completed.', ids, findings,
                       gaps=[] if ids else ['No model finding cites an ID present in this case capture.'],
                       limitations=['Model findings cover a bounded source snapshot, not complete answers to every possible operating question.', 'Original model source snapshot stays historical; no operational action executed.'],
                       model_calls=result.get('model_calls', []), external_run_id=run_id, execution_kind='model_pair',
                       artifacts={'provenance_path': '/api/v1/live-agents/runs/' + run_id + '/provenance', 'source_snapshot_at': (run.get('snapshot') or {}).get('as_of'),
                                  'chief_review': chief_review})

    def _audit(self, execution):
        context = execution.get('context') or {}
        allowed = set(context.get('evidence_ids') or [])
        outputs = execution.get('task_results') or {}
        issues, checked = [], []
        semantic = ((outputs.get('sentinel') or {}).get('artifacts') or {}).get('chief_review') or {}
        for issue in semantic.get('issues', []):
            if issue.get('role') in TOOLS and issue.get('role') != 'auditor':
                issues.append(copy.deepcopy(issue))
        for role, output in outputs.items():
            if role == 'auditor':
                continue
            checked.append(role)
            cited = list(output.get('evidence_ids') or [])
            for finding in output.get('findings') or []:
                cited.extend(finding.get('evidence_ids') or [])
            if any(i not in allowed for i in cited):
                issues.append({'role': role, 'defect': 'A finding cites evidence outside the captured case.', 'expected_output': 'Return findings with canonical captured source IDs only.', 'correctable': True})
            if role == 'quant' and context.get('assessment') and output.get('status') == 'completed':
                assessment = context['assessment']
                exact = mining.compare_contingencies(assessment['scenario']['inputs'], assessment['scenario'].get('options', []))['baseline']
                actual = (output.get('artifacts') or {}).get('baseline')
                if actual != exact:
                    issues.append({'role': 'quant', 'defect': 'Financial output does not match the authoritative deterministic engine.', 'expected_output': 'Recalculate baseline from the immutable saved scenario.', 'correctable': True})
        ids = sorted({i for out in outputs.values() for i in out.get('evidence_ids', []) if i in allowed})
        return _result(f'Independently checked {len(checked)} specialist outputs against captured evidence IDs and available authoritative financial calculations; {len(issues)} correction issues.',
                       ids, issues=issues, artifacts={'checked_roles': checked, 'issue_count': len(issues)},
                       limitations=['This is deterministic evidence/calculation review. The separate model Auditor runs only inside an explicitly authorised model pair.'])
