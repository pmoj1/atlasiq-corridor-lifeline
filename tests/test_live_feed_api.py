import copy
import json
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from corridor_lifeline.api_v1 import create_app, dispatch
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.mining_intelligence import Intelligence, source_records


class LiveFeedApiTests(unittest.TestCase):
    def test_manual_route_authority_strict_input_acceptance_and_conflict(self):
        with tempfile.TemporaryDirectory() as directory:
            service=MiningService(directory)
            try:
                app=create_app(service);path='/api/v1/live-agents/investigate'
                self.assertEqual(TestClient(app).post(path,json={}).status_code,403)
                headers={'content-type':'application/json'}
                for invalid in ({'url':'https://example.invalid'},{'record_id':4},{'record_id':''},{'record_id':'bad\nrecord'}):
                    self.assertEqual(dispatch(app,'POST',path,headers,json.dumps(invalid).encode())[1],422)
                accepted={'accepted':True,'status':'queued','run_id':None}
                with patch.object(service.live_agents,'request_investigation',return_value=accepted) as request:
                    result,status=dispatch(app,'POST',path,headers,b'{"record_id":"gdelt:123"}')
                    self.assertEqual(status,202);self.assertTrue(result['accepted'])
                    request.assert_called_once_with(record_id='gdelt:123')
                with patch.object(service.live_agents,'request_investigation',return_value={'accepted':False,'status':'budget_blocked','error':'Daily attempt cap reached'}):
                    self.assertEqual(dispatch(app,'POST',path,headers,b'{}')[1],409)
                with patch.object(service.live_agents,'request_investigation',side_effect=ValueError('private exception context')):
                    result,status=dispatch(app,'POST',path,headers,b'{}')
                    self.assertEqual(status,409);self.assertNotIn('private',str(result))
            finally:service.close()

    def test_feed_provenance_is_historical_and_source_linked(self):
        with tempfile.TemporaryDirectory() as directory:
            service=MiningService(directory)
            try:
                record={'id':'gdelt:123','layer':'news','source':'GDELT','source_url':'https://example.org/report',
                        'event_date':'2025-12-11','ingested_at':'2026-12-11T09:00:00Z','observed_at':None,
                        'retrieved_at':'2026-12-11T09:01:00Z','temporal_state':'machine_coded_report_unconfirmed'}
                snapshot={'as_of':'2026-12-11T09:02:00Z','feed_context':{'records':[record],'sources':[],
                          'selection':{'record_id':'gdelt:123'},'gaps':['Historical reference is not current incident proof.']},'limitations':[]}
                run={'id':'feed-proof','fingerprint':'proof','status':'completed','started_at':snapshot['as_of'],
                     'snapshot':copy.deepcopy(snapshot),'result':{'agents':[]}}
                service.live_agents._save_run(run)
                with patch.object(service.live_agents,'snapshot',return_value={'as_of':'2026-12-12T00:00:00Z','feed_context':{'records':[],'sources':[{'status':'stale'}]}}):
                    result=Intelligence(service).provenance('feed-proof')
                self.assertEqual(result['recorded_snapshot'],snapshot)
                self.assertEqual(result['sources'][0]['url'],'https://example.org/report')
                self.assertEqual(result['sources'][0]['event_date'],'2025-12-11')
                self.assertIsNone(result['sources'][0]['observed_at'])
                self.assertIn('Historical reference is not current incident proof.',result['recorded_gaps'])
                self.assertEqual(result['current_freshness']['feeds']['sources'][0]['status'],'stale')
                result['sources'][0]['event_date']='changed'
                self.assertEqual(service.live_agents.get_run('feed-proof')['snapshot'],snapshot)
            finally:service.close()

    def test_canonical_sources_do_not_duplicate_existing_ids(self):
        snapshot={'source_context':{'evidence':[{'id':'event:1','observed_at':None}]},
                  'feed_context':{'records':[{'id':'event:1'},{'id':'gdelt:2'}]}}
        self.assertEqual([r['id'] for r in source_records(snapshot)],['event:1','gdelt:2'])
