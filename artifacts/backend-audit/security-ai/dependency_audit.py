import importlib.metadata as md,json,datetime
from pathlib import Path
from urllib.request import Request,urlopen
packages=sorted([{'name':d.metadata['Name'],'version':d.version}for d in md.distributions()],key=lambda x:x['name'].lower())
out={'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'source':'https://api.osv.dev/v1/querybatch','docs':'https://google.github.io/osv.dev/post-v1-querybatch/','scope':'Installed Python distributions in project .venv; exact package version lookup, no install/upgrade; no container/OS/frontend bundle scan','packages':packages}
try:
 data=json.dumps({'queries':[{'package':{'name':p['name'],'ecosystem':'PyPI'},'version':p['version']}for p in packages]}).encode()
 with urlopen(Request(out['source'],data=data,headers={'Content-Type':'application/json'}),timeout=20)as r:result=json.loads(r.read(2000000))
 out['results']=[{**p,**r}for p,r in zip(packages,result['results'])];out['status']='completed';out['vulnerability_entries']=sum(len(r.get('vulns',[]))for r in result['results']);out['pagination_pending']=any(r.get('next_page_token')for r in result['results'])
except Exception as e:out.update(status='blocked',error_type=type(e).__name__)
Path('artifacts/backend-audit/security-ai/dependency-security.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps({k:v for k,v in out.items()if k not in ('results','packages')},indent=2))
