"""A465 deterministic synthetic tests for pilot deploy smoke checker.

No live network, real deployment, DNS, secrets, provider calls or package
installs; a pure synthetic fixture fetcher stands in for HTTP responses.
Covers deterministic pass/fail report, health route, pilot-mode legacy/demo
404 checks, unauthenticated pilot denial checks, required security headers
(including HTTPS HSTS), fixed secret-free errors, response shape tolerance,
no raw header/body/exception leakage and stdlib-only no-network hygiene.
"""
import ast
import json
from pathlib import Path
import unittest
from urllib.parse import urlsplit

from corridor_lifeline import pilot_deploy_smoke as smoke

BASE_HTTPS = 'https://app.atlasiqco.com'
BASE_HTTP = 'http://127.0.0.1:8000'
SECRET_MARKER = 'SYNTHETIC-A465-SECRET-MARKER-33'
EMAIL_FIXTURE = 'synthetic.person@example.invalid'
URL_FIXTURE = 'https://example.invalid/synthetic-smoke'

REPORT_KEYS = {
    'checker', 'version', 'record_source', 'pilot_gate_prep_only',
    'smoke_only', 'deployment_performed', 'mutation_performed',
    'fetcher_injected', 'checker_network_calls', 'secret_values_in_report',
    'not_yet_ready_for_pilots', 'overall_status', 'verdict', 'total',
    'passed', 'failed', 'counts', 'failed_checks', 'checks', 'notice',
}
ITEM_KEYS = {'item', 'category', 'status', 'code', 'detail', 'required'}


def security_headers(*, hsts=True):
    headers = {
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
        'Referrer-Policy': 'no-referrer',
        'Permissions-Policy': (
            'accelerometer=(), autoplay=(), camera=(), geolocation=(), '
            'gyroscope=(), magnetometer=(), microphone=(), payment=(), '
            'usb=()'),
        'X-Frame-Options': 'DENY',
        'Content-Security-Policy': (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self' https://tiles.openfreemap.org; "
            "worker-src 'self'; img-src 'self' data: "
            "https://tiles.openfreemap.org; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'"),
    }
    if hsts:
        headers['Strict-Transport-Security'] = (
            'max-age=31536000; includeSubDomains')
    return headers


_DEFAULT_HEALTH_BODY = object()


class FixtureFetcher:
    def __init__(self, *, https=True, health_status=200,
                 health_body=_DEFAULT_HEALTH_BODY, legacy_status=404,
                 pilot_status=401,
                 header_overrides=None, header_removals=None,
                 status_overrides=None, errors=None, body_overrides=None,
                 response_shape='mapping'):
        self.https = https
        self.health_status = health_status
        self.health_body = (
            json.dumps({'service': 'AtlasIQ mining demo', 'status': 'ok',
                        'mode': 'synthetic'}).encode('utf-8')
            if health_body is _DEFAULT_HEALTH_BODY else health_body)
        self.legacy_status = legacy_status
        self.pilot_status = pilot_status
        self.header_overrides = header_overrides or {}
        self.header_removals = header_removals or {}
        self.status_overrides = status_overrides or {}
        self.errors = errors or {}
        self.body_overrides = body_overrides or {}
        self.response_shape = response_shape
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        parsed = urlsplit(url)
        path = parsed.path
        if path in self.errors:
            error = self.errors[path]
            if isinstance(error, BaseException):
                raise error
            raise RuntimeError(str(error))
        headers = security_headers(hsts=self.https)
        for name in self.header_removals.get(path, ()):
            headers.pop(name, None)
        for name, value in self.header_overrides.get(path, {}).items():
            headers[name] = value
        if path == smoke.HEALTH_PATH:
            status = self.status_overrides.get(path, self.health_status)
            body = self.body_overrides.get(path, self.health_body)
        elif path in smoke.LEGACY_DEMO_PATHS:
            status = self.status_overrides.get(path, self.legacy_status)
            body = self.body_overrides.get(
                path, b'{"error":"Not found"}')
        elif path in smoke.PROTECTED_PILOT_PATHS:
            status = self.status_overrides.get(path, self.pilot_status)
            body = self.body_overrides.get(
                path,
                b'{"error":"Sign in with a pilot account to continue."}')
        else:
            status = 404
            body = b'{"error":"Not found"}'
        if self.response_shape == 'mapping':
            return {'status': status, 'headers': headers, 'body': body}
        if self.response_shape == 'mapping_alias':
            return {'status_code': status, 'response_headers': headers,
                    'data': body}
        if self.response_shape == 'tuple':
            return status, headers, body
        if self.response_shape == 'object':
            return FixtureResponse(status, headers, body)
        if self.response_shape == 'health_dict':
            if path == smoke.HEALTH_PATH:
                return {'status': status, 'headers': headers,
                        'body': {'service': 'synthetic',
                                 'status': 'ok'}}
            return {'status': status, 'headers': headers, 'body': body}
        raise AssertionError(self.response_shape)


