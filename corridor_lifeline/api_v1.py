"""Typed FastAPI contracts sharing the existing application services and ledger.

The compatibility HTTP server mounts this ASGI application under /api/v1 after
its existing authentication, Host and CSRF checks. No second API process.
"""
import asyncio
import json
from urllib.parse import urlsplit
from typing import Annotated, Any, Literal
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StrictBool, StrictInt, field_validator
from .workflow_engine import Definition as WorkflowDefinition, Execute as WorkflowExecute, Approval as WorkflowApproval

Nonnegative = Annotated[FiniteFloat, Field(ge=0, strict=True)]
Finite = Annotated[FiniteFloat, Field(strict=True)]



class Delivery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    hours: Nonnegative
    quantity_l: Nonnegative
    confirmed: StrictBool


class BurnRate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    hours: Nonnegative
    consumption_lph: Nonnegative


class FuelInputs(BaseModel):
    model_config = ConfigDict(extra='forbid')
    fuel_l: Nonnegative
    consumption_lph: Nonnegative
    reserve_l: Nonnegative = 0
    delivery_hours: Nonnegative
    delivery_l: Nonnegative
    downtime_cost_audph: Nonnegative
    horizon_hours: Nonnegative | None = None
    preserve_reserve: StrictBool = False
    capacity_l: Nonnegative | None = None
    deliveries: list[Delivery] | None = Field(default=None, max_length=100)
    burn_schedule: list[BurnRate] | None = Field(default=None, max_length=100)


class Scenario(BaseModel):
    model_config = ConfigDict(extra='forbid')
    inputs: FuelInputs
    options: list[dict[str, Any]] = Field(default_factory=list, max_length=10)


class PublicSourceRefresh(BaseModel):
    model_config = ConfigDict(extra='forbid')
    events: StrictBool = True
    australia: StrictBool = True


class FeedRefresh(BaseModel):
    model_config = ConfigDict(extra='forbid')



class SensitivityRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    assessment_id: str = Field(min_length=1, max_length=128, strict=True)
    arrival_offsets_hours: list[Finite] = Field(default_factory=lambda: [-12, -6, 0, 6, 12], min_length=1, max_length=9)
    consumption_multipliers: list[Nonnegative] = Field(default_factory=lambda: [.8, 1, 1.2], min_length=1, max_length=7)



class SensitivityMetrics(BaseModel):
    exposure_aud: FiniteFloat
    interruption_hours: FiniteFloat
    hours_to_reserve: FiniteFloat | None
    reserve_breach_hours: FiniteFloat | None
    hours_to_physical_depletion: FiniteFloat | None
    fuel_at_horizon_l: FiniteFloat
    capacity_overflow_l: FiniteFloat


class SensitivityCell(BaseModel):
    arrival_offset_hours: FiniteFloat
    consumption_multiplier: FiniteFloat
    status: Literal['ok', 'invalid']
    inputs: dict[str, Any] | None
    metrics: SensitivityMetrics | None
    error: str | None


class SensitivityRow(BaseModel):
    arrival_offset_hours: FiniteFloat
    cells: list[SensitivityCell]


class SensitivityResponse(BaseModel):
    assessment_id: str
    scenario_id: str | None
    mode: str
    as_of: str
    rule_version: str
    currency: str
    monetary_rounding: dict[str, Any] | None
    horizon_hours: FiniteFloat
    base_inputs: dict[str, Any]
    arrival_offsets_hours: list[FiniteFloat]
    consumption_multipliers: list[FiniteFloat]
    baseline: SensitivityCell
    matrix: list[SensitivityRow]
    valid_cells: int
    invalid_cells: int
    provenance: dict[str, Any]
    basis: dict[str, str]
    limitations: list[str]


class Investigation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    assessment_id: str = Field(min_length=1, max_length=128)
    use_ai: StrictBool = False
    refresh_sources: StrictBool = False



