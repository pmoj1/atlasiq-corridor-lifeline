"""Independent bounded model harness tests with injected provider only."""
import sys,copy,json,unittest,os
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from corridor_lifeline.mining_ai import analyze_live_feed,_live_feed_context,ModelBudgetError
class BudgetIndependent(unittest.TestCase):
 def snapshot(self,budget=32000):return {'investigation_brief':'Inspect source:test source facts','model_token_budget':budget,'feed_context':{'records':[{'id':'source:test','layer':'weather','status':'forecast','name':'Offline weather fixture','rain_mm':3}],'sources':[],'selection':{}},'source_context':{'evidence':[]},'weather_context':{}}
 def provider(self,calls,total=100):
  def execute(payload):
   calls.append(copy.deepcopy(payload));choice=payload.get('tool_choice')
   base={'id':'offline-response-'+str(len(calls)),'model':'offline-model','status':'completed','usage':{'total_tokens':total}}
   if isinstance(choice,dict):base['output']=[{'type':'function_call','name':choice['name'],'arguments':'{}','call_id':'offline-call-'+str(len(calls))}]
   else:
    finding={'summary':'Source record reports a value of 3. Human assessment remains required.','findings':[{'source_id':'source:test','finding':'Source record value: 3.'}],'gaps':[],'requires_human_review':True}
    base['output']=[{'type':'message','content':[{'type':'output_text','text':json.dumps(finding)}]}]
   return base
  return execute
 def execute(self,snapshot,calls,total=100):
  with patch.dict(os.environ,{'OPENAI_API_KEY':'offline-fake-not-transmitted','OPENAI_MODEL':'offline-model'}):return analyze_live_feed(snapshot,request_fn=self.provider(calls,total))
 def test_tiny_budget_prevents_any_provider_request(self):
  calls=[];out=self.execute(self.snapshot(1),calls);self.assertEqual(calls,[]);self.assertEqual(out['model_calls'],[])
 def test_post_provider_overrun_keeps_actual_receipt(self):
  calls=[];out=self.execute(self.snapshot(12000),calls,20000)
  self.assertEqual(len(calls),1);self.assertEqual(len(out['model_calls']),1);self.assertEqual(out['model_calls'][0]['response_id'],'offline-response-1')
 def test_successful_pair_keeps_four_actual_injected_receipts(self):
  calls=[];out=self.execute(self.snapshot(),calls);self.assertEqual(out['status'],'completed');self.assertEqual(len(calls),4);self.assertEqual(len(out['model_calls']),4)
 def test_chief_context_is_bounded_preserves_first_record(self):
  raw=self.snapshot();raw['feed_context']['records']=[{'id':'source:'+str(i),'layer':'news','title':'Large offline metadata '*100,'notice':'Description '*300} for i in range(100)]
  raw['weather_context']={'weather':{'sites':[{'name':'Offline point','hours':[{'time':'2030-01-01T00:00:00+00:00','rain_mm':i} for i in range(400)]} for _ in range(30)]}}
  out=_live_feed_context(raw);self.assertLessEqual(len(json.dumps(out,allow_nan=False).encode()),8000);self.assertEqual(out['feed_context']['records'][0]['id'],'source:0');self.assertLessEqual(len(out['feed_context']['records']),8)
if __name__=='__main__':unittest.main(verbosity=2)
