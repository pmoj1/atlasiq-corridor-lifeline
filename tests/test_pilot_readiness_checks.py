"""A308 synthetic tests for composable pilot readiness dependency checks.

Temporary synthetic SQLite files, dict environments and injected disk-usage
probes only; no real data, secrets, network, provider calls, deployment or
filesystem writes beyond TemporaryDirectory fixtures.
"""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import types
import unittest

from corridor_lifeline import pilot_readiness_checks as checks


def write_database(path, tables):
    connection = sqlite3.connect(path)
    try:
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            connection.execute("CREATE TABLE %s(id INTEGER PRIMARY KEY)" % quoted)
        connection.commit()
    finally:
        connection.close()


def make_default_stores(directory):
    write_database(Path(directory) / 'auth.sqlite3',
                   checks.DEFAULT_REQUIRED_TABLES['auth.sqlite3'])
    write_database(Path(directory) / 'pilot.sqlite3',
                   checks.DEFAULT_REQUIRED_TABLES['pilot.sqlite3'])


class ConfigPresenceCheckTests(unittest.TestCase):
    def test_presence_returns_names_only_and_never_leaks_values(self):
        token = 'SYNTHETIC-TOKEN-SECRET-9f3b1d'
        api_key = 'SYNTHETIC-API-KEY-SECRET-4a7c2e'
        env = {
            'ATLASIQ_ACCESS_TOKEN': token,
            'OPENAI_API_KEY': api_key,
            'OPENAI_MODEL': 'synthetic-model',
            'OPTIONAL_LABEL': 'synthetic label',
        }
        report = checks.run_readiness_checks([
            checks.config_presence_check(
                env, required_keys=('ATLASIQ_ACCESS_TOKEN', 'OPENAI_API_KEY', 'OPENAI_MODEL'),
                optional_keys=('OPTIONAL_LABEL',)),
        ])
        self.assertEqual(report['verdict'], checks.VERDICT_READY)
        result = report['checks'][0]
        self.assertEqual(result['status'], checks.STATUS_OK)
        self.assertEqual(result['code'], 'config_ok')
        self.assertEqual(result['name'], 'config')
        self.assertIs(result['required'], True)
        dumped = json.dumps(report, sort_keys=True)
        for secret in (token, api_key, 'synthetic-model', 'synthetic label'):
            self.assertNotIn(secret, dumped)
            self.assertNotIn(secret, result['detail'])
            self.assertNotIn(secret, repr(report))

    def test_missing_required_and_optional_names_are_reported_without_values(self):
        secret = 'SYNTHETIC-MISSING-SECRET-VALUE-123'
        env = {'OPTIONAL_A': secret, 'BLANK_REQUIRED': '   ', 'NON_STRING': object()}
        # Provide optional value so only the required failure remains.
        config = checks.config_presence_check(
            env, required_keys=('BLANK_REQUIRED', 'NON_STRING', 'ABSENT_REQUIRED'),
            optional_keys=('OPTIONAL_A',))
        report = checks.run_readiness_checks([config])
        self.assertEqual(report['verdict'], checks.VERDICT_NOT_READY)
        result = report['checks'][0]
        self.assertEqual(result['status'], checks.STATUS_FAILED)
        self.assertEqual(result['code'], 'config_missing_required')
        self.assertIn('ABSENT_REQUIRED', result['detail'])
        self.assertIn('BLANK_REQUIRED', result['detail'])
        self.assertIn('NON_STRING', result['detail'])
        self.assertNotIn(secret, json.dumps(report, sort_keys=True))
        # A present optional secret value is never emitted either.
        present = {'REQUIRED': 'synthetic-required-value'}
        report_present = checks.run_readiness_checks([
            checks.config_presence_check(
                present, required_keys=('REQUIRED',),
                optional_keys=('OPTIONAL_A',))])
        self.assertEqual(report_present['verdict'], checks.VERDICT_DEGRADED)
        self.assertEqual(report_present['checks'][0]['status'], checks.STATUS_DEGRADED)
        self.assertEqual(report_present['checks'][0]['code'], 'config_missing_optional')
        self.assertIn('OPTIONAL_A', report_present['checks'][0]['detail'])
        self.assertNotIn('synthetic-required-value', json.dumps(report_present, sort_keys=True))

    def test_optional_severity_and_validation(self):
        report = checks.run_readiness_checks([
            checks.config_presence_check(
                {}, required_keys=('MISSING',), required=False)])
        self.assertEqual(report['verdict'], checks.VERDICT_DEGRADED)
        self.assertEqual(report['checks'][0]['status'], checks.STATUS_FAILED)
        self.assertIs(report['checks'][0]['required'], False)
        for kwargs in (
                {'required_keys': ('A',), 'optional_keys': ('A',)},
                {'required_keys': ('A', 'A')},
                {'required_keys': ('',)},
                {'optional_keys': ('A\x00',)}):
            with self.assertRaises(ValueError):
                checks.config_presence_check({}, **kwargs)
        with self.assertRaises(ValueError):
            checks.config_presence_check([], required_keys=('A',))
        with self.assertRaises(ValueError):
            checks.config_presence_check({}, required_keys='A')
        with self.assertRaises(ValueError):
            checks.config_presence_check({}, required_keys=('A',), required='yes')


