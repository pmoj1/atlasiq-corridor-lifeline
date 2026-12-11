"""Read-only projection of cached collection, candidates and model executions.

No collector refresh, model invocation, snapshot mutation or enable operation.
Candidate rows are feed records, never evidence that a model investigated them.
"""
from collections import Counter
from datetime import datetime,timezone
import json
from pathlib import Path
from types import SimpleNamespace
from .live_feed_evidence import compact,build_feed_context,stamp

LAYERS=('floods','fires','cyclones','roads','news','events','weather','aircraft')

def utcnow():return datetime.now(timezone.utc)
def _text(value,limit=500):return value[:limit] if isinstance(value,str) else None

def _peek(service,name):
    # Existing lazy services must not be initialized by this read-only view:
    # constructing LiveAgents, for example, performs ledger initialization.
    state=getattr(service,'__dict__',{})
    if '_'+name in state:return state['_'+name]
    return getattr(service,name,None)

def _read(service,name):
    try:
        collector=_peek(service,name)
        if collector is None:return {'status':'not_initialized'},None
        value=collector.status()
        if not isinstance(value,dict):raise ValueError('Invalid cached status')
        if name=='global_intelligence':
            for field in ('events','australia'):
                nested=value.get(field,{})
                if not isinstance(nested,dict) or not isinstance(nested.get('features' if field=='events' else 'sites',[]),list):raise ValueError('Malformed global cache')
        elif name=='monitor':
            weather=value.get('weather') or {}
            if not isinstance(weather,dict) or not isinstance(weather.get('sites',[]),list):raise ValueError('Malformed weather cache')
        elif not isinstance(value.get('features',[]),list):raise ValueError('Malformed feature cache')
        return value,collector
    except Exception:return {'status':'unavailable','error':True},None

def _count(snapshot,kind):
    if snapshot.get('status') in ('unavailable','not_initialized'):return None
    if kind=='global':
        events=snapshot.get('events',{});weather=snapshot.get('australia',{})
        return len(events.get('features',[]))+len(weather.get('sites',[]))
    if kind=='monitor':return len((snapshot.get('weather') or {}).get('sites',[]))
    return len(snapshot.get('features',[]))

def _coverage(snapshot,kind):
    if kind=='global':return 'Cached worldwide USGS context and 17 Australian reference-point forecasts; not comprehensive intelligence.'
    if kind=='monitor':return 'Four illustrative mine-reference point forecasts; no verified operating telemetry.'
    coverage=snapshot.get('coverage')
    if isinstance(coverage,str):return coverage[:600]
    names=[layer.get('coverage') for layer in snapshot.get('layers',[]) if isinstance(layer,dict) and isinstance(layer.get('coverage'),str)]
    return '; '.join(dict.fromkeys(names))[:1000] or 'Coverage not established from cached source metadata.'

def _worker(service,now):
    unknown={'status':'not_available','heartbeat_fresh':False,'scope':'Optional local deterministic workflow worker; no model/provider readiness inferred.'}
    try:
        store=getattr(service,'store',None);path=getattr(store,'path',None)
        if path is None:return unknown
        root=Path(path).parent.resolve();candidate=root/'workflow-worker-status.json'
        if candidate.is_symlink():return dict(unknown,status='invalid',notice='Worker heartbeat symlink not accepted.')
        with candidate.open('rb') as source:raw=source.read(16385)
        if len(raw)>16384:raise ValueError('Oversize heartbeat')
        value=json.loads(raw);checked=stamp(value.get('checked_at'))
        if checked is None:raise ValueError('Missing heartbeat timestamp')
        age=(now-checked).total_seconds();fresh=-1<=age<=10
        last_tick=value.get('last_successful_tick_at')
        if last_tick is not None and stamp(last_tick) is None:raise ValueError('Invalid last tick timestamp')
        status=value.get('status')
        if status not in ('running','degraded','stopped'):raise ValueError('Unknown worker state')
        return {'status':status if fresh or status=='stopped' else 'stale','heartbeat_fresh':fresh,
            'checked_at':value.get('checked_at'),'last_successful_tick_at':value.get('last_successful_tick_at'),
            'scope':unknown['scope'],'notice':'Recent self-reported heartbeat only; does not independently prove process liveness.'}
    except FileNotFoundError:return unknown
    except (OSError,ValueError,TypeError,AttributeError):return dict(unknown,status='invalid',notice='Worker heartbeat unavailable or invalid.')