class FixtureResponse:
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self.body = body


def items_by_name(report):
    return {item['item']: item for item in report['checks']}


class SmokePassTests(unittest.TestCase):
    def test_constants_pass_report_and_fetch_contract(self):
        self.assertEqual(smoke.CHECKER_NAME, 'pilot_deploy_smoke')
        self.assertEqual(smoke.SMOKE_VERSION, 1)
        self.assertEqual(smoke.STATUS_PASS, 'pass')
        self.assertEqual(smoke.STATUS_FAIL, 'fail')
        self.assertEqual(smoke.HEALTH_PATH, '/api/health')
        self.assertEqual(smoke.LEGACY_DEMO_PATHS, (
            '/api/login', '/api/historical-replays', '/api/mining',
            '/api/mining/demo', '/api/mining/jobs', '/api/mining/monitor',
            '/evidence-replays', '/sissingue-replay', '/reroute-demo'))
        self.assertEqual(smoke.PROTECTED_PILOT_PATHS, (
            '/api/pilot/session', '/api/pilot/sites', '/api/pilot/readings',
            '/api/pilot/audit', '/api/pilot/corridors',
            '/api/pilot/weather', '/api/pilot/hazards',
            '/api/pilot/invites', '/api/pilot/feedback/summary'))
        self.assertEqual(smoke.DENIED_STATUSES, (401, 403))
        self.assertEqual(smoke.RECORD_SOURCE, 'injected_fetcher_smoke')
        self.assertIn('NOT YET READY FOR PILOTS', smoke.NOTICE)
        self.assertIs(smoke.run_deploy_smoke, smoke.run_smoke_checks)
        self.assertIs(smoke.run_deploy_smoke_check, smoke.run_smoke_checks)

        fetcher = FixtureFetcher()
        report = smoke.run_smoke_checks(BASE_HTTPS, fetcher)
        self.assertEqual(set(report), REPORT_KEYS)
        self.assertEqual(report['checker'], 'pilot_deploy_smoke')
        self.assertEqual(report['version'], 1)
        self.assertEqual(report['record_source'], 'injected_fetcher_smoke')
        self.assertIs(report['pilot_gate_prep_only'], True)
        self.assertIs(report['smoke_only'], True)
        self.assertIs(report['deployment_performed'], False)
        self.assertIs(report['mutation_performed'], False)
        self.assertIs(report['fetcher_injected'], True)
        self.assertEqual(report['checker_network_calls'], 0)
        self.assertIs(report['secret_values_in_report'], False)
        self.assertIs(report['not_yet_ready_for_pilots'], True)
        self.assertEqual(report['overall_status'], 'pass')
        self.assertEqual(report['verdict'], 'pass')
        self.assertEqual(report['total'], 4)
        self.assertEqual(report['passed'], 4)
        self.assertEqual(report['failed'], 0)
        self.assertEqual(report['counts'],
                         {'pass': 4, 'fail': 0, 'total': 4})
        self.assertEqual(report['failed_checks'], [])
        self.assertEqual(report['notice'], smoke.NOTICE)
        self.assertIn('NOT YET READY FOR PILOTS', report['notice'])
        self.assertEqual(len(report['checks']), 4)
        for item in report['checks']:
            self.assertEqual(set(item), ITEM_KEYS)
            self.assertEqual(item['status'], 'pass')
            self.assertEqual(item['code'], 'ok')
            self.assertIs(item['required'], True)
        self.assertEqual(
            [item['item'] for item in report['checks']],
            ['health_route', 'legacy_demo_blocked',
             'unauthenticated_pilot_denied', 'security_headers'])
        self.assertEqual(
            [item['category'] for item in report['checks']],
            ['health', 'legacy_demo_block', 'pilot_auth',
             'security_headers'])
        by_name = items_by_name(report)
        self.assertEqual(
            by_name['health_route']['detail'],
            'Health route returned HTTP 200 JSON status ok')
        self.assertEqual(
            by_name['legacy_demo_blocked']['detail'],
            'All 9 legacy/demo routes returned 404')
        self.assertEqual(
            by_name['unauthenticated_pilot_denied']['detail'],
            'All 9 unauthenticated pilot routes were denied with 401 or 403')
        self.assertEqual(
            by_name['security_headers']['detail'],
            'Security headers validated on all 19 fetched responses')

        expected_paths = (smoke.HEALTH_PATH,) + (
            smoke.LEGACY_DEMO_PATHS) + smoke.PROTECTED_PILOT_PATHS
        self.assertEqual(
            fetcher.calls,
            [BASE_HTTPS + path for path in expected_paths])
        self.assertEqual(len(fetcher.calls), 19)
        self.assertEqual(len(set(fetcher.calls)), 19)
        # No base URL or paths leak into a passing report.
        serialized = json.dumps(report, sort_keys=True)
        self.assertNotIn('app.atlasiqco.com', serialized)
        self.assertNotIn('http://', serialized)
        self.assertNotIn('https://', serialized)

        # Repeated deterministic calls on identical synthetic fixtures match.
        report2 = smoke.run_smoke_checks(BASE_HTTPS, FixtureFetcher())
        self.assertEqual(report, report2)
        # Trailing slash is normalized to the clean origin.
        slash_fetcher = FixtureFetcher()
        self.assertEqual(
            smoke.run_deploy_smoke(
                'https://app.atlasiqco.com/', slash_fetcher), report)
        self.assertEqual(slash_fetcher.calls, fetcher.calls)
        self.assertEqual(
            smoke.run_deploy_smoke_check(BASE_HTTPS, FixtureFetcher()),
            report)

        # 401 and 403 are both denied; extra response shapes are accepted.
        mixed = smoke.run_smoke_checks(
            BASE_HTTPS, FixtureFetcher(
                pilot_status=403,
                header_overrides={}))
        self.assertEqual(mixed['overall_status'], 'pass')
        for shape in ('mapping', 'mapping_alias', 'tuple', 'object',
                      'health_dict'):
            with self.subTest(shape=shape):
                shaped = smoke.run_smoke_checks(
                    BASE_HTTPS, FixtureFetcher(response_shape=shape))
                self.assertEqual(shaped, report)

    def test_http_base_without_hsts_and_header_case_normalization(self):
        fetcher = FixtureFetcher(https=False)
        report = smoke.run_smoke_checks(BASE_HTTP, fetcher)
        self.assertEqual(report['overall_status'], 'pass')
        self.assertEqual(len(fetcher.calls), 19)
        self.assertTrue(all(
            url.startswith(BASE_HTTP + '/') for url in fetcher.calls))

        # Header lookup is case-insensitive; values tolerate whitespace/case
        # where HTTP tokens are case-insensitive.
        headers = security_headers(hsts=True)
        mixed_headers = {
            'x-content-type-options': ' NoSniff ',
            'REFERRER-POLICY': ' No-Referrer ',
            'X-FRAME-OPTIONS': ' deny ',
            'PERMISSIONS-POLICY': (
                'camera=() , microphone=() , geolocation=()'),
            'Content-Security-Policy': (
                "DEFAULT-SRC 'SELF'; FRAME-ANCESTORS 'NONE'; "
                "BASE-URI 'NONE'"),
            'strict-transport-security':
                ' MAX-AGE=31536000 ; includeSubDomains ',
        }
        fetcher2 = FixtureFetcher(header_overrides={
            path: mixed_headers for path in (
                (smoke.HEALTH_PATH,) + smoke.LEGACY_DEMO_PATHS
                + smoke.PROTECTED_PILOT_PATHS)})
        report2 = smoke.run_smoke_checks(BASE_HTTPS, fetcher2)
        self.assertEqual(report2['overall_status'], 'pass')


