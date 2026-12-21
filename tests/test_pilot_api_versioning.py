"""A323 focused deterministic tests: pilot API versioning/deprecation backend.

Pure in-memory fixtures + injected dates/clocks only; no network, provider,
deployment or real customer data. Covers version registry statuses, exact
Deprecation/Sunset header planning, client parsing/validation, compatibility
results, secret-free errors and injected-clock determinism for the new
``pilot_api_versioning`` module.
"""
from datetime import date, datetime, timedelta, timezone
import json
import unittest

from corridor_lifeline import pilot_api_versioning as pav

UTC = timezone.utc
DEPRECATED = datetime(2026, 6, 30, tzinfo=UTC)
SUNSET = datetime(2026, 12, 31, tzinfo=UTC)
DEPRECATION_VALUE = f'@{int(DEPRECATED.timestamp())}'
SUNSET_VALUE = 'Thu, 31 Dec 2026 00:00:00 GMT'
SECRET_MARKER = 'SYNTHETIC-A323-SECRET-MARKER-9f3a'
SECRET_TEXT = f'password={SECRET_MARKER}'


class ApiVersionParsingTests(unittest.TestCase):
    def test_client_version_parsing_validation_and_secret_free_errors(self):
        accepted = {
            'v1': 'v1',
            'V1': 'v1',
            '1': 'v1',
            '1.0': 'v1',
            '1.0.0': 'v1',
            '  v1.2  ': 'v1.2',
            '1.2.0': 'v1.2',
            'v1.0.2': 'v1.0.2',
            '1.0.2': 'v1.0.2',
            'v01.002.003': 'v1.2.3',
            '999.999.999': 'v999.999.999',
        }
        for raw, expected in accepted.items():
            with self.subTest(raw=raw):
                self.assertEqual(pav.parse_client_version(raw), expected)

        for raw, fragment in [
            (None, 'API version is required'),
            ('', 'API version is required'),
            ('   ', 'API version is required'),
            (1, 'API version must be text'),
            (['v1'], 'API version must be text'),
            (True, 'API version must be text'),
            ('latest', 'API version is invalid'),
            ('v', 'API version is invalid'),
            ('v1.', 'API version is invalid'),
            ('.v1', 'API version is invalid'),
            ('1.2.3.4', 'API version is invalid'),
            ('-1', 'API version is invalid'),
            ('+1', 'API version is invalid'),
            ('1;DROP', 'API version is invalid'),
            ('١', 'API version is invalid'),
            ('v0', 'major must be between 1 and 999'),
            ('0.0.0', 'major must be between 1 and 999'),
            ('1000', 'API version is invalid'),
            ('1.1000', 'API version is invalid'),
            ('v1\n', 'API version is invalid'),
            ('v1\x00', 'API version is invalid'),
            ('1.2' + '0' * 35, 'API version is invalid'),
            ('2026', 'API version is invalid'),
            (SECRET_TEXT, 'API version is invalid'),
        ]:
            with self.subTest(raw=raw):
                with self.assertRaises(pav.VersionValidationError) as caught:
                    pav.parse_client_version(raw)
                self.assertIn(fragment, str(caught.exception))
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
                self.assertEqual(caught.exception.status, 400)
                self.assertEqual(caught.exception.code, 'invalid_api_version')

        self.assertEqual(pav.CLIENT_VERSION_HEADER, 'X-AtlasIQ-API-Version')
        self.assertEqual(pav.DEPRECATION_HEADER, 'Deprecation')
        self.assertEqual(pav.SUNSET_HEADER, 'Sunset')
        self.assertEqual(pav.VERSION_STATUSES,
                         ('current', 'deprecated', 'sunset'))

    def test_lifecycle_header_planning_exact_values_and_validation(self):
        headers = pav.plan_lifecycle_headers(
            'deprecated', deprecated_at='2026-06-30',
            sunset_at='2026-12-31')
        self.assertEqual(headers, {
            'Deprecation': DEPRECATION_VALUE,
            'Sunset': SUNSET_VALUE,
        })
        self.assertEqual(pav.plan_lifecycle_headers(
            'deprecated', deprecated_at=date(2026, 6, 30)), {
            'Deprecation': DEPRECATION_VALUE})
        self.assertEqual(pav.plan_lifecycle_headers(
            'deprecated', deprecated_at='2026-06-30T08:00:00+08:00',
            sunset_at='2026-12-31T00:00:00Z'), {
            'Deprecation': DEPRECATION_VALUE,
            'Sunset': SUNSET_VALUE,
        })
        self.assertEqual(pav.plan_lifecycle_headers(
            'sunset', deprecated_at='2026-06-30', sunset_at='2026-12-31'), {
            'Sunset': SUNSET_VALUE})
        self.assertEqual(pav.plan_lifecycle_headers(
            'current', deprecated_at='2026-06-30',
            sunset_at='2026-12-31'), {})
        self.assertEqual(pav.plan_lifecycle_headers('current'), {})
        self.assertNotIn('SYNTHETIC-SUNSET-VALUE', json.dumps(headers))

        for kwargs, fragment in [
            ({'status': 'unknown'}, 'status is invalid'),
            ({'status': None}, 'status is invalid'),
            ({'status': 'deprecated'}, 'deprecated_at is required'),
            ({'status': 'sunset'}, 'sunset_at is required'),
            ({'status': 'sunset', 'sunset_at': '2026-12-31',
              'deprecated_at': '2027-01-01'}, 'sunset_at must be after'),
            ({'status': 'deprecated', 'deprecated_at': '2026-06-30',
              'sunset_at': '2026-06-30'}, 'sunset_at must be after'),
            ({'status': 'deprecated', 'deprecated_at': datetime(2026, 6, 30)},
             'deprecated_at must be a valid'),
            ({'status': 'deprecated', 'deprecated_at': 'not-a-date'},
             'deprecated_at must be a valid'),
            ({'status': 'sunset', 'sunset_at': f'2026-12-31 {SECRET_TEXT}'},
             'sunset_at must be a valid'),
            ({'status': 'deprecated', 'deprecated_at': True},
             'deprecated_at must be a valid'),
            ({'status': 'deprecated', 'deprecated_at': float('nan')},
             'deprecated_at must be a valid'),
        ]:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(pav.VersionValidationError) as caught:
                    pav.plan_lifecycle_headers(kwargs.pop('status'), **kwargs)
                self.assertIn(fragment, str(caught.exception))
                self.assertNotIn(SECRET_MARKER, str(caught.exception))


