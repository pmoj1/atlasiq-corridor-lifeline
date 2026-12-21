"""Synthetic tests for the tenant-scoped export bundle (A297).

Temp SQLite files and in-memory document registry only; no real customer data,
secrets, network, provider or deployment calls. Proves:
- authenticated tenant-only generation via TenantAuthStore.require_tenant;
- own-tenant readings/feedback/document metadata/audit CSVs plus JSON manifest
  with matching SHA-256 checksums, sizes and row counts;
- no foreign tenant rows leak, with defense-in-depth rejection of unscoped rows;
- password/password-hash/session-token/secret audit details are never exported;
- pagination collects every row beyond the default page size and output is
  deterministic for a fixed generated_at;
- per-file and total size caps raise clear oversize errors rather than
  truncating.
"""
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import fuel_ingestion, tenant_export_bundle
from corridor_lifeline.feedback_loop import FeedbackStore
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.pilot_document_ingestion import DocumentIngestionService
from corridor_lifeline.pilot_document_store import PilotDocumentStore
from corridor_lifeline.tenant_audit import TenantAuditLog
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

AUDIT_HEADER = ['source', 'record_id', 'at', 'actor', 'action', 'entity_id', 'detail']
DOCUMENTS_HEADER = [
    'upload_id', 'created_at', 'filename', 'extension', 'format', 'media_type',
    'declared_content_type', 'size_bytes', 'sha256', 'extraction_supported',
    'requires_human_review', 'applied', 'table_count', 'row_count',
    'column_count', 'text_block_count', 'warning_count',
]
FEEDBACK_HEADER = [
    'feedback_id', 'category', 'title', 'message', 'status', 'created_at',
    'updated_at',
]
PAYLOAD_FILES = {
    tenant_export_bundle.READINGS_FILENAME,
    tenant_export_bundle.FEEDBACK_FILENAME,
    tenant_export_bundle.DOCUMENTS_FILENAME,
    tenant_export_bundle.AUDIT_FILENAME,
}


class _NoStoreAccess:
    """Fails the test if export reaches a store before authentication passes."""

    def export_readings(self, *args, **kwargs):
        raise AssertionError('pilot store accessed before authentication')

    def list_audit(self, *args, **kwargs):
        raise AssertionError('pilot store accessed before authentication')


class TenantExportBundleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.auth_path = root / 'auth.sqlite3'
        self.pilot_path = root / 'pilot.sqlite3'
        self.audit_path = root / 'tenant_audit.sqlite3'
        self.auth = TenantAuthStore(self.auth_path, iterations=1000)
        self.addCleanup(self.auth.close)
        self.pilot = PilotStore(self.pilot_path)
        self.addCleanup(self.pilot.close)
        self.feedback = FeedbackStore(self.pilot_path)
        self.addCleanup(self.feedback.close)
        self.audit = TenantAuditLog(
            self.audit_path,
            now=lambda: datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc))
        self.addCleanup(self.audit.close)
        self.docs = DocumentIngestionService()
        self.acct_a = self._make_account('alpha')
        self.acct_b = self._make_account('bravo')
        self.generated_at = datetime(2026, 12, 21, 3, 0, 0, tzinfo=timezone.utc)

    def _make_account(self, label):
        password = f'Synthetic-A297-Password-{label}-9f3a'
        email = f'a297-{label}@example.invalid'
        tenant_id = self.auth.create_tenant(f'Synthetic A297 Tenant {label}')
        user_id = self.auth.create_user(tenant_id, email, password)
        token, principal = self.auth.authenticate(email, password)
        return {
            'tenant_id': tenant_id, 'email': email, 'password': password,
            'user_id': user_id, 'token': token, 'principal': principal,
        }

    def _seed_reading(self, acct, site_id, measured_at, level=185000):
        reading = {
            'site_id': site_id, 'measured_at': measured_at,
            'tank_capacity_l': 500000, 'fuel_level_l': level,
            'burn_lph': 4200, 'reserve_l': 50000,
            'next_delivery_at': None, 'next_delivery_l': None,
            'delivery_confirmed': False,
        }
        self.pilot.insert_readings(
            acct['tenant_id'], [reading], actor=acct['email'], source='manual')
        return reading

    def _seed_feedback(self, acct, title, message, category='bug'):
        return self.feedback.create_feedback(
            acct['tenant_id'],
            {'category': category, 'title': title, 'message': message},
            actor=acct['email'])

    def _seed_document(self, acct, filename, content):
        result = self.docs.ingest(
            acct['tenant_id'], filename, content, content_type='text/csv',
            actor=acct['email'])
        self.assertTrue(result['ok'], result)
        return result

    def _seed_tenant_audit(self, acct, entity_id, detail):
        return self.audit.append(
            acct['tenant_id'], acct['email'], 'data_import',
            entity_id=entity_id, detail=detail)

    def _build(self, acct=None, **overrides):
        acct = acct or self.acct_a
        kwargs = {
            'auth': self.auth,
            'pilot_store': self.pilot,
            'feedback_store': self.feedback,
            'document_service': self.docs,
            'tenant_audit_log': self.audit,
            'generated_at': self.generated_at,
        }
        kwargs.update(overrides)
        return tenant_export_bundle.build_tenant_export_bundle(
            acct['principal'], **kwargs)

    def _read_csv(self, bundle, name):
        text = bundle['files'][name].decode('utf-8')
        rows = list(csv.reader(io.StringIO(text, newline='')))
        return rows[0], rows[1:]

    def _assert_manifest_checksums(self, bundle):
        manifest = bundle['manifest']
        manifest_bytes = bundle['files'][tenant_export_bundle.MANIFEST_FILENAME]
        self.assertEqual(
            bundle['manifest_sha256'],
            hashlib.sha256(manifest_bytes).hexdigest())
        self.assertEqual(json.loads(manifest_bytes.decode('utf-8')), manifest)
        self.assertEqual(
            manifest['manifest_file'], tenant_export_bundle.MANIFEST_FILENAME)
        self.assertEqual(manifest['checksum_algorithm'], 'sha256')
        self.assertEqual(
            manifest['total_payload_bytes'],
            sum(entry['size_bytes'] for entry in manifest['files']))
        for entry in manifest['files']:
            data = bundle['files'][entry['name']]
            self.assertEqual(entry['size_bytes'], len(data))
            self.assertEqual(entry['sha256'], hashlib.sha256(data).hexdigest())
            self.assertEqual(entry['content_type'], 'text/csv; charset=utf-8')
            header, rows = self._read_csv(bundle, entry['name'])
            self.assertTrue(header)
            self.assertEqual(entry['row_count'], len(rows))
        self.assertEqual(
            manifest['counts']['readings'],
            next(e['row_count'] for e in manifest['files']
                 if e['name'] == tenant_export_bundle.READINGS_FILENAME))
        self.assertEqual(
            manifest['counts']['feedback'],
            next(e['row_count'] for e in manifest['files']
                 if e['name'] == tenant_export_bundle.FEEDBACK_FILENAME))
        self.assertEqual(
            manifest['counts']['documents'],
            next(e['row_count'] for e in manifest['files']
                 if e['name'] == tenant_export_bundle.DOCUMENTS_FILENAME))
        self.assertEqual(
            manifest['counts']['audit'],
            next(e['row_count'] for e in manifest['files']
                 if e['name'] == tenant_export_bundle.AUDIT_FILENAME))

    def test_bundle_manifest_checksums_and_tenant_isolation(self):
        self._seed_reading(
            self.acct_a, 'a297-site-alpha', '2024-01-01T00:00:00+00:00', 185000)
        self._seed_reading(
            self.acct_a, 'a297-site-alpha', '2024-01-02T00:00:00+00:00', 180000)
        self._seed_reading(
            self.acct_b, 'b297-site-bravo', '2024-01-03T00:00:00+00:00', 190000)
        self._seed_feedback(
            self.acct_a, 'A297-ALPHA-FEEDBACK-TITLE', 'A297-ALPHA-FEEDBACK-MESSAGE')
        self._seed_feedback(
            self.acct_b, 'B297-BRAVO-FEEDBACK-TITLE', 'B297-BRAVO-FEEDBACK-MESSAGE')
        alpha_content = b'site_id,fuel_level_l\nALPHA-CELL,100\n'
        bravo_content = b'site_id,fuel_level_l\nBRAVO-CELL,100\n'
        self._seed_document(self.acct_a, 'a297-alpha.csv', alpha_content)
        self._seed_document(self.acct_b, 'b297-bravo.csv', bravo_content)
        self._seed_tenant_audit(
            self.acct_a, 'A297-ALPHA-AUDIT-ENTITY',
            {'note': 'A297-ALPHA-AUDIT-NOTE'})
        self._seed_tenant_audit(
            self.acct_b, 'B297-BRAVO-AUDIT-ENTITY',
            {'note': 'B297-BRAVO-AUDIT-NOTE'})

        bundle_a = self._build(self.acct_a)
        bundle_b = self._build(self.acct_b)
        self.assertEqual(
            set(bundle_a['files']),
            PAYLOAD_FILES | {tenant_export_bundle.MANIFEST_FILENAME})
        self._assert_manifest_checksums(bundle_a)
        self._assert_manifest_checksums(bundle_b)

        manifest_a = bundle_a['manifest']
        self.assertEqual(manifest_a['format'], tenant_export_bundle.BUNDLE_FORMAT)
        self.assertEqual(manifest_a['version'], tenant_export_bundle.BUNDLE_VERSION)
        self.assertEqual(manifest_a['tenant_id'], self.acct_a['tenant_id'])
        self.assertEqual(manifest_a['generated_at'], '2026-12-21T03:00:00.000000+00:00')
        self.assertEqual(manifest_a['counts']['readings'], 2)
        self.assertEqual(manifest_a['counts']['feedback'], 1)
        self.assertEqual(manifest_a['counts']['documents'], 1)
        self.assertGreater(manifest_a['counts']['audit'], 0)

        readings_header, readings_rows = self._read_csv(
            bundle_a, tenant_export_bundle.READINGS_FILENAME)
        self.assertEqual(readings_header, fuel_ingestion.TEMPLATE_HEADER)
        self.assertEqual(len(readings_rows), 2)
        self.assertEqual({row[0] for row in readings_rows}, {'a297-site-alpha'})

        feedback_header, feedback_rows = self._read_csv(
            bundle_a, tenant_export_bundle.FEEDBACK_FILENAME)
        self.assertEqual(feedback_header, FEEDBACK_HEADER)
        self.assertEqual(len(feedback_rows), 1)
        self.assertEqual(feedback_rows[0][1], 'bug')
        self.assertEqual(feedback_rows[0][2], 'A297-ALPHA-FEEDBACK-TITLE')
        self.assertEqual(feedback_rows[0][3], 'A297-ALPHA-FEEDBACK-MESSAGE')

        documents_header, documents_rows = self._read_csv(
            bundle_a, tenant_export_bundle.DOCUMENTS_FILENAME)
        self.assertEqual(documents_header, DOCUMENTS_HEADER)
        self.assertEqual(len(documents_rows), 1)
        document_row = dict(zip(documents_header, documents_rows[0]))
        self.assertEqual(document_row['filename'], 'a297-alpha.csv')
        self.assertEqual(
            document_row['sha256'],
            hashlib.sha256(alpha_content).hexdigest())
        self.assertEqual(document_row['size_bytes'], str(len(alpha_content)))
        self.assertEqual(document_row['table_count'], '1')
        self.assertEqual(document_row['row_count'], '1')
        self.assertEqual(document_row['column_count'], '2')
        documents_text = bundle_a['files'][
            tenant_export_bundle.DOCUMENTS_FILENAME].decode('utf-8')
        # Metadata only: extracted cell content is not exported.
        self.assertNotIn('ALPHA-CELL', documents_text)
        self.assertNotIn('BRAVO-CELL', documents_text)

        audit_header, audit_rows = self._read_csv(
            bundle_a, tenant_export_bundle.AUDIT_FILENAME)
        self.assertEqual(audit_header, AUDIT_HEADER)
        audit_text = bundle_a['files'][
            tenant_export_bundle.AUDIT_FILENAME].decode('utf-8')
        self.assertIn('A297-ALPHA-AUDIT-ENTITY', audit_text)
        self.assertIn('A297-ALPHA-AUDIT-NOTE', audit_text)
        self.assertIn('pilot_audit', {row[0] for row in audit_rows})
        self.assertIn('tenant_audit', {row[0] for row in audit_rows})
        self.assertIn('auth_audit', {row[0] for row in audit_rows})

        b_markers = [
            self.acct_b['tenant_id'], self.acct_b['email'], 'b297-site-bravo',
            'B297-BRAVO-FEEDBACK-TITLE', 'B297-BRAVO-FEEDBACK-MESSAGE',
            'b297-bravo.csv', 'B297-BRAVO-AUDIT-ENTITY', 'B297-BRAVO-AUDIT-NOTE',
        ]
        combined_a = b''.join(bundle_a['files'].values())
        for marker in b_markers:
            self.assertNotIn(marker.encode('utf-8'), combined_a, marker)
        a_markers = [
            self.acct_a['tenant_id'], self.acct_a['email'], 'a297-site-alpha',
            'A297-ALPHA-FEEDBACK-TITLE', 'A297-ALPHA-FEEDBACK-MESSAGE',
            'a297-alpha.csv', 'A297-ALPHA-AUDIT-ENTITY', 'A297-ALPHA-AUDIT-NOTE',
        ]
        combined_b = b''.join(bundle_b['files'].values())
        for marker in a_markers:
            self.assertNotIn(marker.encode('utf-8'), combined_b, marker)
        self.assertEqual(bundle_b['manifest']['tenant_id'], self.acct_b['tenant_id'])
        self.assertEqual(bundle_b['manifest']['counts']['readings'], 1)
        self.assertEqual(bundle_b['manifest']['counts']['feedback'], 1)
        self.assertEqual(bundle_b['manifest']['counts']['documents'], 1)

    def test_secrets_password_hashes_and_session_tokens_are_not_exported(self):
        connection = sqlite3.connect(self.auth_path)
        try:
            password_hashes = [
                row[0] for row in connection.execute('SELECT password_hash FROM users')]
            token_hashes = [
                row[0] for row in connection.execute('SELECT token_hash FROM sessions')]
        finally:
            connection.close()
        self.assertTrue(password_hashes)
        self.assertTrue(token_hashes)
        password = self.acct_a['password']
        token = self.acct_a['token']
        self.pilot.add_audit(
            self.acct_a['tenant_id'], self.acct_a['email'], 'secret_probe',
            entity_id='A297-SECRET-PROBE-ENTITY',
            detail={
                'safe': 'visible-safe-value',
                'password': password,
                'password_hash': password_hashes[0],
                'session_token': token,
                'nested': {
                    'token': token,
                    'note': f'password={password}',
                    'authorization': f'Bearer {token}',
                    'safe_nested': 'nested-safe-value',
                },
            })
        bundle = self._build(self.acct_a)
        audit_text = bundle['files'][
            tenant_export_bundle.AUDIT_FILENAME].decode('utf-8')
        self.assertIn('visible-safe-value', audit_text)
        self.assertIn('nested-safe-value', audit_text)
        self.assertIn(tenant_export_bundle.REDACTED, audit_text)
        combined = b''.join(bundle['files'].values())
        forbidden = [password, token, 'pbkdf2_sha256$', *password_hashes, *token_hashes]
        for secret in forbidden:
            self.assertNotIn(secret.encode('utf-8'), combined)
        # Own-tenant auth audit rows are present, but only as account events.
        self.assertIn('login_succeeded', audit_text)
        self.assertNotIn('A297-SECRET-PROBE-ENTITY', bundle['files'][
            tenant_export_bundle.MANIFEST_FILENAME].decode('utf-8'))

    def test_unauthenticated_forged_and_disabled_principals_are_rejected(self):
        blocked = _NoStoreAccess()
        direct_kwargs = {
            'auth': self.auth, 'pilot_store': blocked, 'feedback_store': None,
            'document_service': None, 'tenant_audit_log': None,
            'generated_at': self.generated_at,
        }
        forged = {**self.acct_b['principal'],
                  'tenant_id': self.acct_a['tenant_id']}
        for principal in (
                None, {}, 'not-a-principal',
                {'user_id': 'usr_missing', 'tenant_id': 'ten_x'}, forged):
            with self.subTest(principal=principal):
                with self.assertRaises(AuthError):
                    tenant_export_bundle.build_tenant_export_bundle(
                        principal, **direct_kwargs)
        self.auth.disable_user(self.acct_a['tenant_id'], self.acct_a['email'])
        with self.assertRaises(AuthError):
            tenant_export_bundle.build_tenant_export_bundle(
                self.acct_a['principal'], **direct_kwargs)

    def test_size_caps_raise_clear_oversize_errors(self):
        self._seed_reading(
            self.acct_a, 'a297-cap-site', '2024-01-01T00:00:00+00:00')
        with self.assertRaises(tenant_export_bundle.ExportSizeLimitExceeded) as caught:
            self._build(self.acct_a, max_file_bytes=64)
        error = caught.exception
        self.assertEqual(error.name, tenant_export_bundle.READINGS_FILENAME)
        self.assertEqual(error.limit_bytes, 64)
        self.assertGreater(error.size_bytes, 64)
        message = str(error)
        self.assertIn('size limit exceeded', message)
        self.assertIn('readings.csv', message)
        self.assertIn('64', message)

        with self.assertRaises(tenant_export_bundle.ExportSizeLimitExceeded) as caught:
            self._build(
                self.acct_a,
                max_file_bytes=tenant_export_bundle.DEFAULT_MAX_FILE_BYTES,
                max_total_bytes=64)
        error = caught.exception
        self.assertEqual(error.name, 'bundle')
        self.assertEqual(error.limit_bytes, 64)
        self.assertIn('total bundle', str(error))
        self.assertIn('64', str(error))

        for bad in (0, -1, True, '10', 1.5):
            with self.subTest(bad_limit=bad):
                with self.assertRaises(ValueError):
                    self._build(self.acct_a, max_file_bytes=bad)
                with self.assertRaises(ValueError):
                    self._build(self.acct_a, max_total_bytes=bad)
        for bad_time in (datetime(2026, 1, 1), '2026-01-01T00:00:00',
                         'not-a-timestamp', 2026):
            with self.subTest(bad_time=bad_time):
                with self.assertRaises(ValueError):
                    self._build(self.acct_a, generated_at=bad_time)

    def test_pagination_collects_all_rows_and_output_is_deterministic(self):
        base = datetime(2024, 2, 1, tzinfo=timezone.utc)
        for index in range(5):
            measured = (base + timedelta(days=index)).isoformat()
            self._seed_reading(
                self.acct_a, f'a297-page-site-{index}', measured, 180000 + index)
            self._seed_feedback(
                self.acct_a, f'A297-PAGE-FEEDBACK-{index}',
                f'A297-PAGE-MESSAGE-{index}')
            self._seed_document(
                self.acct_a, f'a297-page-{index}.csv',
                f'site_id,fuel_level_l\nPAGE-CELL-{index},100\n'.encode('utf-8'))
            self._seed_tenant_audit(
                self.acct_a, f'A297-PAGE-AUDIT-{index}',
                {'note': f'A297-PAGE-NOTE-{index}'})
        with patch.object(tenant_export_bundle, 'PAGE_SIZE', 2):
            first = self._build(self.acct_a)
            second = self._build(self.acct_a)
        self.assertEqual(first['files'], second['files'])
        self.assertEqual(first['manifest'], second['manifest'])
        self._assert_manifest_checksums(first)
        self.assertEqual(first['manifest']['counts']['readings'], 5)
        self.assertEqual(first['manifest']['counts']['feedback'], 5)
        self.assertEqual(first['manifest']['counts']['documents'], 5)
        self.assertGreaterEqual(first['manifest']['counts']['audit'], 13)

        _, readings_rows = self._read_csv(
            first, tenant_export_bundle.READINGS_FILENAME)
        self.assertEqual(
            {row[0] for row in readings_rows},
            {f'a297-page-site-{index}' for index in range(5)})
        _, feedback_rows = self._read_csv(
            first, tenant_export_bundle.FEEDBACK_FILENAME)
        self.assertEqual(
            {row[2] for row in feedback_rows},
            {f'A297-PAGE-FEEDBACK-{index}' for index in range(5)})
        _, document_rows = self._read_csv(
            first, tenant_export_bundle.DOCUMENTS_FILENAME)
        documents = [dict(zip(DOCUMENTS_HEADER, row)) for row in document_rows]
        self.assertEqual(
            {row['filename'] for row in documents},
            {f'a297-page-{index}.csv' for index in range(5)})
        _, audit_rows = self._read_csv(first, tenant_export_bundle.AUDIT_FILENAME)
        audit_text = first['files'][
            tenant_export_bundle.AUDIT_FILENAME].decode('utf-8')
        self.assertEqual(len(audit_rows), first['manifest']['counts']['audit'])
        for index in range(5):
            self.assertIn(f'a297-page-site-{index}', audit_text)
            self.assertIn(f'A297-PAGE-AUDIT-{index}', audit_text)
            self.assertIn(f'A297-PAGE-NOTE-{index}', audit_text)

    def test_durable_document_store_metadata_is_paginated_and_isolated(self):
        store = PilotDocumentStore(Path(self.tmp.name) / 'durable_docs.sqlite3')
        self.addCleanup(store.close)
        for index in range(3):
            result = store.ingest(
                self.acct_a['tenant_id'], f'a297-durable-{index}.csv',
                f'site_id,fuel_level_l\nDURABLE-CELL-{index},100\n'.encode('utf-8'),
                content_type='text/csv', actor=self.acct_a['email'])
            self.assertTrue(result['ok'], result)
        foreign = store.ingest(
            self.acct_b['tenant_id'], 'b297-durable-foreign.csv',
            b'site_id,fuel_level_l\nFOREIGN-CELL,100\n',
            content_type='text/csv', actor=self.acct_b['email'])
        self.assertTrue(foreign['ok'], foreign)
        with patch.object(tenant_export_bundle, 'PAGE_SIZE', 2):
            bundle = self._build(self.acct_a, document_service=store)
        self._assert_manifest_checksums(bundle)
        self.assertEqual(bundle['manifest']['counts']['documents'], 3)
        _, document_rows = self._read_csv(
            bundle, tenant_export_bundle.DOCUMENTS_FILENAME)
        documents = [dict(zip(DOCUMENTS_HEADER, row)) for row in document_rows]
        self.assertEqual(
            {row['filename'] for row in documents},
            {f'a297-durable-{index}.csv' for index in range(3)})
        combined = b''.join(bundle['files'].values())
        for forbidden in ('b297-durable-foreign.csv', 'FOREIGN-CELL',
                          self.acct_b['tenant_id']):
            self.assertNotIn(forbidden.encode('utf-8'), combined)
        for index in range(3):
            self.assertNotIn(f'DURABLE-CELL-{index}'.encode('utf-8'), combined)

    def test_foreign_or_unscoped_rows_from_stores_are_refused(self):
        foreign_tenant = self.acct_b['tenant_id']
        cases = [
            (self.pilot, 'export_readings',
             {'tenant_id': foreign_tenant, 'site_id': 'injected-site'}),
            (self.feedback, 'list_feedback',
             {'tenant_id': foreign_tenant, 'id': 'fb_injected'}),
            (self.docs, 'list_uploads',
             {'tenant_id': foreign_tenant, 'upload_id': 'upl_injected'}),
            (self.pilot, 'list_audit',
             {'tenant_id': foreign_tenant, 'id': 999, 'action': 'injected'}),
            (self.audit, 'query',
             {'tenant_id': foreign_tenant, 'id': 999, 'action': 'injected'}),
        ]
        for target, method, extra in cases:
            with self.subTest(source=method):
                original = getattr(target, method)

                def injected(*args, _original=original, _extra=extra, **kwargs):
                    return list(_original(*args, **kwargs)) + [_extra]

                with patch.object(target, method, side_effect=injected):
                    with self.assertRaises(tenant_export_bundle.ExportScopeError) as caught:
                        self._build(self.acct_a)
                self.assertIn('Export scope violation', str(caught.exception))
                self.assertNotIn(foreign_tenant, str(caught.exception))

        original_readings = self.pilot.export_readings

        def unscoped(*args, **kwargs):
            return list(original_readings(*args, **kwargs)) + [
                {'site_id': 'missing-tenant-scope'}]

        with patch.object(self.pilot, 'export_readings', side_effect=unscoped):
            with self.assertRaises(tenant_export_bundle.ExportScopeError):
                self._build(self.acct_a)

    def test_empty_tenant_bundle_has_headers_and_auth_audit_entries(self):
        bundle = self._build(self.acct_a)
        self._assert_manifest_checksums(bundle)
        manifest = bundle['manifest']
        self.assertEqual(manifest['counts']['readings'], 0)
        self.assertEqual(manifest['counts']['feedback'], 0)
        self.assertEqual(manifest['counts']['documents'], 0)
        self.assertGreaterEqual(manifest['counts']['audit'], 2)
        readings_header, readings_rows = self._read_csv(
            bundle, tenant_export_bundle.READINGS_FILENAME)
        self.assertEqual(readings_header, fuel_ingestion.TEMPLATE_HEADER)
        self.assertEqual(readings_rows, [])
        feedback_header, feedback_rows = self._read_csv(
            bundle, tenant_export_bundle.FEEDBACK_FILENAME)
        self.assertEqual(feedback_header, FEEDBACK_HEADER)
        self.assertEqual(feedback_rows, [])
        documents_header, document_rows = self._read_csv(
            bundle, tenant_export_bundle.DOCUMENTS_FILENAME)
        self.assertEqual(documents_header, DOCUMENTS_HEADER)
        self.assertEqual(document_rows, [])
        audit_header, audit_rows = self._read_csv(
            bundle, tenant_export_bundle.AUDIT_FILENAME)
        self.assertEqual(audit_header, AUDIT_HEADER)
        self.assertEqual(len(audit_rows), manifest['counts']['audit'])
        self.assertTrue(all(row[0] == 'auth_audit' for row in audit_rows))


if __name__ == '__main__':
    unittest.main()
