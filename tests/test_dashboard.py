import json
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch
from corridor_lifeline.dashboard import render, age_label, make_handler, load_ui_resources
from corridor_lifeline.__main__ import load_config, run_once
from corridor_lifeline.adapters import timestamp


class DashboardTests(unittest.TestCase):
    def handler(self):
        handler_type = make_handler(Path('/missing/latest.json'), 60,
                                    SimpleNamespace(out=Path('/missing')), 'test-token')
        handler = object.__new__(handler_type)
        handler.server = SimpleNamespace(server_port=8770)
        handler.headers = {'Host': '127.0.0.1:8770'}
        handler.request_version = 'HTTP/1.1'
        handler.command = 'GET'
        handler.requestline = 'GET / HTTP/1.1'
        handler.wfile = BytesIO()
        handler.log_request = lambda *args: None
        return handler

    def test_ui_files_are_ready_before_health_and_served_without_disk_reads(self):
        handler = self.handler()
        with patch.object(Path, 'read_bytes', side_effect=OSError('disk unavailable')):
            handler.path = '/api/health'
            handler.do_GET()
            self.assertIn(b'"ui_ready": true', handler.wfile.getvalue())
            handler.wfile = BytesIO()
            handler.path = '/assets/app.js'
            handler.do_GET()
            self.assertIn(b'200 OK', handler.wfile.getvalue())

    def test_committed_templates_do_not_need_more_template_reads(self):
        templates, _ = load_ui_resources()
        with patch.object(Path, 'read_text', side_effect=OSError('disk unavailable')):
            html = render(Path('/missing/latest.json'), templates=templates)
        self.assertIn(templates['weather.html'], html)
        self.assertIn('Result unavailable', html)

    def test_disconnected_client_does_not_send_second_error_response(self):
        handler = self.handler()
        class ClosedClient:
            def write(self, data):
                raise BrokenPipeError('client closed')
        handler.wfile = ClosedClient()
        handler.path = '/'
        with patch.object(handler, 'send_response', wraps=handler.send_response) as response:
            handler.do_GET()
        response.assert_called_once_with(200)
        self.assertTrue(handler.close_connection)

    def test_age_policy(self):
        now = datetime(2026, 10, 23, tzinfo=timezone.utc)
        self.assertIn('STALE', age_label('2024-01-01T00:00:00Z', now, 60))
        self.assertIn('future', age_label('2027-01-01T00:00:00Z', now, 60))
        self.assertIn('UNKNOWN', age_label('2026-10-23', now, 60))
        self.assertIn('RECENT', age_label(now.isoformat(), now, 60))

    def test_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'latest.json'
            self.assertIn('Result unavailable', render(path))
            for content in ('{', '[]', '{"score":0}'):
                path.write_text(content)
                self.assertIn('Result unavailable', render(path))

    def test_demo_and_escaping(self):
        base = Path(__file__).resolve().parents[1] / 'fixtures/2024'
        config = load_config(base / 'config.json')
        with tempfile.TemporaryDirectory() as directory:
            data = run_once(config, base, Path(directory), timestamp(config['as_of']), demo=True)
            data['reasons'].append('<script>alert(1)</script>')
            data['issues'] = ['Missing weather']
            path = Path(directory) / 'latest.json'
            path.write_text(json.dumps(data))
            html = render(path)
        self.assertIn('HISTORICAL DEMO', html)
        self.assertIn('Observed / verified at', html)
        self.assertIn('Fetched at', html)
        self.assertIn('Health at assessment', html)
        self.assertNotIn('<details open>', html)
        self.assertIn('STALE', html)
        self.assertIn('Missing weather', html)
        self.assertIn('100/100', html)
        self.assertIn('&lt;script&gt;', html)
        self.assertNotIn('<script>', html)
