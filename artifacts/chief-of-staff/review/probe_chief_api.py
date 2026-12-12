"""Independent actual HTTP gateway checks; cached source fixtures, no paid/network providers."""
import sys,tempfile,threading,json,unittest
from pathlib import Path
from unittest.mock import patch
from http.server import ThreadingHTTPServer
from urllib.request import Request,urlopen
from urllib.error import HTTPError
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from corridor_lifeline.mining_server import MiningService
from probe_chief_tools import CachedLive,record
class ApiIndependent(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.service=MiningService(self.tmp.name,'x'*32)
  self.service._live_agents=CachedLive([record('flood','floods'),record('road','roads'),record('weather','weather'),record('news','news')])
  self.service._live_agents.stop=lambda:None
  self.server=ThreadingHTTPServer(('127.0.0.1',0),self.service.handler());self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
  self.base=f'http://127.0.0.1:{self.server.server_port}';self.cookie=''
 def tearDown(self):self.server.shutdown();self.server.server_close();self.thread.join();self.service.close();self.tmp.cleanup()
 def req(self,path,body=None,headers=None):
  h={'Origin':self.base,'X-AtlasIQ-Token':self.service.csrf,'Cookie':self.cookie,'Content-Type':'application/json'};h.update(headers or {})
  try:response=urlopen(Request(self.base+path,headers=h,data=None if body is None else json.dumps(body).encode()),timeout=5)
  except HTTPError as error:response=error
  return response.status,json.loads(response.read()),response.headers
 def login(self):
  status,_,headers=self.req('/api/login',{'token':'x'*32});self.assertEqual(status,200);self.cookie=headers['Set-Cookie'].split(';')[0]
 def create(self):
  with patch.object(self.service.chief,'start',return_value=None):status,case,_=self.req('/api/v1/chief/investigations',{'brief':'Inspect the explicit synthetic mine scenario','scope':'mine','allow_paid':False})
  self.assertEqual(status,202);return case
 def test_authentication_csrf_and_strict_input(self):
  self.assertEqual(self.req('/api/v1/chief/investigations')[0],401);self.login()
  self.assertEqual(self.req('/api/v1/chief/investigations',{'brief':'Valid synthetic question'},headers={'X-AtlasIQ-Token':''})[0],403)
  for body in ({'brief':'Valid synthetic question','allow_paid':1},{'brief':'Valid synthetic question','url':'https://example.test/untrusted'},{'brief':'Valid synthetic question','roles':['root-shell']},{'brief':'Valid synthetic question','requirements':[{'id':'bad','role':'sentinel','question':'test','requires_evidence':1}]}):
   self.assertEqual(self.req('/api/v1/chief/investigations',body)[0],422)
  self.assertEqual(self.service._live_agents.requests,0)
 def test_real_route_case_history_events_control_and_no_model(self):
  self.login();case=self.create();identity=case['id'];path='/api/v1/chief/investigations/'+identity
  for _ in range(20):self.service.chief.step(identity)
  status,out,_=self.req(path);self.assertEqual(status,200);self.assertEqual(out['state'],'completed_with_limitations')
  self.assertNotIn('snapshot',out['context']);self.assertNotIn('assessment',out['context']);self.assertGreater(out['context']['evidence_count'],0)
  events=self.req(path+'/events')[1]['items'];self.assertTrue(events);self.assertEqual(self.req(path+'/events?after='+str(events[-1]['id']))[1]['items'],[])
  self.assertEqual(self.req(path+'/events?limit=501')[0],422);self.assertEqual(self.req(path+'/control',{'action':'resume'})[0],409)
  self.assertEqual(self.req(path+'/input',{'context':{'evidence_ids':['invented']}})[0],422)
  self.assertEqual(self.req('/api/v1/chief/investigations/missing')[0],404);self.assertEqual(self.service._live_agents.requests,0)
if __name__=='__main__':unittest.main(verbosity=2)
