"""Independent offline audit runner. No external network, credentials or live DB."""
import hashlib,datetime,ipaddress,json,os,platform,socket,subprocess,sys,time,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT));os.chdir(ROOT)
os.environ.pop('OPENAI_API_KEY',None);os.environ.pop('OPENAI_MODEL',None)
original_connect=socket.socket.connect
blocked=[]
def connect(sock,address):
    if isinstance(address,tuple):
        host=address[0]
        try:allowed=ipaddress.ip_address(host).is_loopback
        except ValueError:allowed=host=='localhost'
        if not allowed:
            blocked.append('non-loopback connection blocked')
            raise OSError('Audit forbids external network')
    return original_connect(sock,address)
socket.socket.connect=connect
start=datetime.datetime.now(datetime.timezone.utc).isoformat();clock=time.perf_counter()
suite=unittest.defaultTestLoader.discover('tests')
with Path('artifacts/backend-audit/remediation/tests/full-unittest.log').open('w') as log:
    result=unittest.TextTestRunner(stream=log,verbosity=2).run(suite)
report={'started_at':start,'finished_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'duration_seconds':time.perf_counter()-clock,'command':'.venv/bin/python artifacts/backend-audit/remediation/tests/run_audit_tests.py','equivalent_discovery':'python -m unittest discover -s tests -v','tests_run':result.testsRun,'passed':result.testsRun-len(result.failures)-len(result.errors)-len(result.skipped),'failures':len(result.failures),'errors':len(result.errors),'skipped':len(result.skipped),'expected_failures':len(result.expectedFailures),'unexpected_successes':len(result.unexpectedSuccesses),'success':result.wasSuccessful(),'external_network_attempts_blocked':len(blocked),'environment':{'python':sys.version,'executable':sys.executable,'prefix':sys.prefix,'platform':platform.platform(),'working_directory':str(ROOT),'git_commit':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),'branch':subprocess.check_output(['git','branch','--show-current'],text=True).strip(),'safety':'OpenAI environment credentials removed in audit subprocess; socket connections restricted to loopback. No real application database loaded.'}}
report['working_tree_dirty']=bool(subprocess.check_output(['git','status','--porcelain'],text=True).strip())
report['source_sha256']={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ROOT/'corridor_lifeline').rglob('*')) if p.is_file() and p.suffix in ('.py','.js','.mjs','.html','.css') and 'vendor' not in p.parts}
Path('artifacts/backend-audit/remediation/tests/test-results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2));sys.exit(0 if result.wasSuccessful() else 1)
