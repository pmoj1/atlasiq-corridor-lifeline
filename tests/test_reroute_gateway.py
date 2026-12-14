"""The fictional reroute page stays behind the existing workspace gateway."""
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from corridor_lifeline.mining_server import MiningService

class RerouteGatewayTests(unittest.TestCase):
    def test_page_requires_session_and_assets_are_served_with_correct_types(self):
        with tempfile.TemporaryDirectory() as directory:
            service = MiningService(directory, 'x' * 32)
            server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_port}'
            try:
                with self.assertRaises(HTTPError) as error:
                    urlopen(base + '/reroute-demo')
                self.assertEqual(error.exception.code, 401)
                request = Request(base + '/api/login', data=json.dumps({'token':'x'*32}).encode(), headers={'Origin':base,'X-AtlasIQ-Token':service.csrf,'Content-Type':'application/json'})
                with urlopen(request) as response:
                    cookie = response.headers['Set-Cookie'].split(';')[0]
                with urlopen(Request(base + '/reroute-demo',headers={'Cookie':cookie})) as response:
                    self.assertIn('text/html',response.headers['Content-Type'])
                    self.assertIn(b'reroute-demo.js',response.read())
                for path,mime in [('reroute-demo.js','javascript'),('reroute-demo.css','text/css')]:
                    with urlopen(base + '/assets/' + path) as response:
                        self.assertIn(mime,response.headers['Content-Type'])
                        self.assertGreater(len(response.read()),100)
            finally:
                server.shutdown();server.server_close();thread.join();service.close()
