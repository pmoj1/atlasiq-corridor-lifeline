"""Factual, read-only telemetry for the self-hosted office presentation.

No Claude hooks, terminal sessions, permission dialogs or model calls. Native
snapshot fields are a presentation bridge; Atlas role status remains authoritative.
"""
from datetime import datetime,timezone
from .agent_dashboard import dashboard,_peek

ACTOR_NAMES={'Sentinel':'Sentinel','Sentinel operational-intelligence analyst':'Sentinel',
 'Chief of Staff model reviewer':'Chief of Staff','Chief of Staff':'Chief of Staff',
 'Auditor':'Auditor','Auditor evidence reviewer':'Auditor',
 'orchestrator':'Atlas Prime','Atlas Prime coordinator':'Atlas Prime'}

ROLES=(('atlas-prime','Atlas Prime','orchestrator','deterministic'),
 ('sentinel','Sentinel','environmental analyst','model'),
 ('vanguard','Vanguard','geopolitical analyst','unavailable'),
 ('navigator','Navigator','logistics analyst','unavailable'),
 ('supply','Supply','resource analyst','unavailable'),
 ('quant','Quant','financial analyst','unavailable'),
 ('oracle','Oracle','forecast analyst','unavailable'),
 ('resolve','Resolve','contingency analyst','unavailable'),
 ('auditor','Auditor','evidence auditor','model'))

def scalar(value,limit=500):
    if isinstance(value,str):return value[:limit]
    if type(value) in (int,bool) or value is None:return value
    return None

def _events(raw):
    result=[]
    values=raw if isinstance(raw,list) else []
    for item in values[-100:]:
        if not isinstance(item,dict):continue
        # Message strings are program-generated tool summaries, not private
        # model reasoning. Do not expose raw errors, prompts, settings or output.
        value={key:scalar(item.get(key),500 if key=='message' else 200) for key in
               ('id','run_id','at','stage','status','actor','tool') if key in item}
        result.append(value)
    return result

def _connection(agents):
    if agents is None:return {'configured':False,'verified':False,'model':None,'verification_status':'not_initialized'}
    try:
        value=agents.connection_status()
        if not isinstance(value,dict):raise ValueError('Invalid connection status')
        return {'configured':value.get('configured') is True,'verified':value.get('verified') is True,
                'model':scalar(value.get('model'),120),'verification_status':scalar(value.get('verification_status'),100) or 'unknown'}
    except Exception:return {'configured':None,'verified':False,'model':None,'verification_status':'unavailable'}

