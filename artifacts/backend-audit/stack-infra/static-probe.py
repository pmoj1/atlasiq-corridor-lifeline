from pathlib import Path
import subprocess,json,ast,fnmatch,sys,shutil,os,hashlib
ROOT=Path('artifacts/backend-audit/stack-infra');tmp=Path('/tmp/atlasiq-backend-audit-stack');tmp.mkdir(exist_ok=True)
git=lambda *args:subprocess.check_output(['/usr/bin/git',*args],text=True)
paths=git('ls-tree','-r','--name-only','HEAD').splitlines();existing=set(str(p) for p in Path('.').rglob('*') if p.is_file() and '.git' not in p.parts)
python=[];manifests={}
for path in paths:
 if path.endswith('.py'):
  code=git('show','HEAD:'+path)
  try:
   tree=ast.parse(code);refs=[]
   for node in ast.walk(tree):
    if isinstance(node,ast.Import):refs += [a.name for a in node.names]
    elif isinstance(node,ast.ImportFrom):refs.append(('.'*node.level)+(node.module or ''))
   python.append({'path':path,'present_in_working_tree':path in existing,'imports':sorted(set(refs))})
  except SyntaxError as exc:python.append({'path':path,'parse_error':str(exc)})
 if path.endswith(('package.json','requirements.txt','pyproject.toml','pnpm-lock.yaml','uv.lock','.yml','.yaml','Dockerfile','.env.example')) and not path.startswith('artifacts/'):
  if len(git('show','HEAD:'+path))<50000:manifests[path]=git('show','HEAD:'+path)
ROOT.joinpath('full-tree-source-inventory.json').write_text(json.dumps({'tracked_paths':len(paths),'omitted_worktree_paths':sum(p not in existing for p in paths),'source_files':python,'manifest_contents':manifests,'git_head':git('rev-parse','HEAD').strip(),'branch':git('branch','--show-current').strip(),'diff_initial':git('status','--short'),'no_secret_values':'Only tracked source manifests imported; actual key/environment contents not read.'},indent=2))
patterns=[line.strip() for line in Path('deploy/mining-demo/Dockerfile.dockerignore').read_text().splitlines() if line.strip() and not line.startswith('#')]
matched={path:[pattern for pattern in patterns if fnmatch.fnmatch(path,pattern)] for path in paths if path.startswith('corridor_lifeline/') and path.endswith('.py')};matched={p:v for p,v in matched.items() if v}
# Reproduce only omitted source-package startup imports, not a Docker build.
sim=tmp/'docker-context-simulation';package=sim/'corridor_lifeline';package.mkdir(parents=True,exist_ok=True)
for path in paths:
 if path.startswith('corridor_lifeline/') and path.endswith('.py') and path not in matched:
  dest=sim/path;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_text(git('show','HEAD:'+path))
env=os.environ.copy()
for key in ('OPENAI_API_KEY','OPENAI_MODEL','ATLASIQ_ACCESS_TOKEN','ATLASIQ_PUBLIC_ORIGIN'):env.pop(key,None)
env['PYTHONPATH']=str(sim);env['PYTHONDONTWRITEBYTECODE']='1'
command=[sys.executable,'-m','corridor_lifeline.mining_server','--port','0'];probe=subprocess.run(command,cwd=sim,env=env,capture_output=True,text=True,timeout=10)
ROOT.joinpath('docker-context-proof.json').write_text(json.dumps({'method':'Static fnmatch check plus credential-free Python startup from a filtered .py-only package. Docker/Compose build/run NOT executed.','ignore_file':'deploy/mining-demo/Dockerfile.dockerignore','patterns':patterns,'matched_required_python':matched,'command':command,'cwd':str(sim),'exit_code':probe.returncode,'stdout':probe.stdout,'stderr':probe.stderr,'docker_available':shutil.which('docker') is not None,'container_status':'BLOCKED: Docker runtime/daemon unavailable; Python reproduction proves missing-module consequence, not full image behavior'},indent=2))
# Tool availability only; do not dump auth configuration or environment.
ROOT.joinpath('tools-runtime.json').write_text(json.dumps({'tools':{name:shutil.which(name) for name in ['docker','podman','gh','psql','postgres','redis-server','redis-cli','uv','pnpm','npm','ruff','mypy','pyright','pytest','gitleaks','trivy','terraform','caddy']},'node_off_cloud':'v24.22.3 observed directly','git_version':git('--version').strip(),'os_uname':list(os.uname()),'disk_free_bytes':shutil.disk_usage('.').free,'limits':'Absent executable on PATH does not alone prove no remote service; full tree/config/runtime listeners checked separately.'},indent=2))
print(json.dumps({'tracked':len(paths),'omitted':sum(p not in existing for p in paths),'python_files':len(python),'docker_ignored_required':matched,'filtered_startup_exit':probe.returncode,'last_stderr_line':probe.stderr.strip().splitlines()[-1] if probe.stderr.strip() else None},indent=2))
