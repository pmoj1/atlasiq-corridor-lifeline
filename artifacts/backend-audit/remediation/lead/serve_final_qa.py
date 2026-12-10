"""Isolated final API/browser replay. Actual saved forecasts; no provider/model work."""
from datetime import datetime,timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
import json,os,shutil,signal,tempfile,threading
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.mining_admin import copy_database

os.environ.pop('OPENAI_API_KEY',None);os.environ.pop('OPENAI_MODEL',None)
root=Path(__file__).resolve().parents[4]
evidence=root/'artifacts/backend-audit/remediation/browser';evidence.mkdir(parents=True,exist_ok=True)
folder=Path(tempfile.mkdtemp(prefix='atlasiq-backend-final-qa-'))
backup=copy_database('/Users/a111/.codex/app-data/atlasiq/mining.sqlite3',folder/'mining.sqlite3')
shutil.copyfile('/Users/a111/.codex/app-data/atlasiq/weather-monitor.json',folder/'weather-monitor.json')
service=MiningService(folder)
# Existing real, explicitly captured public USGS snapshot; no fresh source check.
context=json.loads((root/'artifacts/backend-audit/lead/live-usgs-context.json').read_text());src=context['sources'][0]
events=sorted(context['events'],key=lambda x:x['observed_at'],reverse=True)[:20]
service.source_state={'status':src['status'],'fetched_at':src['fetched_at'],'error':src.get('error'),
 'notice':'Captured public USGS audit snapshot; no new source request in this QA service; global context does not establish mine impact.',
 'evidence':[{'id':x['id'],'title':x['title'],'url':x['url'],'observed_at':x['observed_at'],'retrieved_at':src['fetched_at'],'max_age_hours':168,'summary':'Captured USGS earthquake report; no mine impact or supply disruption verified.','lat':x['lat'],'lon':x['lon'],'magnitude':x['magnitude']} for x in events]}
lock=threading.Lock()
class Handler(service.handler()):
 def log_request(self,code='-',size='-'):
  with lock,(evidence/'requests.jsonl').open('a') as output:
   output.write(json.dumps({'at':datetime.now(timezone.utc).isoformat(),'method':self.command,'path':self.path.split('?')[0],'status':code,'scope':'Isolated QA ledger; no headers/bodies/cookies/keys logged'})+'\n')
def stop(*_):raise KeyboardInterrupt
signal.signal(signal.SIGTERM,stop)
with ThreadingHTTPServer(('127.0.0.1',8781),Handler) as server:
 (evidence/'service.json').write_text(json.dumps({'at':datetime.now(timezone.utc).isoformat(),'port':8781,'directory':str(folder),'database_backup':backup,'model':'unconfigured; real credential file not read','monitor':'disabled; copied real forecast retains source times','sources':'Captured earlier real public snapshot, no new source collection'},indent=2)+'\n')
 print('Final isolated QA service ready on127.0.0.1:8781',flush=True)
 try:server.serve_forever()
 except KeyboardInterrupt:pass
 finally:service.close()