class StoreCheckTests(unittest.TestCase):
    def test_default_store_check_is_read_only_and_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_default_stores(root)
            before = {p.name: p.read_bytes() for p in sorted(root.iterdir())}
            report = checks.run_readiness_checks([checks.store_check(root)])
            self.assertEqual(report['verdict'], checks.VERDICT_READY)
            result = report['checks'][0]
            self.assertEqual(result['status'], checks.STATUS_OK)
            self.assertEqual(result['code'], 'store_ok')
            self.assertEqual(result['name'], 'store')
            self.assertNotIn(str(root), result['detail'])
            self.assertEqual({p.name: p.read_bytes() for p in sorted(root.iterdir())}, before)

    def test_missing_and_corrupt_stores_fail_closed_without_writes_or_leaks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_database(root / 'auth.sqlite3',
                           checks.DEFAULT_REQUIRED_TABLES['auth.sqlite3'])
            report = checks.run_readiness_checks([checks.store_check(root)])
            self.assertEqual(report['verdict'], checks.VERDICT_NOT_READY)
            result = report['checks'][0]
            self.assertEqual(result['status'], checks.STATUS_FAILED)
            self.assertEqual(result['code'], 'store_not_ready')
            self.assertIn('pilot.sqlite3: missing', result['detail'])
            self.assertFalse((root / 'pilot.sqlite3').exists())

            secret = 'SYNTHETIC-CORRUPT-SECRET-77bd'
            (root / 'pilot.sqlite3').write_bytes(
                b'SYNTHETIC-NOT-SQLITE-' + secret.encode('ascii') + b'x' * 128)
            corrupt_bytes = (root / 'pilot.sqlite3').read_bytes()
            report = checks.run_readiness_checks([checks.store_check(root)])
            result = report['checks'][0]
            self.assertEqual(report['verdict'], checks.VERDICT_NOT_READY)
            self.assertEqual(result['status'], checks.STATUS_FAILED)
            self.assertIn('pilot.sqlite3: unreadable', result['detail'])
            self.assertNotIn(secret, json.dumps(report, sort_keys=True))
            self.assertEqual((root / 'pilot.sqlite3').read_bytes(), corrupt_bytes)

    def test_missing_required_tables_custom_tables_and_symlink_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_database(root / 'auth.sqlite3',
                           checks.DEFAULT_REQUIRED_TABLES['auth.sqlite3'])
            write_database(root / 'pilot.sqlite3', ('pilot_readings',))
            report = checks.run_readiness_checks([checks.store_check(root)])
            self.assertEqual(report['verdict'], checks.VERDICT_NOT_READY)
            self.assertIn('missing_tables=pilot_audit', report['checks'][0]['detail'])

            custom = checks.store_check(
                root, required_tables={
                    'auth.sqlite3': ('tenants',),
                    'pilot.sqlite3': ('pilot_readings',),
                })
            self.assertEqual(
                checks.run_readiness_checks([custom])['verdict'], checks.VERDICT_READY)
            optional_like = checks.store_check(
                root, required_tables={'pilot.sqlite3': ('pilot_audit',)},
                required=False)
            optional_report = checks.run_readiness_checks([optional_like])
            self.assertEqual(optional_report['verdict'], checks.VERDICT_DEGRADED)
            self.assertIs(optional_report['checks'][0]['required'], False)

            symlink_root = Path(tmp) / 'symlink-case'
            symlink_root.mkdir()
            write_database(symlink_root / 'auth.sqlite3',
                           checks.DEFAULT_REQUIRED_TABLES['auth.sqlite3'])
            target = Path(tmp) / 'outside-target.sqlite3'
            write_database(target, checks.DEFAULT_REQUIRED_TABLES['pilot.sqlite3'])
            os.symlink(target, symlink_root / 'pilot.sqlite3')
            symlink_report = checks.run_readiness_checks([checks.store_check(symlink_root)])
            self.assertEqual(symlink_report['verdict'], checks.VERDICT_NOT_READY)
            self.assertIn('pilot.sqlite3: not_regular_file',
                          symlink_report['checks'][0]['detail'])

    def test_store_check_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for kwargs in (
                    {'required_databases': ()},
                    {'required_databases': ('../escape.sqlite3',)},
                    {'required_databases': ('a/a.sqlite3',)},
                    {'required_databases': ('a.sqlite3', 'a.sqlite3')},
                    {'required_databases': 'auth.sqlite3'},
                    {'required_tables': {'unknown.sqlite3': ('x',)}},
                    {'required_tables': ['not', 'a', 'mapping']},
                    {'required_tables': {'auth.sqlite3': 'tenants'}}):
                with self.assertRaises(ValueError):
                    checks.store_check(root, **kwargs)
            with self.assertRaises(ValueError):
                checks.store_check(root, required=True, name='')
            with self.assertRaises(ValueError):
                checks.store_check(root, timeout_seconds=0)

    def test_store_check_waits_through_transient_write_lock(self):
        # CI contention soak regression: a concurrent SQLite write/commit can
        # briefly hold an exclusive lock longer than the old 0.1s busy wait.
        # The read-only probe must wait within its bounded busy timeout and
        # still return ready once the transient lock releases.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_default_stores(root)
            lock = sqlite3.connect(
                root / 'pilot.sqlite3', isolation_level=None,
                check_same_thread=False)
            locked = threading.Event()
            release = threading.Event()

            def hold_write_lock():
                try:
                    lock.execute('BEGIN EXCLUSIVE')
                    locked.set()
                    release.wait(timeout=5.0)
                    lock.execute('COMMIT')
                finally:
                    lock.close()

            holder = threading.Thread(target=hold_write_lock, daemon=True)
            holder.start()
            self.assertTrue(locked.wait(timeout=2.0))
            timer = threading.Timer(0.3, release.set)
            timer.start()
            try:
                report = checks.run_readiness_checks(
                    [checks.store_check(root)], timeout_seconds=2.0)
            finally:
                release.set()
                timer.cancel()
                holder.join(timeout=5.0)
            self.assertFalse(holder.is_alive())
            self.assertEqual(report['verdict'], checks.VERDICT_READY)
            self.assertEqual(report['checks'][0]['status'], checks.STATUS_OK)
            self.assertEqual(report['checks'][0]['code'], 'store_ok')


