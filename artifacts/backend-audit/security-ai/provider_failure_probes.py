import json,os,socket,sys
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT))
from corridor_lifeline.mining_ai import analyze_live_feed
results=[]
with patch.dict(os.environ,{'OPENAI_API_KEY':'offline-fake','OPENAI_MODEL':'offline-mock'}),patch.object(socket.socket,'connect',side_effect=AssertionError('Network forbidden')):
 for kind,exc in [('unauthorized',HTTPError('https://api.openai.com/v1/responses',401,'private upstream detail',{},None)),('rate_limit',HTTPError('https://api.openai.com/v1/responses',429,'private upstream detail',{},None)),('timeout',TimeoutError('private upstream detail')),('malformed',ValueError('private upstream detail'))]:
  def fail(_payload):raise exc
  r=analyze_live_feed({'weather_context':{'weather':{'sites':[]}}},request_fn=fail)
  results.append({'case':kind,'status':r['status'],'narrative_empty':r.get('narrative')=='','error':r.get('error'),'upstream_private_detail_leaked':'private upstream detail'in json.dumps(r),'passed':r['status']=='error' and r.get('narrative')==''and'private upstream detail'not in json.dumps(r)})
Path('artifacts/backend-audit/security-ai/provider-failure-results.json').write_text(json.dumps(results,indent=2)+'\n');print(json.dumps({'cases':len(results),'passed':sum(x['passed']for x in results)}))
