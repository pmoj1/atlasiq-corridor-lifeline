import importlib.util
import tempfile
import unittest


@unittest.skipUnless(importlib.util.find_spec('fastapi'), 'Typed API requires the documented project environment')
class TypedAPITests(unittest.TestCase):
    def test_shared_domain_validation_openapi_and_gateway_boundary(self):
        from corridor_lifeline.api_v1 import create_app, dispatch
        from corridor_lifeline.mining_server import MiningService
        from corridor_lifeline.mining import demo_scenario
        from fastapi.testclient import TestClient
        import json
        with tempfile.TemporaryDirectory() as tmp:
            service=MiningService(tmp)
            try:
                app=create_app(service)
                data,status=dispatch(app,'GET','/api/v1/sites',{})
                self.assertEqual(status,200);self.assertTrue(data['items'][0]['simulated'])
                data,status=dispatch(app,'GET','/api/v1/openapi.json',{})
                self.assertEqual(status,200);self.assertIn('/api/v1/continuity/scenarios',data['paths'])
                scenario=demo_scenario()
                body={'inputs':scenario['inputs'],'options':scenario['options']}
                data,status=dispatch(app,'POST','/api/v1/continuity/scenarios',{'content-type':'application/json'},json.dumps(body).encode())
                self.assertEqual(status,201);self.assertAlmostEqual(data['comparison']['baseline']['exposure_aud'],240000)
                self.assertEqual(service.store.load(data['assessment_id'])['assessment_id'],data['assessment_id'])
                body['inputs']['fuel_l']=True
                _,status=dispatch(app,'POST','/api/v1/continuity/scenarios',{'content-type':'application/json'},json.dumps(body).encode())
                self.assertEqual(status,422)
                self.assertEqual(TestClient(app).get('/api/v1/sites').status_code,403)
            finally:service.close()

    def test_intelligence_and_incident_routes_are_typed_and_authenticated(self):
        import json
        from fastapi.testclient import TestClient
        from corridor_lifeline.api_v1 import create_app, dispatch
        from corridor_lifeline.mining_server import MiningService
        with tempfile.TemporaryDirectory() as tmp:
            service = MiningService(tmp)
            try:
                app = create_app(service)
                headers = {'content-type': 'application/json'}
                incident_id = service.domain.network()['incidents'][0]['id']
                for path in ('/api/v1/intelligence/briefing', '/api/v1/ai/connection',
                             f'/api/v1/incidents/{incident_id}', f'/api/v1/incidents/{incident_id}/audit',
                             '/api/v1/live-agents/runs/missing/provenance'):
                    self.assertEqual(TestClient(app).get(path).status_code, 403)
                detail, status = dispatch(app, 'GET', f'/api/v1/incidents/{incident_id}', {})
                self.assertEqual(status, 200)
                self.assertTrue(detail['incident']['simulated'])
                self.assertTrue(detail['related']['shipments'])
                transition = {'state': 'acknowledged', 'expected_version': 1, 'actor': 'Reviewer', 'reason': 'Read-only demo review'}
                path = f'/api/v1/incidents/{incident_id}/transitions'
                result, status = dispatch(app, 'POST', path, headers, json.dumps(transition).encode())
                self.assertEqual(status, 200)
                self.assertEqual(result['incident']['version'], 2)
                self.assertIn('no external action', result['audit']['notice'])
                _, status = dispatch(app, 'POST', path, headers, json.dumps(transition).encode())
                self.assertEqual(status, 409)
                _, status = dispatch(app, 'POST', path, headers, json.dumps(dict(transition, expected_version=True)).encode())
                self.assertEqual(status, 422)
                _, status = dispatch(app, 'POST', path, headers, json.dumps(dict(transition, actor=' ')).encode())
                self.assertEqual(status, 422)
                audit, status = dispatch(app, 'GET', f'/api/v1/incidents/{incident_id}/audit', {})
                self.assertEqual(status, 200)
                self.assertEqual(len(audit['items']), 1)
                self.assertEqual(audit['items'][0]['reason'], transition['reason'])
                for path in ('/api/v1/incidents/missing', '/api/v1/incidents/missing/audit', '/api/v1/live-agents/runs/missing/provenance'):
                    self.assertEqual(dispatch(app, 'GET', path, {})[1], 404)
                brief, status = dispatch(app, 'GET', '/api/v1/intelligence/briefing', {})
                self.assertEqual(status, 200)
                self.assertIsNone(brief['latest_successful_run'])
                self.assertIn('current_freshness', brief)
            finally:
                service.close()
