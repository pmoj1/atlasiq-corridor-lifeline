"""Cloud lifecycle tests use injected offline services, never provider feeds."""
from contextlib import contextmanager
from dataclasses import replace
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import signal
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from corridor_lifeline.cloud_server import (
    CloudConfig, _cloud_handler, cloud_lock, load_config, main,
    prepare_data_directory, run_cloud,
)
from corridor_lifeline.mining_server import MiningService


class CloudConfigTests(unittest.TestCase):
    def env(self, **extra):
        return {'RENDER_EXTERNAL_URL': 'https://atlasiq-test.onrender.com',
                'ATLASIQ_ACCESS_TOKEN': 'offline-token-' + 'x' * 32, **extra}

    def test_default_is_no_paid_autostart_and_render_origin_is_used(self):
        config = load_config(self.env())
        self.assertFalse(config.auto_ai)
        self.assertEqual(config.origin, 'https://atlasiq-test.onrender.com')
        self.assertEqual(config.data_dir, '/var/data/atlasiq')

    def test_default_https_port_and_host_case_are_canonical_for_browser_origin(self):
        config = load_config(self.env(RENDER_EXTERNAL_URL='https://Example.COM:443/'))
        self.assertEqual(config.origin, 'https://example.com')

    def test_invalid_origin_token_port_or_policy_rejected_before_service_entry(self):
        for extra in ({'RENDER_EXTERNAL_URL': 'http://demo.example.com'},
                      {'RENDER_EXTERNAL_URL': 'https://name:secret@demo.example.com'},
                      {'RENDER_EXTERNAL_URL': 'https://demo.example.com/path'},
                      {'RENDER_EXTERNAL_URL': 'https://demo.example.com?key=secret'},
                      {'RENDER_EXTERNAL_URL': 'https://127.0.0.1'},
                      {'RENDER_EXTERNAL_URL': 'https://localhost'},
                      {'RENDER_EXTERNAL_URL': 'https://bad_host.example.com'},
                      {'RENDER_EXTERNAL_URL': 'https://foo..example.com'},
                      {'RENDER_EXTERNAL_URL': 'https://%40foo.example.com'},
                      {'RENDER_EXTERNAL_URL': 'https://foo\\bar.example.com'},
                      {'RENDER_EXTERNAL_URL': 'https://0177.0.0.1'},
                      {'RENDER_EXTERNAL_URL': 'https://demo.internal'},
                      {'ATLASIQ_ACCESS_TOKEN': 'short'}, {'PORT': '0'}, {'PORT': '1.5'},
                      {'ATLASIQ_CLOUD_AUTO_AI': 'yes'}, {'ATLASIQ_CLOUD_DAILY_ATTEMPTS': '0'},
                      {'ATLASIQ_DATA_DIR': 'relative'}, {'ATLASIQ_CLOUD_AUTO_AI': 'true'}):
            with self.subTest(extra=list(extra)):
                with self.assertRaises(ValueError): load_config(self.env(**extra))

    def test_explicit_paid_policy_needs_credentials_and_keeps_requested_cap(self):
        config = load_config(self.env(ATLASIQ_CLOUD_AUTO_AI='true', ATLASIQ_CLOUD_DAILY_ATTEMPTS='8',
                                     OPENAI_API_KEY='offline-never-transmitted', OPENAI_MODEL='offline'))
        self.assertTrue(config.auto_ai)
        self.assertEqual(config.daily_attempts, 8)

    def test_local_development_opt_in_defaults_false_and_is_strictly_validated(self):
        self.assertFalse(load_config(self.env()).local_development)
        self.assertFalse(load_config(self.env(ATLASIQ_CLOUD_LOCAL_DEV='false')).local_development)
        self.assertTrue(load_config(self.env(ATLASIQ_CLOUD_LOCAL_DEV='true')).local_development)
        for value in ('yes', 'TRUE', '1', 'on'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                load_config(self.env(ATLASIQ_CLOUD_LOCAL_DEV=value))

    def test_invalid_main_never_constructs_service(self):
        with patch.dict(os.environ, {}, clear=True), patch('corridor_lifeline.cloud_server.run_cloud') as run:
            self.assertEqual(main(), 2)
            run.assert_not_called()

    def test_sigterm_installs_cooperative_shutdown(self):
        handlers = {}
        with patch.dict(os.environ, self.env(), clear=True), patch('corridor_lifeline.cloud_server.prepare_data_directory'), \
             patch('corridor_lifeline.cloud_server.signal.signal', side_effect=lambda sig, fn: handlers.update({sig: fn})):
            def run(config, stop_event=None):
                self.assertFalse(stop_event.is_set())
                handlers[signal.SIGTERM](signal.SIGTERM, None)
                self.assertTrue(stop_event.is_set())
                return 0
            with patch('corridor_lifeline.cloud_server.run_cloud', side_effect=run): self.assertEqual(main(), 0)


class CloudFilesystemTests(unittest.TestCase):
    def test_root_never_bootstraps_arbitrary_data_path(self):
        with patch('corridor_lifeline.cloud_server.os.geteuid', return_value=0), \
             patch('corridor_lifeline.cloud_server.os.chown') as chown:
            with self.assertRaises(ValueError): prepare_data_directory('/tmp/unrelated-data')
            chown.assert_not_called()

    def test_symlink_parent_is_rejected_before_ownership_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)/'real'; target.mkdir()
            link = Path(tmp)/'link'; link.symlink_to(target, target_is_directory=True)
            with patch('corridor_lifeline.cloud_server.os.geteuid', return_value=0), \
                 patch('corridor_lifeline.cloud_server.os.chown') as chown:
                with self.assertRaises(ValueError): prepare_data_directory(link/'atlasiq')
                chown.assert_not_called()

    def test_singleton_lock_stops_second_http_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            with cloud_lock(tmp):
                with self.assertRaises(ValueError):
                    with cloud_lock(tmp): pass
            with cloud_lock(tmp): pass