def dashboard(service):
    now=utcnow();specs=(('global_intelligence','global','Global context and Australia forecasts'),
        ('hazard_intelligence','hazards','Hazard reports and provider areas'),('open_operations','operations','Road notices and reported aircraft'),
        ('news_intelligence','news','Machine-coded news events'),('monitor','monitor','Mine reference forecasts'))
    snapshots={};collectors=[];gaps=[]
    for attribute,identity,name in specs:
        snapshot,collector=_read(service,attribute);snapshots[attribute]=snapshot
        count=_count(snapshot,identity)
        public=bool(getattr(service,'public_origin',''))
        if public and identity=='hazards' and count is not None:count=sum(f.get('properties',{}).get('source_id')!='vic' for f in snapshot.get('features',[]) if isinstance(f,dict))
        fetched=snapshot.get('fetched_at') or snapshot.get('retrieved_at') or snapshot.get('last_check_at')
        if identity=='global':fetched=max((str(snapshot.get(k,{}).get('fetched_at') or '') for k in ('events','australia')),default='') or None
        alive=snapshot.get('scheduler_alive')
        if type(alive) is not bool:
            worker=getattr(collector,'thread',None) if collector is not None else None
            alive=bool(worker and worker.is_alive()) if collector is not None and hasattr(collector,'thread') else None
        collectors.append({'id':identity,'name':name,'status':_text(snapshot.get('status')) or 'unknown',
            'checking':snapshot.get('checking') is True,'enabled':snapshot.get('enabled') is True,
            'scheduler_alive':alive,
            'next_check_at':_text(snapshot.get('next_check_at')),'fetched_at':_text(fetched),'record_count':count,
            'error':'Cached collector reports an error; inspect source details.' if snapshot.get('error') else None,
            'coverage':_coverage(snapshot,identity)})
        if count is None:gaps.append(name+' cached state is unavailable or not initialized.')
    # Reuse bounded projections without asking LiveAgents.snapshot(), which
    # updates analysis coverage. Proxy collectors return the already read cache.
    proxy=SimpleNamespace(public_origin=getattr(service,'public_origin',''))
    for attribute in ('global_intelligence','hazard_intelligence','open_operations','news_intelligence'):
        cached=snapshots[attribute];setattr(proxy,attribute,SimpleNamespace(status=lambda cached=cached:cached))
    source_context=getattr(service,'source_state',{})
    if not isinstance(source_context,dict):source_context={}
    try:context=build_feed_context(proxy,snapshots['monitor'],source_context,now)
    except Exception:context={'records':[],'coverage':{},'gaps':['Compact evidence projection unavailable.']}
    # Draw a balanced queue from actual compact records, including source sets
    # which might have fallen outside the model context's priority cap.
    records={r['id']:r for r in context.get('records',[]) if isinstance(r,dict) and isinstance(r.get('id'),str)}
    public=bool(getattr(service,'public_origin',''));by_layer=Counter()
    global_snapshot=snapshots['global_intelligence'];all_feature_sets=[global_snapshot.get('events',{}).get('features',[])]
    all_feature_sets.extend(snapshots[name].get('features',[]) for name in ('hazard_intelligence','open_operations','news_intelligence'))
    for features in all_feature_sets:
        if not isinstance(features,list):continue
        for feature in features:
            item=compact(feature,public)
            if item is None:continue
            by_layer[item['layer']]+=1
            records.setdefault(item['id'],item)
    weather_count=len(global_snapshot.get('australia',{}).get('sites',[]))+len((snapshots['monitor'].get('weather') or {}).get('sites',[]))
    by_layer['weather']=weather_count
    buckets={layer:[] for layer in LAYERS}
    for record in records.values():
        if record.get('layer') in buckets:buckets[record['layer']].append(record)
    for values in buckets.values():values.sort(key=lambda r:(r.get('status') not in ('current','ok','partial','forecast'),r['id']))
    queue=[]
    while len(queue)<20 and any(buckets.values()):
        for layer in LAYERS:
            if not buckets[layer] or len(queue)>=20:continue
            item=dict(buckets[layer].pop(0));healthy=item.get('status') in ('current','ok','partial','forecast')
            item['candidate_status']='candidate' if healthy else 'stale_or_unknown'
            item['analysis_status']='not_assessed_by_dashboard'
            basis=next((key for key in ('observed_at','valid_at','geometry_date','ingested_at','retrieved_at') if item.get(key)),None)
            item.update(time=item.get(basis) if basis else None,time_basis=basis)
            queue.append(item)
    try:
        agents=_peek(service,'live_agents')
        model=agents.status(include_snapshots=False) if agents is not None else {'status':'not_initialized'}
        if not isinstance(model,dict):raise ValueError('Invalid model state')
    except Exception:model={'status':'unavailable','used_today':None,'error':True};agents=None
    checking=model.get('checking') if type(model.get('checking')) is bool else bool(getattr(agents,'checking',False))
    model_state={key:model.get(key) for key in ('status','enabled','used_today','max_runs_per_day','worker_alive','next_check_at')}
    model_state.update(checking=checking,manual_request_pending=model.get('manual_request_pending') is True,
        persistence_pending=model.get('persistence_pending') is True,error='Model service reports a blocked/error state; inspect agent details.' if model.get('error') else None)
    # Metadata only: never include immutable snapshots, full model output,
    # credentials/configuration or raw collector/provider responses.
    runs=[]
    run_rows=model.get('runs') if isinstance(model.get('runs'),list) else []
    for run in run_rows[:10]:
        if not isinstance(run,dict):continue
        runs.append({k:run.get(k) for k in ('id','status','started_at','finished_at','analysis_type','execution_status','provider_attempted','trigger') if k in run and type(run[k]) in (str,int,float,bool,type(None))})
    events=[]
    event_rows=model.get('events') if isinstance(model.get('events'),list) else []
    for event in event_rows[-30:]:
        if isinstance(event,dict):events.append({k:event.get(k) for k in ('id','at','run_id','stage','status','actor','tool') if k in event and type(event[k]) in (str,int,float,bool,type(None))})
    counts=[c['record_count'] for c in collectors]
    return {'as_of':now.isoformat(),'collectors':collectors,'model_state':model_state,
        'totals':{'records':sum(counts) if all(type(c) is int for c in counts) else None,'known_records':sum(c for c in counts if type(c) is int),
            'by_layer':dict(by_layer),'queue_count':len(queue),'queue_current_candidates':sum(r['candidate_status']=='candidate' for r in queue),
            'unknown_collectors':sum(c is None for c in counts),'basis':'Collector cached-record counts; queue is a bounded candidate selection and may include legacy context.'},
        'queue':queue,'recent':{'runs':runs,'events':events},'workflow_worker':_worker(service,now),
        'gaps':gaps+context.get('gaps',[])[:12],
        'notice':'Read-only cached operational view. Candidate records do not establish model investigation, verified impact or autonomous action.'}
