"""Tests for the stdlib-only local loopback pilot load/smoke harness (A9)."""
import ast
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'load_check.py'
REPO_ROOT = Path(__file__).resolve().parents[1]


def load_script():
    spec = importlib.util.spec_from_file_location('load_check', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LoadCheckUnitTests(unittest.TestCase):
    def test_script_is_stdlib_only(self):
        tree = ast.parse(SCRIPT.read_text())
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split('.')[0])
        self.assertTrue(roots <= set(sys.stdlib_module_names), f'non-stdlib imports: {sorted(roots - set(sys.stdlib_module_names))}')
        self.assertFalse(roots & {'requests', 'httpx', 'aiohttp', 'urllib3', 'corridor_lifeline'})

    def test_percentiles_and_error_counts_are_safe_aggregates(self):
        load = load_script()
        samples = [
            load.Sample('health', True, 10.0),
            load.Sample('health', True, 20.0),
            load.Sample('health', True, 30.0),
            load.Sample('health', True, 40.0),
            load.Sample('health', True, 100.0),
            load.Sample('csv_import', False, 5.0, 'http_500'),
            load.Sample('csv_import', False, 15.0, 'http_500'),
            load.Sample('runway', False, 25.0, 'timeout'),
        ]
        summary = load.summarize(samples)
        health = summary['operations']['health']
        self.assertEqual(health['requests'], 5)
        self.assertEqual(health['errors'], 0)
        self.assertEqual(health['error_classes'], {})
        self.assertEqual(health['latency_ms'], {'p50': 30.0, 'p95': 100.0, 'p99': 100.0, 'max': 100.0})
        self.assertEqual(summary['operations']['csv_import']['errors'], 2)
        self.assertEqual(summary['operations']['csv_import']['error_classes'], {'http_500': 2})
        self.assertEqual(summary['operations']['runway']['error_classes'], {'timeout': 1})
        self.assertEqual(summary['totals']['requests'], 8)
        self.assertEqual(summary['totals']['errors'], 3)
        self.assertEqual(summary['totals']['error_classes'], {'http_500': 2, 'timeout': 1})
        self.assertEqual(summary['totals']['latency_ms'], {'p50': 20.0, 'p95': 100.0, 'p99': 100.0, 'max': 100.0})

    def test_empty_summary_has_zero_counts_and_null_percentiles(self):
        load = load_script()
        summary = load.summarize([])
        self.assertEqual(summary['operations'], {})
        self.assertEqual(summary['totals']['requests'], 0)
        self.assertEqual(summary['totals']['errors'], 0)
        self.assertEqual(summary['totals']['latency_ms'], {'p50': None, 'p95': None, 'p99': None, 'max': None})

    def test_child_environment_is_hermetic_synthetic_pilot_only(self):
        load = load_script()
        env = load._minimal_env(Path('/tmp/load-data'), Path('/tmp/load-home'))
        self.assertEqual(env['HOME'], '/tmp/load-home')
        self.assertEqual(env['ATLASIQ_DATA_DIR'], '/tmp/load-data')
        self.assertEqual(env['ATLASIQ_PILOT_ONLY'], 'true')
        self.assertEqual(env['ATLASIQ_CLOUD_AUTO_AI'], 'false')
        for key in ('ATLASIQ_ACCESS_TOKEN', 'ATLASIQ_PUBLIC_ORIGIN', 'OPENAI_API_KEY', 'OPENAI_MODEL'):
            self.assertEqual(env[key], '')
        self.assertNotIn('PATH', env)
        self.assertEqual(set(env), {
            'HOME', 'LANG', 'PYTHONDONTWRITEBYTECODE', 'PYTHONPATH', 'ATLASIQ_DATA_DIR',
            'ATLASIQ_PILOT_ONLY', 'ATLASIQ_CLOUD_AUTO_AI', 'ATLASIQ_ACCESS_TOKEN',
            'ATLASIQ_PUBLIC_ORIGIN', 'OPENAI_API_KEY', 'OPENAI_MODEL'})

    def test_cli_runs_loopback_pilot_load_check_with_synthetic_data_only(self):
        env = dict(os.environ)
        env.update({
            'OPENAI_API_KEY': 'decoy-openai-key-value',
            'OPENAI_MODEL': 'decoy-model',
            'ATLASIQ_ACCESS_TOKEN': 'decoy-parent-shared-token-value',
            'ATLASIQ_PILOT_ONLY': 'false',
            'ATLASIQ_DATA_DIR': '/decoy/parent/data-dir',
        })
        result = subprocess.run(
            [sys.executable, str(SCRIPT), '--concurrency', '2', '--rounds', '1'],
            capture_output=True, text=True, timeout=90, cwd=str(REPO_ROOT), env=env)
        self.assertEqual(result.returncode, 0, result.stdout[:1500] + result.stderr[:500])
        report = json.loads(result.stdout)
        self.assertTrue(report['ok'])
        self.assertEqual(report['check'], 'atlasiq-local-loopback-load-check')
        self.assertTrue(report['synthetic_data_only'])
        self.assertTrue(report['loopback_only'])
        self.assertTrue(report['pilot_only'])
        self.assertEqual(report['concurrency'], 2)
        self.assertEqual(report['rounds'], 1)
        expected = {
            'health': 2, 'pilot_login': 2, 'pilot_session': 2,
            'runway': 2, 'csv_import': 2, 'csv_export': 2,
        }
        self.assertEqual(set(report['operations']), set(expected))
        for name, count in expected.items():
            operation = report['operations'][name]
            self.assertEqual(operation['requests'], count, name)
            self.assertEqual(operation['errors'], 0, name)
            self.assertEqual(operation['error_classes'], {}, name)
            self.assertEqual(set(operation['latency_ms']), {'p50', 'p95', 'p99', 'max'}, name)
            for value in operation['latency_ms'].values():
                self.assertIsInstance(value, (int, float), name)
                self.assertGreaterEqual(value, 0.0, name)
        self.assertEqual(report['totals']['requests'], 12)
        self.assertEqual(report['totals']['errors'], 0)
        self.assertEqual(report['totals']['error_classes'], {})
        self.assertEqual(set(report['totals']['latency_ms']), {'p50', 'p95', 'p99', 'max'})
        # Output must not contain secrets, cookies/tokens, synthetic identifiers,
        # reading values, temp paths or response bodies.
        output = (result.stdout + result.stderr).lower()
        for forbidden in ('decoy-openai-key', 'decoy-parent', 'decoy-model', '/decoy', '@', 'example.invalid',
                          'password', 'cookie', 'token', 'secret', 'csrf', 'request_id', 'tenant',
                          'load-site', '500000', '185000', '4200', '50000', 'atlasiq_pilot_session',
                          'set-cookie'):
            self.assertNotIn(forbidden, output, forbidden)

    def test_cli_rejects_out_of_range_limits(self):
        for flags in (('--concurrency', '0'), ('--concurrency', '9'),
                      ('--rounds', '0'), ('--rounds', '21'), ('--timeout', '0')):
            with self.subTest(flags=flags):
                result = subprocess.run(
                    [sys.executable, str(SCRIPT), *flags],
                    capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 2)
                self.assertIn('usage:', result.stderr.lower())
                self.assertEqual(result.stdout, '')


if __name__ == '__main__':
    unittest.main()