class LiveFeedInvestigation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    record_id: str | None = Field(default=None, min_length=1, max_length=256, strict=True)

    @field_validator('record_id')
    @classmethod
    def valid_record_id(cls, value):
        if value is not None and (not value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value)):
            raise ValueError('Provide a canonical live record ID')
        return value


class IncidentTransition(BaseModel):
    model_config = ConfigDict(extra='forbid')
    state: Literal['open', 'acknowledged', 'investigating', 'review', 'resolved']
    expected_version: Annotated[StrictInt, Field(ge=1)]
    actor: str = Field(min_length=1, max_length=1000, strict=True)
    reason: str = Field(min_length=1, max_length=1000, strict=True)

    @field_validator('actor', 'reason')
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError('Nonblank actor and reason required')
        return value


class IncidentDetail(BaseModel):
    incident: dict[str, Any]
    related: dict[str, list[dict[str, Any]]]
    allowed_transitions: list[str]
    scope: str
    execution_status: str


class IncidentAudit(BaseModel):
    incident_id: str
    items: list[dict[str, Any]]
    scope: str


class IncidentTransitionResult(BaseModel):
    incident: dict[str, Any]
    audit: dict[str, Any]


ChiefRole = Literal['sentinel', 'vanguard', 'navigator', 'supply', 'quant', 'oracle', 'resolve', 'auditor']


class ChiefRequirement(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(min_length=1, max_length=64)
    role: ChiefRole
    question: str = Field(min_length=1, max_length=2000)
    requires_evidence: StrictBool = True


class ChiefInvestigation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    brief: str = Field(min_length=10, max_length=2000)
    scope: Literal['global', 'mine'] = 'global'
    assessment_id: str | None = Field(default=None, min_length=1, max_length=128)
    record_id: str | None = Field(default=None, min_length=1, max_length=200)
    roles: list[ChiefRole] | None = Field(default=None, min_length=1, max_length=8)
    requirements: list[ChiefRequirement] | None = Field(default=None, min_length=1, max_length=32)
    limits: dict[str, StrictInt] | None = None
    allow_paid: StrictBool = False
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=100)

    @field_validator('brief')
    @classmethod
    def clean_brief(cls, value):
        if not value.strip() or any(ord(c) < 32 and c not in '\n\t' for c in value):
            raise ValueError('Use readable investigation text')
        return value.strip()

    @field_validator('idempotency_key')
    @classmethod
    def user_request_key(cls, value):
        if value and (value.startswith('live-review:') or any(ord(c) < 32 for c in value)):
            raise ValueError('Choose a nonreserved readable request identity')
        return value


