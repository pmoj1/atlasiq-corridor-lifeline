"""A452 deterministic synthetic tests for the read-only deployment preflight.

Temporary synthetic SQLite stores and dict environments only. No real
credentials/secrets, network, DNS, SMTP, provider call, deployment or
filesystem writes beyond disposable TemporaryDirectory fixtures.
"""
import ast
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from corridor_lifeline import pilot_deploy_preflight as preflight
from corridor_lifeline import pilot_readiness_checks as readiness

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / 'corridor_lifeline' / 'pilot_deploy_preflight.py'

SYNTHETIC_SECRETS = (
    'SYNTHETIC-ATLASIQ-ACCESS-TOKEN-4e7a1b2c',
    'SYNTHETIC-FLY-API-TOKEN-9c3d5e7f',
    'SYNTHETIC-SMTP-PASSWORD-8a6b4c2d',
    'SYNTHETIC-OPENAI-API-KEY-7f1e3d5c',
    'SYNTHETIC-ORIGIN-VALUE-2b4d6f8a.invalid',
    'SYNTHETIC-DATA-DIR-VALUE-6c8e0a2b',
    'SYNTHETIC-PORT-VALUE-13579',
    'SYNTHETIC-AUTO-AI-VALUE-2468',
    'SYNTHETIC-DAILY-ATTEMPTS-VALUE-1357',
    'SYNTHETIC-PILOT-ONLY-VALUE-8642',
)

REPORT_KEYS = {
    'checker', 'version', 'record_source', 'preparation_only', 'read_only',
    'deployment_performed', 'network_calls', 'external_calls',
    'persistent_mutations', 'ephemeral_probe_removed',
    'secret_values_in_output', 'secret_values_logged',
    'ready_for_deployment', 'not_yet_ready_for_pilots', 'founder_gates_open',
    'verdict', 'overall_status', 'blocking_failures',
    'founder_gates_awaiting_jaydeane', 'counts', 'items', 'notice',
}
ITEM_KEYS = {
    'item', 'category', 'status', 'code', 'detail', 'required',
    'founder_gate', 'awaiting', 'label',
}
ITEM_ORDER = [
    'env_presence',
    'data_dir_writable',
    'sqlite_integrity',
    'founder_fly_token',
    'founder_dns',
    'founder_smtp',
    'founder_pricing',
]


def write_database(path, tables):
    connection = sqlite3.connect(path)
    try:
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            connection.execute(
                'CREATE TABLE %s(id INTEGER PRIMARY KEY, value TEXT)' % quoted)
        connection.commit()
    finally:
        connection.close()


def make_default_stores(directory):
    write_database(Path(directory) / 'auth.sqlite3',
                   readiness.DEFAULT_REQUIRED_TABLES['auth.sqlite3'])
    write_database(Path(directory) / 'pilot.sqlite3',
                   readiness.DEFAULT_REQUIRED_TABLES['pilot.sqlite3'])


def synthetic_env():
    return {
        'ATLASIQ_PUBLIC_ORIGIN': SYNTHETIC_SECRETS[4],
        'ATLASIQ_ACCESS_TOKEN': SYNTHETIC_SECRETS[0],
        'ATLASIQ_DATA_DIR': SYNTHETIC_SECRETS[5],
        'ATLASIQ_PILOT_ONLY': SYNTHETIC_SECRETS[9],
        'PORT': SYNTHETIC_SECRETS[6],
        'ATLASIQ_CLOUD_AUTO_AI': SYNTHETIC_SECRETS[7],
        'ATLASIQ_CLOUD_DAILY_ATTEMPTS': SYNTHETIC_SECRETS[8],
        'FLY_API_TOKEN': SYNTHETIC_SECRETS[1],
        'SMTP_PASSWORD': SYNTHETIC_SECRETS[2],
        'OPENAI_API_KEY': SYNTHETIC_SECRETS[3],
    }


def items_by_name(report):
    return {item['item']: item for item in report['items']}


