"""A486 pilot configuration fail-closed gate proof (renumbered from A485 collision).

PILOT-GATE work, not another registry. Audit first (read-only, coverage not
duplicated): ``cloud_server.py`` ``load_config``/``CloudConfig``/
``prepare_data_directory``/``main``, ``runtime_config.py``
``validate_public_origin``/``parse_dev_origins``, ``mining_server.py``
``parse_pilot_only``/``validate_local_config``/``main``/``MiningService``,
``pilot_deploy_preflight.py`` env-name presence, ``pilot_env_promotion.py``
approval workflow, CLI config/error tests and existing ``test_cloud_server.py``,
``test_pilot_only_gating.py``, ``test_dashboard_api_contract_prep.py``,
``test_a14_server_operability.py``, ``test_fly_deploy_config.py``,
``test_pilot_cli_config_errors.py``, ``test_pilot_deploy_preflight.py``.

One real config gap was proven failing-first and fixed with the smallest
backend change in the implicated module: ``cloud_server.load_config`` raised
raw ``AttributeError`` (not a fixed secret-free ``ValueError``) when
``ATLASIQ_CLOUD_AUTO_AI='true'`` and ``OPENAI_API_KEY``/``OPENAI_MODEL`` were
non-string values; it now validates both are non-blank strings and raises the
same fixed ``Cloud automatic AI requires model credentials in the host secret
manager`` error. No routes/OpenAPI/frontend/CLI/sibling files were touched.

Synthetic fixtures, loopback and temp dirs on SSD only; no real deployment,
DNS, secrets, provider calls, email, package installs or buyer contact.
**NOT YET READY FOR PILOTS** retained.
"""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import cloud_server, mining_server
from corridor_lifeline.cloud_server import load_config
from corridor_lifeline.mining_server import (
    MiningService,
    parse_pilot_only,
    validate_local_config,
)
from corridor_lifeline.runtime_config import (
    parse_dev_origins,
    validate_public_origin,
)

SECRET_TOKEN = 'synthetic-a486-access-token-SECRET-9f3a-DO-NOT-ECHO-123456'
SECRET_KEY = 'sk-synthetic-a486-api-key-SECRET-8e2b'
SECRET_PASSWORD = 'synthetic-a486-password-SECRET-7d1c'
SECRET_ORIGIN = 'https://app.example.com'
SECRET_MARKERS = (SECRET_TOKEN, SECRET_KEY, SECRET_PASSWORD,
                  'DO-NOT-ECHO', 'SYNTHETIC-A486-SECRET')
FIXED_ORIGIN_ERRORS = {
    'Configure an exact HTTPS public origin',
    'Use a public HTTPS hostname',
}
FIXED_DEV_ORIGIN_ERRORS = {
    'Configure explicit loopback development origins',
    'Configure at most eight loopback development origins',
    'Configure distinct loopback development origins',
}
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError',
                 'RuntimeError', 'AttributeError')


def cloud_env(**extra):
    env = {
        'RENDER_EXTERNAL_URL': SECRET_ORIGIN,
        'ATLASIQ_ACCESS_TOKEN': SECRET_TOKEN,
        'ATLASIQ_PILOT_ONLY': 'true',
    }
    env.update(extra)
    return env


def assert_no_secret_output(test, text, *extra):
    markers = SECRET_MARKERS + STACK_MARKERS + tuple(
        marker for marker in extra
        if isinstance(marker, str) and len(marker.strip()) >= 4)
    for marker in markers:
        test.assertNotIn(marker, text)
    test.assertNotRegex(text, r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
                              r'[0-9a-f]{4}-[0-9a-f]{12}')