class DiskSpaceCheckTests(unittest.TestCase):
    def test_threshold_boundaries_and_injectable_usage(self):
        usage = lambda _path: types.SimpleNamespace(free=1000, total=2000, used=1000)
        at_threshold = checks.run_readiness_checks([
            checks.disk_space_check('/synthetic/only', 1000, usage_fn=usage)])
        self.assertEqual(at_threshold['verdict'], checks.VERDICT_READY)
        result = at_threshold['checks'][0]
        self.assertEqual(result['status'], checks.STATUS_OK)
        self.assertEqual(result['code'], 'disk_space_ok')
        self.assertEqual(result['detail'], 'free_bytes=1000 minimum_free_bytes=1000')
        self.assertNotIn('/synthetic/only', json.dumps(at_threshold, sort_keys=True))

        low = checks.run_readiness_checks([
            checks.disk_space_check('/synthetic/only', 1001, usage_fn=usage)])
        self.assertEqual(low['verdict'], checks.VERDICT_NOT_READY)
        self.assertEqual(low['checks'][0]['status'], checks.STATUS_FAILED)
        self.assertEqual(low['checks'][0]['code'], 'disk_space_low')
        self.assertEqual(low['checks'][0]['detail'],
                         'free_bytes=1000 minimum_free_bytes=1001')

        zero = checks.run_readiness_checks([
            checks.disk_space_check('/synthetic/only', 0,
                                    usage_fn=lambda _p: types.SimpleNamespace(free=0))])
        self.assertEqual(zero['verdict'], checks.VERDICT_READY)

    def test_unavailable_invalid_default_probe_and_validation(self):
        def unavailable(_path):
            raise OSError('SYNTHETIC-PATH-SECRET-/private/example')

        report = checks.run_readiness_checks([
            checks.disk_space_check('/synthetic/only', 10, usage_fn=unavailable)])
        result = report['checks'][0]
        self.assertEqual(report['verdict'], checks.VERDICT_NOT_READY)
        self.assertEqual(result['status'], checks.STATUS_FAILED)
        self.assertEqual(result['code'], 'disk_space_unavailable')
        self.assertNotIn('SYNTHETIC-PATH-SECRET', json.dumps(report, sort_keys=True))
        self.assertNotIn('/private/example', json.dumps(report, sort_keys=True))

        for bad_free in (-1, '1000', True, None):
            bad = checks.run_readiness_checks([
                checks.disk_space_check(
                    '/synthetic/only', 1,
                    usage_fn=lambda _p, value=bad_free: types.SimpleNamespace(free=value))])
            self.assertEqual(bad['checks'][0]['status'], checks.STATUS_FAILED)
            self.assertEqual(bad['checks'][0]['code'], 'disk_space_invalid')

        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / 'does-not-exist'
            real = checks.run_readiness_checks([checks.disk_space_check(missing, 0)])
            self.assertEqual(real['checks'][0]['status'], checks.STATUS_FAILED)
            self.assertEqual(real['checks'][0]['code'], 'disk_space_unavailable')
            self.assertFalse(missing.exists())
            self.assertEqual(
                checks.run_readiness_checks([checks.disk_space_check(tmp, 0)])['verdict'],
                checks.VERDICT_READY)
        for minimum in (-1, True, 1.5, '10', None):
            with self.assertRaises(ValueError):
                checks.disk_space_check('/synthetic/only', minimum)
        with self.assertRaises(ValueError):
            checks.disk_space_check('/synthetic/only', 1, usage_fn='not-callable')
        with self.assertRaises(ValueError):
            checks.disk_space_check('/synthetic/only', 1, required='yes')


