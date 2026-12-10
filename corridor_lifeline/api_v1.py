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
                   'tenant_isolation': False, 'ledger_schema': schema}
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