class CloudLifecycleTests(unittest.TestCase):
    def runtime(self, auto_ai=False, worker_fails=False):
        self.calls = []; self.stop = threading.Event()
        calls = self.calls
        class Component:
            def __init__(self, name): self.name=name
            def start(self): calls.append(('start',self.name))
            def configure(self, *args): calls.append(('configure',self.name,args))
        service = SimpleNamespace(**{name:Component(name) for name in ('chief','live_agents','chief_monitor','monitor','global_intelligence','hazard_intelligence','open_operations','news_intelligence')})
        service.handler=lambda: object
        service.close=lambda: calls.append(('close','service'))
        class Server:
            def __init__(self, address, handler): calls.append(('bind',address)); self.end=threading.Event()
            def serve_forever(self, **kwargs): self.end.wait(2)
            def shutdown(self): calls.append(('shutdown','http')); self.end.set()
            def server_close(self): calls.append(('close','http'))
        def worker(*args,stop_event=None,**kwargs):
            calls.append(('worker','start'))
            if worker_fails: raise RuntimeError('offline failure')
            self.stop.set(); stop_event.wait(1); calls.append(('worker','stop')); return 0
        with tempfile.TemporaryDirectory() as tmp:
            config=CloudConfig('https://demo.example.com','x'*40,tmp,10000,auto_ai,8)
            return run_cloud(config,self.stop,lambda *args:service,Server,worker)

    def test_monitors_chief_workflow_start_and_close_without_paid_configure(self):
        self.assertEqual(self.runtime(),0)
        self.assertIn(('start','chief_monitor'),self.calls)
        self.assertIn(('start','news_intelligence'),self.calls)
        self.assertIn(('configure','monitor',(True,)),self.calls)
        self.assertNotIn(('configure','live_agents',(True,8)),self.calls)
        self.assertIn(('worker','stop'),self.calls)
        self.assertIn(('close','service'),self.calls)

    def test_explicit_model_enablement_calls_configure_only_not_database_reset(self):
        self.assertEqual(self.runtime(auto_ai=True),0)
        self.assertEqual(self.calls.count(('configure','live_agents',(True,8))),1)

    def test_unexpected_workflow_exit_fails_runtime_and_closes_service(self):
        self.assertEqual(self.runtime(worker_fails=True),1)
        self.assertIn(('close','service'),self.calls)

    def test_saved_daily_count_and_cap_survive_explicit_cloud_reenable_and_restart(self):
        import json
        from datetime import datetime, timezone
        from unittest.mock import MagicMock
        from corridor_lifeline.mining_live_agents import LiveAgents
        from corridor_lifeline.mining_server import Store
        with tempfile.TemporaryDirectory() as tmp:
            stop = threading.Event()
            service = MagicMock()
            service.store = Store(Path(tmp)/'mining.sqlite3')
            service.lock = threading.Lock()
            live = LiveAgents(service, configuration_fn=lambda: {'configured': False, 'model': None},
                              ai_fn=lambda *a, **k: self.fail('No model request allowed'))
            live.max_runs_per_day = 8
            live._save_settings()
            stamp = datetime.now(timezone.utc).isoformat()
            with service.store.connect() as db:
                for i in range(8):
                    db.execute('INSERT INTO live_agent_runs VALUES (?,?,?,?,?)',
                               ('offline-'+str(i),'offline-fingerprint-'+str(i),'error',stamp,
                                json.dumps({'id':'offline-'+str(i),'status':'error','started_at':stamp})))
            service.live_agents = live
            service.close.side_effect = live.stop
            class Server:
                def __init__(self,*args): self.end=threading.Event()
                def serve_forever(self,**kwargs): self.end.wait(2)
                def shutdown(self): self.end.set()
                def server_close(self): pass
            def worker(*args,stop_event=None,**kwargs): stop_event.set(); return 0
            config=CloudConfig('https://demo.example.com','x'*40,tmp,10000,True,8)
            self.assertEqual(run_cloud(config,stop,lambda *a:service,Server,worker),0)
            with service.store.connect() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM live_agent_runs').fetchone()[0],8)
            restarted=LiveAgents(service,configuration_fn=lambda:{'configured':False,'model':None})
            try:
                self.assertFalse(restarted.enabled)
                self.assertEqual(restarted.max_runs_per_day,8)
                self.assertEqual(restarted._used_today(),8)
            finally: restarted.stop()


