import copy
from datetime import datetime,timezone
import json
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace
from corridor_lifeline.live_feed_evidence import build_feed_context,MAX_BYTES
from corridor_lifeline.mining_live_agents import LiveAgents,content_fingerprint
from corridor_lifeline.mining_server import Store

NOW=datetime(2026,12,11,10,tzinfo=timezone.utc)
class Cache:
    def __init__(self,features):self.value={'status':'ok','features':features,'sources':[{'id':'source','status':'ok'}]}
    def status(self):return copy.deepcopy(self.value)
class Monitor:
    def status(self):return {'status':'stale','weather':{'status':'stale','sites':[]}}
def feature(key,layer='news',**props):
    return {'id':key,'type':'Feature','geometry':{'type':'Point','coordinates':[115.8,-31.9]},
            'properties':dict(layer=layer,source='Public provider',status='current',simulated=False,
                              source_url='https://example.org/report',observed_at=None,retrieved_at='2026-12-11T10:00:00Z',**props)}
def service(path=None):
    result=SimpleNamespace(monitor=Monitor(),source_state={'evidence':[]},public_origin='',
                           lock=threading.Lock(),news_intelligence=Cache([feature('gdelt:1')]))
    if path:result.store=Store(path)
    return result

class FeedEvidenceTests(unittest.TestCase):
    def test_balanced_layers_selected_identity_and_byte_bound(self):
        s=service();features=[feature('tc:'+str(i),'cyclones') for i in range(200)]
        s.hazard_intelligence=Cache(features);s.open_operations=Cache([feature('road:1','roads'),feature('plane:1','aircraft')])
        x=build_feed_context(s,{}, {},NOW)
        self.assertEqual(len(x['records']),100)
        self.assertTrue({'cyclones','roads','aircraft','news'}.issubset({r['layer'] for r in x['records']}))
        self.assertLessEqual(len(json.dumps(x).encode()),MAX_BYTES)
        selected=build_feed_context(s,{}, {},NOW,'tc:199')
        self.assertEqual(selected['records'][0]['id'],'tc:199')
        self.assertEqual(selected['selection']['record_id'],'tc:199')
        with self.assertRaises(ValueError):build_feed_context(s,{}, {},NOW,'made-up')

    def test_no_synthetic_or_restricted_context_and_no_polygon_vertices(self):
        s=service();synthetic=feature('fake');synthetic['properties']['simulated']=True
        polygon=feature('gdacs:1','floods');polygon['geometry']={'type':'Polygon','coordinates':[[[1,2]]]*10000}
        s.hazard_intelligence=Cache([feature('vic:1','fires',source_id='vic'),synthetic,polygon]);s.public_origin='https://example.org'
        x=build_feed_context(s,{}, {},NOW)
        self.assertNotIn('fake',[r['id'] for r in x['records']]);self.assertNotIn('vic:1',[r['id'] for r in x['records']])
        self.assertNotIn('coordinates',next(r for r in x['records'] if r['id']=='gdacs:1')['geometry'])
        with self.assertRaises(ValueError):build_feed_context(s,{}, {},NOW,'vic:1')

    def test_fingerprint_transport_changes_deduped_but_evidence_changes_not(self):
        s=service();a={'weather_context':{'weather':{}},'feed_context':build_feed_context(s,{}, {},NOW)}
        b=copy.deepcopy(a);b['feed_context']['records'][0]['retrieved_at']='2026-12-11T11:00:00Z'
        self.assertEqual(content_fingerprint(a),content_fingerprint(b))
        b['feed_context']['records'][0]['event_date']='2025-12-11'
        self.assertNotEqual(content_fingerprint(a),content_fingerprint(b))

    def test_manual_works_without_weather_preserves_pause_and_counts_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            s=service(Path(directory)/'data.sqlite3');called=threading.Event();release=threading.Event();completed=threading.Event()
            def analyze(snapshot,on_event=None):
                self.assertIn('gdelt:1',[r['id'] for r in snapshot['feed_context']['records']]);called.set();release.wait(2)
                on_event({'stage':'tool_completed','status':'completed','actor':'Test stub','tool':'read_live_feed','message':'Fixture callback only'})
                completed.set();return {'status':'completed','agents':[],'model_calls':[]}
            agent=LiveAgents(s,ai_fn=analyze,configuration_fn=lambda:{'configured':True})
            try:
                agent.max_runs_per_day=1
                result=agent.request_investigation('gdelt:1');self.assertTrue(result['accepted']);self.assertTrue(called.wait(2))
                self.assertFalse(agent.enabled)
                with self.assertRaises(ValueError):agent.request_investigation('gdelt:1')
                s.news_intelligence.value['features'][0]['properties']['name']='Later cache mutation'
                release.set();self.assertTrue(completed.wait(2))
                with agent.condition:agent.condition.wait_for(lambda:not agent.checking,timeout=2)
                run=agent.get_run(result['run_id'])
                self.assertEqual(run['status'],'completed');self.assertFalse(agent.enabled)
                self.assertNotIn('name',run['snapshot']['feed_context']['records'][0])
                self.assertEqual(agent.request_investigation()['status'],'budget_blocked')
                self.assertEqual(agent.status()['used_today'],1)
            finally:release.set();agent.stop()

    def test_stale_selection_blocked_and_unknown_selection_not_substituted(self):
        with tempfile.TemporaryDirectory() as directory:
            s=service(Path(directory)/'data.sqlite3');s.news_intelligence.value['features'][0]['properties']['status']='stale'
            agent=LiveAgents(s,ai_fn=lambda *_:self.fail('No model call allowed'),configuration_fn=lambda:{'configured':True})
            try:
                self.assertFalse(agent.request_investigation('gdelt:1')['accepted'])
                with self.assertRaises(ValueError):agent.request_investigation('other')
                self.assertEqual(agent.status()['used_today'],0)
            finally:agent.stop()