def office_state(service):
    atlas=dashboard(service)
    agents=_peek(service,'live_agents')
    try:
        telemetry=agents.status(include_snapshots=False) if agents is not None else {}
        if not isinstance(telemetry,dict):raise ValueError('Invalid agent telemetry')
    except Exception:telemetry={}
    connection=_connection(agents);model=atlas['model_state'];events=_events(telemetry.get('events',[]))
    rows=telemetry.get('runs') if isinstance(telemetry.get('runs'),list) else []
    last=telemetry.get('last_run')
    if not isinstance(last,dict):last=rows[0] if rows and isinstance(rows[0],dict) else {}
    current_id=last.get('id')
    running=bool(model.get('checking') and last.get('status')=='running')
    current_events=[e for e in events if e.get('run_id')==current_id]
    pending=set();latest={};blocked_roles=set()
    for event in current_events:
        actor=ACTOR_NAMES.get(event.get('actor'));tool=event.get('tool');stage=event.get('stage')
        if actor is None:continue
        latest[actor]=event
        if stage=='tool_started' and event.get('status')=='running':pending.add((actor,tool))
        elif stage=='tool_completed':pending.discard((actor,tool))
        elif stage in ('blocked','validation_rejected','error'):
            pending={item for item in pending if item[0]!=actor};blocked_roles.add(actor)
    active={actor for actor,_ in pending} if running else set()
    used,cap=model.get('used_today'),model.get('max_runs_per_day')
    capped=type(used) is int and type(cap) is int and used>=cap
    blocked=(connection['configured'] is not True or model.get('status') in
             ('blocked','storage_error','worker_error','unavailable','not_initialized','indeterminate'))
    roster=[]
    for identity,name,role,kind in ROLES:
        supported=kind!='unavailable';event=latest.get(name)
        status='unavailable';detail='No executor for this role is implemented in the current platform.'
        if supported:
            if running and (identity=='atlas-prime' or name in active):
                status='working';detail='Coordinating this recorded investigation; deterministic service, not a model role.' if kind=='deterministic' else 'Actual role tool/model operation is in progress in the recorded run.'
            elif running and name in blocked_roles:
                status='blocked';detail='This role draft was rejected or blocked; consult the recorded validation event.'
            elif capped:
                status='capped';detail='Daily attempt limit reached; failures remain counted.'
            elif blocked:
                status='blocked';detail='Model execution is unavailable, blocked or lacks a known current connection/ledger state.'
            elif not running and model.get('status')=='error':
                status='failed';detail='Latest investigation failed; no new successful result is implied.'
            else:
                status='idle';detail='Waiting for a real role operation.' if model.get('enabled') else 'Recurring model automation is paused; no role operation is active.'
        row={'id':identity,'name':name,'role':role,'kind':kind,'supported':supported,'status':status,'detail':detail,
             'run_id':scalar(current_id) if running and supported else None}
        if event and running and supported:row['event']=event
        roster.append(row)
    runs=[]
    for run in rows[:10]:
        if not isinstance(run,dict):continue
        row={key:scalar(run[key]) for key in ('id','status','started_at','finished_at','analysis_type','execution_status','provider_attempted') if key in run}
        calls=(run.get('result') or {}).get('model_calls',[]) if isinstance(run.get('result'),dict) else []
        row['provider_receipt_count']=len(calls) if isinstance(calls,list) else None
        if isinstance(run.get('id'),str):row['provenance_path']='/api/v1/live-agents/runs/'+run['id']+'/provenance'
        runs.append(row)
    # Current queue provenance, not an immutable prior-run verification. Full
    # historical evidence remains behind each run's existing provenance route.
    sources=[];seen=set()
    for record in atlas.get('queue',[]):
        if len(sources)>=20:break
        if not isinstance(record,dict) or record.get('id') in seen:continue
        seen.add(record.get('id'))
        source={key:record.get(key) for key in ('id','layer','source','source_url','event_url','observed_at','retrieved_at','valid_at','geometry_date','event_date','ingested_at','status','geometry_role','temporal_state') if key in record}
        source['scope']='current_cached_candidate';sources.append(source)
    try:when=datetime.fromisoformat(atlas['as_of'].replace('Z','+00:00')).timestamp()*1000
    except (ValueError,TypeError,KeyError):when=None
    snapshot={'type':'snapshot','timestamp':int(when) if when is not None else None,
              'activeAgents':[{'id':r['id'],'name':r['name'],'role':r['role'],'state':'working' if r['status']=='working' else 'idle',
                               'status':r['detail'],'atlasStatus':r['status']} for r in roster if r['supported']],
              'sessions':[],'mcpServers':[],'pendingPermissions':[],'taskBoards':[],'signals':[]}
    from .chief_view import projection
    chief = projection(service)
    if _peek(service, 'chief') is not None:
        old_roles = {row['id']: row for row in roster}
        merged = []
        for row in chief['roles']:
            prior = old_roles.get(row['id'])
            # Actual model operation events remain authoritative even while
            # the Chief task waits for that shared external execution.
            if prior and prior['status'] == 'working' and row['status'] != 'working':
                row = {**row, **prior, 'execution_kind': 'model' if prior['kind'] == 'model' else 'deterministic'}
            if row['id'] == 'chief-of-staff' and running and 'Chief of Staff' in active:
                row = {**row, 'status': 'working', 'kind': 'model', 'execution_kind': 'model', 'run_id': current_id,
                       'event': latest.get('Chief of Staff'), 'detail': 'Actual Chief of Staff model review is inspecting the originating brief and bounded evidence.'}
            merged.append(row)
        roster = merged
        snapshot['activeAgents'] = [{'id':r['id'],'name':r['name'],'role':r['role'],'state':'working' if r['status']=='working' else 'idle',
                                    'status':r['detail'],'atlasStatus':r['status']} for r in roster]
    return {'as_of':atlas['as_of'],'connection':connection,'model_state':model,'agents':roster,'chief':chief,
            'collectors':atlas['collectors'],'runs':runs,'events':events[-50:],'sources':sources,
            'atlas':atlas,'snapshot':snapshot,'transport':{'mode':'authenticated_cached_projection','read_only':True},
            'notice':'Office characters visualize actual AtlasIQ telemetry. Unsupported roles are unavailable. Collector checks are deterministic, not AI activity; no terminal, permissions, fictional chat or simulated work is connected.'}