def snapshot_tree(directory):
    return {
        str(path.relative_to(directory)): path.read_bytes()
        for path in sorted(Path(directory).rglob('*')) if path.is_file()
    }


class PilotDeployPreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / 'synthetic-data'
        self.data_dir.mkdir(mode=0o700)
        make_default_stores(self.data_dir)
        self.env = synthetic_env()

    def assert_no_secret_or_path_leak(self, report, *paths):
        dumped = json.dumps(report, sort_keys=True)
        for text in (dumped, repr(report), str(report)):
            for secret in SYNTHETIC_SECRETS:
                self.assertNotIn(secret, text)
            for path in paths:
                self.assertNotIn(str(path), text)
        for item in report['items']:
            for secret in SYNTHETIC_SECRETS:
                self.assertNotIn(secret, item['detail'])
            for path in paths:
                self.assertNotIn(str(path), item['detail'])

    def test_full_pass_local_checks_and_founder_gaps_are_deterministic(self):
        before_tree = snapshot_tree(self.data_dir)
        env_before = dict(self.env)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            first = preflight.run_deploy_preflight(
                self.data_dir, environ=self.env)
            second = preflight.run_deploy_preflight(
                self.data_dir, environ=self.env)
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(err.getvalue(), '')
        self.assertEqual(first, second)
        self.assertEqual(set(first), REPORT_KEYS)
        self.assertEqual(first['checker'], preflight.CHECKER_NAME)
        self.assertEqual(first['version'], preflight.PREFLIGHT_VERSION)
        self.assertEqual(first['record_source'],
                         'synthetic_local_preflight')
        self.assertIs(first['preparation_only'], True)
        self.assertIs(first['read_only'], True)
        self.assertIs(first['deployment_performed'], False)
        self.assertEqual(first['network_calls'], 0)
        self.assertEqual(first['external_calls'], 0)
        self.assertEqual(first['persistent_mutations'], 0)
        self.assertIs(first['ephemeral_probe_removed'], True)
        self.assertIs(first['secret_values_in_output'], False)
        self.assertIs(first['secret_values_logged'], False)
        self.assertIs(first['ready_for_deployment'], False)
        self.assertIs(first['not_yet_ready_for_pilots'], True)
        self.assertIs(first['founder_gates_open'], True)
        self.assertEqual(first['verdict'], 'not_ready')
        self.assertEqual(first['overall_status'], 'gap')
        self.assertEqual(first['blocking_failures'], [])
        self.assertEqual(first['founder_gates_awaiting_jaydeane'],
                         list(preflight.FOUNDER_GATE_NAMES))
        self.assertEqual(first['counts'], {
            'total': 7, 'pass': 3, 'fail': 0, 'gap': 4})
        self.assertEqual([item['item'] for item in first['items']], ITEM_ORDER)
        for item in first['items']:
            self.assertEqual(set(item), ITEM_KEYS)
            self.assertIn(item['status'], preflight.PREFLIGHT_STATUSES)
        items = items_by_name(first)
        for name, category, code in (
                ('env_presence', 'environment_names', 'config_ok'),
                ('data_dir_writable', 'filesystem', 'data_dir_writable'),
                ('sqlite_integrity', 'sqlite_integrity', 'store_ok')):
            item = items[name]
            self.assertEqual(item['status'], 'pass')
            self.assertEqual(item['category'], category)
            self.assertEqual(item['code'], code)
            self.assertIs(item['required'], True)
            self.assertIs(item['founder_gate'], False)
            self.assertIsNone(item['awaiting'])
            self.assertIsNone(item['label'])
        self.assertEqual(items['env_presence']['detail'],
                         'all 4 required and 3 optional config name(s) present')
        self.assertIn('ephemeral writability probe',
                      items['data_dir_writable']['detail'])
        self.assertIn('integrity ok',
                      items['sqlite_integrity']['detail'])
        for name in preflight.FOUNDER_GATE_NAMES:
            item = items[name]
            self.assertEqual(item['status'], 'gap')
            self.assertEqual(item['category'], 'founder_gate')
            self.assertEqual(item['code'], 'awaiting_jaydeane')
            self.assertIs(item['founder_gate'], True)
            self.assertEqual(item['awaiting'], 'Jaydeane')
            self.assertEqual(item['label'], 'awaiting Jaydeane')
            self.assertIs(item['required'], True)
        details = ' '.join(items[name]['detail']
                           for name in preflight.FOUNDER_GATE_NAMES).lower()
        for keyword in ('fly token', 'dns', 'smtp', 'pricing'):
            self.assertIn(keyword, details)
        self.assertIn('NOT YET READY FOR PILOTS', first['notice'])
        self.assertIn('no deployment', first['notice'])
        self.assertIn('Jaydeane', first['notice'])
        self.assert_no_secret_or_path_leak(first, self.data_dir, self.tmp.name)
        self.assertEqual(self.env, env_before)
        self.assertEqual(snapshot_tree(self.data_dir), before_tree)
        self.assertEqual(sorted(p.name for p in self.data_dir.iterdir()),
                         ['auth.sqlite3', 'pilot.sqlite3'])

    def test_missing_or_blank_required_env_fails_with_names_only(self):
        env = synthetic_env()
        env.pop('ATLASIQ_ACCESS_TOKEN')
        env['ATLASIQ_PILOT_ONLY'] = '   '
        env['ATLASIQ_PUBLIC_ORIGIN'] = 12345  # non-string treated as missing
        report = preflight.run_deploy_preflight(self.data_dir, environ=env)
        items = items_by_name(report)
        env_item = items['env_presence']
        self.assertEqual(env_item['status'], 'fail')
        self.assertEqual(env_item['code'], 'config_missing_required')
        for missing in ('ATLASIQ_ACCESS_TOKEN', 'ATLASIQ_PILOT_ONLY',
                        'ATLASIQ_PUBLIC_ORIGIN'):
            self.assertIn(missing, env_item['detail'])
        self.assertNotIn('ATLASIQ_DATA_DIR', env_item['detail'])
        self.assertEqual(report['overall_status'], 'fail')
        self.assertEqual(report['verdict'], 'not_ready')
        self.assertEqual(report['blocking_failures'], ['env_presence'])
        self.assertEqual(report['counts'], {
            'total': 7, 'pass': 2, 'fail': 1, 'gap': 4})
        self.assertIs(report['ready_for_deployment'], False)
        self.assertEqual(items['data_dir_writable']['status'], 'pass')
        self.assertEqual(items['sqlite_integrity']['status'], 'pass')
        self.assert_no_secret_or_path_leak(report, self.data_dir, self.tmp.name)
        # Empty environment lists only missing names, never any value.
        empty = preflight.run_deploy_preflight(self.data_dir, environ={})
        empty_item = items_by_name(empty)['env_presence']
        self.assertEqual(empty_item['status'], 'fail')
        for name in preflight.REQUIRED_ENV_NAMES:
            self.assertIn(name, empty_item['detail'])
        self.assertNotIn('VALUES', empty_item['detail'].upper())

    def test_missing_optional_env_is_gap_not_failure(self):
        env = synthetic_env()
        for name in preflight.OPTIONAL_ENV_NAMES:
            env.pop(name)
        report = preflight.run_deploy_preflight(self.data_dir, environ=env)
        items = items_by_name(report)
        env_item = items['env_presence']
        self.assertEqual(env_item['status'], 'gap')
        self.assertEqual(env_item['code'], 'config_missing_optional')
        for name in preflight.OPTIONAL_ENV_NAMES:
            self.assertIn(name, env_item['detail'])
        self.assertEqual(report['overall_status'], 'gap')
        self.assertEqual(report['blocking_failures'], [])
        self.assertEqual(report['counts'], {
            'total': 7, 'pass': 2, 'fail': 0, 'gap': 5})
        self.assertEqual(report['verdict'], 'not_ready')
        self.assert_no_secret_or_path_leak(report, self.data_dir, self.tmp.name)

    def test_data_dir_writability_failures_are_safe_and_leave_no_files(self):
        # Missing directory: reported missing, never created.
        missing = Path(self.tmp.name) / 'never-created'
        report = preflight.run_deploy_preflight(missing, environ=self.env)
        items = items_by_name(report)
        self.assertEqual(items['data_dir_writable']['status'], 'fail')
        self.assertEqual(items['data_dir_writable']['code'],
                         'data_dir_missing')
        self.assertFalse(missing.exists())
        self.assertEqual(items['sqlite_integrity']['status'], 'fail')
        self.assertIn('missing', items['sqlite_integrity']['detail'])
        self.assertEqual(report['blocking_failures'],
                         ['data_dir_writable', 'sqlite_integrity'])
        self.assert_no_secret_or_path_leak(report, missing, self.tmp.name)

        # Regular file instead of directory.
        file_path = Path(self.tmp.name) / 'not-a-directory'
        file_path.write_bytes(b'SYNTHETIC-NOT-A-DIRECTORY')
        report = preflight.run_deploy_preflight(file_path, environ=self.env)
        item = items_by_name(report)['data_dir_writable']
        self.assertEqual(item['status'], 'fail')
        self.assertEqual(item['code'], 'data_dir_not_directory')
        self.assertEqual(file_path.read_bytes(), b'SYNTHETIC-NOT-A-DIRECTORY')
        self.assert_no_secret_or_path_leak(report, file_path, self.tmp.name)

        # Symlink is refused without touching the target.
        link_path = Path(self.tmp.name) / 'synthetic-link'
        os.symlink(self.data_dir, link_path)
        report = preflight.run_deploy_preflight(link_path, environ=self.env)
        item = items_by_name(report)['data_dir_writable']
        self.assertEqual(item['status'], 'fail')
        self.assertEqual(item['code'], 'data_dir_symlink')
        self.assertTrue(link_path.is_symlink())
        self.assert_no_secret_or_path_leak(report, link_path, self.tmp.name)

        # An OSError during the ephemeral probe is fixed secret-free fail.
        before = snapshot_tree(self.data_dir)
        with mock.patch.object(
                preflight.tempfile, 'mkstemp',
                side_effect=PermissionError('SYNTHETIC-DENIED-MESSAGE')) as mocked:
            report = preflight.run_deploy_preflight(
                self.data_dir, environ=self.env)
            self.assertEqual(mocked.call_count, 1)
        item = items_by_name(report)['data_dir_writable']
        self.assertEqual(item['status'], 'fail')
        self.assertEqual(item['code'], 'data_dir_not_writable')
        self.assertEqual(item['detail'], 'data_dir is not writable')
        self.assertNotIn('SYNTHETIC-DENIED-MESSAGE',
                         json.dumps(report, sort_keys=True))
        self.assertEqual(snapshot_tree(self.data_dir), before)
        self.assert_no_secret_or_path_leak(report, self.data_dir, self.tmp.name)

    def test_sqlite_integrity_synthetic_dbs_read_only_and_failure_codes(self):
        # Good synthetic DBs: pass, byte-for-byte unchanged.
        before = snapshot_tree(self.data_dir)
        report = preflight.run_deploy_preflight(
            self.data_dir, environ=self.env)
        self.assertEqual(items_by_name(report)['sqlite_integrity']['status'],
                         'pass')
        self.assertEqual(snapshot_tree(self.data_dir), before)

        # Custom databases/tables pass-through.
        custom_dir = Path(self.tmp.name) / 'custom-stores'
        custom_dir.mkdir()
        write_database(custom_dir / 'synthetic.sqlite3', ('items',))
        custom = preflight.run_deploy_preflight(
            custom_dir, environ=self.env,
            required_databases=('synthetic.sqlite3',),
            required_tables={'synthetic.sqlite3': ('items',)})
        self.assertEqual(items_by_name(custom)['sqlite_integrity']['status'],
                         'pass')

        # Missing required table: fail with table name only, no writes.
        missing_table_dir = Path(self.tmp.name) / 'missing-table'
        missing_table_dir.mkdir()
        write_database(missing_table_dir / 'auth.sqlite3',
                       readiness.DEFAULT_REQUIRED_TABLES['auth.sqlite3'])
        write_database(missing_table_dir / 'pilot.sqlite3', ('pilot_readings',))
        before_missing = snapshot_tree(missing_table_dir)
        report = preflight.run_deploy_preflight(
            missing_table_dir, environ=self.env)
        item = items_by_name(report)['sqlite_integrity']
        self.assertEqual(item['status'], 'fail')
        self.assertEqual(item['code'], 'store_not_ready')
        self.assertIn('pilot.sqlite3: missing_tables=pilot_audit',
                      item['detail'])
        self.assertEqual(snapshot_tree(missing_table_dir), before_missing)
        self.assert_no_secret_or_path_leak(
            report, missing_table_dir, self.tmp.name)

        # Missing database: fail without creating it.
        missing_db_dir = Path(self.tmp.name) / 'missing-db'
        missing_db_dir.mkdir()
        write_database(missing_db_dir / 'auth.sqlite3',
                       readiness.DEFAULT_REQUIRED_TABLES['auth.sqlite3'])
        report = preflight.run_deploy_preflight(
            missing_db_dir, environ=self.env)
        item = items_by_name(report)['sqlite_integrity']
        self.assertEqual(item['status'], 'fail')
        self.assertIn('pilot.sqlite3: missing', item['detail'])
        self.assertFalse((missing_db_dir / 'pilot.sqlite3').exists())

        # Corrupt bytes with synthetic sentinel: fail, bytes unchanged, no leak.
        corrupt_dir = Path(self.tmp.name) / 'corrupt-db'
        corrupt_dir.mkdir()
        corrupt_secret = 'SYNTHETIC-CORRUPT-DB-SECRET-6b2e'
        (corrupt_dir / 'auth.sqlite3').write_bytes(
            b'SYNTHETIC-NOT-SQLITE-' + corrupt_secret.encode('ascii') + b'x' * 128)
        (corrupt_dir / 'pilot.sqlite3').write_bytes(
            b'SYNTHETIC-NOT-SQLITE-' + corrupt_secret.encode('ascii') + b'y' * 128)
        before_corrupt = snapshot_tree(corrupt_dir)
        report = preflight.run_deploy_preflight(
            corrupt_dir, environ=self.env)
        item = items_by_name(report)['sqlite_integrity']
        self.assertEqual(item['status'], 'fail')
        self.assertEqual(item['code'], 'store_not_ready')
        self.assertIn('auth.sqlite3', item['detail'])
        self.assertIn('pilot.sqlite3', item['detail'])
        self.assertTrue('unreadable' in item['detail']
                        or 'integrity_failed' in item['detail'])
        self.assertNotIn(corrupt_secret, json.dumps(report, sort_keys=True))
        self.assertEqual(snapshot_tree(corrupt_dir), before_corrupt)
        self.assert_no_secret_or_path_leak(
            report, corrupt_dir, self.tmp.name)

        # Symlinked required database is refused without touching target.
        symlink_dir = Path(self.tmp.name) / 'db-symlink'
        symlink_dir.mkdir()
        target_db = Path(self.tmp.name) / 'outside-target.sqlite3'
        write_database(target_db,
                       readiness.DEFAULT_REQUIRED_TABLES['pilot.sqlite3'])
        write_database(symlink_dir / 'auth.sqlite3',
                       readiness.DEFAULT_REQUIRED_TABLES['auth.sqlite3'])
        os.symlink(target_db, symlink_dir / 'pilot.sqlite3')
        target_before = target_db.read_bytes()
        report = preflight.run_deploy_preflight(symlink_dir, environ=self.env)
        item = items_by_name(report)['sqlite_integrity']
        self.assertEqual(item['status'], 'fail')
        self.assertIn('pilot.sqlite3: not_regular_file', item['detail'])
        self.assertEqual(target_db.read_bytes(), target_before)

    def test_founder_gates_always_gap_and_present_tokens_never_clear_or_leak(self):
        items = preflight.founder_gate_items()
        self.assertEqual([i['item'] for i in items],
                         list(preflight.FOUNDER_GATE_NAMES))
        for item in items:
            self.assertEqual(item['status'], 'gap')
            self.assertEqual(item['code'], 'awaiting_jaydeane')
            self.assertIs(item['founder_gate'], True)
            self.assertEqual(item['awaiting'], 'Jaydeane')
            self.assertEqual(item['label'], 'awaiting Jaydeane')
            self.assertEqual(item['category'], 'founder_gate')
        # Returned list is a fresh copy each call.
        items[0]['status'] = 'pass'
        self.assertEqual(preflight.founder_gate_items()[0]['status'], 'gap')
        # A synthetic Fly token present in env does not clear the gate or leak.
        with_token = synthetic_env()
        with_token['FLY_API_TOKEN'] = SYNTHETIC_SECRETS[1]
        without_token = synthetic_env()
        without_token.pop('FLY_API_TOKEN')
        report_with = preflight.run_deploy_preflight(
            self.data_dir, environ=with_token)
        report_without = preflight.run_deploy_preflight(
            self.data_dir, environ=without_token)
        self.assertEqual(report_with, report_without)
        fly = items_by_name(report_with)['founder_fly_token']
        self.assertEqual(fly['status'], 'gap')
        self.assertEqual(fly['awaiting'], 'Jaydeane')
        self.assertEqual(fly['label'], 'awaiting Jaydeane')
        for secret in (SYNTHETIC_SECRETS[0], SYNTHETIC_SECRETS[1]):
            self.assertNotIn(secret, json.dumps(report_with, sort_keys=True))
            self.assertNotIn(secret, repr(report_with))

    def test_invalid_arguments_raise_fixed_secret_free_errors(self):
        for bad_data_dir in (None, True, 3, 1.5, b'bytes', '', '   '):
            with self.subTest(data_dir=repr(bad_data_dir)):
                with self.assertRaises(ValueError) as caught:
                    preflight.run_deploy_preflight(
                        bad_data_dir, environ=self.env)
                self.assertEqual(str(caught.exception),
                                 'data_dir must be a filesystem path')
                self.assertNotIn('SYNTHETIC', str(caught.exception))
        for bad_env in ([], (), 'not-a-mapping', 3, object()):
            with self.subTest(environ=type(bad_env).__name__):
                with self.assertRaises(ValueError) as caught:
                    preflight.run_deploy_preflight(
                        self.data_dir, environ=bad_env)
                self.assertEqual(str(caught.exception),
                                 'environ must be a mapping')
                self.assertNotIn('SYNTHETIC', str(caught.exception))
        for bad_names in (
                {'required_env_names': 'ATLASIQ_ACCESS_TOKEN'},
                {'required_env_names': ('A', 'A')},
                {'optional_env_names': ('A', 'A')},
                {'required_env_names': ('A',), 'optional_env_names': ('A',)},
                {'required_env_names': ('',)},
                {'optional_env_names': ('bad\x00name',)}):
            with self.subTest(bad_names=bad_names):
                with self.assertRaises(ValueError):
                    preflight.run_deploy_preflight(
                        self.data_dir, environ=self.env, **bad_names)
        for bad_timeout in (0, -1, True, '1', float('nan'), float('inf'), None):
            with self.subTest(timeout=repr(bad_timeout)):
                with self.assertRaises(ValueError):
                    preflight.run_deploy_preflight(
                        self.data_dir, environ=self.env,
                        timeout_seconds=bad_timeout)
        for bad_databases in ((), ('../escape.sqlite3',),
                              ('auth.sqlite3', 'auth.sqlite3'),
                              'auth.sqlite3'):
            with self.subTest(databases=repr(bad_databases)):
                with self.assertRaises(ValueError):
                    preflight.run_deploy_preflight(
                        self.data_dir, environ=self.env,
                        required_databases=bad_databases)
        with self.assertRaises(ValueError):
            preflight.run_deploy_preflight(
                self.data_dir, environ=self.env,
                required_tables={'unknown.sqlite3': ('x',)})
        # Failed validation never leaves probe/db changes.
        self.assertEqual(sorted(p.name for p in self.data_dir.iterdir()),
                         ['auth.sqlite3', 'pilot.sqlite3'])

    def test_constants_aliases_import_guard_and_no_logging_or_output(self):
        self.assertEqual(preflight.CHECKER_NAME, 'pilot_deploy_preflight')
        self.assertEqual(preflight.PREFLIGHT_VERSION, 1)
        self.assertEqual(preflight.PREFLIGHT_STATUSES,
                         frozenset({'pass', 'fail', 'gap'}))
        self.assertEqual(preflight.REQUIRED_ENV_NAMES, (
            'ATLASIQ_PUBLIC_ORIGIN', 'ATLASIQ_ACCESS_TOKEN',
            'ATLASIQ_DATA_DIR', 'ATLASIQ_PILOT_ONLY'))
        self.assertEqual(preflight.OPTIONAL_ENV_NAMES, (
            'PORT', 'ATLASIQ_CLOUD_AUTO_AI', 'ATLASIQ_CLOUD_DAILY_ATTEMPTS'))
        self.assertEqual(preflight.FOUNDER_GATE_NAMES, (
            'founder_fly_token', 'founder_dns', 'founder_smtp',
            'founder_pricing'))
        self.assertEqual(preflight.AWAITING_JAYDEANE, 'awaiting Jaydeane')
        self.assertEqual(preflight.FOUNDER_GATE_LABEL, 'awaiting Jaydeane')
        self.assertIs(preflight.run_preflight, preflight.run_deploy_preflight)
        self.assertIs(preflight.deployment_preflight,
                      preflight.run_deploy_preflight)
        for name in (
                'run_deploy_preflight', 'run_preflight', 'deployment_preflight',
                'founder_gate_items', 'REQUIRED_ENV_NAMES',
                'OPTIONAL_ENV_NAMES', 'FOUNDER_GATE_NAMES',
                'AWAITING_JAYDEANE', 'PREFLIGHT_STATUSES'):
            self.assertIn(name, preflight.__all__)
        self.assertIn('NOT YET READY FOR PILOTS', preflight.__doc__)
        self.assertIn('secret', preflight.__doc__.lower())
        self.assertIn('preparation-only', preflight.NOTICE.lower())

        source = MODULE_PATH.read_text(encoding='utf-8')
        tree = ast.parse(source, filename=str(MODULE_PATH))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0]
                                for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported.add(node.module.split('.')[0])
                else:
                    imported.update(
                        alias.name.split('.')[0] for alias in node.names)
        allowed = {
            '__future__', 'collections', 'os', 'pathlib', 'tempfile',
            'typing', 'pilot_readiness_checks',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        for forbidden in (
                'socket', 'urllib', 'http', 'requests', 'subprocess',
                'smtplib', 'logging', 'ssl', 'ftplib', 'paramiko', 'boto3',
                'cloud_server', 'mining_server', 'flyctl'):
            self.assertNotIn(forbidden, imported)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotEqual(node.func.id, 'print')
                self.assertNotEqual(node.func.id, 'open')
        self.assertNotIn('logging.', source)
        self.assertNotIn('os.getenv', source)
        self.assertNotIn('os.environ[', source)
        self.assertNotIn('os.environ.get', source)
        self.assertNotIn('.write(', source)
        self.assertNotIn('requests.', source)
        self.assertNotIn('urllib', source)
        self.assertNotIn('smtplib', source)

        # Successful call emits nothing to stdout/stderr and leaves os.environ.
        env_before = dict(os.environ)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            report = preflight.run_deploy_preflight(
                self.data_dir, environ=self.env)
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(err.getvalue(), '')
        self.assertEqual(dict(os.environ), env_before)
        self.assertEqual(report['overall_status'], 'gap')


if __name__ == '__main__':
    unittest.main()
