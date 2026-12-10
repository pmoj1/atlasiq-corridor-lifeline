"""Isolated fixture-only release measurements. Never calls mining_server.main."""
from pathlib import Path
import os,sys,json,time,socket,sqlite3,threading,statistics,resource,urllib.request,concurrent.futures
for key in ('OPENAI_API_KEY','OPENAI_MODEL','ATLASIQ_ACCESS_TOKEN','ATLASIQ_PUBLIC_ORIGIN','WORLD_MONITOR_API_KEY'):
 os.environ.pop(key,None)
ROOT=Path('/tmp/atlasiq-backend-audit-stack/runtime');ROOT.mkdir(parents=True,exist_ok=True)
EVIDENCE=Path('artifacts/backend-audit/stack-infra')
blocked=[];original_connect=socket.socket.connect
def guarded_connect(sock,address):
 if isinstance(address,tuple) and address[0] not in ('127.0.0.1','::1','localhost'):
  blocked.append(str(address[0]));raise OSError('Audit outbound network disabled')
 return original_connect(sock,address)
socket.socket.connect=guarded_connect
from corridor_lifeline import mining_server,mining, mining_credentials
mining_credentials.load_credentials=lambda *a,**k: (_ for _ in ()).throw(RuntimeError('Private credential reads forbidden by audit'))
from http.server import ThreadingHTTPServer
started=time.perf_counter();service=mining_server.MiningService(ROOT);server=ThreadingHTTPServer(('127.0.0.1',0),service.handler());port=server.server_port
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
base=f'http://127.0.0.1:{port}';opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def request(path):
 t=time.perf_counter()
 try:
  with opener.open(base+path,timeout=10) as response:raw=response.read();status=response.status
  return {'path':path,'status':status,'bytes':len(raw),'ms':(time.perf_counter()-t)*1000}
 except Exception as e:return {'path':path,'status':'error','error_type':type(e).__name__,'ms':(time.perf_counter()-t)*1000}
first=request('/api/v1/health/ready');ready_ms=(time.perf_counter()-started)*1000
# Seed saved synthetic assessment directly; this is this process's new isolated ledger.
assessment=service.store.save(mining.demo_scenario())
paths=['/api/health','/api/v1/health/ready','/api/v1/operations/network','/api/mining/history','/api/mining/monitor','/assets/mining.js','/assets/vendor/maplibre-gl.mjs']
serial=[request(path) for path in paths for _ in range(10)]
batches=[]
for workers in (1,4,8):
 t=time.perf_counter()
 with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:rows=list(pool.map(request,['/api/v1/operations/network','/api/mining/history','/api/v1/health/ready']*16))
 batches.append({'concurrency':workers,'requests':len(rows),'wall_seconds':time.perf_counter()-t,'errors':sum(r['status']!=200 for r in rows),'median_ms':statistics.median(r['ms'] for r in rows),'max_ms':max(r['ms'] for r in rows),'requests_detail':rows})
with service.store.connect() as db:
 integrity=db.execute('PRAGMA integrity_check').fetchone()[0];tables=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")];counts={name:db.execute('SELECT COUNT(*) FROM "'+name+'"').fetchone()[0] for name in tables};query=[]
 for _ in range(100):
  t=time.perf_counter();db.execute('SELECT payload FROM assessments WHERE id=?',(assessment['assessment_id'],)).fetchone();query.append((time.perf_counter()-t)*1000)
usage=resource.getrusage(resource.RUSAGE_SELF)
t=time.perf_counter();server.shutdown();server.server_close();service.close();thread.join(timeout=3);shutdown_ms=(time.perf_counter()-t)*1000
result={'baseline':'f77946e','scope':'One new isolated fixture ledger/service, no main mutations, no monitoring/provider/model calls, not enterprise load or container performance','method':{'runtime':sys.version,'machine':os.uname().machine,'host_cpus':os.cpu_count(),'port':port,'network':'Only loopback socket.connect allowed','credential_policy':'Environment model variables unset; credential loader forbidden; main() not called','timer':'time.perf_counter','serial_per_path':10,'concurrency_requests_per_level':48},'cold_start_through_first_typed_readiness_ms':ready_ms,'first_readiness':first,'serial':serial,'serial_summary':{path:{'median_ms':statistics.median(r['ms'] for r in serial if r['path']==path),'max_ms':max(r['ms'] for r in serial if r['path']==path),'status_counts':{str(code):sum(r['path']==path and r['status']==code for r in serial) for code in set(r['status'] for r in serial if r['path']==path)}} for path in paths},'concurrent':batches,'database':{'path':str(service.store.path),'integrity':integrity,'counts':counts,'primary_key_lookup_100_median_ms':statistics.median(query),'primary_key_lookup_100_max_ms':max(query)},'process_usage':{'maxrss_bytes_macos':usage.ru_maxrss,'user_cpu_seconds':usage.ru_utime,'system_cpu_seconds':usage.ru_stime,'caveat':'Whole probe process high-water RSS includes API/server/client/test harness; not isolated server heap and not steady-state cloud sizing'},'shutdown_ms':shutdown_ms,'server_thread_alive_after_close':thread.is_alive(),'outbound_attempts_blocked':blocked,'provider_or_model_requests':0}
(EVIDENCE/'runtime-performance.json').write_text(json.dumps(result,indent=2));print(json.dumps({'ready_ms':ready_ms,'shutdown_ms':shutdown_ms,'serial':result['serial_summary'],'concurrent':[{k:v for k,v in b.items() if k!='requests_detail'} for b in batches],'integrity':integrity,'maxrss':usage.ru_maxrss,'blocked':blocked},indent=2))
