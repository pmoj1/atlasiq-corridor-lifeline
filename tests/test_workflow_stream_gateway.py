"""Actual HTTP streaming and replay; no provider calls."""
import http.client
from http.server import ThreadingHTTPServer
import tempfile
import threading
import unittest
from corridor_lifeline.mining_server import MiningService


class WorkflowStreamTests(unittest.TestCase):
    def test_stream_replays_durable_event_ids_and_rejects_bad_cursors(self):
        with tempfile.TemporaryDirectory() as directory:
            service = MiningService(directory)
            server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                definition = service.workflows.create({'name': 'Stream check', 'nodes': [
                    {'id': 'result', 'type': 'output.json_artifact', 'config': {}}]})
                service.workflows.publish(definition['id'])
                run = service.workflows.execute(definition['id'], {})
                path = '/api/v1/workflows/executions/'+run['id']+'/stream'
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                conn.request('GET', path)
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader('Content-Type'), 'text/event-stream')
                self.assertEqual(response.readline(), b'retry: 3000\n')
                first_id = None
                for _ in range(10):
                    line = response.readline()
                    if line.startswith(b'id: '):
                        first_id = int(line[4:]); break
                self.assertIsNotNone(first_id)
                response.close(); conn.close()
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                conn.request('GET', path, headers={'Last-Event-ID': str(first_id)})
                response = conn.getresponse()
                for _ in range(20):
                    line = response.readline()
                    if line.startswith(b'id: '):
                        self.assertGreater(int(line[4:]), first_id); break
                else:
                    self.fail('Missed events were not replayed')
                response.close(); conn.close()
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                conn.request('GET', path+'?after=bad')
                response = conn.getresponse()
                self.assertEqual(response.status, 422)
                response.read(); conn.close()
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                conn.request('GET', path+'?after=9223372036854775808')
                response = conn.getresponse()
                self.assertEqual(response.status, 422)
                response.read(); conn.close()
            finally:
                service.close(); server.shutdown(); server.server_close(); thread.join(2)

    def test_stream_requires_gateway_login(self):
        with tempfile.TemporaryDirectory() as directory:
            service = MiningService(directory, access_token='test-only')
            server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            try:
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                conn.request('GET', '/api/v1/workflows/executions/missing/stream')
                response = conn.getresponse()
                self.assertEqual(response.status, 401)
                response.read(); conn.close()
                self.assertIsNone(service._workflows)
            finally:
                service.close(); server.shutdown(); server.server_close(); thread.join(2)
