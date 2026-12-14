"""Saved evidence projection, auth and honest missing-source behavior."""
from http.server import ThreadingHTTPServer
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from corridor_lifeline.historical_replays import replay_cases
from corridor_lifeline.mining_server import MiningService

class HistoricalReplayTests(unittest.TestCase):
    def test_saved_results_and_financial_labels(self):
        cases={c['id']:c for c in replay_cases()['cases']}
        self.assertEqual(set(cases), {'sissingue','bhp'})
        self.assertEqual(cases['sissingue']['scenario']['base_usd'],149479)
        self.assertEqual(cases['sissingue']['scenario']['downside_usd'],-51917)
        self.assertIn('not historical savings',cases['sissingue']['scenario']['summary'])
        sis=cases['sissingue']
        self.assertIn('165,000 t at 1.31', str(sis['real_metrics']))
        self.assertIn('not been admitted', sis['test']['summary'])
        self.assertIn('216 hourly', str(sis['test']['results']))
        self.assertIn('after the 1 July cutoff', str(sis['test']['limits']))
        self.assertIn('not incremental action costs', str(sis['scenario']['assumptions']))
        self.assertEqual(sis['test']['verdict'], 'Early warning not demonstrated')
        self.assertFalse(cases['bhp']['scenario']['available'])
        self.assertIsNone(cases['bhp']['scenario']['base_usd'])
        self.assertIn('UNKNOWN',cases['bhp']['test']['results'][0]['value'])
        self.assertIn('WATCH',cases['bhp']['test']['results'][1]['value'])
        for case in cases.values():
            self.assertTrue(case['sources'])
            self.assertTrue(case['test']['limits'])

    def test_gateway_auth_and_unavailable_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            service=MiningService(tmp,'k'*32)
            server=ThreadingHTTPServer(('127.0.0.1',0),service.handler())
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            base=f'http://127.0.0.1:{server.server_port}'
            try:
                for path in ('/evidence-replays','/api/historical-replays'):
                    with self.assertRaises(HTTPError) as err:urlopen(base+path,timeout=5)
                    self.assertEqual(err.exception.code,401)
                request=Request(base+'/api/login',data=json.dumps({'token':'k'*32}).encode(),headers={'Origin':base,'X-AtlasIQ-Token':service.csrf,'Content-Type':'application/json'})
                cookie=urlopen(request,timeout=5).headers['Set-Cookie'].split(';')[0]
                request=Request(base+'/api/historical-replays',headers={'Cookie':cookie})
                result=json.load(urlopen(request,timeout=5));self.assertEqual(len(result['cases']),2)
                html=urlopen(Request(base+'/evidence-replays',headers={'Cookie':cookie}),timeout=5).read()
                self.assertIn(b'evidence-replays.js',html)
                with patch('corridor_lifeline.historical_replays.replay_cases',side_effect=FileNotFoundError):
                    with self.assertRaises(HTTPError) as err:urlopen(request,timeout=5)
                    self.assertEqual(err.exception.code,503)
                    self.assertIn('No result is assumed',json.load(err.exception)['error'])
            finally:
                server.shutdown();server.server_close();thread.join();service.close()