class SmokeFailureTests(unittest.TestCase):
    def test_health_failures_codes_and_secret_free_report(self):
        fetcher = FixtureFetcher(health_status=503)
        report = smoke.run_smoke_checks(BASE_HTTPS, fetcher)
        self.assertEqual(report['overall_status'], 'fail')
        self.assertEqual(report['verdict'], 'fail')
        self.assertEqual(report['passed'], 3)
        self.assertEqual(report['failed'], 1)
        self.assertEqual(report['counts'],
                         {'pass': 3, 'fail': 1, 'total': 4})
        self.assertEqual(report['failed_checks'], ['health_route'])
        item = items_by_name(report)['health_route']
        self.assertEqual(item['status'], 'fail')
        self.assertEqual(item['code'], 'health_status_unexpected')
        self.assertEqual(item['detail'],
                         'Health route did not return HTTP 200')

        for body in (
                b'not-json',
                b'[]',
                b'{"status":"degraded"}',
                b'{"status":123}',
                b'{"service":"AtlasIQ"}',
                b'',
                '',
                None,
                42,
        ):
            with self.subTest(body=body):
                bad = smoke.run_smoke_checks(
                    BASE_HTTPS, FixtureFetcher(health_body=body))
                self.assertEqual(bad['overall_status'], 'fail')
                self.assertEqual(bad['failed_checks'], ['health_route'])
                item = items_by_name(bad)['health_route']
                self.assertEqual(item['status'], 'fail')
                if body in (b'{"status":123}', b'{"service":"AtlasIQ"}'):
                    self.assertEqual(item['code'], 'health_body_invalid')
                elif isinstance(body, (int, type(None))):
                    # Non-JSON body returns invalid response shape? It is
                    # accepted as invalid bytes/body object -> response invalid
                    # only if type not allowed; JSON body invalid otherwise.
                    self.assertIn(item['code'], (
                        'health_body_invalid', 'health_response_invalid'))
                else:
                    self.assertEqual(item['code'], 'health_body_invalid')

        # Valid JSON string body with status ok passes.
        good_str = smoke.run_smoke_checks(
            BASE_HTTPS,
            FixtureFetcher(health_body='{"status":"ok"}'))
        self.assertEqual(good_str['overall_status'], 'pass')
        good_bytes = smoke.run_smoke_checks(
            BASE_HTTPS,
            FixtureFetcher(
                health_body=json.dumps(
                    {'status': 'ok', 'service': 'synthetic'}).encode()))
        self.assertEqual(good_bytes['overall_status'], 'pass')

        # Fetcher exception never leaks its text.
        error = RuntimeError('boom ' + SECRET_MARKER + ' ' + EMAIL_FIXTURE)
        failed = smoke.run_smoke_checks(
            BASE_HTTPS, FixtureFetcher(errors={smoke.HEALTH_PATH: error}))
        self.assertEqual(failed['overall_status'], 'fail')
        self.assertEqual(failed['failed_checks'], ['health_route'])
        item = items_by_name(failed)['health_route']
        self.assertEqual(item['code'], 'health_fetch_failed')
        self.assertEqual(item['detail'], 'Health route fetch failed')
        serialized = json.dumps(failed, sort_keys=True)
        for marker in (SECRET_MARKER, EMAIL_FIXTURE, 'boom'):
            self.assertNotIn(marker, serialized)

        # Invalid response objects produce fixed response-invalid failure.
        for invalid in (
                None, 42, 'response', {'status': True, 'headers': {}},
                {'status': '200', 'headers': {}},
                {'status': 99, 'headers': {}},
                {'status': 600, 'headers': {}},
                {'status': 200, 'headers': None},
                {'status': 200, 'headers': {'X-Test': 1}},
                {'status': 200, 'headers': []},
        ):
            def bad_fetch(_url, value=invalid):
                return value

            report = smoke.run_smoke_checks(BASE_HTTPS, bad_fetch)
            self.assertEqual(report['overall_status'], 'fail')
            self.assertEqual(report['failed_checks'], [
                'health_route', 'legacy_demo_blocked',
                'unauthenticated_pilot_denied', 'security_headers'])
            self.assertEqual(
                items_by_name(report)['health_route']['code'],
                'health_response_invalid')
            self.assertEqual(
                items_by_name(report)['security_headers']['code'],
                'security_headers_unchecked')

    def test_legacy_and_pilot_route_failures_exact_details(self):
        # One legacy path returns 200 -> aggregate fail names fixed path/status.
        legacy_bad = smoke.run_smoke_checks(
            BASE_HTTPS,
            FixtureFetcher(status_overrides={'/api/mining/demo': 200}))
        self.assertEqual(legacy_bad['overall_status'], 'fail')
        self.assertEqual(legacy_bad['failed_checks'],
                         ['legacy_demo_blocked'])
        item = items_by_name(legacy_bad)['legacy_demo_blocked']
        self.assertEqual(item['status'], 'fail')
        self.assertEqual(item['code'], 'legacy_demo_not_blocked')
        self.assertEqual(
            item['detail'],
            'Legacy/demo routes not blocked with 404: '
            '/api/mining/demo (status 200)')
        for status in (200, 204, 301, 401, 403, 500, 503):
            with self.subTest(status=status):
                report = smoke.run_smoke_checks(
                    BASE_HTTPS,
                    FixtureFetcher(
                        status_overrides={'/api/login': status}))
                self.assertEqual(report['failed_checks'],
                                 ['legacy_demo_blocked'])
                self.assertIn('/api/login (status ' + str(status) + ')',
                              items_by_name(
                                  report)['legacy_demo_blocked']['detail'])

        # Fetch error and invalid response on legacy paths fail safely.
        legacy_error = smoke.run_smoke_checks(
            BASE_HTTPS, FixtureFetcher(errors={
                '/api/login': RuntimeError(SECRET_MARKER)}))
        self.assertEqual(legacy_error['failed_checks'],
                         ['legacy_demo_blocked'])
        detail = items_by_name(
            legacy_error)['legacy_demo_blocked']['detail']
        self.assertEqual(
            detail,
            'Legacy/demo routes not blocked with 404: '
            '/api/login (fetch failed)')
        self.assertNotIn(SECRET_MARKER, json.dumps(legacy_error))

        def invalid_legacy(url):
            if url.endswith('/api/login'):
                return {'status': 404, 'headers': {'X-Test': 1}}
            return FixtureFetcher()(url)

        invalid_legacy_report = smoke.run_smoke_checks(
            BASE_HTTPS, invalid_legacy)
        self.assertEqual(invalid_legacy_report['failed_checks'],
                         ['legacy_demo_blocked'])
        self.assertIn('/api/login (response invalid)',
                      items_by_name(
                          invalid_legacy_report)['legacy_demo_blocked']
                      ['detail'])

        # Pilot route 200 or 404 fails; 401/403 pass.
        for status in (200, 204, 301, 404, 500, 503):
            with self.subTest(status=status):
                report = smoke.run_smoke_checks(
                    BASE_HTTPS,
                    FixtureFetcher(
                        status_overrides={'/api/pilot/sites': status}))
                self.assertEqual(report['failed_checks'],
                                 ['unauthenticated_pilot_denied'])
                item = items_by_name(
                    report)['unauthenticated_pilot_denied']
                self.assertEqual(item['code'], 'pilot_route_not_denied')
                self.assertEqual(
                    item['detail'],
                    'Unauthenticated pilot routes not denied: '
                    f'/api/pilot/sites (status {status})')
        for allowed in (401, 403):
            report = smoke.run_smoke_checks(
                BASE_HTTPS, FixtureFetcher(pilot_status=allowed))
            self.assertEqual(report['overall_status'], 'pass')
        pilot_error = smoke.run_smoke_checks(
            BASE_HTTPS, FixtureFetcher(errors={
                '/api/pilot/session': RuntimeError(URL_FIXTURE)}))
        self.assertEqual(pilot_error['failed_checks'],
                         ['unauthenticated_pilot_denied'])
        self.assertEqual(
            items_by_name(pilot_error)['unauthenticated_pilot_denied']
            ['detail'],
            'Unauthenticated pilot routes not denied: '
            '/api/pilot/session (fetch failed)')
        self.assertNotIn(URL_FIXTURE, json.dumps(pilot_error))

    def test_security_header_failures_secret_free_and_all_responses(self):
        cases = (
            ('X-Content-Type-Options', None, 'X-Content-Type-Options'),
            ('X-Content-Type-Options', 'sniff', 'X-Content-Type-Options'),
            ('Referrer-Policy', None, 'Referrer-Policy'),
            ('Referrer-Policy', 'unsafe-url', 'Referrer-Policy'),
            ('X-Frame-Options', None, 'X-Frame-Options'),
            ('X-Frame-Options', 'SAMEORIGIN', 'X-Frame-Options'),
            ('X-Frame-Options', 'ALLOWALL', 'X-Frame-Options'),
            ('Permissions-Policy',
             'camera=(), microphone=()', 'Permissions-Policy'),
            ('Permissions-Policy',
             'camera=(), microphone=(), geolocation=(self)',
             'Permissions-Policy'),
            ('Content-Security-Policy',
             "default-src 'self'; base-uri 'none'",
             'Content-Security-Policy'),
            ('Content-Security-Policy',
             "default-src *; frame-ancestors 'none'; base-uri 'none'",
             'Content-Security-Policy'),
            ('Strict-Transport-Security', None,
             'Strict-Transport-Security'),
            ('Strict-Transport-Security', 'max-age=0',
             'Strict-Transport-Security'),
            ('Strict-Transport-Security', 'includeSubDomains',
             'Strict-Transport-Security'),
        )
        for header, value, expected_name in cases:
            with self.subTest(header=header, value=value):
                if value is None:
                    fetcher = FixtureFetcher(
                        header_removals={smoke.HEALTH_PATH: (header,)})
                else:
                    fetcher = FixtureFetcher(header_overrides={
                        smoke.HEALTH_PATH: {header: value}})
                report = smoke.run_smoke_checks(BASE_HTTPS, fetcher)
                self.assertEqual(report['overall_status'], 'fail')
                self.assertEqual(report['failed_checks'],
                                 ['security_headers'])
                item = items_by_name(report)['security_headers']
                self.assertEqual(item['status'], 'fail')
                self.assertEqual(item['code'],
                                 'security_headers_invalid')
                self.assertEqual(
                    item['detail'],
                    'Security headers missing or invalid: '
                    + expected_name)
                for forbidden in (value, SECRET_MARKER):
                    if isinstance(forbidden, str):
                        self.assertNotIn(forbidden, json.dumps(report))

        # Missing security headers on a legacy 404 or pilot 401 also fail
        # because all fetched responses are checked, not only health.
        for path in ('/api/login', '/api/pilot/session'):
            report = smoke.run_smoke_checks(
                BASE_HTTPS,
                FixtureFetcher(header_removals={
                    path: ('X-Frame-Options',
                           'Content-Security-Policy')}))
            self.assertEqual(report['failed_checks'], ['security_headers'])
            detail = items_by_name(
                report)['security_headers']['detail']
            self.assertEqual(
                detail,
                'Security headers missing or invalid: '
                'X-Frame-Options, Content-Security-Policy')

        # Multiple bad headers list fixed names in deterministic rule order.
        report = smoke.run_smoke_checks(
            BASE_HTTPS,
            FixtureFetcher(header_removals={
                smoke.HEALTH_PATH: (
                    'X-Content-Type-Options', 'X-Frame-Options',
                    'Content-Security-Policy',
                    'Strict-Transport-Security')}))
        self.assertEqual(
            items_by_name(report)['security_headers']['detail'],
            'Security headers missing or invalid: '
            'X-Content-Type-Options, X-Frame-Options, '
            'Content-Security-Policy, Strict-Transport-Security')

        # Header values carrying sentinel secrets never enter the report.
        secret_fetcher = FixtureFetcher(header_overrides={
            smoke.HEALTH_PATH: {
                'X-Synthetic-Secret': SECRET_MARKER + ' ' + EMAIL_FIXTURE,
                'X-Content-Type-Options': SECRET_MARKER,
            }})
        secret_report = smoke.run_smoke_checks(BASE_HTTPS, secret_fetcher)
        serialized = json.dumps(secret_report, sort_keys=True)
        self.assertEqual(secret_report['failed_checks'],
                         ['security_headers'])
        self.assertNotIn(SECRET_MARKER, serialized)
        self.assertNotIn(EMAIL_FIXTURE, serialized)
        self.assertNotIn('X-Synthetic-Secret', serialized)

        # All fetches failing yields fixed failures and no raw exception text.
        errors = {
            path: RuntimeError('failure ' + SECRET_MARKER + ' ' + URL_FIXTURE)
            for path in ((smoke.HEALTH_PATH,) + smoke.LEGACY_DEMO_PATHS
                         + smoke.PROTECTED_PILOT_PATHS)}
        all_fail = smoke.run_smoke_checks(
            BASE_HTTPS, FixtureFetcher(errors=errors))
        self.assertEqual(all_fail['overall_status'], 'fail')
        self.assertEqual(all_fail['failed_checks'], [
            'health_route', 'legacy_demo_blocked',
            'unauthenticated_pilot_denied', 'security_headers'])
        self.assertEqual(
            items_by_name(all_fail)['security_headers']['code'],
            'security_headers_unchecked')
        serialized = json.dumps(all_fail, sort_keys=True)
        for marker in (SECRET_MARKER, URL_FIXTURE, 'failure'):
            self.assertNotIn(marker, serialized)
        self.assertEqual(
            items_by_name(all_fail)['health_route']['code'],
            'health_fetch_failed')

    def test_invalid_invocation_fixed_secret_free_validation_errors(self):
        calls = []

        def fetch(_url):
            calls.append(_url)
            return FixtureFetcher()(_url)

        for bad_base in (
                None, 123, '', '   ', 'ftp://example.com',
                'https://user:pass@example.com',
                'https://user@example.com',
                'https://example.com/path',
                'https://example.com/path/',
                'https://example.com/?a=1',
                'https://example.com/?token=' + SECRET_MARKER,
                'https://example.com/#fragment',
                'https://', 'http://', 'https://exa mple.com',
                'https://example.com\n', 'https://example.com:99999',
                'https://example.com:0', 'x' * 2049,
                'https://' + SECRET_MARKER + '@example.com',
        ):
            with self.subTest(base_url=bad_base):
                with self.assertRaises(
                        smoke.SmokeValidationError) as caught:
                    smoke.run_smoke_checks(bad_base, fetch)
                self.assertEqual(
                    str(caught.exception),
                    'base_url must be a clean http(s) origin')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(calls, [])
        for bad_fetch in (None, 42, 'fetch', [], {}):
            with self.assertRaises(
                    smoke.SmokeValidationError) as caught:
                smoke.run_smoke_checks(BASE_HTTPS, bad_fetch)
            self.assertEqual(str(caught.exception),
                             'fetch must be callable')
        # Bad base/fetch raises before any fetch call.
        self.assertEqual(calls, [])


