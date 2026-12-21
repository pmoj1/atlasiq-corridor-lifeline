"""A302 deterministic tests for pilot error envelopes and request ids.

Pure synthetic fixtures only. No HTTP server, temp database, wall-clock
timing, providers or secrets are used. Every redaction marker below is a
fabricated test string.
"""
import json
import re
import sqlite3
import unittest

from corridor_lifeline import pilot_error_envelope as envelope
from corridor_lifeline.pilot_data import PilotQuotaExceeded
from corridor_lifeline.tenant_auth import AuthError


class ConflictError(Exception):
    pass


class NotFoundError(Exception):
    pass


class RateLimitError(Exception):
    pass


class StorageUnavailableError(Exception):
    pass


SECRET_MARKERS = (
    'super-secret-password-123',
    'secret-bearer-token-456',
    'customer.private@example.com',
    '/srv/private/app.py',
    '/private/var/secret.db',
    '/etc/passwd',
    'Traceback (most recent call last)',
    'File "/srv/private/app.py", line 42',
    'SELECT * FROM pilot_users',
    'super-secret-site-id',
)


class PilotErrorEnvelopeTests(unittest.TestCase):
    def assert_no_leak(self, payload, *extra_markers):
        text = json.dumps(payload, allow_nan=False, ensure_ascii=False).lower()
        for marker in SECRET_MARKERS + tuple(extra_markers):
            self.assertNotIn(marker.lower(), text)
        self.assertNotIn('traceback', text)
        self.assertNotIn('private/app.py', text)
        self.assertNotIn('secret.db', text)

    def test_common_error_mapping_and_redaction(self):
        secret_message = (
            'Traceback (most recent call last): File "/srv/private/app.py", '
            'line 42; SELECT * FROM pilot_users; password=super-secret-password-123; '
            'token=secret-bearer-token-456; /private/var/secret.db; /etc/passwd; '
            'customer.private@example.com; /srv/private/app.py; super-secret-site-id'
        )
        cases = [
            ('validation', ValueError(secret_message), 422, 'validation_error',
             'Request validation failed.'),
            ('authentication', AuthError(secret_message), 401,
             'authentication_required', 'Authentication required.'),
            ('not_found', FileNotFoundError(secret_message), 404, 'not_found',
             'Resource not found.'),
            ('conflict', ConflictError(secret_message), 409, 'conflict',
             'Request conflicts with existing state.'),
            ('rate_limit', PilotQuotaExceeded(secret_message), 429,
             'rate_limited', 'Too many requests; retry later.'),
            ('storage_unavailable', sqlite3.OperationalError(secret_message), 503,
             'storage_unavailable', 'Storage is temporarily unavailable.'),
            ('internal', RuntimeError(secret_message), 500, 'internal_error',
             'Internal server error.'),
        ]
        generated = 'a' * 32
        for label, error, status, code, message in cases:
            with self.subTest(case=label):
                mapping = envelope.map_error(error)
                self.assertEqual(set(mapping), {'status', 'error_code', 'message'})
                self.assertEqual(mapping, {
                    'status': status, 'error_code': code, 'message': message,
                })
                self.assert_no_leak(mapping)
                result = envelope.build_error_envelope(
                    error, request_id='client-request-123',
                    generator=lambda size: generated)
                self.assertEqual(set(result), set(envelope.ERROR_ENVELOPE_FIELDS))
                self.assertEqual(result, {
                    'error_code': code,
                    'message': message,
                    'request_id': 'client-request-123',
                    'status': status,
                })
                self.assertIs(type(result['status']), int)
                self.assertNotIn(secret_message, json.dumps(result, allow_nan=False))
                self.assert_no_leak(result)

    def test_exception_class_name_aliases_map_to_safe_categories(self):
        cases = [
            (NotFoundError('secret-path-/etc/passwd'), 404, 'not_found'),
            (RateLimitError('secret-token-abc123'), 429, 'rate_limited'),
            (StorageUnavailableError('secret-db-/private/var/secret.db'), 503,
             'storage_unavailable'),
        ]
        for error, status, code in cases:
            with self.subTest(error=type(error).__name__):
                mapping = envelope.map_error(error)
                self.assertEqual(mapping['status'], status)
                self.assertEqual(mapping['error_code'], code)
                result = envelope.build_error_envelope(
                    error, request_id='client-safe-2',
                    generator=lambda size: '9' * 32)
                self.assertEqual(result['status'], status)
                self.assertEqual(result['error_code'], code)
                self.assert_no_leak(result)
                self.assertNotIn(str(error), json.dumps(result, allow_nan=False))

    def test_explicit_category_aliases_and_extra_mappings(self):
        expected = {
            'validation': (422, 'validation_error'),
            'auth': (401, 'authentication_required'),
            'authentication': (401, 'authentication_required'),
            'not-found': (404, 'not_found'),
            'not_found': (404, 'not_found'),
            'conflict': (409, 'conflict'),
            'rate-limit': (429, 'rate_limited'),
            'rate_limit': (429, 'rate_limited'),
            'storage-unavailable': (503, 'storage_unavailable'),
            'storage_unavailable': (503, 'storage_unavailable'),
            'forbidden': (403, 'forbidden'),
            'internal': (500, 'internal_error'),
        }
        for category, (status, code) in expected.items():
            with self.subTest(category=category):
                mapping = envelope.map_error(category=category)
                self.assertEqual(mapping['status'], status)
                self.assertEqual(mapping['error_code'], code)
                result = envelope.build_error_envelope(
                    category=category, request_id='safe.client:ID_1',
                    generator=lambda size: 'b' * 32)
                self.assertEqual(result['status'], status)
                self.assertEqual(result['error_code'], code)
                self.assertEqual(result['request_id'], 'safe.client:ID_1')
                self.assertEqual(set(result), set(envelope.ERROR_ENVELOPE_FIELDS))

        with self.assertRaisesRegex(ValueError, '^Unknown error category$'):
            envelope.build_error_envelope(category='bogus-secret-category')

    def test_exception_category_and_status_attributes_are_honoured_without_text(self):
        class CategorisedError(Exception):
            error_category = 'conflict'

        class StatusError(Exception):
            status_code = 503

        conflict = envelope.build_error_envelope(
            CategorisedError('secret-text-not-used'),
            request_id='client-1', generator=lambda size: 'c' * 32)
        self.assertEqual((conflict['status'], conflict['error_code']),
                         (409, 'conflict'))
        storage = envelope.build_error_envelope(
            StatusError('secret-text-not-used'),
            request_id='client-2', generator=lambda size: 'd' * 32)
        self.assertEqual((storage['status'], storage['error_code']),
                         (503, 'storage_unavailable'))
        for result in (conflict, storage):
            self.assertNotIn('secret-text-not-used',
                             json.dumps(result, allow_nan=False))

    def test_request_id_generation_validation_and_replacement(self):
        safe_ids = [
            'a',
            'client-request-123',
            'safe.client:ID_1',
            '550e8400-e29b-41d4-a716-446655440000',
            'A' * envelope.MAX_CLIENT_REQUEST_ID_LENGTH,
            'a' * 32,
        ]
        for value in safe_ids:
            with self.subTest(safe=value):
                self.assertTrue(envelope.validate_request_id(value))
                self.assertEqual(envelope.resolve_request_id(
                    value, generator=lambda size: 'e' * 32), value)

        unsafe_ids = [
            None, '', ' leading', 'trailing ', 'has space', 'has/slash',
            '../etc/passwd', 'line\r\nX-Injected: 1', '<script>alert(1)</script>',
            'a?b', 'a=b', 'a;b', 'a\\b', '"quoted"', 'é', 'a\tb',
            'a' * (envelope.MAX_CLIENT_REQUEST_ID_LENGTH + 1), 1, True,
            b'bytes', ['list'], {'dict': 1},
        ]
        replacement = 'f' * 32
        for value in unsafe_ids:
            with self.subTest(unsafe=value):
                self.assertFalse(envelope.validate_request_id(value))
                result = envelope.resolve_request_id(
                    value, generator=lambda size: replacement)
                self.assertEqual(result, replacement)
                self.assertRegex(result, r'^[0-9a-f]{32}$')

        generated_hex = '0123456789abcdef0123456789abcdef'
        calls = []

        def deterministic_generator(size):
            calls.append(size)
            return generated_hex

        first = envelope.generate_request_id(generator=deterministic_generator)
        second = envelope.resolve_request_id('bad id\u0000',
                                             generator=deterministic_generator)
        self.assertEqual(first, generated_hex)
        self.assertEqual(second, generated_hex)
        self.assertEqual(calls, [envelope.REQUEST_ID_BYTES, envelope.REQUEST_ID_BYTES])
        # Bad generator output never reaches a response; fallback is valid.
        fallback = envelope.generate_request_id(generator=lambda size: 'NOT-HEX')
        self.assertRegex(fallback, r'^[0-9a-f]{32}$')
        # Default production generator shape (no wall-clock/timing dependency).
        production = envelope.generate_request_id()
        self.assertRegex(production, r'^[0-9a-f]{32}$')
        self.assertTrue(envelope.validate_request_id(production))

        # Unsafe or oversized ids containing fabricated secret markers are
        # replaced, never echoed into the envelope.
        result = envelope.build_error_envelope(
            ValueError('secret message'), request_id='secret-bearer-token-456\r\n',
            generator=lambda size: '1' * 32)
        self.assertEqual(result['request_id'], '1' * 32)
        self.assertNotIn('secret-bearer-token-456',
                         json.dumps(result, allow_nan=False))
        self.assert_no_leak(result, 'secret-bearer-token-456')


if __name__ == '__main__':
    unittest.main()
