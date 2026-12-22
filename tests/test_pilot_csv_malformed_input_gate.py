"""A558 pilot CSV ingestion malformed-input gate proof.

Synthetic temp private SQLite + deterministic injected-clock-independent CSV
fixtures only; no real customers, contacts, secrets, network/provider/LLM/
email/deployment calls. Audits `fuel_ingestion.parse_csv`/`validate_reading`
and `MiningService.pilot_import_csv`/`PilotStore.insert_csv_readings` (read-only
for production code) and proves malformed/oversized/duplicate synthetic rows
fail closed with bounded secret-free errors and no partial tenant readings,
unknown/missing values are never invented, and exact re-import duplicate
semantics remain the documented A49 idempotent skip.
**NOT YET READY FOR PILOTS** retained.
"""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import tempfile
import unittest

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MiningService

HEADER = ','.join(fuel_ingestion.TEMPLATE_HEADER)
MEASURED = '2026-12-22T18:00:00+00:00'
EARLIER = '2026-12-22T16:00:00+00:00'
LATER = '2026-12-22T19:00:00+00:00'
EMAIL_A = 'a558.alpha.synthetic@example.invalid'
EMAIL_B = 'a558.bravo.synthetic@example.invalid'
PASSWORD_A = 'synthetic-a558-alpha-password-1'
PASSWORD_B = 'synthetic-a558-bravo-password-2'
SECRET_MARKER = 'SYNTHETIC-A558-SECRET-MARKER'
SECRET_TEXT = 'token=' + SECRET_MARKER
PII_EMAIL = 'sentinel.a558.person@example.invalid'
PII_PHONE = '+61 400 558 558'
SENTINELS = (SECRET_MARKER, SECRET_TEXT, PII_EMAIL, PII_PHONE)


def csv_row(site='site-alpha', measured=MEASURED, capacity=500000,
            level=185000, burn=4200, reserve=50000, next_at='',
            next_l='', confirmed=''):
    return (f'{site},{measured},{capacity},{level},{burn},{reserve},'
            f'{next_at},{next_l},{confirmed}')


def csv_doc(*rows):
    return HEADER + '\n' + '\n'.join(rows) + '\n'


class PilotCsvMalformedInputGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='a558-csv-gate-')
        cls.service = MiningService(
            cls.tmp.name, '', auth_iterations=1000)
        cls._fixture_counter = 0

    @classmethod
    def tearDownClass(cls):
        cls.service.close()
        cls.tmp.cleanup()

    def setUp(self):
        type(self)._fixture_counter += 1
        tag = type(self)._fixture_counter
        self.tenant_a = self.service.auth.create_tenant(
            f'Synthetic A558 Alpha {tag}')
        self.tenant_b = self.service.auth.create_tenant(
            f'Synthetic A558 Bravo {tag}')
        email_a = f'a558.a{tag}.' + EMAIL_A
        email_b = f'a558.b{tag}.' + EMAIL_B
        self.service.auth.create_user(
            self.tenant_a, email_a, PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_b, email_b, PASSWORD_B, 'member')
        _token_a, self.principal_a = self.service.auth.authenticate(
            email_a, PASSWORD_A)
        _token_b, self.principal_b = self.service.auth.authenticate(
            email_b, PASSWORD_B)

    def assert_bounded_secret_free(self, value, extra=()):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, allow_nan=False, default=str)
        self.assertLess(len(text), 20000)
        for marker in (*SENTINELS, *extra):
            self.assertNotIn(str(marker), text)
        self.assertNotIn(str(Path(self.tmp.name)), text)
        self.assertIsNone(re.search(
            r'(?i)(?:Traceback|OperationalError|sqlite3\.|password\s*[:=])',
            text))
        # Every returned error string is bounded (no raw cell echo).
        def walk(item):
            if isinstance(item, str):
                self.assertLessEqual(len(item), 512)
            elif isinstance(item, dict):
                for value in item.values():
                    walk(value)
            elif isinstance(item, list):
                for value in item:
                    walk(value)
        walk(value)

    def test_malformed_rows_fail_closed_atomic_and_bounded_secret_free(self):
        self.service.pilot_store.insert_readings(
            self.tenant_b, [{
                'site_id': 'site-bravo-existing',
                'measured_at': MEASURED,
                'tank_capacity_l': 500000,
                'fuel_level_l': 195000,
                'burn_lph': 4200,
                'reserve_l': 50000,
                'next_delivery_at': None,
                'next_delivery_l': None,
                'delivery_confirmed': False,
            }], actor='synthetic-a558', source='manual')
        b_before = self.service.pilot_store.list_readings(self.tenant_b)
        valid_row = csv_row('site-valid')
        malformed_rows = [
            csv_row('site-bad-time', measured='not-a-time-' + PII_EMAIL),
            csv_row('=SUM(' + SECRET_TEXT + ')', measured=MEASURED),
            csv_row('=SUM(A1:A2)'),
            csv_row('site-missing-fields', capacity='', level='',
                    burn='', reserve=''),
            csv_row('site-bad-number', burn='unknown-' + PII_EMAIL),
            csv_row('site-huge-level', capacity=1000, level=2000),
            csv_row('site-reserve', capacity=50000, reserve=50000),
            csv_row('site-partial-delivery', next_at=LATER),
            csv_row('site-delivery-before', measured=MEASURED,
                    next_at=EARLIER, next_l=1000),
            csv_row('site-wrong-columns').rsplit(',', 1)[0],
            'not,a,valid,row',
        ]
        malformed = csv_doc(valid_row, *malformed_rows)
        parsed, row_errors = fuel_ingestion.parse_csv(malformed)
        self.assertEqual(len(parsed), 1)
        self.assertGreaterEqual(len(row_errors), 7)
        self.assert_bounded_secret_free(row_errors)

        before_a = self.service.pilot_store.list_readings(self.tenant_a)
        response, status = self.service.pilot_import_csv(
            self.principal_a, malformed)
        self.assertEqual(status, 422, response)
        self.assertEqual(response['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(response['imported'], 0)
        self.assertEqual(response['row_errors'], row_errors)
        self.assert_bounded_secret_free(response)
        self.assertEqual(
            self.service.pilot_store.list_readings(self.tenant_a), before_a)
        self.assertEqual(
            self.service.pilot_store.list_sites(self.tenant_a), [])
        # No partial valid row written, tenant B unchanged, repeat deterministic.
        repeat, status_repeat = self.service.pilot_import_csv(
            self.principal_a, malformed)
        self.assertEqual(status_repeat, 422)
        self.assertEqual(repeat, response)
        self.assertEqual(
            self.service.pilot_store.list_readings(self.tenant_a), before_a)
        self.assertEqual(
            self.service.pilot_store.list_readings(self.tenant_b), b_before)

        # Malformed/unknown/empty headers all fail closed with fixed errors and
        # never echo unknown header or secret/PII cell text.
        header_cases = [
            HEADER.replace('reserve_l', 'unknown_' + SECRET_MARKER),
            'site_id,site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph',
            'site_id,,measured_at,tank_capacity_l,fuel_level_l,burn_lph',
            'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph',
            HEADER,
            '',
            '   \n',
        ]
        for bad in header_cases:
            parsed_bad, header_errors = fuel_ingestion.parse_csv(bad)
            self.assertEqual(parsed_bad, [])
            self.assertTrue(header_errors)
            self.assert_bounded_secret_free(header_errors)
            response_bad, status_bad = self.service.pilot_import_csv(
                self.principal_a, bad)
            self.assertEqual(status_bad, 422, response_bad)
            self.assertEqual(response_bad['imported'], 0)
            self.assertEqual(response_bad['row_errors'], header_errors)
            self.assert_bounded_secret_free(response_bad)
            self.assertEqual(
                self.service.pilot_store.list_readings(self.tenant_a), [])

    def test_oversized_file_field_and_row_count_fail_closed_no_partial(self):
        # File over 1 MB: parser returns fixed row-0 error and service rejects
        # atomically without writing valid rows embedded in the payload.
        huge_file = HEADER + '\n' + csv_row('site-huge-file') + '\n'
        huge_file += ('padding-' + SECRET_MARKER + ',') * 50000
        parsed, errors = fuel_ingestion.parse_csv(huge_file)
        self.assertEqual(parsed, [])
        self.assertEqual(errors, [{'row': 0, 'errors': ['file is larger than 1 MB']}])
        response, status = self.service.pilot_import_csv(
            self.principal_a, huge_file)
        self.assertEqual(status, 422)
        self.assertEqual(response['imported'], 0)
        self.assertEqual(response['row_errors'], errors)
        self.assert_bounded_secret_free(response)
        self.assertEqual(self.service.pilot_store.list_readings(
            self.tenant_a), [])

        # Oversized field > 4096 chars: bounded fixed row error, no raw echo.
        long_site = 'S' * 4097 + PII_EMAIL
        long_row = csv_row(long_site)
        parsed, errors = fuel_ingestion.parse_csv(csv_doc(long_row))
        self.assertEqual(parsed, [])
        self.assertTrue(errors)
        self.assert_bounded_secret_free(errors)
        response, status = self.service.pilot_import_csv(
            self.principal_a, csv_doc(long_row))
        self.assertEqual(status, 422)
        self.assertEqual(response['imported'], 0)
        self.assert_bounded_secret_free(response)
        self.assertEqual(self.service.pilot_store.list_readings(
            self.tenant_a), [])

        # Over 500 data rows: parser stops at the bound with one fixed error;
        # service rejects the entire file, never partially importing 500 rows.
        rows = [
            csv_row(f'site-bulk-{index:03d}',
                    measured=(datetime(2026, 12, 22, 18, 0, tzinfo=timezone.utc)
                              + timedelta(minutes=index)).isoformat())
            for index in range(501)
        ]
        bulk = csv_doc(*rows)
        parsed, errors = fuel_ingestion.parse_csv(bulk)
        self.assertEqual(len(parsed), 500)
        self.assertEqual(errors, [{
            'row': 502,
            'errors': ['more than 500 rows; split the file'],
        }])
        self.assert_bounded_secret_free(errors)
        response, status = self.service.pilot_import_csv(
            self.principal_a, bulk)
        self.assertEqual(status, 422)
        self.assertEqual(response['imported'], 0)
        self.assertEqual(response['row_errors'], errors)
        self.assert_bounded_secret_free(response)
        self.assertEqual(self.service.pilot_store.list_readings(
            self.tenant_a), [])

        # Invalid UTF-8 surrogate string fails closed at parser boundary.
        parsed, errors = fuel_ingestion.parse_csv(HEADER + '\n\ud800\n')
        self.assertEqual(parsed, [])
        self.assertEqual(
            errors, [{'row': 0, 'errors': ['file must be valid UTF-8 text']}])

    def test_duplicate_rows_within_file_rejected_and_reimport_idempotent(self):
        duplicate_file = csv_doc(
            csv_row('site-dup'), csv_row('site-dup'))
        parsed, errors = fuel_ingestion.parse_csv(duplicate_file)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(errors, [{
            'row': 3,
            'errors': ['duplicate site_id and measured_at in file'],
        }])
        response, status = self.service.pilot_import_csv(
            self.principal_a, duplicate_file)
        self.assertEqual(status, 422)
        self.assertEqual(response['imported'], 0)
        self.assert_bounded_secret_free(response)
        self.assertEqual(self.service.pilot_store.list_readings(
            self.tenant_a), [])

        # First exact import succeeds; exact re-import follows documented A49
        # idempotent skip semantics (no duplicate rows/readings, bounded
        # duplicate summary), and cross-tenant same CSV is independent.
        unique_file = csv_doc(csv_row('site-keep'))
        first, first_status = self.service.pilot_import_csv(
            self.principal_a, unique_file)
        self.assertEqual(first_status, 201, first)
        self.assertEqual(first['imported'], 1)
        self.assertEqual(first['duplicates'], [])
        stored = self.service.pilot_store.list_readings(self.tenant_a)
        self.assertEqual(len(stored), 1)
        audit_before = self.service.pilot_store.list_audit(self.tenant_a)
        second, second_status = self.service.pilot_import_csv(
            self.principal_a, unique_file)
        self.assertEqual(second_status, 201, second)
        self.assertEqual(second['imported'], 0)
        self.assertEqual(len(second['duplicates']), 1)
        self.assertEqual(second['duplicates'][0]['row'], 2)
        self.assertEqual(second['duplicates'][0]['site_id'], 'site-keep')
        self.assertEqual(second['duplicates'][0]['existing_reading_id'],
                         stored[0]['id'])
        self.assert_bounded_secret_free(second)
        self.assertEqual(
            self.service.pilot_store.list_readings(self.tenant_a), stored)
        audit_after = self.service.pilot_store.list_audit(self.tenant_a)
        self.assertEqual(
            sum(1 for item in audit_after
                if item['action'] == 'reading_csv_import'), 1)
        self.assertEqual(
            sum(1 for item in audit_after
                if item['action'] == 'csv_import_duplicates_skipped'), 1)
        self.assertGreaterEqual(len(audit_after), len(audit_before))

        other, other_status = self.service.pilot_import_csv(
            self.principal_b, unique_file)
        self.assertEqual(other_status, 201, other)
        self.assertEqual(other['imported'], 1)
        self.assertEqual(len(self.service.pilot_store.list_readings(
            self.tenant_b)), 1)
        self.assertEqual(len(self.service.pilot_store.list_readings(
            self.tenant_a)), 1)

        # Re-import with a mix of existing + new row imports only the new row.
        mixed = csv_doc(csv_row('site-keep'), csv_row(
            'site-new', measured=LATER))
        mixed_result, mixed_status = self.service.pilot_import_csv(
            self.principal_a, mixed)
        self.assertEqual(mixed_status, 201, mixed_result)
        self.assertEqual(mixed_result['imported'], 1)
        self.assertEqual(len(mixed_result['duplicates']), 1)
        self.assertEqual(
            sorted(r['site_id'] for r in
                   self.service.pilot_store.list_readings(self.tenant_a)),
            ['site-keep', 'site-new'])

    def test_unknown_values_never_invented_and_missing_required_rejected(self):
        # Empty optional delivery fields stay missing/false and are not
        # invented as dates/amounts or confirmed delivery.
        optional_empty = csv_doc(csv_row(
            'site-optional', next_at='', next_l='', confirmed=''))
        parsed, errors = fuel_ingestion.parse_csv(optional_empty)
        self.assertEqual(errors, [])
        self.assertEqual(len(parsed), 1)
        reading = parsed[0]
        self.assertIsNone(reading['next_delivery_at'])
        self.assertIsNone(reading['next_delivery_l'])
        self.assertIs(reading['delivery_confirmed'], False)
        response, status = self.service.pilot_import_csv(
            self.principal_a, optional_empty)
        self.assertEqual(status, 201, response)
        stored = self.service.pilot_store.list_readings(self.tenant_a)
        self.assertEqual(len(stored), 1)
        self.assertIsNone(stored[0]['next_delivery_at'])
        self.assertIsNone(stored[0]['next_delivery_l'])
        self.assertIs(stored[0]['delivery_confirmed'], False)
        self.assertIsNotNone(stored[0]['runway'])

        # Missing required values, unknown tokens and partial delivery fail;
        # none are defaulted to zero/yes/invented.
        invalid_rows = [
            csv_row('site-no-reserve', reserve=''),
            csv_row('site-no-burn', burn=''),
            csv_row(site=''),
            csv_row('site-no-measured', measured=''),
            csv_row('site-unknown-number', level='unknown-' + PII_EMAIL),
            csv_row('site-unknown-flag', next_at=LATER, next_l=1000,
                    confirmed='maybe-' + PII_EMAIL),
            csv_row('site-partial-delivery-2', next_l=1000),
        ]
        bad_doc = csv_doc(*invalid_rows)
        parsed_bad, errors = fuel_ingestion.parse_csv(bad_doc)
        self.assertEqual(parsed_bad, [])
        self.assertEqual(len(errors), len(invalid_rows))
        self.assert_bounded_secret_free(errors)
        before = self.service.pilot_store.list_readings(self.tenant_a)
        response, status = self.service.pilot_import_csv(
            self.principal_a, bad_doc)
        self.assertEqual(status, 422)
        self.assertEqual(response['imported'], 0)
        self.assertEqual(response['row_errors'], errors)
        self.assert_bounded_secret_free(response)
        self.assertEqual(
            self.service.pilot_store.list_readings(self.tenant_a), before)


if __name__ == '__main__':
    unittest.main()
