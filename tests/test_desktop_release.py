"""Independent native URL-boundary regressions; no server/network access."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
# Bounded generous subprocess timeouts for parallel-lane Mac load; genuine
# compiler/probe hangs still fail when these bounds expire.
SWIFT_COMPILE_TIMEOUT_SECONDS = 300
SWIFT_PROBE_TIMEOUT_SECONDS = 120


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('xcrun'), 'Native Swift checks require macOS')
class DesktopOriginBoundaryTests(unittest.TestCase):
    def test_actual_origin_parser_and_navigation_remain_cloud_only(self):
        # Compile the actual parser without launching NSApplication or web views.
        source = (ROOT / 'desktop/macos/AtlasIQ.swift').read_text().split('func runSelfTests()')[0]
        probe = r'''
let valid = CloudOrigin.parse(" HTTPS://CLOUD.EXAMPLE.COM:443/ ")!
precondition(valid.url.absoluteString == "https://cloud.example.com")
for value in ["http://cloud.example.com", "https://cloud.example.com:444", "https://secret@cloud.example.com", "https://cloud.example.com/?key=secret", "https://cloud.example.com/#token", "https://cloud.example.com/path", "https://127.1", "https://0177.0.0.1", "https://0x7f.0x0.0x0.0x1", "https://0x7f.0.0.1", "https://2130706433", "https://[::ffff:127.0.0.1]", "https://foo.github.io", "https://foo.local", "https://cloud.example.com.", "https://cloud..example.com", "https://cloud.example.com\\evil.com", "https://cloud.example.com%2fevil.com"] {
    precondition(CloudOrigin.parse(value) == nil, "Origin boundary unexpectedly accepted an unsafe value")
}
for value in ["https://cloud.example.com.evil.com/", "https://evil.com/", "http://cloud.example.com/", "https://cloud.example.com:444/", "https://user@cloud.example.com/"] {
    precondition(!valid.contains(URL(string: value)!), "Navigation crossed the selected origin")
}
precondition(valid.contains(URL(string: "https://cloud.example.com/office/?record=public-metadata")!))
print("Independent origin and navigation boundaries passed")
'''
        with tempfile.TemporaryDirectory(prefix='atlasiq-native-review-') as directory:
            path = Path(directory)
            swift = path / 'probe.swift'
            swift.write_text(source + probe)
            compile_result = subprocess.run(['xcrun', 'swiftc', str(swift), '-framework', 'AppKit', '-framework', 'WebKit', '-o', str(path / 'probe')], capture_output=True, text=True, timeout=SWIFT_COMPILE_TIMEOUT_SECONDS)
            self.assertEqual(compile_result.returncode, 0, compile_result.stderr)
            result = subprocess.run([str(path / 'probe')], capture_output=True, text=True, timeout=SWIFT_PROBE_TIMEOUT_SECONDS)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('Independent origin and navigation boundaries passed', result.stdout)


class CloudQuotaPersistenceReviewTests(unittest.TestCase):
    def test_cloud_reenable_keeps_failed_and_completed_attempts_after_restart(self):
        import json
        import threading
        from datetime import datetime, timezone
        from types import SimpleNamespace
        from unittest.mock import patch
        from corridor_lifeline.mining_live_agents import LiveAgents
        from corridor_lifeline.mining_server import Store
        with tempfile.TemporaryDirectory(prefix='atlasiq-quota-review-') as directory:
            service = SimpleNamespace(store=Store(Path(directory) / 'mining.sqlite3'), lock=threading.Lock())
            configuration = lambda: {'configured': False, 'model': None}
            first = LiveAgents(service, configuration_fn=configuration,
                               ai_fn=lambda *_a, **_k: self.fail('No provider call is allowed'))
            with patch.object(first, 'start', return_value={}):
                first.configure(False, 8)
            timestamp = datetime.now(timezone.utc).isoformat()
            with service.store.connect() as connection:
                for index, status in enumerate(('completed', 'error', 'indeterminate')):
                    identity = 'offline-review-' + str(index)
                    payload = {'id': identity, 'status': status, 'started_at': timestamp}
                    connection.execute('INSERT INTO live_agent_runs VALUES (?,?,?,?,?)',
                                       (identity, identity, status, timestamp, json.dumps(payload)))
            self.assertEqual(first._used_today(), 3)
            first.stop()
            second = LiveAgents(service, configuration_fn=configuration,
                                ai_fn=lambda *_a, **_k: self.fail('No provider call is allowed'))
            try:
                self.assertFalse(second.enabled)
                self.assertEqual(second.max_runs_per_day, 8)
                with patch.object(second, 'start', return_value={}):
                    second.configure(True, 8)
                self.assertTrue(second.enabled)
                self.assertEqual(second._used_today(), 3)
                with service.store.connect() as connection:
                    self.assertEqual(connection.execute('SELECT count(*) FROM live_agent_runs').fetchone()[0], 3)
            finally:
                second.stop()