class ChiefControl(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['run', 'pause', 'resume', 'cancel']


class ChiefAnswer(BaseModel):
    model_config = ConfigDict(extra='forbid')
    question_id: str = Field(min_length=1, max_length=64, strict=True)
    answer: str = Field(default='', max_length=4000, strict=True)
    unknown: StrictBool = False


class ChiefInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    refresh_cached_evidence: StrictBool = True
    assessment_id: str | None = Field(default=None, min_length=1, max_length=128)
    answers: list[ChiefAnswer] | None = Field(default=None, min_length=1, max_length=32)
    expected_revision: Annotated[StrictInt, Field(ge=0)] | None = None
    submission_id: str | None = Field(default=None, min_length=8, max_length=100, strict=True)
    resume: StrictBool = False


class ChiefFollowup(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: Annotated[StrictInt, Field(ge=0)]
    submission_id: str = Field(min_length=8, max_length=100, strict=True)


def create_app(service):
    app = FastAPI(title='AtlasIQ operational intelligence API', version='1.0.0',
                  openapi_url='/api/v1/openapi.json', docs_url=None, redoc_url=None)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, exc):
        # Do not echo untrusted input: NaN/Infinity cannot form JSON errors, and
        # request values may contain sensitive operational details.
        return JSONResponse({'detail': [{key: error[key] for key in ('type', 'loc', 'msg')}
                                        for error in exc.errors()]}, status_code=422)

    @app.middleware('http')
    async def gateway_boundary(request, call_next):
        if request.scope.get('state', {}).get('atlasiq_authorized') is not True:
            return JSONResponse({'error': 'Use the authenticated AtlasIQ application gateway'}, status_code=403)
        return await call_next(request)

    @app.get('/api/v1/health/ready', responses={503: {'description': 'Required persistent ledger schema is incompatible or unavailable'}})
    async def ready():
        from .mining_schema import ledger_schema_status
        schema = ledger_schema_status(service.store.path)
        payload = {'status': 'ok' if schema['ready'] else 'not_ready',
                   'workspace': 'single-demonstration', 'database': 'sqlite',
                   'tenant_isolation': False, 'ledger_schema': schema,
                   'pilot_namespace': {'path': '/api/pilot', 'per_user_auth': True,
                                       'tenant_isolation': True,
                                       'notice': 'Demo ledger remains shared-token; pilot readings/auth live in auth.sqlite3 and pilot.sqlite3.'}}
        return JSONResponse(payload, status_code=200 if schema['ready'] else 503)

    @app.get('/api/v1/sources/health')
    async def sources():
        return {'weather': service.monitor.status(), 'context': service._source_public() if hasattr(service, '_source_public') else service.source_state}

    @app.get('/api/v1/sites')
    async def sites():
        return {'items': service.domain.network()['sites'], 'scope': 'fictional-demo'}

    @app.get('/api/v1/legacy/status')
    async def legacy():
        from .mining_legacy import legacy_status
        return legacy_status(service.public_origin)

    @app.get('/api/v1/operations/network')
    async def network():
        return service.domain.network()

    @app.get('/api/v1/geospatial/features')
    async def geospatial_features(
        west: float = Query(-180, ge=-180, le=180, allow_inf_nan=False),
        east: float = Query(180, ge=-180, le=180, allow_inf_nan=False),
        south: float = Query(-90, ge=-90, le=90, allow_inf_nan=False),
        north: float = Query(90, ge=-90, le=90, allow_inf_nan=False),
        at: str | None = Query(None, max_length=64),
        limit: int = Query(500, ge=1, le=2000),
    ):
        if south > north:
            raise HTTPException(422, 'South must not exceed north')
        from .geospatial import features
        try:
            return features(service, west, east, south, north, at, limit)
        except ValueError:
            raise HTTPException(422, 'Forecast time must be a timezone-aware ISO timestamp') from None

    @app.get('/api/v1/geospatial/sources')
    async def geospatial_sources():
        return source_summary(service.global_intelligence.status())

    def map_source_summary(snapshot):
        result = {**{key:value for key,value in snapshot.items() if key!='features'},
                  'feature_count':len(snapshot.get('features', []))}
        result['sources'] = [{**{key:value for key,value in source.items() if key!='features'},
                              'feature_count':len(source.get('features', []))}
                             for source in snapshot.get('sources', [])]
        return result

    @app.get('/api/v1/geospatial/connections')
    async def all_free_connections():
        return {'public':source_summary(service.global_intelligence.status()),
                'hazards':map_source_summary(service.hazard_intelligence.status()),
                'operations':map_source_summary(service.open_operations.status()),
                'news':map_source_summary(service.news_intelligence.status())}

    @app.post('/api/v1/geospatial/connections', status_code=202)
    async def refresh_all_free_connections(body: FeedRefresh):
        if service.limited('all-free-map-sources', 4):
            raise HTTPException(429, 'Combined refresh is limited to four requests per minute')
        results={}
        for key, collector, summarize in (
            ('public',service.global_intelligence,source_summary),
            ('hazards',service.hazard_intelligence,map_source_summary),
            ('operations',service.open_operations,map_source_summary),
            ('news',service.news_intelligence,map_source_summary)):
            try:
                results[key]={'accepted':True,**summarize(collector.refresh())}
            except ValueError:
                results[key]={'accepted':False,'error':'Source refresh is already running with different options or the collector is closed',**summarize(collector.status())}
        return results

    @app.get('/api/v1/geospatial/hazards')
    async def hazard_sources():
        return map_source_summary(service.hazard_intelligence.status())

    @app.post('/api/v1/geospatial/hazards', status_code=202)
    async def refresh_hazard_sources(body: FeedRefresh):
        if service.limited('hazard-map-sources', 4):
            raise HTTPException(429, 'Hazard refresh is limited to four requests per minute')
        return map_source_summary(service.hazard_intelligence.refresh())

    @app.get('/api/v1/geospatial/operations')
    async def operation_sources():
        return map_source_summary(service.open_operations.status())

    @app.post('/api/v1/geospatial/operations', status_code=202)
    async def refresh_operation_sources(body: FeedRefresh):
        if service.limited('operations-map-sources', 4):
            raise HTTPException(429, 'Operational-source refresh is limited to four requests per minute')
        return map_source_summary(service.open_operations.refresh())

    def source_summary(snapshot):
        # Health polling needs source receipts, not hundreds of event/frame rows.
        result = dict(snapshot)
        for name in ('events', 'australia'):
            source = dict(snapshot[name])
            records = source.pop('features', [])
            sites = source.pop('sites', [])
            source['cached_event_count'] = len(records)
            source['cached_point_count'] = len(sites)
            source['cached_hour_count'] = sum(len(site.get('hours', [])) for site in sites)
            source['point_names'] = [site.get('name') for site in sites]
            result[name] = source
        return result

    @app.post('/api/v1/geospatial/sources', status_code=202)
    async def refresh_geospatial_sources(body: PublicSourceRefresh):
        if service.limited('public-map-sources', 4):
            raise HTTPException(429, 'Public source refresh is limited to four requests per minute')
        try:
            return source_summary(service.global_intelligence.refresh(**body.model_dump()))
        except ValueError as exc:
            if str(exc).startswith('A different source refresh'):
                raise HTTPException(409, 'A different source refresh is running; retry when it finishes') from None
            raise HTTPException(422, 'Select at least one public source to refresh') from None

    @app.post('/api/v1/continuity/scenarios', status_code=201)
    async def scenario(body: Scenario):
        from .mining import demo_scenario
        candidate = demo_scenario()
        candidate['inputs'] = body.inputs.model_dump(exclude_none=True)
        candidate['options'] = body.options
        try:
            result = service.store.save(candidate)
            from .mining_ai import configuration
            result['ai'] = configuration()
            return result
        except (ValueError, TypeError, KeyError, OverflowError):
            raise HTTPException(422, 'Invalid continuity assumptions or contingency inputs') from None


    @app.post('/api/v1/continuity/sensitivity', response_model=SensitivityResponse)
    async def scenario_sensitivity(body: SensitivityRequest):
        if service.limited('sensitivity', 10):
            raise HTTPException(429, 'Sensitivity calculation rate limit reached')
        try:
            assessment = service.store.load(body.assessment_id)
        except ValueError:
            raise HTTPException(404, 'Saved assessment not found') from None
        from .mining_sensitivity import sensitivity
        try:
            return sensitivity(assessment, body.arrival_offsets_hours, body.consumption_multipliers)
        except (ValueError, TypeError, KeyError, OverflowError):
            raise HTTPException(422, 'Saved scenario cannot be evaluated by the continuity engine') from None

    @app.post('/api/v1/investigations', status_code=202)
    async def investigate(body: Investigation):
        if service.limited('jobs', 6) or (body.use_ai and service.limited('ai', 3)) or (body.refresh_sources and service.limited('sources', 3)):
            raise HTTPException(429, 'Investigation rate limit reached')
        try:
            return service.jobs.submit(body.assessment_id, body.use_ai, body.refresh_sources)
        except ValueError:
            raise HTTPException(409, 'Assessment missing, investigation already active, or queue unavailable') from None

    @app.get('/api/v1/jobs/{job_id}')
    async def job(job_id: str):
        try:
            return service.jobs.get(job_id)
        except ValueError:
            raise HTTPException(404, 'Investigation not found') from None

    @app.post('/api/v1/live-agents/investigate', status_code=202)
    async def investigate_live_feed(body: LiveFeedInvestigation):
        if service.limited('live-investigation', 6) or service.limited('ai', 3):
            raise HTTPException(429, 'Live investigation request rate limit reached')
        try:
            result = service.live_agents.request_investigation(record_id=body.record_id)
        except ValueError:
            raise HTTPException(409, 'Live investigation unavailable. Check source selection, current feed health and agent status.') from None
        if not result.get('accepted'):
            return JSONResponse(result, status_code=409)
        return result

    @app.get('/api/v1/agents/dashboard')
    async def agent_dashboard():
        from .agent_dashboard import dashboard
        return dashboard(service)

    @app.get('/api/v1/office/state')
    async def office_state():
        from .office_state import office_state
        return office_state(service)

    @app.get('/api/v1/chief/investigations')
    async def chief_investigations():
        from .chief_view import projection
        view = projection(service)
        return {'items': view['cases'], 'roles': view['roles'], 'worker': view['worker']}

    @app.post('/api/v1/chief/investigations', status_code=202)
    async def create_chief_investigation(body: ChiefInvestigation):
        from .chief_tools import capture_context, plan_requirements
        from .chief_view import public_case
        if service.limited('chief-create', 6):
            raise HTTPException(429, 'Investigation creation rate limit reached')
        try:
            engine = service.chief
            if sum(c['state'] in ('queued', 'running', 'revision_requested', 'under_review') for c in engine.list(100)['items']) >= 8:
                raise HTTPException(409, 'Eight Chief investigations are already active; pause or finish one before adding more')
            roles, requirements = plan_requirements(body.scope, body.roles, body.brief)
            if body.allow_paid and 'sentinel' not in roles:
                roles, requirements = plan_requirements(body.scope, ['sentinel'] + roles)
            if body.requirements:
                requirements = [r.model_dump() for r in body.requirements]
            if body.allow_paid:
                if body.requirements is None:
                    requirements = [r for r in requirements if r['role'] != 'sentinel']
                if any(r['id'] == 'original-brief' and (r['question'] != body.brief or r['role'] != 'sentinel' or not r['requires_evidence']) for r in requirements):
                    raise ValueError('original-brief is reserved for evidence-grounded Sentinel coverage of the submitted brief')
                if not any(r['id'] == 'original-brief' for r in requirements):
                    requirements.append({'id': 'original-brief', 'role': 'sentinel', 'question': body.brief, 'requires_evidence': True})
            context = capture_context(service, body.scope, body.assessment_id, body.record_id, body.brief)
            created = engine.create(body.brief, roles=roles,
                                    requirements=requirements,
                                    context=context, limits=body.limits, allow_paid=body.allow_paid,
                                    idempotency_key=body.idempotency_key)
            engine.start()
            return public_case(created)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @app.get('/api/v1/chief/investigations/{case_id}')
    async def chief_investigation(case_id: str):
        from .chief_view import public_case
        if service._chief is None:
            raise HTTPException(404, 'Chief investigation not found')
        try:
            return public_case(service.chief.get(case_id))
        except ValueError:
            raise HTTPException(404, 'Chief investigation not found') from None

    @app.get('/api/v1/chief/investigations/{case_id}/events')
    async def chief_events(case_id: str, after: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=500)):
        if service._chief is None:
            raise HTTPException(404, 'Chief investigation not found')
        try:
            return {'items': service.chief.events(case_id, after, limit)}
        except ValueError:
            raise HTTPException(404, 'Chief investigation not found') from None

    @app.post('/api/v1/chief/investigations/{case_id}/control')
    async def chief_control(case_id: str, body: ChiefControl):
        from .chief_view import public_case
        if service._chief is None:
            raise HTTPException(404, 'Chief investigation not found')
        try:
            result = service.chief.control(case_id, 'resume' if body.action == 'run' else body.action)
            if body.action in ('run', 'resume'):
                service.chief.start()
            return public_case(result)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None

    @app.post('/api/v1/chief/investigations/{case_id}/input')
    async def chief_input(case_id: str, body: ChiefInput):
        from .chief_tools import capture_context
        from .chief_view import public_case
        if service._chief is None:
            raise HTTPException(404, 'Chief investigation not found')
        try:
            case = service.chief.get(case_id)
            if body.answers is not None:
                if body.expected_revision is None or body.submission_id is None or body.assessment_id is not None:
                    raise ValueError('Answer submissions require expected_revision and submission_id, without an assessment change')
                # Answer submission never refreshes sources, even when omitted
                # refresh_cached_evidence retains its legacy true default.
                result = service.chief.provide_answers(case_id, [a.model_dump() for a in body.answers],
                                                       body.expected_revision, body.submission_id, body.resume)
                if result['state'] == 'queued':
                    service.chief.start()
                return public_case(result)
            if body.expected_revision is not None or body.submission_id is not None or body.resume:
                raise ValueError('Answer revision, submission and resume fields require answers')
            old = case.get('context') or {}
            assessment_id = body.assessment_id or (old.get('assessment') or {}).get('assessment_id')
            if body.refresh_cached_evidence:
                context = capture_context(service, old.get('scope', 'global'), assessment_id, old.get('record_id'), case['brief'])
                context.update(historical_review=False, review_origin='human_requested_followup')
            else:
                if not body.assessment_id or old.get('scope') != 'mine':
                    raise ValueError('An assessment-only update requires a selected mine assessment')
                import copy
                context = copy.deepcopy(old)
                assessment = service.store.load(body.assessment_id)
                context['assessment'] = assessment
                context['evidence_ids'] = list(dict.fromkeys(context.get('evidence_ids', []) + ['assessment:' + body.assessment_id]))
            result = service.chief.provide_input(case_id, context)
            service.chief.start()
            return public_case(result)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None

    @app.post('/api/v1/chief/investigations/{case_id}/followup', status_code=202)
    async def chief_followup(case_id: str, body: ChiefFollowup):
        from .chief_view import public_case
        if service._chief is None:
            raise HTTPException(404, 'Chief investigation not found')
        if service.limited('chief-create', 6):
            raise HTTPException(429, 'Investigation creation rate limit reached')
        try:
            result = service.chief.followup(case_id, body.expected_revision, body.submission_id)
            service.chief.start()
            return public_case(result)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None

    @app.get('/api/v1/live-agents')
    async def live_agents():
        return service.live_agents.status(include_snapshots=False)


    from .mining_intelligence import Intelligence
    intelligence = Intelligence(service)

    @app.get('/api/v1/ai/connection')
    async def connection():
        return {**service.live_agents.connection_status(), 'local_setup_allowed': not bool(service.public_origin)}

    @app.get('/api/v1/intelligence/briefing')
    async def briefing():
        return intelligence.briefing()

    @app.get('/api/v1/live-agents/runs/{run_id}/provenance')
    async def provenance(run_id: str):
        try:
            return intelligence.provenance(run_id)
        except ValueError:
            raise HTTPException(404, 'Live analysis run not found') from None

    @app.get('/api/v1/incidents/{incident_id}', response_model=IncidentDetail)
    async def incident(incident_id: str):
        try:
            return intelligence.incident(incident_id)
        except ValueError:
            raise HTTPException(404, 'Incident not found') from None

    @app.get('/api/v1/incidents/{incident_id}/audit', response_model=IncidentAudit)
    async def audit(incident_id: str):
        try:
            return intelligence.audit(incident_id)
        except ValueError:
            raise HTTPException(404, 'Incident not found') from None

    @app.post('/api/v1/incidents/{incident_id}/transitions', response_model=IncidentTransitionResult)
    async def transition(incident_id: str, body: IncidentTransition):
        try:
            intelligence.incident(incident_id)
        except ValueError:
            raise HTTPException(404, 'Incident not found') from None
        try:
            return service.domain.transition(incident_id, body.model_dump())
        except ValueError:
            raise HTTPException(409, 'Incident version changed or transition is not allowed; reload the incident') from None

    # Workflow payloads are validated by the engine's closed, strict node models.
    # Existing gateway authentication, Host/Origin and CSRF checks remain required.
    def workflow_call(method, *args):
        from pydantic import ValidationError
        try:
            return getattr(service.workflows, method)(*args)
        except ValidationError:
            raise HTTPException(422, 'Invalid workflow payload; check the node registry and definition schema') from None
        except KeyError:
            raise HTTPException(404, 'Workflow record not found') from None
        except ValueError as exc:
            # Engine messages are fixed validation strings, never provider errors.
            raise HTTPException(409, str(exc)) from None

    @app.get('/api/v1/workflows/registry')
    async def workflow_registry():
        return workflow_call('registry')

    @app.get('/api/v1/workflows/templates')
    async def workflow_templates():
        return workflow_call('templates')

    @app.get('/api/v1/workflows/definitions')
    async def workflow_definitions():
        return workflow_call('definitions')

    @app.post('/api/v1/workflows/definitions', status_code=201)
    async def workflow_create(body: WorkflowDefinition):
        return workflow_call('create', body.model_dump())

    @app.post('/api/v1/workflows/definitions/{workflow_id}/publish')
    async def workflow_publish(workflow_id: str):
        return workflow_call('publish', workflow_id)

    @app.post('/api/v1/workflows/definitions/{workflow_id}/execute', status_code=202)
    async def workflow_execute(workflow_id: str, body: WorkflowExecute):
        return workflow_call('execute', workflow_id, body.model_dump())

    @app.get('/api/v1/workflows/executions')
    async def workflow_executions():
        return workflow_call('executions')

    @app.get('/api/v1/workflows/executions/{execution_id}')
    async def workflow_execution(execution_id: str):
        return workflow_call('get_execution', execution_id)

    @app.get('/api/v1/workflows/executions/{execution_id}/events')
    async def workflow_events(execution_id: str, after: int = 0):
        if not 0 <= after <= 9223372036854775807:
            raise HTTPException(422, 'Event cursor must be a nonnegative signed 64-bit integer')
        return workflow_call('events', execution_id, after)

    @app.post('/api/v1/workflows/executions/{execution_id}/approve')
    async def workflow_approve(execution_id: str, body: WorkflowApproval):
        return workflow_call('approve', execution_id, body.model_dump())

    @app.post('/api/v1/workflows/executions/{execution_id}/cancel')
    async def workflow_cancel(execution_id: str):
        return workflow_call('cancel', execution_id)

    return app


def dispatch(app, method, path, headers, body=b''):
    """Adapt an authenticated in-process request to ASGI without network proxying."""
    async def run():
        parsed = urlsplit(path)
        received = False
        messages = []
        async def receive():
            nonlocal received
            if not received:
                received = True
                return {'type': 'http.request', 'body': body, 'more_body': False}
            return {'type': 'http.disconnect'}
        async def send(message):
            messages.append(message)
        scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method,
                 'scheme': 'http', 'path': parsed.path, 'raw_path': parsed.path.encode(), 'query_string': parsed.query.encode(),
                 'root_path': '', 'headers': [(k.lower().encode(), v.encode()) for k, v in headers.items()],
                 'server': ('127.0.0.1', 8780), 'client': ('127.0.0.1', 0)}
        scope['state'] = {'atlasiq_authorized': True}
        await app(scope, receive, send)
        start = next(m for m in messages if m['type'] == 'http.response.start')
        raw = b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body')
        return json.loads(raw), start['status']
    return asyncio.run(run())