class CloudHostOriginPolicyTests(unittest.TestCase):
    """Synthetic real-handler probes for A21 P2-3 / A26 cloud Host+Origin policy."""

    @contextmanager
    def running_handler(self, origin='https://pilot.example.test', local_development=False):
        with tempfile.TemporaryDirectory() as tmp:
            service = MiningService(tmp, '', origin, False, auth_iterations=1000)
            config = CloudConfig(origin, 'offline-token-' + 'x' * 32, tmp, 10000,
                                 local_development=local_development)
            handler = _cloud_handler(service, config)
            server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield service, server.server_port
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
                service.close()

    def request(self, port, method, path, host, origin=None, *, csrf=None, body=None):
        headers = {'Host': host}
        if origin is not None:
            headers['Origin'] = origin
        if csrf is not None:
            headers['X-AtlasIQ-Token'] = csrf
        raw = None
        if body is not None:
            raw = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
            headers['Content-Length'] = str(len(raw))
        connection = HTTPConnection('127.0.0.1', port, timeout=5)
        try:
            connection.request(method, path, body=raw, headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_cloud_https_rejects_loopback_host_and_origin(self):
        with self.running_handler('https://pilot.example.test') as (service, port):
            loopback_host = f'127.0.0.1:{port}'
            localhost_host = f'localhost:{port}'
            loopback_origin = f'http://127.0.0.1:{port}'
            localhost_origin = f'http://localhost:{port}'
            public_origin = 'https://pilot.example.test'

            for host in (loopback_host, localhost_host, 'evil.example.test'):
                status, raw = self.request(port, 'GET', '/api/health', host)
                self.assertEqual(status, 403, host)
                self.assertEqual(json.loads(raw)['error'], 'Host not allowed')
            status, raw = self.request(port, 'GET', '/api/health', 'pilot.example.test')
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(raw)['status'], 'ok')

            for origin in (loopback_origin, localhost_origin):
                status, raw = self.request(
                    port, 'POST', '/api/pilot/readings', 'pilot.example.test', origin,
                    csrf=service.csrf, body={})
                self.assertEqual(status, 403, origin)
                self.assertEqual(json.loads(raw)['error'],
                                 'Same-origin authorization required. Reload the page.')
                status, raw = self.request(
                    port, 'DELETE', '/api/pilot/sites/site-a/readings', 'pilot.example.test',
                    origin, csrf=service.csrf)
                self.assertEqual(status, 403, origin)
                self.assertEqual(json.loads(raw)['error'],
                                 'Same-origin authorization required. Reload the page.')

            status, raw = self.request(
                port, 'POST', '/api/pilot/readings', loopback_host, loopback_origin,
                csrf=service.csrf, body={})
            self.assertEqual(status, 403)
            self.assertEqual(json.loads(raw)['error'], 'Host not allowed')
            status, raw = self.request(
                port, 'DELETE', '/api/pilot/sites/site-a/readings', loopback_host,
                public_origin, csrf=service.csrf)
            self.assertEqual(status, 403)
            self.assertEqual(json.loads(raw)['error'],
                             'Same-origin authorization required. Reload the page.')

    def test_cloud_https_allows_exact_public_host_and_origin(self):
        with self.running_handler('https://pilot.example.test/') as (service, port):
            public_origin = 'https://pilot.example.test'
            status, raw = self.request(port, 'GET', '/api/pilot/session', 'pilot.example.test')
            self.assertEqual(status, 401)
            self.assertIn('Sign in', json.loads(raw)['error'])
            status, raw = self.request(
                port, 'POST', '/api/pilot/readings', 'pilot.example.test', public_origin,
                csrf=service.csrf, body={})
            self.assertEqual(status, 401)
            self.assertEqual(json.loads(raw)['error'],
                             'Sign in with a pilot account to continue.')
            status, raw = self.request(
                port, 'DELETE', '/api/pilot/sites/site-a/readings', 'pilot.example.test',
                public_origin, csrf=service.csrf)
            self.assertEqual(status, 401)
            self.assertEqual(json.loads(raw)['error'],
                             'Sign in with a pilot account to continue.')

            tenant = service.auth.create_tenant('Synthetic Cloud Tenant')
            email = 'cloud-user@example.invalid'
            password = secrets.token_urlsafe(24)
            service.auth.create_user(tenant, email, password, 'member')
            credentials = {'email': email, 'password': password}
            status, raw = self.request(
                port, 'POST', '/api/pilot/login', 'pilot.example.test',
                f'http://127.0.0.1:{port}', csrf=service.csrf, body=credentials)
            self.assertEqual(status, 403)
            self.assertEqual(json.loads(raw)['error'],
                             'Same-origin authorization required. Reload the page.')
            status, raw = self.request(
                port, 'POST', '/api/pilot/login', 'pilot.example.test',
                public_origin, csrf=service.csrf, body=credentials)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(raw)['status'], 'authenticated')

    def test_local_demo_mode_keeps_loopback_host_and_origin_behaviour(self):
        with self.running_handler('') as (service, port):
            loopback_host = f'127.0.0.1:{port}'
            for host in (loopback_host, f'localhost:{port}'):
                status, _raw = self.request(port, 'GET', '/api/health', host)
                self.assertEqual(status, 200, host)
            for origin in (f'http://127.0.0.1:{port}', f'http://localhost:{port}'):
                status, raw = self.request(
                    port, 'POST', '/api/pilot/readings', loopback_host, origin,
                    csrf=service.csrf, body={})
                self.assertEqual(status, 401, origin)
                self.assertEqual(json.loads(raw)['error'],
                                 'Sign in with a pilot account to continue.')

    def test_explicit_local_development_opt_in_allows_loopback_under_https_origin(self):
        with self.running_handler('https://pilot.example.test',
                                  local_development=True) as (service, port):
            loopback_host = f'127.0.0.1:{port}'
            status, _raw = self.request(port, 'GET', '/api/health', loopback_host)
            self.assertEqual(status, 200)
            status, raw = self.request(
                port, 'POST', '/api/pilot/readings', loopback_host,
                f'http://127.0.0.1:{port}', csrf=service.csrf, body={})
            self.assertEqual(status, 401)
            self.assertEqual(json.loads(raw)['error'],
                             'Sign in with a pilot account to continue.')
