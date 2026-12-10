"""Bounded owned-repository/history scan; output locations/types only, no values."""
import collections,json,re,shutil,subprocess
from pathlib import Path
root=Path.cwd(); patterns={'openai_key':re.compile(rb'sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}'),'aws_access_id':re.compile(rb'AKIA[0-9A-Z]{16}'),'github_token':re.compile(rb'(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})'),'private_key':re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----')}
report={'scope':'Git tracked working files and all reachable Git blobs; owned repository only; no credential file read','tools':{x:shutil.which(x)for x in ['gitleaks','trufflehog','pip-audit','bandit','osv-scanner','safety','trivy']},'matches':[],'scanned_worktree_files':0,'scanned_history_blobs':0,'skipped_large_blobs':0,'limits':{'per_blob_bytes':3000000,'aggregate_bytes':100000000}}
def scan(data,path,scope,oid=None):
 for kind,pattern in patterns.items():
  matches=list(pattern.finditer(data))
  if matches:report['matches'].append({'path':path,'type':kind,'count':len(matches),'scope':scope,**({'blob':oid}if oid else{})})
for name in subprocess.check_output(['git','ls-files','-z']).split(b'\0'):
 if not name:continue
 p=root/name.decode()
 if p.is_file() and not p.is_symlink() and p.stat().st_size<=3000000:
  scan(p.read_bytes(),str(p.relative_to(root)),'tracked-working-tree');report['scanned_worktree_files']+=1
objects=subprocess.check_output(['git','rev-list','--objects','--all'],text=True).splitlines();total=0
for item in objects:
 oid,_,path=item.partition(' ')
 meta=subprocess.check_output(['git','cat-file','-t',oid],text=True).strip()
 if meta!='blob':continue
 size=int(subprocess.check_output(['git','cat-file','-s',oid]))
 if size>3000000 or total+size>100000000:report['skipped_large_blobs']+=1;continue
 data=subprocess.check_output(['git','cat-file','blob',oid]);total+=len(data);scan(data,path,'reachable-history',oid);report['scanned_history_blobs']+=1
report['history_scanned_bytes']=total;report['finding_note']='Pattern candidates require review; test fixtures/placeholders can match. No entropy/complete vendor image scanner available; no clean-secret guarantee.'
Path('artifacts/backend-audit/security-ai/security-scan-results.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({k:v for k,v in report.items()if k!='matches'},indent=2));print('candidate_location_count',len(report['matches']))