class RunnerAndVerdictTests(unittest.TestCase):
    def test_aggregate_verdict_cases(self):
        def item(status, required=True):
            return {'status': status, 'required': required}
        self.assertEqual(checks.aggregate_verdict([]), checks.VERDICT_READY)
        self.assertEqual(checks.aggregate_verdict([item('ok')]), checks.VERDICT_READY)
        self.assertEqual(checks.aggregate_verdict([item('degraded')]), checks.VERDICT_DEGRADED)
        self.assertEqual(checks.aggregate_verdict([item('failed', False)]),
                         checks.VERDICT_DEGRADED)
        self.assertEqual(checks.aggregate_verdict([item('timeout', False)]),
                         checks.VERDICT_DEGRADED)
        self.assertEqual(checks.aggregate_verdict([item('failed')]),
                         checks.VERDICT_NOT_READY)
        self.assertEqual(checks.aggregate_verdict([item('timeout')]),
                         checks.VERDICT_NOT_READY)
        self.assertEqual(checks.aggregate_verdict([item('ok'), item('timeout', False)]),
                         checks.VERDICT_DEGRADED)
        for bad in ([{'status': 'unknown'}], [{'status': 'ok', 'required': 1}], ['not-a-mapping']):
            with self.assertRaises(ValueError):
                checks.aggregate_verdict(bad)
        with self.assertRaises(ValueError):
            checks.aggregate_verdict('not-a-list')

    def test_timeout_and_exception_failure_isolation_and_no_secret_leak(self):
        release = threading.Event()
        started = threading.Event()
        calls = []
        secret = 'SYNTHETIC-EXCEPTION-SECRET-5e2a'

        def slow_probe():
            started.set()
            release.wait(5.0)
            return {'status': 'ok', 'code': 'late_ok', 'detail': 'late'}

        def failing_probe():
            calls.append('failing')
            raise RuntimeError(secret)

        def later_probe():
            calls.append('later')
            return {'status': 'ok', 'code': 'later_ok', 'detail': 'done'}

        try:
            begin = time.monotonic()
            report = checks.run_readiness_checks([
                checks.DependencyCheck('slow', slow_probe, required=True,
                                       timeout_seconds=0.05),
                checks.DependencyCheck('failing', failing_probe, required=True),
                checks.DependencyCheck('invalid', lambda: None, required=True),
                checks.DependencyCheck('later', later_probe, required=True),
            ])
            elapsed = time.monotonic() - begin
        finally:
            release.set()
        self.assertLess(elapsed, 1.0)
        self.assertTrue(started.is_set())
        self.assertEqual(calls, ['failing', 'later'])
        self.assertEqual([item['name'] for item in report['checks']],
                         ['slow', 'failing', 'invalid', 'later'])
        self.assertEqual(report['checks'][0]['status'], checks.STATUS_TIMEOUT)
        self.assertEqual(report['checks'][0]['code'], 'timeout')
        self.assertIn('timeout', report['checks'][0]['detail'])
        self.assertEqual(report['checks'][1]['status'], checks.STATUS_FAILED)
        self.assertEqual(report['checks'][1]['code'], 'exception')
        self.assertEqual(report['checks'][1]['detail'], 'check raised RuntimeError')
        self.assertEqual(report['checks'][2]['status'], checks.STATUS_FAILED)
        self.assertEqual(report['checks'][2]['code'], 'invalid_result')
        self.assertEqual(report['checks'][3]['status'], checks.STATUS_OK)
        self.assertEqual(report['verdict'], checks.VERDICT_NOT_READY)
        self.assertEqual(report['summary'],
                         {'total': 4, 'ok': 1, 'degraded': 0, 'failed': 2, 'timeout': 1})
        dumped = json.dumps(report, sort_keys=True)
        self.assertNotIn(secret, dumped)
        self.assertNotIn('RuntimeError: ', dumped)

    def test_optional_timeout_degrades_and_per_check_timeout_overrides_default(self):
        release = threading.Event()
        try:
            begin = time.monotonic()
            report = checks.run_readiness_checks([
                checks.DependencyCheck(
                    'optional_slow', lambda: (release.wait(5.0), {
                        'status': 'ok', 'code': 'ok', 'detail': 'late'})[1],
                    required=False, timeout_seconds=0.05),
                checks.DependencyCheck(
                    'required_ok',
                    lambda: {'status': 'ok', 'code': 'ok', 'detail': 'ready'},
                    required=True),
            ], timeout_seconds=5.0)
            elapsed = time.monotonic() - begin
        finally:
            release.set()
        self.assertLess(elapsed, 1.0)
        self.assertEqual(report['verdict'], checks.VERDICT_DEGRADED)
        self.assertEqual(report['checks'][0]['status'], checks.STATUS_TIMEOUT)
        self.assertIs(report['checks'][0]['required'], False)
        self.assertEqual(report['checks'][1]['status'], checks.STATUS_OK)
        self.assertEqual(report['summary'],
                         {'total': 2, 'ok': 1, 'degraded': 0, 'failed': 0, 'timeout': 1})

    def test_runner_validation_mapping_forms_and_empty(self):
        empty = checks.run_readiness_checks([])
        self.assertEqual(empty, {
            'verdict': checks.VERDICT_READY, 'checks': [],
            'summary': {'total': 0, 'ok': 0, 'degraded': 0, 'failed': 0, 'timeout': 0},
        })
        mapping_report = checks.run_readiness_checks([{
            'name': 'mapping_ok',
            'probe': lambda: {'status': 'ok', 'code': 'ok', 'detail': 'ok'},
        }])
        self.assertEqual(mapping_report['verdict'], checks.VERDICT_READY)
        self.assertEqual(mapping_report['checks'][0]['name'], 'mapping_ok')
        self.assertIs(mapping_report['checks'][0]['required'], True)

        for checks_arg in (
                'not-checks',
                [{'name': 'a', 'probe': lambda: None, 'unexpected': 1}],
                [{'name': 'a', 'probe': lambda: None},
                 {'name': 'a', 'probe': lambda: None}]):
            with self.assertRaises(ValueError):
                checks.run_readiness_checks(checks_arg)
        for bad_timeout in (0, -1, float('inf'), float('nan'), True, '1', None):
            with self.assertRaises(ValueError):
                checks.run_readiness_checks([], timeout_seconds=bad_timeout)
        for name in ('', '   ', 'bad\x00name', 'x' * 129):
            with self.assertRaises(ValueError):
                checks.DependencyCheck(name, lambda: None)
        with self.assertRaises(ValueError):
            checks.DependencyCheck('bad_probe', 'not-callable')
        with self.assertRaises(ValueError):
            checks.DependencyCheck('bad_required', lambda: None, required=1)
        with self.assertRaises(ValueError):
            checks.DependencyCheck('bad_timeout', lambda: None, timeout_seconds=0)

        invalid_results = [
            {'status': 'timeout', 'code': 'ok', 'detail': 'ok'},
            {'status': 'ok', 'code': '', 'detail': 'ok'},
            {'status': 'ok', 'code': 'ok', 'detail': 1},
            {'status': 'ok', 'code': 'ok', 'detail': 'x' * 1001},
        ]
        for invalid in invalid_results:
            report = checks.run_readiness_checks([
                checks.DependencyCheck('invalid_result', lambda value=invalid: value)])
            self.assertEqual(report['checks'][0]['status'], checks.STATUS_FAILED)
            self.assertEqual(report['checks'][0]['code'], 'invalid_result')

    def test_composed_checks_are_deterministic_and_cover_ready_degraded_not_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_default_stores(root)
            env = {'ATLASIQ_ACCESS_TOKEN': 'synthetic-token-value',
                   'ATLASIQ_PILOT_ONLY': 'true'}
            usage = lambda _path: types.SimpleNamespace(free=5000, total=10000, used=5000)
            checks_list = [
                checks.store_check(root),
                checks.config_presence_check(
                    env, required_keys=('ATLASIQ_ACCESS_TOKEN',),
                    optional_keys=('OPENAI_API_KEY',)),
                checks.disk_space_check(root, 1000, usage_fn=usage),
            ]
            first = checks.run_readiness_checks(checks_list, timeout_seconds=1.0)
            second = checks.run_readiness_checks(checks_list, timeout_seconds=1.0)
            self.assertEqual(first, second)
            self.assertEqual(first['verdict'], checks.VERDICT_DEGRADED)
            self.assertEqual([item['name'] for item in first['checks']],
                             ['store', 'config', 'disk_space'])
            self.assertEqual([item['status'] for item in first['checks']],
                             ['ok', 'degraded', 'ok'])
            self.assertEqual(first['summary'],
                             {'total': 3, 'ok': 2, 'degraded': 1, 'failed': 0, 'timeout': 0})
            self.assertNotIn('synthetic-token-value', json.dumps(first, sort_keys=True))

            env['OPENAI_API_KEY'] = 'synthetic-key-value'
            ready = checks.run_readiness_checks(checks_list, timeout_seconds=1.0)
            self.assertEqual(ready['verdict'], checks.VERDICT_READY)
            self.assertEqual(ready['summary'],
                             {'total': 3, 'ok': 3, 'degraded': 0, 'failed': 0, 'timeout': 0})

            low_optional = checks.run_readiness_checks([
                checks.store_check(root),
                checks.disk_space_check(root, 6000, usage_fn=usage, required=False),
            ])
            self.assertEqual(low_optional['verdict'], checks.VERDICT_DEGRADED)
            self.assertEqual(low_optional['summary']['failed'], 1)

            low_required = checks.run_readiness_checks([
                checks.store_check(root),
                checks.disk_space_check(root, 6000, usage_fn=usage, required=True),
            ])
            self.assertEqual(low_required['verdict'], checks.VERDICT_NOT_READY)
            self.assertEqual(low_required['summary']['failed'], 1)


if __name__ == '__main__':
    unittest.main()
