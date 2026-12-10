"""Isolated HTTP and direct-ASGI security probes; no production service."""
import ipaddress,json,os,socket,sys,tempfile,threading,time
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT))
os.environ.pop('OPENAI_API_KEY',None);os.environ.pop('OPENAI_MODEL',None)
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.api_v1 import create_app
from fastapi.testclient import TestClient
original=socket.socket.connect
out=[]
def guard(sock,address):
 if isinstance(address,tuple)and not ipaddress.ip_address(address[0]).is_loopback:raise AssertionError('External network forbidden')
 return original(sock,address)
with tempfile.TemporaryDirectory() as tmp,patch.object(socket.socket,'connect',guard):
 service=MiningService(tmp,'audit-shared-token'+'x'*32,public_origin='https://audit.example.test');server=ThreadingHTTPServer(('127.0.0.1',0),service.handler());thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();base='http://127.0.0.1:'+str(server.server_port);cookie=''
 def request(name,path,body=None,headers=None,expected=200):
  h={'Origin':base,'X-AtlasIQ-Token':service.csrf,'Cookie':cookie};h.update(headers or {})
  if body is not None:h['Content-Type']='application/json'
  try:r=urlopen(Request(base+path,data=body,headers=h),timeout=3)
  except HTTPError as e:r=e
  raw=r.read();out.append({'name':name,'actual':r.status,'expected':expected,'passed':r.status==expected});return r.headers,raw
 try:
  request('unauthenticated typed data','/api/v1/sites',expected=401)
  request('Host reject','/api/v1/sites',headers={'Host':'evil.invalid'},expected=403)
  request('cross-origin login reject','/api/login',json.dumps({'token':service.access_token}).encode(),{'Origin':'https://evil.invalid'},403)
  h,_=request('valid login','/api/login',json.dumps({'token':service.access_token}).encode());cookie=h['Set-Cookie'].split(';')[0]
  out.append({'name':'Secure HttpOnly SameSiteStrict cookie','passed':all(v in h['Set-Cookie']for v in ['Secure','HttpOnly','SameSite=Strict','Max-Age=28800'])})
  request('authenticated typed network','/api/v1/sites')
  request('CSRF reject','/api/v1/continuity/scenarios',b'{}',{'X-AtlasIQ-Token':''},403)
  request('nonfinite input rejected','/api/v1/continuity/scenarios',b'{"inputs":{"fuel_l":NaN}}',expected=400)
  request('oversized body rejected','/api/v1/continuity/scenarios',b'{"x":"'+b'x'*32768+b'"}',expected=400)
  request('static traversal unavailable','/assets/../mining_credentials.py',expected=404)
  for sid in service.sessions:service.sessions[sid]=time.time()-1
  request('expired session rejected','/api/v1/sites',expected=401)
  direct=TestClient(create_app(service)).get('/api/v1/sites',headers={'X-AtlasIQ-Authorized':'true'})
  out.append({'name':'direct ASGI forged authorization header rejected','actual':direct.status_code,'expected':403,'passed':direct.status_code==403})
 finally:server.shutdown();server.server_close();thread.join();service.close()
Path('artifacts/backend-audit/security-ai/api-probes.json').write_text(json.dumps({'scope':'Ephemeral loopback service and isolated SQLite, no real credentials/provider calls','cases':out,'passed':sum(bool(x['passed'])for x in out),'total':len(out)},indent=2)+'\n');print(json.dumps({'passed':sum(bool(x['passed'])for x in out),'total':len(out),'failures':[x for x in out if not x['passed']]},indent=2))
