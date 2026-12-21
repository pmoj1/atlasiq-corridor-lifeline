"""A315 deterministic synthetic tests for redacted pilot diagnostics snapshots.

Temporary synthetic SQLite files/dicts only; no real data, secrets, network,
provider calls, deployment or files outside TemporaryDirectory fixtures.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile
import types
import unittest

from corridor_lifeline import pilot_diagnostics as diagnostics
from corridor_lifeline import pilot_readiness_checks as readiness

FIXED_TIME = '2026-12-21T00:00:00Z'
TENANT_A = 'ten_synthetic_alpha_1'
TENANT_B = 'ten_synthetic_beta_2'
SECRET_EMAIL_A = 'synthetic.alpha@example.invalid'
SECRET_EMAIL_B = 'synthetic.beta@example.invalid'
SECRET_PASSWORD = 'SYNTHETIC-PASSWORD-VALUE-9d1c'
SECRET_TOKEN = 'SYNTHETIC-TOKEN-VALUE-2f8a'
SECRET_API_KEY = 'sk-synthetic-key-value-4b7c9d1e2f'
SECRET_SITE = 'synthetic-site-alpha-1'
SECRET_ACTOR = 'synthetic-actor-alpha@example.invalid'
SECRET_DETAIL = 'SYNTHETIC-AUDIT-DETAIL-VALUE-3e9a'
SECRET_FILENAME = 'synthetic-secret-upload-file.csv'
SECRET_MESSAGE = 'SYNTHETIC-FEEDBACK-MESSAGE-5c7d'
ALL_SECRETS = (
    SECRET_EMAIL_A, SECRET_EMAIL_B, SECRET_PASSWORD, SECRET_TOKEN, SECRET_API_KEY,
    SECRET_SITE, SECRET_ACTOR, SECRET_DETAIL, SECRET_FILENAME, SECRET_MESSAGE,
    TENANT_A, TENANT_B,
)


class FakeAuth:
    def __init__(self, error=None, result=None):
        self.calls = []
        self.error = error
        self.result = result

    def require_tenant(self, principal, tenant_id):
        self.calls.append((principal, tenant_id))
        if self.error is not None:
            raise self.error
        if self.result is not None:
            return self.result
        return {'tenant_id': tenant_id}


def create_synthetic_stores(directory):
    auth = sqlite3.connect(Path(directory) / 'auth.sqlite3')
    try:
        auth.executescript(
            "CREATE TABLE tenants(id TEXT);"
            "CREATE TABLE users(tenant_id TEXT, email TEXT, password_hash TEXT);"
            "CREATE TABLE sessions(id TEXT);"
            "CREATE TABLE auth_audit(id TEXT);"
            "PRAGMA user_version=7;")
        auth.executemany("INSERT INTO users VALUES(?,?,?)", [
            (TENANT_A, SECRET_EMAIL_A, SECRET_PASSWORD),
            (TENANT_A, 'synthetic.alpha.two@example.invalid', SECRET_PASSWORD),
            (TENANT_B, SECRET_EMAIL_B, SECRET_PASSWORD),
        ])
        auth.commit()
    finally:
        auth.close()
    pilot = sqlite3.connect(Path(directory) / 'pilot.sqlite3')
    try:
        pilot.executescript(
            "CREATE TABLE pilot_readings(tenant_id TEXT, site_id TEXT, fuel TEXT);"
            "CREATE TABLE pilot_audit(tenant_id TEXT, actor TEXT, detail TEXT);"
            "CREATE TABLE pilot_feedback(tenant_id TEXT, status TEXT, message TEXT);"
            "CREATE TABLE pilot_document_uploads(tenant_id TEXT, filename TEXT);"
            "CREATE TABLE tenant_audit_log(tenant_id TEXT, actor TEXT, detail TEXT);"
            "PRAGMA user_version=3;")
        pilot.executemany("INSERT INTO pilot_readings VALUES(?,?,?)", [
            (TENANT_A, SECRET_SITE, SECRET_TOKEN),
            (TENANT_A, SECRET_SITE, SECRET_TOKEN),
            (TENANT_A, SECRET_SITE + '-2', SECRET_TOKEN),
            (TENANT_B, 'synthetic-site-beta-1', SECRET_TOKEN),
            (TENANT_B, 'synthetic-site-beta-1', SECRET_TOKEN),
        ])
        pilot.executemany("INSERT INTO pilot_audit VALUES(?,?,?)", [
            (TENANT_A, SECRET_ACTOR, SECRET_DETAIL),
            (TENANT_A, SECRET_ACTOR, SECRET_DETAIL),
            (TENANT_A, SECRET_ACTOR, SECRET_DETAIL),
            (TENANT_A, SECRET_ACTOR, SECRET_DETAIL),
            (TENANT_B, SECRET_ACTOR, SECRET_DETAIL),
            (TENANT_B, SECRET_ACTOR, SECRET_DETAIL),
            (TENANT_B, SECRET_ACTOR, SECRET_DETAIL),
            (TENANT_B, SECRET_ACTOR, SECRET_DETAIL),
            (TENANT_B, SECRET_ACTOR, SECRET_DETAIL),
        ])
        pilot.executemany("INSERT INTO pilot_feedback VALUES(?,?,?)", [
            (TENANT_A, 'new', SECRET_MESSAGE),
            (TENANT_A, 'triaged', SECRET_MESSAGE),
            (TENANT_A, 'triaged', SECRET_MESSAGE),
            (TENANT_A, 'closed', SECRET_MESSAGE),
            (TENANT_B, 'new', SECRET_MESSAGE),
            (TENANT_B, 'new', SECRET_MESSAGE),
            (TENANT_B, 'triaged', SECRET_MESSAGE),
            (TENANT_B, 'actioned', SECRET_MESSAGE),
        ])
        pilot.executemany("INSERT INTO pilot_document_uploads VALUES(?,?)", [
            (TENANT_A, SECRET_FILENAME),
            (TENANT_A, SECRET_FILENAME + '-2'),
            (TENANT_B, SECRET_FILENAME),
            (TENANT_B, SECRET_FILENAME),
            (TENANT_B, SECRET_FILENAME),
            (TENANT_B, SECRET_FILENAME),
            (TENANT_B, SECRET_FILENAME),
            (TENANT_B, SECRET_FILENAME),
        ])
        pilot.executemany("INSERT INTO tenant_audit_log VALUES(?,?,?)", [
            (TENANT_A, SECRET_ACTOR, SECRET_DETAIL),
            (TENANT_A, SECRET_ACTOR, SECRET_DETAIL),
            (TENANT_A, SECRET_ACTOR, SECRET_DETAIL),
            (TENANT_A, SECRET_ACTOR, SECRET_DETAIL),
            (TENANT_A, SECRET_ACTOR, SECRET_DETAIL),
            (TENANT_B, SECRET_ACTOR, SECRET_DETAIL),
        ])
        pilot.commit()
    finally:
        pilot.close()


def tree_bytes(directory):
    return {p.name: p.read_bytes() for p in sorted(Path(directory).iterdir()) if p.is_file()}


def dummy_readiness(verdict='ready', status='ok'):
    return {
        'verdict': verdict,
        'summary': {'total': 1, 'ok': int(status == 'ok'),
                    'degraded': int(status == 'degraded'),
                    'failed': int(status == 'failed'),
                    'timeout': int(status == 'timeout')},
        'checks': [{'name': 'synthetic', 'status': status, 'required': True,
                    'code': 'synthetic_ok' if status == 'ok' else 'synthetic_issue'}],
    }


class RedactionTests(unittest.TestCase):
    def test_text_and_mapping_redaction_guards_remove_secret_and_pii_markers(self):
        text = ('contact synthetic.help@example.invalid bearer abcdefghijklmnop '
                'https://user:pass@example.invalid/path?token=abc123&email=synthetic@example.invalid '
                'password=SYNTHETIC-PASSWORD-VALUE-9d1c sk-synthetic-key-value-4b7c9d1e2f')
        redacted = diagnostics.redact_text(text)
        for marker in ('synthetic.help@example.invalid', 'abcdefghijklmnop',
                       'user:pass@example.invalid', 'abc123', 'SYNTHETIC-PASSWORD-VALUE-9d1c',
                       'sk-synthetic-key-value-4b7c9d1e2f'):
            self.assertNotIn(marker, redacted)
        self.assertIn('[REDACTED_EMAIL]', redacted)
        self.assertIn('[REDACTED]', redacted)

        source = {
            'password': SECRET_PASSWORD,
            'api_token': SECRET_TOKEN,
            'authorization': 'Bearer ' + SECRET_TOKEN,
            'cookie': 'session=' + SECRET_TOKEN,
            'csrf': SECRET_TOKEN,
            'email': SECRET_EMAIL_A,
            'phone': '+61 400 000 000',
            'site_id': SECRET_SITE,
            'actor': SECRET_ACTOR,
            'filename': SECRET_FILENAME,
            'path': '/private/synthetic/secret/path.sqlite3',
            'support_url': 'https://example.invalid/?token=' + SECRET_TOKEN,
            'note': 'Owner ' + SECRET_EMAIL_A + ' used ' + SECRET_API_KEY,
            'nested': {'items': [SECRET_EMAIL_B, 'benign note'], 'version': 3},
            'version': '1.2.3',
            'count': 7,
            'enabled': True,
            'none_value': None,
            'raw_bytes': SECRET_PASSWORD.encode('utf-8'),
            42: 'non-string-key-value',
        }
        result = diagnostics.redact_diagnostics(source)
        dumped = json.dumps(result, sort_keys=True)
        for secret in ALL_SECRETS + ('+61 400 000 000', 'synthetic.alpha.two@example.invalid',
                                     '/private/synthetic/secret/path.sqlite3'):
            self.assertNotIn(secret, dumped)
        self.assertEqual(result['password'], diagnostics.SENSITIVE_KEY)
        self.assertEqual(result['api_token'], diagnostics.SENSITIVE_KEY)
        self.assertEqual(result['phone'], diagnostics.SENSITIVE_KEY)
        self.assertEqual(result['site_id'], diagnostics.SENSITIVE_KEY)
        self.assertEqual(result['raw_bytes'], '[REDACTED_BYTES]')
        self.assertEqual(result['version'], '1.2.3')
        self.assertEqual(result['count'], 7)
        self.assertTrue(result['enabled'])
        self.assertIsNone(result['none_value'])
        self.assertEqual(result['nested']['version'], 3)
        self.assertIn('benign note', result['nested']['items'])
        self.assertIn(diagnostics.REDACTED_KEY, result)
        self.assertNotIn('non-string-key-value', dumped)

    def test_redaction_bounds_depth_items_strings_and_unprintable_objects(self):
        class SecretObject:
            def __repr__(self):
                raise AssertionError('repr must not be called')
            def __str__(self):
                raise AssertionError('str must not be called')

        self.assertEqual(diagnostics.redact_text('short', max_length=10), 'short')
        long_result = diagnostics.redact_text('a' * 100, max_length=30)
        self.assertEqual(len(long_result), 30)
        self.assertTrue(long_result.endswith(diagnostics.TRUNCATED_SUFFIX))
        self.assertEqual(diagnostics.redact_text(123), diagnostics.SENSITIVE_KEY)
        self.assertEqual(diagnostics.redact_text('ab', max_length=1), 'a')

        bounded = diagnostics.redact_diagnostics(
            {'items': ['one', 'two', 'three'], 'extra1': 1, 'extra2': 2, 'extra3': 3},
            max_items=2, max_string_length=12)
        self.assertEqual(bounded['items'], ['one', 'two', diagnostics.TRUNCATED_ITEMS])
        self.assertTrue(bounded['_truncated_items'])
        self.assertEqual([k for k in bounded if k.startswith('extra')], ['extra1'])

        deep = diagnostics.redact_diagnostics({'a': {'b': {'c': 'leaf'}}}, max_depth=2)
        self.assertEqual(deep['a']['b'], diagnostics.TRUNCATED_DEPTH)
        self.assertEqual(diagnostics.redact_diagnostics({'a': 1}, max_depth=0),
                         diagnostics.TRUNCATED_DEPTH)

        special = diagnostics.redact_diagnostics({
            'non_finite': math.nan,
            'infinite': math.inf,
            'object': SecretObject(),
            'bytes': b'SYNTHETIC-SECRET-BYTES',
            'tuple': ('x', 2),
        })
        self.assertEqual(special['non_finite'], '[NON_FINITE]')
        self.assertEqual(special['infinite'], '[NON_FINITE]')
        self.assertEqual(special['object'], '[UNSUPPORTED_TYPE]')
        self.assertEqual(special['bytes'], '[REDACTED_BYTES]')
        self.assertEqual(special['tuple'], ['x', 2])

        for kwargs in ({'max_string_length': 0}, {'max_string_length': True},
                       {'max_items': 0}, {'max_items': '2'}, {'max_depth': -1},
                       {'max_depth': True}, {'max_depth': '2'}):
            with self.assertRaises(ValueError):
                diagnostics.redact_diagnostics({}, **kwargs)


class DiagnosticSnapshotTests(unittest.TestCase):
    def test_versions_counts_and_tenant_scope_are_redacted_and_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            create_synthetic_stores(root)
            before = tree_bytes(root)
            auth = FakeAuth()
            snapshot_a = diagnostics.build_diagnostics_snapshot(
                {'tenant_id': TENANT_A, 'email': SECRET_EMAIL_A}, auth=auth,
                data_dir=root, generated_at=FIXED_TIME, min_free_bytes=0)
            self.assertEqual(snapshot_a['service'], 'AtlasIQ')
            self.assertEqual(snapshot_a['format'], diagnostics.DIAGNOSTICS_FORMAT)
            self.assertEqual(snapshot_a['version'], diagnostics.DIAGNOSTICS_VERSION)
            self.assertEqual(snapshot_a['generated_at'], FIXED_TIME)
            expected_ref = 'sha256:' + hashlib.sha256(TENANT_A.encode('utf-8')).hexdigest()[:16]
            self.assertEqual(snapshot_a['tenant_ref'], expected_ref)
            self.assertEqual(auth.calls,
                             [({'tenant_id': TENANT_A, 'email': SECRET_EMAIL_A}, TENANT_A)])
            self.assertEqual(snapshot_a['versions']['schema_user_version'],
                             {'auth.sqlite3': 7, 'pilot.sqlite3': 3})
            self.assertEqual(snapshot_a['versions']['diagnostics_format'],
                             diagnostics.DIAGNOSTICS_FORMAT)
            self.assertEqual(snapshot_a['versions']['diagnostics_version'], 1)
            self.assertIn('python', snapshot_a['versions'])
            self.assertIn('sqlite', snapshot_a['versions'])
            counts_a = snapshot_a['counts']
            self.assertEqual(counts_a['store_availability'], {'auth': True, 'pilot': True})
            self.assertEqual(counts_a['users'], 2)
            self.assertEqual(counts_a['readings'], 3)
            self.assertEqual(counts_a['sites'], 2)
            self.assertEqual(counts_a['pilot_audit'], 4)
            self.assertEqual(counts_a['feedback_total'], 4)
            self.assertEqual(counts_a['feedback_by_status'],
                             {'new': 1, 'triaged': 2, 'actioned': 0, 'closed': 1})
            self.assertEqual(counts_a['document_uploads'], 2)
            self.assertEqual(counts_a['tenant_audit'], 5)

            snapshot_b = diagnostics.build_diagnostics_snapshot(
                {'tenant_id': TENANT_B}, auth=FakeAuth(), data_dir=root,
                generated_at=FIXED_TIME, min_free_bytes=0)
            counts_b = snapshot_b['counts']
            self.assertNotEqual(snapshot_a['tenant_ref'], snapshot_b['tenant_ref'])
            self.assertEqual(counts_b['users'], 1)
            self.assertEqual(counts_b['readings'], 2)
            self.assertEqual(counts_b['sites'], 1)
            self.assertEqual(counts_b['pilot_audit'], 5)
            self.assertEqual(counts_b['feedback_total'], 4)
            self.assertEqual(counts_b['feedback_by_status'],
                             {'new': 2, 'triaged': 1, 'actioned': 1, 'closed': 0})
            self.assertEqual(counts_b['document_uploads'], 6)
            self.assertEqual(counts_b['tenant_audit'], 1)

            for snapshot in (snapshot_a, snapshot_b):
                dumped = json.dumps(snapshot, sort_keys=True)
                for secret in ALL_SECRETS + ('synthetic.alpha.two@example.invalid',):
                    self.assertNotIn(secret, dumped)
                self.assertNotIn(str(root), dumped)
            self.assertEqual(tree_bytes(root), before)
            repeated = diagnostics.build_diagnostics_snapshot(
                {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=root,
                generated_at=FIXED_TIME, min_free_bytes=0)
            self.assertEqual(snapshot_a, repeated)

    def test_missing_corrupt_and_symlink_stores_fail_safe_without_leaks_or_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing_dir = root / 'missing'
            snapshot = diagnostics.build_diagnostics_snapshot(
                {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=missing_dir,
                generated_at=FIXED_TIME, readiness_report=dummy_readiness())
            self.assertEqual(snapshot['counts']['store_availability'],
                             {'auth': False, 'pilot': False})
            self.assertIsNone(snapshot['counts']['readings'])
            self.assertIsNone(snapshot['counts']['users'])
            self.assertEqual(snapshot['versions']['schema_user_version'],
                             {'auth.sqlite3': None, 'pilot.sqlite3': None})
            self.assertFalse(missing_dir.exists())

            corrupt_dir = root / 'corrupt'
            corrupt_dir.mkdir()
            secret_bytes = b'SYNTHETIC-CORRUPT-DB-' + SECRET_DETAIL.encode('utf-8')
            (corrupt_dir / 'auth.sqlite3').write_bytes(secret_bytes)
            (corrupt_dir / 'pilot.sqlite3').write_bytes(secret_bytes)
            corrupt_snapshot = diagnostics.build_diagnostics_snapshot(
                {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=corrupt_dir,
                generated_at=FIXED_TIME, readiness_report=dummy_readiness(
                    'not_ready', 'failed'))
            self.assertEqual(corrupt_snapshot['counts']['store_availability'],
                             {'auth': False, 'pilot': False})
            dumped = json.dumps(corrupt_snapshot, sort_keys=True)
            self.assertNotIn(SECRET_DETAIL, dumped)
            self.assertNotIn('SYNTHETIC-CORRUPT-DB', dumped)
            self.assertEqual((corrupt_dir / 'auth.sqlite3').read_bytes(), secret_bytes)
            self.assertEqual((corrupt_dir / 'pilot.sqlite3').read_bytes(), secret_bytes)

            symlink_dir = root / 'symlink'
            symlink_dir.mkdir()
            target_dir = root / 'target'
            target_dir.mkdir()
            create_synthetic_stores(target_dir)
            os.symlink(target_dir / 'auth.sqlite3', symlink_dir / 'auth.sqlite3')
            os.symlink(target_dir / 'pilot.sqlite3', symlink_dir / 'pilot.sqlite3')
            symlink_snapshot = diagnostics.build_diagnostics_snapshot(
                {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=symlink_dir,
                generated_at=FIXED_TIME, readiness_report=dummy_readiness())
            self.assertEqual(symlink_snapshot['counts']['store_availability'],
                             {'auth': False, 'pilot': False})
            self.assertIsNone(symlink_snapshot['counts']['readings'])

    def test_authorization_failures_are_generic_and_do_not_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            create_synthetic_stores(root)
            cases = [
                (None, FakeAuth()),
                ('not-a-principal', FakeAuth()),
                ({}, FakeAuth()),
                ({'tenant_id': TENANT_A}, None),
                ({'tenant_id': TENANT_A}, types.SimpleNamespace(require_tenant='no')),
                ({'tenant_id': TENANT_A}, FakeAuth(error=RuntimeError(
                    'SYNTHETIC-AUTH-ERROR ' + SECRET_EMAIL_A + ' ' + SECRET_TOKEN))),
                ({'tenant_id': TENANT_A}, FakeAuth(result={})),
                ({'tenant_id': TENANT_A}, FakeAuth(result={'tenant_id': ''})),
                ({'tenant_id': '   '}, FakeAuth()),
            ]
            for principal, auth in cases:
                with self.assertRaises(diagnostics.DiagnosticsError) as caught:
                    diagnostics.build_diagnostics_snapshot(
                        principal, auth=auth, data_dir=root,
                        generated_at=FIXED_TIME, readiness_report=dummy_readiness())
                message = str(caught.exception)
                self.assertEqual(message, 'diagnostics request is not authorized')
                for secret in ALL_SECRETS + ('SYNTHETIC-AUTH-ERROR', 'not-a-principal'):
                    self.assertNotIn(secret, message)

    def test_metadata_redaction_and_size_caps_never_leak_into_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            create_synthetic_stores(root)
            metadata = {
                'password': SECRET_PASSWORD,
                'owner_email': SECRET_EMAIL_A,
                'note': 'contact ' + SECRET_EMAIL_B + ' token=' + SECRET_TOKEN,
                'api_key': SECRET_API_KEY,
                'site_id': SECRET_SITE,
                'phone': '+61 400 000 000',
                'nested': {'filename': SECRET_FILENAME, 'benign': 'ok'},
            }
            snapshot = diagnostics.build_diagnostics_snapshot(
                {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=root,
                generated_at=FIXED_TIME, metadata=metadata,
                readiness_report=dummy_readiness())
            dumped = json.dumps(snapshot, sort_keys=True)
            for secret in ALL_SECRETS + ('+61 400 000 000',):
                self.assertNotIn(secret, dumped)
            self.assertEqual(snapshot['metadata']['password'], diagnostics.SENSITIVE_KEY)
            self.assertEqual(snapshot['metadata']['nested']['benign'], 'ok')
            self.assertEqual(snapshot['metadata']['nested']['filename'],
                             diagnostics.SENSITIVE_KEY)
            with self.assertRaises(diagnostics.DiagnosticsSizeExceeded) as caught:
                diagnostics.build_diagnostics_snapshot(
                    {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=root,
                    generated_at=FIXED_TIME, metadata=metadata,
                    readiness_report=dummy_readiness(), max_bytes=100)
            self.assertIn('diagnostics snapshot exceeds size cap:', str(caught.exception))
            for secret in ALL_SECRETS + ('synthetic.alpha.two@example.invalid',):
                self.assertNotIn(secret, str(caught.exception))

    def test_bounded_metadata_and_validation_edges(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            create_synthetic_stores(root)
            metadata = {
                'long': 'x' * 2000,
                'items': list(range(50)),
                'deep': {'a': {'b': {'c': 'too deep'}}},
            }
            snapshot = diagnostics.build_diagnostics_snapshot(
                {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=root,
                generated_at=FIXED_TIME, metadata=metadata,
                readiness_report=dummy_readiness(), max_string_length=40,
                max_items=5, max_depth=2, max_bytes=4096)
            self.assertLessEqual(len(snapshot['metadata']['long']), 40)
            self.assertEqual(len(snapshot['metadata']['items']), 6)
            self.assertEqual(snapshot['metadata']['items'][-1], diagnostics.TRUNCATED_ITEMS)
            encoded = json.dumps(snapshot, sort_keys=True, separators=(',', ':'),
                                 ensure_ascii=False).encode('utf-8')
            self.assertLessEqual(len(encoded), 4096)

            for kwargs in ({'max_bytes': 0}, {'max_bytes': -1}, {'max_bytes': True},
                           {'max_bytes': 1.5}, {'max_string_length': 0},
                           {'max_items': 0}, {'max_depth': -1},
                           {'generated_at': 'not-a-time'},
                           {'generated_at': '2026-12-21T00:00:00+08:00'},
                           {'generated_at': '2026-12-21T00:00:00Z\n' + SECRET_TOKEN},
                           {'min_free_bytes': -1}, {'min_free_bytes': True},
                           {'min_free_bytes': '10'}):
                with self.assertRaises(ValueError):
                    diagnostics.build_diagnostics_snapshot(
                        {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=root,
                        metadata=metadata, readiness_report=dummy_readiness(), **kwargs)
            with self.assertRaises(ValueError):
                diagnostics.build_diagnostics_snapshot(
                    {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=root,
                    generated_at=FIXED_TIME, metadata='not-a-mapping',
                    readiness_report=dummy_readiness())
            # Max-bytes error must not echo metadata secrets or timestamp input.
            with self.assertRaises(ValueError) as caught:
                diagnostics.build_diagnostics_snapshot(
                    {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=root,
                    metadata={'secret': SECRET_PASSWORD},
                    generated_at='2026-12-21T00:00:00Z\n' + SECRET_TOKEN,
                    readiness_report=dummy_readiness())
            self.assertNotIn(SECRET_TOKEN, str(caught.exception))
            self.assertNotIn(SECRET_PASSWORD, str(caught.exception))

    def test_readiness_summary_composition_timeout_isolation_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            create_synthetic_stores(root)
            snapshot = diagnostics.build_diagnostics_snapshot(
                {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=root,
                generated_at=FIXED_TIME, min_free_bytes=0)
            self.assertEqual(snapshot['readiness']['verdict'], 'ready')
            self.assertEqual(snapshot['readiness']['summary'],
                             {'total': 2, 'ok': 2, 'degraded': 0, 'failed': 0, 'timeout': 0})
            self.assertEqual([item['name'] for item in snapshot['readiness']['checks']],
                             ['store', 'disk_space'])
            self.assertEqual([item['status'] for item in snapshot['readiness']['checks']],
                             ['ok', 'ok'])
            self.assertNotIn(str(root), json.dumps(snapshot, sort_keys=True))

            missing = diagnostics.build_diagnostics_snapshot(
                {'tenant_id': TENANT_A}, auth=FakeAuth(),
                data_dir=Path(tmp) / 'no-such-dir', generated_at=FIXED_TIME,
                min_free_bytes=0)
            self.assertEqual(missing['readiness']['verdict'], 'not_ready')
            self.assertEqual(missing['readiness']['summary']['failed'], 2)

            env = {'ATLASIQ_ACCESS_TOKEN': SECRET_TOKEN, 'OPENAI_MODEL': 'synthetic-model'}
            configured = diagnostics.build_diagnostics_snapshot(
                {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=root,
                generated_at=FIXED_TIME, config_env=env,
                required_config_keys=('ATLASIQ_ACCESS_TOKEN',),
                optional_config_keys=('OPENAI_API_KEY',))
            self.assertEqual(configured['readiness']['verdict'], 'degraded')
            self.assertEqual([item['name'] for item in configured['readiness']['checks']],
                             ['store', 'config'])
            self.assertEqual(configured['readiness']['checks'][1]['status'], 'degraded')
            self.assertEqual(configured['readiness']['checks'][1]['code'],
                             'config_missing_optional')
            dumped = json.dumps(configured, sort_keys=True)
            self.assertNotIn(SECRET_TOKEN, dumped)
            self.assertNotIn('synthetic-model', dumped)

            custom_checks = [
                readiness.DependencyCheck(
                    'required_store', lambda: {'status': 'ok', 'code': 'store_ok',
                                               'detail': 'ok'}, required=True),
                readiness.DependencyCheck(
                    'optional_feedback', lambda: {'status': 'failed',
                                                  'code': 'feedback_down',
                                                  'detail': 'synthetic'},
                    required=False),
            ]
            composed = diagnostics.build_diagnostics_snapshot(
                {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=root,
                generated_at=FIXED_TIME, readiness_checks=custom_checks)
            self.assertEqual(composed['readiness']['verdict'], 'degraded')
            self.assertEqual(composed['readiness']['summary'],
                             {'total': 2, 'ok': 1, 'degraded': 0, 'failed': 1, 'timeout': 0})
            self.assertEqual(composed['readiness']['checks'][1]['name'], 'optional_feedback')
            self.assertEqual(composed['readiness']['checks'][1]['status'], 'failed')
            self.assertNotIn('synthetic', json.dumps(composed['readiness']['checks']))

            simplified = diagnostics.build_diagnostics_snapshot(
                {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=root,
                generated_at=FIXED_TIME, readiness_report={
                    'verdict': 'degraded',
                    'summary': {'total': 1, 'ok': 0, 'degraded': 0, 'failed': 1, 'timeout': 0},
                })
            self.assertEqual(simplified['readiness']['summary']['failed'], 1)
            self.assertEqual(simplified['readiness']['checks'], [])

            for bad_report in (
                    'not-a-report',
                    {'verdict': 'unknown'},
                    {'verdict': 'ready', 'summary': {'total': 2, 'ok': 1, 'degraded': 0,
                                                     'failed': 0, 'timeout': 0}},
                    {'verdict': 'ready', 'checks': [{'name': 'x', 'status': 'ok',
                                                     'required': 1, 'code': 'ok'}]},
                    {'verdict': 'ready', 'checks': [
                        {'name': 'x', 'status': 'ok', 'required': True, 'code': 'ok'}],
                     'summary': {'total': 1, 'ok': 0, 'degraded': 0, 'failed': 1, 'timeout': 0}}):
                with self.assertRaises(diagnostics.DiagnosticsError):
                    diagnostics.build_diagnostics_snapshot(
                        {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=root,
                        generated_at=FIXED_TIME, readiness_report=bad_report)

    def test_timeout_isolated_readiness_summary_is_preserved(self):
        import threading
        release = threading.Event()
        try:
            slow = readiness.DependencyCheck(
                'slow_optional',
                lambda: (release.wait(5.0), {'status': 'ok', 'code': 'late',
                                             'detail': 'late'})[1],
                required=False, timeout_seconds=0.05)
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                create_synthetic_stores(root)
                snapshot = diagnostics.build_diagnostics_snapshot(
                    {'tenant_id': TENANT_A}, auth=FakeAuth(), data_dir=root,
                    generated_at=FIXED_TIME, readiness_checks=[slow])
        finally:
            release.set()
        self.assertEqual(snapshot['readiness']['verdict'], 'degraded')
        self.assertEqual(snapshot['readiness']['summary'],
                         {'total': 1, 'ok': 0, 'degraded': 0, 'failed': 0, 'timeout': 1})
        self.assertEqual(snapshot['readiness']['checks'][0]['status'], 'timeout')


if __name__ == '__main__':
    unittest.main()
