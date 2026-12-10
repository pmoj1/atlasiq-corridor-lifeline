"""Workflow gateway contract and real persisted review round trip."""
import json
import tempfile
import time
import unittest
from corridor_lifeline.api_v1 import create_app, dispatch
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.mining import demo_scenario


class WorkflowAPITests(unittest.TestCase):
    def test_authenticated_persisted_workflow_and_event_cursor(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as directory:
            service = MiningService(directory)
            try:
                app = create_app(service)
                base = '/api/v1/workflows'
                def request(method, path, body=None):
                    return dispatch(app, method, base + path, {'content-type': 'application/json'},
                                    json.dumps(body).encode() if body is not None else b'')
                self.assertEqual(TestClient(app).get(base+'/registry').status_code, 403)
                templates, status = request('GET', '/templates')
                self.assertEqual(status, 200)
                definition, status = request('POST', '/definitions', templates[0]['definition'])
                self.assertEqual(status, 201)
                identity = definition['id']
                _, status = request('POST', f'/definitions/{identity}/publish', {})
                self.assertEqual(status, 200)
                assessment = service.store.save(demo_scenario())
                body = {'inputs': {'assessment_id': assessment['assessment_id']}, 'idempotency_key': 'api-round-trip'}
                run, status = request('POST', f'/definitions/{identity}/execute', body)
                self.assertEqual(status, 202)
                again, _ = request('POST', f'/definitions/{identity}/execute', body)
                self.assertEqual(again['id'], run['id'])
                def wait(expected):
                    deadline = time.monotonic()+5
                    while time.monotonic() < deadline:
                        result, code = request('GET', '/executions/'+run['id'])
                        self.assertEqual(code, 200)
                        if result['status'] == expected:
                            return result
                        time.sleep(.02)
                    self.fail('Workflow did not reach '+expected+': '+str(result))
                waiting = wait('WAITING_FOR_APPROVAL')
                self.assertTrue(waiting['events'])
                events, code = request('GET', '/executions/'+run['id']+'/events?after=9999999')
                self.assertEqual(code, 200)
                self.assertEqual(events, [])
                _, code = request('POST', '/executions/'+run['id']+'/approve',
                                  {'decision': 'approve', 'reviewer': 'Local reviewer', 'reason': 'Verified synthetic assumptions'})
                self.assertEqual(code, 200)
                complete = wait('COMPLETED')
                self.assertTrue(complete['artifacts'])
                _, code = request('GET', '/executions/'+run['id']+'/events?after=-1')
                self.assertEqual(code, 422)
                _, code = request('GET', '/executions/'+run['id']+'/events?after=9223372036854775808')
                self.assertEqual(code, 422)
            finally:
                service.close()
