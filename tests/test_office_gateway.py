"""Office files share the existing gateway; no new control or public API."""
import importlib.util
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import mining_server


class OfficeGatewayTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec('fastapi'), 'Typed API requires the documented project environment')
    def test_auth_safe_paths_scoped_policy_and_read_only_endpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            assets = Path(directory) / 'assets'
            office = assets / 'office'
            office.mkdir(parents=True)
            (office / 'index.html').write_text('<!doctype html><title>Office</title><meta name="atlasiq-token" content="__MINING_TOKEN__">')
            (office / 'entry.js').write_text('console.info("Office")')
            (assets / 'private.txt').write_text('must not expose')
            (office / 'private.py').write_text('must not expose')
            (office / 'link.txt').symlink_to(assets / 'private.txt')
            service = mining_server.MiningService(Path(directory) / 'state', 'x' * 32)
            server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_port}'

            def request(path, cookie='', body=None):
                headers = {'Cookie': cookie, 'Origin': base, 'X-AtlasIQ-Token': service.csrf,
                           'Content-Type': 'application/json'}
                try:
                    reply = urlopen(Request(base + path, headers=headers, data=body), timeout=5)
                except HTTPError as error:
                    reply = error
                return reply.status, reply.read(), reply.headers

            try:
                with patch.object(mining_server, 'ASSETS', assets):
                    for path in ('/office/', '/office/entry.js', '/api/v1/office/state'):
                        self.assertEqual(request(path)[0], 401)
                    code, _, headers = request('/api/login', body=json.dumps({'token': 'x' * 32}).encode())
                    self.assertEqual(code, 200)
                    cookie = headers['Set-Cookie'].split(';')[0]
                    code, content, headers = request('/office/', cookie)
                    self.assertEqual(code, 200)
                    self.assertIn(b'<title>Office</title>', content)
                    self.assertNotIn(b'__MINING_TOKEN__', content)
                    self.assertIn(service.csrf.encode(), content)
                    self.assertIn("frame-ancestors 'self'", headers['Content-Security-Policy'])
                    self.assertIn("script-src 'self';", headers['Content-Security-Policy'])
                    self.assertEqual(headers['X-Frame-Options'], 'SAMEORIGIN')
                    self.assertEqual(request('/office/entry.js', cookie)[0], 200)
                    for path in ('/office/%2e%2e/private.txt', '/office/link.txt', '/office/private.py', '/office/missing.js'):
                        self.assertEqual(request(path, cookie)[0], 404)
                    code, raw, headers = request('/api/v1/office/state', cookie)
                    self.assertEqual(code, 200)
                    self.assertIsInstance(json.loads(raw), dict)
                    self.assertNotIn('unsafe-inline', headers['Content-Security-Policy'])
                    self.assertEqual(request('/api/v1/office/state', cookie, b'{}')[0], 405)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
                service.close()