class CloudLoadConfigFailClosedTests(unittest.TestCase):
    def test_valid_config_and_token_pilot_flag_fail_closed(self):
        config = load_config(cloud_env())
        self.assertEqual(config.origin, SECRET_ORIGIN)
        self.assertEqual(config.access_token, SECRET_TOKEN)
        self.assertIs(config.pilot_only, True)
        self.assertIs(config.auto_ai, False)
        self.assertIs(config.local_development, False)
        self.assertEqual(config.port, 10000)
        self.assertEqual(config.daily_attempts, 8)
        self.assertEqual(config.data_dir, '/var/data/atlasiq')

        # Strong token boundaries: exact 32 and 1024 printable accepted; all
        # missing/blank/weak/control/non-string tokens rejected with one fixed
        # secret-free error.
        for count in (32, 64, 1024):
            token = ('T' * count)
            loaded = load_config(cloud_env(ATLASIQ_ACCESS_TOKEN=token))
            self.assertEqual(loaded.access_token, token)
        weak_values = (
            None, '', ' ', '\t', 'x' * 31, 'x' * 31 + ' ',
            'x' * 32 + '\n', 'x' * 1024 + 'x', 'x' * 31 + 'é',
            32, True, ['x' * 32], {'token': SECRET_PASSWORD},
            SECRET_PASSWORD[:20],
        )
        for bad in weak_values:
            with self.subTest(token=bad):
                env = cloud_env(ATLASIQ_ACCESS_TOKEN=bad)
                with self.assertRaises(ValueError) as caught:
                    load_config(env)
                self.assertEqual(
                    str(caught.exception),
                    'Configure a private access token of at least 32 characters')
                assert_no_secret_output(self, str(caught.exception), str(bad))

        # Pilot-only flag is strict literal true/false; invalid or native
        # values never silently become false/open/demo behaviour.
        self.assertIs(load_config(cloud_env(ATLASIQ_PILOT_ONLY='true')).pilot_only,
                      True)
        self.assertIs(load_config(cloud_env(ATLASIQ_PILOT_ONLY='false')).pilot_only,
                      False)
        missing_flag = cloud_env()
        del missing_flag['ATLASIQ_PILOT_ONLY']
        self.assertIs(load_config(missing_flag).pilot_only, False)
        for bad in ('yes', '1', 'TRUE', 'on', '', ' true', 'true ', 'True',
                    '0', 'false ', 'yes-' + SECRET_PASSWORD, True, 1, None,
                    ['true']):
            with self.subTest(pilot_only=bad):
                with self.assertRaises(ValueError) as caught:
                    load_config(cloud_env(ATLASIQ_PILOT_ONLY=bad))
                self.assertEqual(str(caught.exception),
                                 'ATLASIQ_PILOT_ONLY must be true or false')
                assert_no_secret_output(self, str(caught.exception))

    def test_auto_ai_credentials_and_invalid_env_values_fixed_no_secret(self):
        for bad_env in (
                {'ATLASIQ_CLOUD_AUTO_AI': 'true'},
                {'ATLASIQ_CLOUD_AUTO_AI': 'true', 'OPENAI_API_KEY': ''},
                {'ATLASIQ_CLOUD_AUTO_AI': 'true', 'OPENAI_API_KEY': '   ',
                 'OPENAI_MODEL': 'synthetic'},
                {'ATLASIQ_CLOUD_AUTO_AI': 'true', 'OPENAI_API_KEY': SECRET_KEY,
                 'OPENAI_MODEL': ''},
                {'ATLASIQ_CLOUD_AUTO_AI': 'true', 'OPENAI_API_KEY': SECRET_KEY,
                 'OPENAI_MODEL': '   '},
                {'ATLASIQ_CLOUD_AUTO_AI': 'true', 'OPENAI_API_KEY': 123,
                 'OPENAI_MODEL': 'synthetic'},
                {'ATLASIQ_CLOUD_AUTO_AI': 'true', 'OPENAI_API_KEY': [SECRET_KEY],
                 'OPENAI_MODEL': 'synthetic'},
                {'ATLASIQ_CLOUD_AUTO_AI': 'true', 'OPENAI_API_KEY': SECRET_KEY,
                 'OPENAI_MODEL': []},
                {'ATLASIQ_CLOUD_AUTO_AI': 'true', 'OPENAI_API_KEY': None,
                 'OPENAI_MODEL': 'synthetic'},
        ):
            with self.subTest(auto_ai=bad_env):
                with self.assertRaises(ValueError) as caught:
                    load_config(cloud_env(**bad_env))
                self.assertEqual(
                    str(caught.exception),
                    'Cloud automatic AI requires model credentials in the host '
                    'secret manager')
                assert_no_secret_output(self, str(caught.exception))
        for bad in ('yes', 'True', '1', '', 'true ', 1, True, None):
            with self.assertRaises(ValueError) as caught:
                load_config(cloud_env(ATLASIQ_CLOUD_AUTO_AI=bad))
            self.assertEqual(str(caught.exception),
                             'ATLASIQ_CLOUD_AUTO_AI must be true or false')
            assert_no_secret_output(self, str(caught.exception))
        valid_ai = load_config(cloud_env(
            ATLASIQ_CLOUD_AUTO_AI='true', OPENAI_API_KEY=SECRET_KEY,
            OPENAI_MODEL='synthetic-model', ATLASIQ_CLOUD_DAILY_ATTEMPTS='3'))
        self.assertIs(valid_ai.auto_ai, True)
        self.assertEqual(valid_ai.daily_attempts, 3)

        # Numeric/boolean/data-dir env values are strictly parsed; fixed
        # errors never include raw values or secret sentinels.
        bad_numeric = {
            'PORT': ('0', '65536', '-1', '1.5', ' 10000', '10000 ', 'abc',
                     '١٢٣', 10000, True, 1.0, SECRET_PASSWORD,
                     '10000;' + SECRET_PASSWORD),
            'ATLASIQ_CLOUD_DAILY_ATTEMPTS': (
                '0', '25', '-1', '1.5', ' 8', '8 ', 'abc', 8, True, 1.0,
                SECRET_PASSWORD),
        }
        for key, values in bad_numeric.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    with self.assertRaises(ValueError) as caught:
                        load_config(cloud_env(**{key: value}))
                    if key == 'PORT':
                        self.assertEqual(str(caught.exception),
                                         'PORT must be an integer from 1 to 65535')
                    else:
                        self.assertEqual(
                            str(caught.exception),
                            'ATLASIQ_CLOUD_DAILY_ATTEMPTS must be from 1 to 24')
                    assert_no_secret_output(self, str(caught.exception))
        self.assertEqual(load_config(cloud_env(PORT='1')).port, 1)
        self.assertEqual(load_config(cloud_env(PORT='65535')).port, 65535)
        self.assertEqual(load_config(cloud_env(
            ATLASIQ_CLOUD_DAILY_ATTEMPTS='1')).daily_attempts, 1)
        self.assertEqual(load_config(cloud_env(
            ATLASIQ_CLOUD_DAILY_ATTEMPTS='24')).daily_attempts, 24)
        for bad in ('yes', 'TRUE', '1', '', True, 1, None):
            with self.assertRaises(ValueError) as caught:
                load_config(cloud_env(ATLASIQ_CLOUD_LOCAL_DEV=bad))
            self.assertEqual(str(caught.exception),
                             'ATLASIQ_CLOUD_LOCAL_DEV must be true or false')
            assert_no_secret_output(self, str(caught.exception))
        for bad in ('', 'relative/path', '/var/data/../atlasiq',
                    '/var/data/atlasiq\x00x',
                    '/var/data/../' + SECRET_PASSWORD,
                    None, 123, ['/var/data']):
            with self.subTest(data_dir=bad):
                with self.assertRaises(ValueError) as caught:
                    load_config(cloud_env(ATLASIQ_DATA_DIR=bad))
                self.assertEqual(
                    str(caught.exception),
                    'ATLASIQ_DATA_DIR must be an absolute persistent directory')
                assert_no_secret_output(self, str(caught.exception))

    def test_cloud_main_invalid_and_valid_output_never_leaks_secrets(self):
        invalid_envs = (
            cloud_env(ATLASIQ_ACCESS_TOKEN=SECRET_PASSWORD[:20]),
            cloud_env(RENDER_EXTERNAL_URL='http://user:' + SECRET_PASSWORD +
                      '@app.example.com'),
            cloud_env(RENDER_EXTERNAL_URL='https://app.example.com?token=' +
                      SECRET_TOKEN),
            cloud_env(ATLASIQ_CORS_DEV_ORIGINS='http://localhost:5173'),
            cloud_env(ATLASIQ_CORS_DEV_ORIGINS='*,token=' + SECRET_TOKEN),
            cloud_env(ATLASIQ_PILOT_ONLY='yes-' + SECRET_PASSWORD),
            cloud_env(PORT='port-' + SECRET_PASSWORD),
            cloud_env(ATLASIQ_DATA_DIR='relative/' + SECRET_PASSWORD),
            cloud_env(ATLASIQ_CLOUD_AUTO_AI='true',
                      OPENAI_API_KEY='   ', OPENAI_MODEL='m'),
        )
        for env in invalid_envs:
            with self.subTest(env_keys=sorted(k for k in env if 'SECRET' not in k)):
                out, err = io.StringIO(), io.StringIO()
                with patch.dict(os.environ, env, clear=True), \
                     patch.object(cloud_server, 'run_cloud') as run, \
                     redirect_stdout(out), redirect_stderr(err):
                    self.assertEqual(cloud_server.main(), 2)
                run.assert_not_called()
                self.assertEqual(
                    out.getvalue(),
                    'Cloud configuration or persistent-storage permissions '
                    'are invalid; no services started.\n')
                self.assertEqual(err.getvalue(), '')
                assert_no_secret_output(self, out.getvalue() + err.getvalue())
        valid_env = cloud_env(
            ATLASIQ_CLOUD_AUTO_AI='true', OPENAI_API_KEY=SECRET_KEY,
            OPENAI_MODEL='synthetic-model')
        out, err = io.StringIO(), io.StringIO()
        seen = {}
        with patch.dict(os.environ, valid_env, clear=True), \
             patch.object(cloud_server, 'prepare_data_directory'), \
             patch.object(cloud_server, 'run_cloud',
                          side_effect=lambda config, stop_event=None: (
                              seen.setdefault('ok', config.pilot_only) and 0) or 0) as run, \
             redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(cloud_server.main(), 0)
        run.assert_called_once()
        self.assertEqual(seen['ok'], True)
        self.assertIn('AtlasIQ cloud runtime starting', out.getvalue())
        assert_no_secret_output(self, out.getvalue() + err.getvalue())