class ApiVersionRegistryTests(unittest.TestCase):
    def setUp(self):
        self.clock = [datetime(2026, 1, 1, tzinfo=UTC)]
        self.registry = pav.PilotAPIVersionRegistry(now=lambda: self.clock[0])
        self.registry.register_version(
            'v1', deprecated_at='2026-06-30', sunset_at='2026-12-31',
            successor='v2', notes='Synthetic lifecycle note')
        self.registry.register_version('v2')
        self.registry.register_version(
            '1.5', deprecated_at=date(2026, 3, 1))

    def test_registry_statuses_with_injected_dates_and_clock(self):
        current_v1 = self.registry.get_version('1.0.0')
        self.assertEqual(current_v1['version'], 'v1')
        self.assertEqual(current_v1['status'], 'current')
        self.assertTrue(current_v1['supported'])
        self.assertEqual(current_v1['deprecated_at'],
                         '2026-06-30T00:00:00+00:00')
        self.assertEqual(current_v1['sunset_at'],
                         '2026-12-31T00:00:00+00:00')
        self.assertEqual(current_v1['successor'], 'v2')
        self.assertEqual(current_v1['notes'], 'Synthetic lifecycle note')

        expected = [
            ('2026-06-29T23:59:59Z', 'current'),
            ('2026-06-30T00:00:00Z', 'deprecated'),
            ('2026-12-30T23:59:59Z', 'deprecated'),
            ('2026-12-31T00:00:00Z', 'sunset'),
            ('2027-01-01T00:00:00Z', 'sunset'),
        ]
        for at, status in expected:
            with self.subTest(at=at):
                info = self.registry.get_version('v1', at=at)
                self.assertEqual(info['status'], status)
                self.assertEqual(info['supported'],
                                 status in ('current', 'deprecated'))

        # Injected clock is used whenever at is omitted; moving it changes
        # status without re-registering.
        self.assertEqual(self.registry.get_version('v1')['status'], 'current')
        self.clock[0] = datetime(2026, 7, 1, 0, 0, 1, tzinfo=UTC)
        self.assertEqual(self.registry.get_version('v1')['status'], 'deprecated')
        self.clock[0] = datetime(2027, 1, 1, tzinfo=UTC)
        self.assertEqual(self.registry.get_version('v1')['status'], 'sunset')

        # Equivalent date/clock representations are deterministic.
        variants = [
            datetime(2026, 6, 30, tzinfo=UTC),
            date(2026, 6, 30),
            '2026-06-30',
            '2026-06-30T00:00:00Z',
            '2026-06-30T08:00:00+08:00',
            int(DEPRECATED.timestamp()),
            float(DEPRECATED.timestamp()),
        ]
        for at in variants:
            self.assertEqual(
                self.registry.get_version('v1', at=at),
                self.registry.get_version('v1', at='2026-06-30'))
        self.assertEqual(
            self.registry.get_version('v1.5', at='2026-02-28')['status'],
            'current')
        self.assertEqual(
            self.registry.get_version('1.5.0', at='2026-03-01')['status'],
            'deprecated')
        self.assertIsNone(self.registry.get_version('v9'))

        listed = self.registry.list_versions(
            at='2026-10-01T00:00:00Z')
        self.assertEqual([item['version'] for item in listed],
                         ['v2', 'v1.5', 'v1'])
        self.assertEqual([item['status'] for item in listed],
                         ['current', 'deprecated', 'deprecated'])
        self.assertEqual(self.registry.list_versions(at='2027-01-01')[2]
                         ['status'], 'sunset')
        self.assertEqual(self.registry.list_versions(at='2026-02-01')[1]
                         ['status'], 'current')
        json.dumps(listed, allow_nan=False)

    def test_compatibility_results_current_deprecated_sunset_unknown(self):
        current = self.registry.check_compatibility('v2', at='2026-10-01')
        self.assertEqual(current, {
            'version': 'v2',
            'status': 'current',
            'compatible': True,
            'reason': None,
            'warning': None,
            'error_code': None,
            'message': None,
            'successor': None,
            'deprecated_at': None,
            'sunset_at': None,
            'evaluated_at': '2026-10-01T00:00:00+00:00',
            'headers': {},
        })
        deprecated = self.registry.evaluate_client_version(
            '1.0.0', at='2026-10-01')
        self.assertTrue(deprecated['compatible'])
        self.assertEqual(deprecated['version'], 'v1')
        self.assertEqual(deprecated['status'], 'deprecated')
        self.assertIsNone(deprecated['reason'])
        self.assertEqual(deprecated['warning'], 'version_deprecated')
        self.assertIsNone(deprecated['error_code'])
        self.assertIsNone(deprecated['message'])
        self.assertEqual(deprecated['successor'], 'v2')
        self.assertEqual(deprecated['deprecated_at'],
                         '2026-06-30T00:00:00+00:00')
        self.assertEqual(deprecated['sunset_at'],
                         '2026-12-31T00:00:00+00:00')
        self.assertEqual(deprecated['evaluated_at'],
                         '2026-10-01T00:00:00+00:00')
        self.assertEqual(deprecated['headers'], {
            'Deprecation': DEPRECATION_VALUE,
            'Sunset': SUNSET_VALUE,
        })
        sunset = self.registry.check_compatibility('v1', at='2026-12-31')
        self.assertFalse(sunset['compatible'])
        self.assertEqual(sunset['status'], 'sunset')
        self.assertEqual(sunset['reason'], 'version_sunset')
        self.assertIsNone(sunset['warning'])
        self.assertEqual(sunset['error_code'], 'api_version_sunset')
        self.assertEqual(sunset['message'],
                         'Requested API version has been sunset.')
        self.assertEqual(sunset['headers'], {'Sunset': SUNSET_VALUE})
        self.assertEqual(sunset['successor'], 'v2')
        unknown = self.registry.check_compatibility('9.0.0', at='2026-10-01')
        self.assertEqual(unknown, {
            'version': 'v9',
            'status': 'unknown',
            'compatible': False,
            'reason': 'unknown_version',
            'warning': None,
            'error_code': 'api_version_unknown',
            'message': 'Requested API version is not registered.',
            'successor': None,
            'deprecated_at': None,
            'sunset_at': None,
            'evaluated_at': '2026-10-01T00:00:00+00:00',
            'headers': {},
        })
        self.assertEqual(
            self.registry.check_compatibility('v1.5', at='2026-03-01')['headers'],
            {'Deprecation': f'@{int(datetime(2026, 3, 1, tzinfo=UTC).timestamp())}'})
        for result in (current, deprecated, sunset, unknown):
            json.dumps(result, allow_nan=False)
            self.assertNotIn(SECRET_MARKER, json.dumps(result))
        with self.assertRaises(pav.VersionValidationError) as caught:
            self.registry.check_compatibility(
                SECRET_MARKER, at='2026-10-01')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(pav.VersionValidationError) as caught:
            self.registry.evaluate_client_version('')
        self.assertEqual(str(caught.exception), 'API version is required')

    def test_registration_validation_duplicates_successors_notes_and_clock(self):
        with self.assertRaises(pav.VersionValidationError) as caught:
            self.registry.register_version('1.0.0')
        self.assertEqual(str(caught.exception), 'API version already registered')
        with self.assertRaises(pav.VersionValidationError):
            self.registry.register_version('v3', successor='3.0.0')
        with self.assertRaises(pav.VersionValidationError):
            self.registry.register_version('v4', successor='bad version')
        with self.assertRaises(pav.VersionValidationError):
            self.registry.register_version(
                'v5', deprecated_at='2026-01-01', sunset_at='2026-01-01')
        with self.assertRaises(pav.VersionValidationError):
            self.registry.register_version('v6', sunset_at='2026-01-01')
        with self.assertRaises(pav.VersionValidationError):
            self.registry.register_version(
                'v7', deprecated_at=datetime(2026, 1, 1))
        with self.assertRaises(pav.VersionValidationError):
            self.registry.register_version('v8', notes='x' * 201)
        with self.assertRaises(pav.VersionValidationError):
            self.registry.register_version('v8', notes='bad\nnote')
        with self.assertRaises(pav.VersionValidationError):
            self.registry.register_version('v8', notes=123)
        with self.assertRaises(pav.VersionValidationError) as caught:
            self.registry.register_version(
                'v8', deprecated_at=f'2026-01-01 {SECRET_TEXT}')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(pav.VersionValidationError):
            self.registry.register_version('v8', successor='bad successor')
        with self.assertRaises(pav.VersionValidationError):
            self.registry.register_version('bad version')
        with self.assertRaises(pav.VersionValidationError):
            pav.PilotAPIVersionRegistry(now='not-callable')

        bad_clocks = [
            lambda: datetime(2026, 1, 1),  # naive
            lambda: 'not-a-date',
            lambda: True,
            lambda: float('nan'),
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)),
        ]
        for index, clock in enumerate(bad_clocks):
            registry = pav.PilotAPIVersionRegistry(now=clock)
            if index < 4:
                with self.assertRaises(pav.VersionValidationError) as caught:
                    registry.get_version('v1')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
            else:
                registry_r = registry
                with self.assertRaises(pav.VersionValidationError) as caught:
                    registry_r.list_versions()
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(pav.VersionValidationError) as caught:
            self.registry.get_version('v1', at=f'2026-01-01 {SECRET_TEXT}')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Future successor may be unregistered; notes are optional/bounded.
        future = self.registry.register_version(
            'v10', deprecated_at='2027-01-01', successor='v11')
        self.assertEqual(future['successor'], 'v11')
        self.assertIsNone(future['notes'])
        self.assertEqual(future['status'], 'current')
        self.assertEqual(self.registry.list_versions()[0]['version'], 'v10')

    def test_header_planning_timezone_boundaries_determinism_and_no_secrets(self):
        registry = pav.PilotAPIVersionRegistry(
            now=lambda: '2026-01-01T00:00:00Z')
        registry.register_version(
            'v1', deprecated_at='2026-06-30T08:00:00+08:00',
            sunset_at='2026-12-31T00:00:00Z')
        registry.register_version(
            'v2', deprecated_at='2026-06-30T00:00:00Z')
        before = registry.check_compatibility('v1', at='2026-06-29T23:59:59Z')
        at = registry.check_compatibility('v1', at='2026-06-30T00:00:00Z')
        self.assertEqual(before['headers'], {})
        self.assertEqual(at['status'], 'deprecated')
        self.assertEqual(at['headers'], {
            'Deprecation': DEPRECATION_VALUE,
            'Sunset': SUNSET_VALUE,
        })
        # Repeated calls and explicitly injected dates are bit-identical.
        self.assertEqual(
            registry.check_compatibility('v1', at='2026-06-30T00:00:00Z'),
            at)
        self.assertEqual(
            registry.check_compatibility('v1', at=date(2026, 6, 30)),
            registry.check_compatibility('v1', at=date(2026, 6, 30)))
        # Same calendar date with +08:00 midnight (previous UTC day) differs
        # from UTC midnight for v2 as expected.
        self.assertEqual(
            registry.check_compatibility('v2', at='2026-06-29T23:59:59Z')
            ['status'], 'current')
        self.assertEqual(
            registry.check_compatibility('v2', at='2026-06-30T00:00:00Z')
            ['status'], 'deprecated')
        # Failure details use fixed messages and never echo injected secrets.
        with self.assertRaises(pav.VersionValidationError) as caught:
            registry.register_version(
                'v3', deprecated_at='2026-01-01', sunset_at='2025-01-01')
        self.assertEqual(str(caught.exception),
                         'sunset_at must be after deprecated_at')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        # At sunset boundary the sunset header remains deterministic and the
        # version is incompatible; deprecated warning is absent.
        sunset = registry.check_compatibility('v1', at=SUNSET)
        self.assertEqual(sunset['status'], 'sunset')
        self.assertFalse(sunset['compatible'])
        self.assertEqual(sunset['headers'], {'Sunset': SUNSET_VALUE})
        self.assertIsNone(sunset['warning'])
        self.assertNotIn(SECRET_MARKER, json.dumps(sunset))

    def test_empty_registry_unknowns_and_result_json_strictness(self):
        empty = pav.PilotAPIVersionRegistry(
            now=lambda: datetime(2026, 1, 1, tzinfo=UTC))
        self.assertEqual(empty.list_versions(), [])
        self.assertIsNone(empty.get_version('v1'))
        result = empty.check_compatibility('v1')
        self.assertFalse(result['compatible'])
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['error_code'], 'api_version_unknown')
        self.assertEqual(result['evaluated_at'],
                         '2026-01-01T00:00:00+00:00')
        self.assertEqual(result['headers'], {})
        self.assertIsNone(result['successor'])
        json.dumps(result, allow_nan=False)
        with self.assertRaises(pav.VersionValidationError) as caught:
            empty.check_compatibility('v1', at=float('inf'))
        self.assertNotIn('inf', str(caught.exception).lower())
        with self.assertRaises(pav.VersionValidationError):
            empty.check_compatibility('1.2.3.4')


if __name__ == '__main__':
    unittest.main()
