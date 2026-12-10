import json
import os
import unittest
from unittest.mock import patch
from corridor_lifeline.mining_ai import analyze_live_feed


class LiveAITests(unittest.TestCase):
    def fixture(self, citation='weather:Demo mine', gaps=None):
        calls=[]
        def request(payload):
            calls.append(payload)
            if len(calls)%2:
                name=payload['tools'][0]['name']
                return {'id':'tool-'+str(len(calls)), 'usage':{'input_tokens':12,'output_tokens':4},
                        'output':[{'type':'function_call','name':name,'arguments':'{}','call_id':name}]}
            finding={'summary':'Actual forecast snapshot requires review.', 'findings':[{'source_id':citation,'finding':'Point forecast context only.'}],
                     'gaps':gaps if gaps is not None else ['Model initialization unknown.'], 'requires_human_review':True}
            return {'id':'answer-'+str(len(calls)), 'usage':{'input_tokens':24,'output_tokens':30},
                    'output':[{'type':'message','content':[{'type':'output_text','text':json.dumps(finding)}]}]}
        return calls,request

    def test_two_actual_roles_tools_receipts_and_no_operational_inputs(self):
        calls,request=self.fixture();events=[]
        snapshot={'weather_context':{'weather':{'sites':[{'name':'Demo mine','hours':[]}]}},'source_context':{'evidence':[]}}
        with patch.dict(os.environ,{'OPENAI_API_KEY':'test-only','OPENAI_MODEL':'fixture'}):
            result=analyze_live_feed(snapshot,on_event=events.append,request_fn=request)
        self.assertEqual(result['status'],'completed');self.assertEqual(len(calls),4)
        self.assertEqual(len(result['agents']),2);self.assertEqual(len(result['model_calls']),4)
        self.assertTrue(all(not call['store'] for call in calls))
        self.assertNotIn('test-only',json.dumps(calls));self.assertTrue(events)
        self.assertNotIn('fuel_l',json.dumps(calls))

    def test_unsupported_citation_and_malformed_gap_rejected(self):
        for citation,gaps in [('invented-source',None),('weather:Demo mine',[{'not':'a string'}])]:
            calls,request=self.fixture(citation,gaps)
            with patch.dict(os.environ,{'OPENAI_API_KEY':'test-only','OPENAI_MODEL':'fixture'}):
                result=analyze_live_feed({'weather_context':{'weather':{'sites':[{'name':'Demo mine'}]}}},request_fn=request)
            self.assertEqual(result['status'],'error');self.assertEqual(len(calls),2)
            self.assertEqual(result['narrative'],'')