class OriginCorsFailClosedTests(unittest.TestCase):
    def test_public_origin_fail_closed_and_secret_free(self):
        self.assertEqual(validate_public_origin('https://Example.COM:443/'),
                         'https://example.com')
        self.assertEqual(validate_public_origin('https://app.example.com'),
                         'https://app.example.com')
        bad_origins = (
            '', ' ', 'http://example.com', 'ftp://example.com',
            'https://user:pass@example.com', 'https://user@example.com',
            'https://example.com/path', 'https://example.com?q=1',
            'https://example.com?token=' + SECRET_TOKEN,
            'https://example.com#frag', 'https://example.com:8443',
            'https://localhost', 'https://127.0.0.1', 'https://10.0.0.1',
            'https://192.168.1.1', 'https://169.254.169.254',
            'https://demo.internal', 'https://demo.test',
            'https://demo.invalid', 'https://demo.local',
            'https://bad_host.example.com', 'https://foo..example.com',
            'https://example.com.', 'https://', ' https://example.com',
            'https://example.com ', 'https://example.com\n',
            'https://user:' + SECRET_PASSWORD + '@example.com',
            'https://example.com/path?token=' + SECRET_TOKEN,
            None, 123, True, [], {'origin': SECRET_ORIGIN},
        )
        for value in bad_origins:
            with self.subTest(origin=value):
                with self.assertRaises(ValueError) as caught:
                    validate_public_origin(value)
                self.assertIn(str(caught.exception), FIXED_ORIGIN_ERRORS)
                assert_no_secret_output(self, str(caught.exception), str(value))

    def test_dev_origins_and_service_config_fail_closed_no_partial_storage(self):
        self.assertEqual(parse_dev_origins(None), ())
        self.assertEqual(parse_dev_origins(''), ())
        self.assertEqual(
            parse_dev_origins('http://localhost:5173,http://127.0.0.1:5173,'
                              'https://[::1]:8443'),
            ('http://localhost:5173', 'http://127.0.0.1:5173',
             'https://[::1]:8443'))
        bad_origins = (
            '*', 'http://*:5173', 'http://localhost', 'http://localhost/',
            'http://localhost:5173/path', 'http://localhost:5173?x=1',
            'http://localhost:5173#frag', 'http://localhost:0',
            'http://localhost:65536', 'http://127.0.0.2:5173',
            'http://example.com:5173', 'http://localhost:5173,',
            'http://localhost:5173,http://localhost:5173',
            'http://user:' + SECRET_PASSWORD + '@localhost:5173',
            'http://localhost:5173?token=' + SECRET_TOKEN,
            'https://evil.example.com:5173',
            'http://localhost:5173\x00',
            ' http://localhost:5173', 'http://localhost:5173 ',
            'ftp://localhost:5173',
            ','.join(f'http://localhost:{5173 + i}' for i in range(9)),
            None, 123, ['http://localhost:5173', 1],
        )
        for value in bad_origins:
            if value is None:
                continue
            with self.subTest(dev_origin=value):
                with self.assertRaises(ValueError) as caught:
                    parse_dev_origins(value)
                self.assertIn(str(caught.exception), FIXED_DEV_ORIGIN_ERRORS)
                assert_no_secret_output(self, str(caught.exception), str(value))
        # Cloud explicitly refuses any CORS development origin allowlist.
        for value in ('http://localhost:5173',
                      'http://localhost:5173,http://127.0.0.1:5173'):
            with self.assertRaises(ValueError) as caught:
                load_config(cloud_env(ATLASIQ_CORS_DEV_ORIGINS=value))
            self.assertEqual(
                str(caught.exception),
                'ATLASIQ_CORS_DEV_ORIGINS is not allowed for the cloud runtime')
            assert_no_secret_output(self, str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            load_config(cloud_env(
                ATLASIQ_CORS_DEV_ORIGINS='https://evil.example.com?token=' +
                SECRET_TOKEN))
        self.assertIn(str(caught.exception), FIXED_DEV_ORIGIN_ERRORS)
        assert_no_secret_output(self, str(caught.exception))

        with tempfile.TemporaryDirectory() as tmp:
            before = list(Path(tmp).iterdir())
            for kwargs in (
                    {'pilot_only': 'true'},
                    {'pilot_only': 1},
                    {'pilot_only': None},
                    {'public_origin': 'https://pilot.example.test',
                     'cors_dev_origins': ('http://localhost:5173',)},
                    {'cors_dev_origins': ('https://evil.example.com:5173',)},
                    {'cors_dev_origins': ('*',)},
                    {'cors_dev_origins': ('http://user:' + SECRET_PASSWORD +
                                          '@localhost:5173',)},
            ):
                with self.subTest(kwargs=kwargs):
                    with self.assertRaises(ValueError) as caught:
                        MiningService(Path(tmp) / 'data' if False else tmp,
                                      SECRET_TOKEN, auth_iterations=1000,
                                      **kwargs)
                    assert_no_secret_output(self, str(caught.exception))
            self.assertEqual(list(Path(tmp).iterdir()), before)
            self.assertFalse((Path(tmp) / 'auth.sqlite3').exists())
            self.assertFalse((Path(tmp) / 'pilot.sqlite3').exists())
        # Valid explicit loopback CORS list without public origin succeeds.
        with tempfile.TemporaryDirectory() as tmp:
            service = MiningService(
                tmp, SECRET_TOKEN, pilot_only=True, auth_iterations=1000,
                cors_dev_origins=('http://localhost:5173',))
            try:
                self.assertEqual(service.cors_dev_origins,
                                 ('http://localhost:5173',))
                self.assertIs(service.pilot_only, True)
            finally:
                service.close()


class LocalStartupConfigFailClosedTests(unittest.TestCase):
    def test_local_validators_and_main_fail_closed_no_secret_output(self):
        self.assertIs(parse_pilot_only('true'), True)
        self.assertIs(parse_pilot_only('false'), False)
        for bad in ('yes', '1', 'TRUE', 'on', '', ' true', 'true ', 'True',
                    '0', 'false-echo-' + SECRET_PASSWORD, True, 1, None):
            with self.subTest(parse=bad):
                with self.assertRaises(ValueError) as caught:
                    parse_pilot_only(bad)
                self.assertEqual(str(caught.exception),
                                 'ATLASIQ_PILOT_ONLY must be true or false')
                assert_no_secret_output(self, str(caught.exception))

        self.assertEqual(validate_local_config('127.0.0.1', '', ''), '')
        self.assertEqual(validate_local_config('localhost', '', ''), '')
        self.assertEqual(
            validate_local_config('0.0.0.0', SECRET_TOKEN,
                                  'https://Pilot.Example.com/'),
            'https://pilot.example.com')
        token = 'T' * 32
        for host, bad_token, origin, expected in (
                ('bad host', token, SECRET_ORIGIN, 'Configure a valid bind host'),
                ('0.0.0.0', '', SECRET_ORIGIN,
                 'Nonloopback requires a 32-1024 character printable '
                 'ATLASIQ_ACCESS_TOKEN'),
                ('0.0.0.0', SECRET_PASSWORD[:20], SECRET_ORIGIN,
                 'Nonloopback requires a 32-1024 character printable '
                 'ATLASIQ_ACCESS_TOKEN'),
                ('0.0.0.0', token, '',
                 'Nonloopback requires an exact HTTPS ATLASIQ_PUBLIC_ORIGIN'),
                ('0.0.0.0', token, 'http://pilot.example.com',
                 'Configure an exact HTTPS public origin'),
                ('0.0.0.0', token,
                 'https://user:' + SECRET_PASSWORD + '@pilot.example.com',
                 'Configure an exact HTTPS public origin'),
                ('127.0.0.1', token, 'http://127.0.0.1:8780',
                 'Configure an exact HTTPS public origin'),
                (None, token, SECRET_ORIGIN, 'Configure a valid bind host'),
                ('0.0.0.0', None, SECRET_ORIGIN,
                 'Nonloopback requires a 32-1024 character printable '
                 'ATLASIQ_ACCESS_TOKEN'),
        ):
            with self.subTest(host=host, origin=origin):
                with self.assertRaises(ValueError) as caught:
                    validate_local_config(host, bad_token, origin)
                self.assertEqual(str(caught.exception), expected)
                assert_no_secret_output(self, str(caught.exception))

        class FakeService:
            created = False

            def __init__(self, *args, **kwargs):
                FakeService.created = True

        invalid_cases = (
            (['mining_server', '--host', '127.0.0.1'],
             cloud_env(ATLASIQ_PILOT_ONLY='yes-' + SECRET_PASSWORD)),
            (['mining_server', '--host', '0.0.0.0'],
             cloud_env(ATLASIQ_ACCESS_TOKEN=SECRET_PASSWORD[:20])),
            (['mining_server', '--host', '0.0.0.0'],
             cloud_env(ATLASIQ_PUBLIC_ORIGIN='https://user:' + SECRET_PASSWORD +
                       '@app.example.com')),
            (['mining_server'],
             cloud_env(ATLASIQ_PUBLIC_ORIGIN='https://app.example.com',
                       ATLASIQ_CORS_DEV_ORIGINS='http://localhost:5173')),
            (['mining_server'],
             cloud_env(ATLASIQ_CORS_DEV_ORIGINS='*,token=' + SECRET_TOKEN)),
            (['mining_server'],
             cloud_env(ATLASIQ_PILOT_ONLY='true ', ATLASIQ_PUBLIC_ORIGIN='',
                       ATLASIQ_ACCESS_TOKEN=SECRET_TOKEN)),
        )
        for argv, env in invalid_cases:
            with self.subTest(argv=argv, env=env):
                FakeService.created = False
                out, err = io.StringIO(), io.StringIO()
                with patch.dict(os.environ, env, clear=True), \
                     patch.object(sys, 'argv', argv), \
                     patch.object(mining_server, 'MiningService', FakeService), \
                     patch('corridor_lifeline.mining_credentials.load_credentials') as load_creds, \
                     redirect_stdout(out), redirect_stderr(err):
                    with self.assertRaises(SystemExit) as outcome:
                        mining_server.main()
                self.assertEqual(outcome.exception.code, 2)
                self.assertFalse(FakeService.created)
                load_creds.assert_not_called()
                self.assertEqual(out.getvalue(), '')
                self.assertIn('error:', err.getvalue())
                assert_no_secret_output(self, out.getvalue() + err.getvalue())

        # Status/diagnostics output never echoes configured token/origin values.
        with tempfile.TemporaryDirectory() as tmp:
            service = MiningService(tmp, SECRET_TOKEN, pilot_only=True,
                                    auth_iterations=1000)
            try:
                status, code = service.readiness_status()
                self.assertEqual(code, 200, status)
                diagnostics = service.pilot_readiness_diagnostics()
                blob = json.dumps({'status': status,
                                   'diagnostics': diagnostics},
                                  sort_keys=True)
                for marker in SECRET_MARKERS:
                    self.assertNotIn(marker, blob)
                self.assertNotIn(SECRET_TOKEN, blob)
                self.assertNotIn(SECRET_PASSWORD, blob)
            finally:
                service.close()


class PilotOnlyRuntimeConfigTests(unittest.TestCase):
    def request(self, base, method, path, *, body=None):
        headers = {'Host': base.split('//', 1)[1]}
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = Request(base + path, data=data, headers=headers, method=method)
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        payload = (json.loads(raw.decode('utf-8'))
                   if 'json' in (resp.headers.get('Content-Type') or '')
                   else raw)
        return resp.status, payload, resp.headers, raw

    def test_pilot_only_true_blocks_demo_and_keeps_auth_required_secret_free(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = MiningService(tmp, SECRET_TOKEN, pilot_only=True,
                                    auth_iterations=1000)
            server = __import__('http.server', fromlist=['ThreadingHTTPServer']).ThreadingHTTPServer(
                ('127.0.0.1', 0), service.handler())
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_port}'
            try:
                status, payload, _headers, raw = self.request(
                    base, 'GET', '/api/health')
                self.assertEqual(status, 200)
                self.assertEqual(payload['status'], 'ok')
                for path in ('/api/mining/history', '/api/mining/demo',
                             '/sissingue-replay', '/reroute-demo'):
                    status, payload, _headers, raw = self.request(
                        base, 'GET', path)
                    self.assertEqual(status, 404, (path, payload))
                status, payload, _headers, raw = self.request(
                    base, 'POST', '/api/login', body={'token': SECRET_TOKEN})
                self.assertEqual(status, 404, payload)
                status, payload, _headers, raw = self.request(
                    base, 'GET', '/api/pilot/session')
                self.assertEqual(status, 401, payload)
                self.assertEqual(payload['error'],
                                 'Sign in with a pilot account to continue.')
                blob = json.dumps(payload)
                assert_no_secret_output(self, blob)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
                service.close()


if __name__ == '__main__':
    unittest.main()
