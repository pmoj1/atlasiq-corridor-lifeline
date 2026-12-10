import io
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler
from corridor_lifeline.mining_legacy import legacy_status, DESK_URL
from corridor_lifeline.mining_legacy import _NoRedirect


class LegacyAvailabilityTests(unittest.TestCase):
    def test_matching_ready_service_is_the_only_enabled_destination(self):
        calls = []
        def fetch(url, timeout):
            calls.append((url, timeout))
            return io.BytesIO(b'{"service":"AtlasIQ","version":"desktop-4","ui_ready":true}')
        status = legacy_status(fetch=fetch)
        self.assertEqual(status['status'], 'available')
        self.assertEqual(status['url'], DESK_URL)
        self.assertFalse(status['shared_shell'])
        self.assertEqual(calls, [(DESK_URL + '/api/health', 0.75)])

    def test_unavailable_malformed_oversized_or_other_listener_stays_disabled(self):
        for raw in (b'invalid JSON', b'[]', b'{}', b'x' * 2049,
                    b'{"service":"Other app","version":"desktop-4","ui_ready":true}',
                    b'{"service":"AtlasIQ","version":"desktop-3","ui_ready":true}',
                    b'{"service":"AtlasIQ","version":"desktop-4","ui_ready":false}'):
            with self.subTest(raw=raw[:100]):
                result = legacy_status(fetch=lambda *_args, **_kwargs: io.BytesIO(raw))
                self.assertEqual(result['status'], 'unavailable')
                self.assertIsNone(result['url'])
        def offline(*_args, **_kwargs):
            raise OSError('Do not expose internal error')
        result = legacy_status(fetch=offline)
        self.assertNotIn('internal error', str(result))
        self.assertIsNone(result['url'])

    def test_public_workspace_does_not_probe_or_offer_a_localhost_destination(self):
        def forbidden(*_args, **_kwargs):
            self.fail('Cloud workspace must not probe a local desk')
        result = legacy_status('https://demo.example.test', fetch=forbidden)
        self.assertIsNone(result['url'])
        self.assertEqual(result['status'], 'unavailable')

    def test_default_probe_disables_proxy_environment(self):
        with patch('corridor_lifeline.mining_legacy.build_opener') as build:
            build.return_value.open.return_value = io.BytesIO(b'{}')
            legacy_status()
        handlers = build.call_args.args
        self.assertIsInstance(handlers[0], ProxyHandler)
        self.assertEqual(handlers[0].proxies, {})
        self.assertIsInstance(handlers[1], _NoRedirect)
        build.return_value.open.assert_called_once_with(DESK_URL + '/api/health', timeout=0.75)

    def test_redirect_target_is_rejected_without_network_access(self):
        for destination in ('https://external.example.invalid/', 'http://127.0.0.1:9999/'):
            with self.subTest(destination=destination), self.assertRaises(HTTPError):
                _NoRedirect().redirect_request(Request(DESK_URL + '/api/health'), None,
                                               302, 'Found', {}, destination)