class HygieneTests(unittest.TestCase):
    def test_import_ast_no_network_no_logging_and_honesty_hygiene(self):
        source = Path(smoke.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    imported.add(node.module)
                else:
                    imported.add(node.module or '')
        self.assertTrue(imported <= {
            '__future__', 'collections.abc', 'json', 're', 'urllib.parse',
        }, imported)
        self.assertIn('urllib.parse', imported)
        self.assertTrue(imported.isdisjoint({
            'urllib.request', 'http.client', 'http.server', 'socket',
            'requests', 'httpx', 'aiohttp', 'subprocess', 'os', 'ssl',
            'smtplib', 'email', 'ftplib', 'asyncio', 'pickle', 'ctypes',
            'mining_server', 'cloud_server', 'pilot_deploy_preflight',
        }), imported)
        for forbidden in (
                'urlopen', 'requests.', 'http.client', 'socket.', 'smtplib',
                'subprocess', 'os.system', 'os.popen', 'print(',
                'import logging', 'logging.getLogger',
                'send_email', 'send_notification', 'eval(', 'exec(',
                'open('):
            self.assertNotIn(forbidden, source)
        self.assertNotIn('FLY_API_TOKEN', source)
        self.assertNotIn('ATLASIQ_ACCESS_TOKEN', source)

        for doc_marker in (
                'NOT YET READY FOR PILOTS', 'A452', 'injected fetcher',
                'pilot_deploy_preflight.py', 'mining_server.py',
                'cloud_server.py', 'deployment_performed=False',
                'checker_network_calls=0', 'secret_values_in_report=False',
                'LEGACY_DEMO_PATHS', 'PROTECTED_PILOT_PATHS',
                'Strict-Transport-Security'):
            self.assertIn(doc_marker, smoke.__doc__, doc_marker)
        for source_marker in (
                "'deployment_performed': False",
                "'mutation_performed': False",
                "'fetcher_injected': True",
                "'checker_network_calls': 0",
                "'secret_values_in_report': False",
                "'not_yet_ready_for_pilots': True",
                "'record_source': RECORD_SOURCE"):
            self.assertIn(source_marker, source, source_marker)

        # Report remains honest and deterministic over synthetic fixtures.
        report = smoke.run_smoke_checks(BASE_HTTPS, FixtureFetcher())
        self.assertIs(report['pilot_gate_prep_only'], True)
        self.assertIs(report['smoke_only'], True)
        self.assertIs(report['deployment_performed'], False)
        self.assertIs(report['mutation_performed'], False)
        self.assertEqual(report['checker_network_calls'], 0)
        self.assertIs(report['not_yet_ready_for_pilots'], True)
        self.assertIn('NOT YET READY FOR PILOTS', report['notice'])
        self.assertNotIn('deployed successfully', json.dumps(
            report, sort_keys=True).lower())


if __name__ == '__main__':
    unittest.main()
