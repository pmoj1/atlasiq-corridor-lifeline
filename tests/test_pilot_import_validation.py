"""A313 focused synthetic tests: pilot bulk-import validation backend.

Pure stdlib/in-memory CSV and mapping fixtures only; no network, database,
real customer data or secrets. Covers corridor/site/fuel schema validation,
line-numbered row errors, in-file and same-tenant existing duplicate
detection, size/row hard caps, tenant-scoped dry-run metadata and documented
no-partial-commit semantics for the new ``pilot_import_validation`` module.
"""
import csv
import json
import unittest

from corridor_lifeline import fuel_ingestion
from corridor_lifeline import pilot_import_validation as piv

TENANT_A = 'ten_a313'
TENANT_B = 'ten_b313'
EMAIL_MARKER = 'SYNTHETIC-A313-MARKER-9f3a'
PASSWORD_MARKER = 'SYNTHETIC-A313-PASSWORD-8e2b'

SITE_HEADER = ['site_id', 'site_name', 'site_address', 'site_region',
               'site_latitude', 'site_longitude']
CORRIDOR_HEADER = [
    'corridor_id', 'corridor_name', 'road_status', 'segment_id',
    'closure_status', 'risk_level', 'corridor_latitude', 'corridor_longitude',
    'effective_at',
]


def csv_text(header, rows):
    lines = [','.join(header)]
    for row in rows:
        if isinstance(row, str):
            lines.append(row)
        else:
            lines.append(','.join('' if value is None else str(value) for value in row))
    return '\n'.join(lines) + '\n'


def site_csv(rows=None):
    rows = rows if rows is not None else [
        ['site-a', 'Alpha Site', '1 Synthetic Rd', 'Pilbara', '-21.1', '119.2'],
        ['site-b', 'Beta Site', '', '', '', ''],
    ]
    return csv_text(SITE_HEADER, rows)


def corridor_csv(rows=None):
    rows = rows if rows is not None else [
        ['corr-a', 'North Haul', 'open', 'seg-1', 'open', 'low',
         '-21.1', '119.2', '2024-01-01T08:00:00+08:00'],
        ['corr-b', 'South Haul', 'restricted', 'seg-2', '', 'medium',
         '', '', ''],
    ]
    return csv_text(CORRIDOR_HEADER, rows)


def fuel_csv(rows=None, header=None):
    header = header or fuel_ingestion.TEMPLATE_HEADER
    rows = rows if rows is not None else [
        ['fuel-site', '2024-01-01T08:00:00+08:00', '500000', '185000',
         '4200', '50000', '2024-01-02T08:00:00+08:00', '120000', 'yes'],
    ]
    return csv_text(header, rows)


class ImportValidationContractTests(unittest.TestCase):
    def assert_invalid_result(self, result):
        self.assertEqual(result['dry_run'], True)
        self.assertEqual(result['commit_performed'], False)
        self.assertEqual(result['writes_performed'], 0)
        self.assertEqual(result['no_partial_commit'], True)
        self.assertEqual(result['commit_ready'], False)
        self.assertEqual(result['status'], 'invalid')
        self.assertEqual(result['committable_rows'], [])
        self.assertGreater(result['error_count'], 0)
        self.assertTrue(result['errors'])
        json.dumps(result, allow_nan=False)

    def test_valid_csv_dry_runs_for_corridor_site_and_fuel(self):
        corridor = piv.validate_import_csv(
            ('\ufeff' + corridor_csv()).encode('utf-8'), kind='corridor',
            tenant_id=TENANT_A)
        self.assertTrue(corridor['commit_ready'])
        self.assertEqual(corridor['status'], 'valid')
        self.assertEqual(corridor['kind'], 'corridor')
        self.assertEqual(corridor['tenant_id'], TENANT_A)
        self.assertEqual(corridor['schema_version'], piv.SCHEMA_VERSION)
        self.assertEqual((corridor['row_count'], corridor['valid_row_count']),
                         (2, 2))
        self.assertEqual(corridor['error_count'], 0)
        self.assertEqual(corridor['duplicate_count'], 0)
        self.assertEqual(corridor['errors'], [])
        self.assertEqual(corridor['duplicates'], [])
        self.assertEqual(corridor['committable_rows'], corridor['valid_rows'])
        self.assertEqual(corridor['limits'],
                         {'max_bytes': piv.MAX_IMPORT_BYTES,
                          'max_rows': piv.MAX_IMPORT_ROWS})
        first, second = corridor['valid_rows']
        self.assertEqual(first['corridor_id'], 'corr-a')
        self.assertEqual(first['corridor_name'], 'North Haul')
        self.assertEqual(first['segment_id'], 'seg-1')
        self.assertEqual(first['road_status'], 'open')
        self.assertEqual(first['corridor_latitude'], -21.1)
        self.assertEqual(first['corridor_longitude'], 119.2)
        self.assertEqual(first['effective_at'],
                         '2024-01-01T00:00:00.000000+00:00')
        self.assertEqual(second['segment_id'], 'seg-2')
        self.assertIsNone(second['closure_status'])
        self.assertEqual(second['risk_level'], 'medium')
        self.assertIsNone(second['corridor_latitude'])
        self.assertIsNone(second['corridor_longitude'])
        self.assertIsNone(second['effective_at'])
        self.assertNotIn('tenant_id', first)

        site = piv.validate_import(
            'site', site_csv(), tenant_id=TENANT_A)
        self.assertTrue(site['commit_ready'])
        self.assertEqual(site['valid_rows'][0], {
            'site_id': 'site-a', 'site_name': 'Alpha Site',
            'site_address': '1 Synthetic Rd', 'site_region': 'Pilbara',
            'site_latitude': -21.1, 'site_longitude': 119.2,
        })
        self.assertEqual(site['valid_rows'][1]['site_id'], 'site-b')
        self.assertIsNone(site['valid_rows'][1]['site_address'])
        self.assertIsNone(site['valid_rows'][1]['site_latitude'])
        self.assertNotIn('tenant_id', site['valid_rows'][0])

        fuel = piv.validate_import_csv(
            fuel_csv(), kind='fuel', tenant_id=TENANT_A)
        self.assertTrue(fuel['commit_ready'])
        self.assertEqual(fuel['valid_row_count'], 1)
        reading = fuel['valid_rows'][0]
        self.assertEqual(reading['site_id'], 'fuel-site')
        self.assertEqual(reading['fuel_level_l'], 185000.0)
        self.assertEqual(reading['burn_lph'], 4200.0)
        self.assertTrue(reading['delivery_confirmed'])
        self.assertIn('runway', reading)
        self.assertIn('hours_to_reserve', reading['runway'])
        self.assertEqual(fuel['committable_rows'], fuel['valid_rows'])

        # Optional fuel delivery columns may be omitted, matching existing CSV.
        reduced_header = fuel_ingestion.TEMPLATE_HEADER[:6]
        reduced = piv.validate_import_csv(
            fuel_csv(header=reduced_header,
                     rows=[['fuel-site', '2024-01-01T00:00:00Z', '500000',
                            '185000', '4200', '50000']]),
            kind='fuel', tenant_id=TENANT_A)
        self.assertTrue(reduced['commit_ready'])
        self.assertFalse(reduced['valid_rows'][0]['delivery_confirmed'])

    def test_valid_rows_mode_line_numbers_and_dispatch(self):
        corridor = piv.validate_import_rows([
            {'corridor_id': 'corr-1', 'corridor_name': 'One',
             'road_status': 'open', 'segment_id': 'seg-1',
             'corridor_latitude': -21, 'corridor_longitude': 119,
             'effective_at': '2024-01-01T08:00:00+08:00'},
            {'corridor_id': 'corr-2', 'corridor_name': 'Two',
             'road_status': 'closed'},
        ], kind='corridor', tenant_id=TENANT_A)
        self.assertTrue(corridor['commit_ready'])
        self.assertEqual(corridor['row_count'], 2)
        self.assertEqual(corridor['valid_rows'][0]['effective_at'],
                         '2024-01-01T00:00:00.000000+00:00')
        self.assertIsNone(corridor['valid_rows'][1]['segment_id'])

        site_rows = [
            {'site_id': 'site-row', 'site_name': 'Row Site',
             'site_latitude': 10, 'site_longitude': -20},
        ]
        site = piv.validate_import('site', (row for row in site_rows),
                                   tenant_id=TENANT_A)
        self.assertTrue(site['commit_ready'])
        self.assertEqual(site['valid_rows'][0]['site_latitude'], 10.0)
        self.assertEqual(site['valid_rows'][0]['site_longitude'], -20.0)
        self.assertEqual(len(site['committable_rows']), 1)

        fuel = piv.validate_import_rows([
            {'site_id': 'fuel-row', 'measured_at': '2024-01-01T08:00:00+08:00',
             'tank_capacity_l': 500000, 'fuel_level_l': 185000,
             'burn_lph': 4200, 'reserve_l': 50000},
        ], kind='fuel', tenant_id=TENANT_A)
        self.assertTrue(fuel['commit_ready'])
        self.assertEqual(fuel['valid_rows'][0]['site_id'], 'fuel-row')
        self.assertIn('runway', fuel['valid_rows'][0])

        # Returned result is deep-copied and input rows are not mutated.
        original_name = site_rows[0]['site_name']
        site['valid_rows'][0]['site_name'] = 'mutated'
        site['committable_rows'][0]['site_name'] = 'mutated'
        self.assertEqual(site_rows[0]['site_name'], original_name)

    def test_row_errors_carry_line_numbers_and_do_not_echo_markers(self):
        rows = [
            ['site-good', 'Good Site'],  # line 2
            '',  # blank line 3 ignored
            ['=bad-formula', 'Bad Formula Site'],  # line 4
            ['site-3', ''],  # line 5 missing name
            'site-only-one-column',  # line 6 wrong column count
        ]
        result = piv.validate_import_csv(
            csv_text(['site_id', 'site_name'], rows), kind='site',
            tenant_id=TENANT_A)
        self.assert_invalid_result(result)
        self.assertEqual(result['row_count'], 4)
        self.assertEqual(result['valid_row_count'], 1)
        errors_by_line = {item['line']: item['errors'] for item in result['errors']}
        self.assertEqual(set(errors_by_line), {4, 5, 6})
        self.assertTrue(any('site_id' in message for message in errors_by_line[4]))
        self.assertIn('site_name is missing', errors_by_line[5])
        self.assertIn('row has a different number of fields than the header',
                      errors_by_line[6])
        self.assertEqual(result['valid_rows'][0]['site_id'], 'site-good')
        text = json.dumps(result, sort_keys=True)
        for marker in ('=bad-formula', 'Bad Formula Site'):
            self.assertNotIn(marker, json.dumps(result['errors']))

        # Header and file-level errors use line 1 / line 0 respectively.
        missing = piv.validate_import_csv(
            'site_id,site_name\n', kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(missing)
        self.assertEqual(missing['errors'][0]['line'], 1)
        self.assertIn('file has no data rows', missing['errors'][0]['errors'][0])
        unknown = piv.validate_import_csv(
            'site_id,site_name,SECRET-HEADER-MARK\nsite-a,Alpha,x\n',
            kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(unknown)
        self.assertEqual(unknown['errors'][0]['line'], 1)
        self.assertNotIn('SECRET-HEADER-MARK', json.dumps(unknown))
        missing_column = piv.validate_import_csv(
            'site_id,site_name\n', kind='corridor', tenant_id=TENANT_A)
        self.assert_invalid_result(missing_column)
        self.assertEqual(missing_column['errors'][0]['line'], 1)
        self.assertIn('missing column(s): corridor_id',
                      missing_column['errors'][0]['errors'][0])

        bad_csv = piv.validate_import_csv(
            'site_id,site_name\nsite-a,"unterminated\n', kind='site',
            tenant_id=TENANT_A)
        self.assert_invalid_result(bad_csv)
        self.assertEqual(bad_csv['errors'][0]['line'], 2)
        self.assertIn('malformed CSV row', bad_csv['errors'][0]['errors'][0])

        empty = piv.validate_import_csv('  \n', kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(empty)
        self.assertEqual(empty['errors'][0]['line'], 0)
        self.assertEqual(empty['errors'][0]['errors'], ['file is empty'])
        duplicate_header = piv.validate_import_csv(
            'site_id,site_name,site_id\nsite-a,Alpha,site-a\n',
            kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(duplicate_header)
        self.assertEqual(duplicate_header['errors'][0]['line'], 1)
        empty_column = piv.validate_import_csv(
            'site_id,site_name,\nsite-a,Alpha,\n', kind='site',
            tenant_id=TENANT_A)
        self.assert_invalid_result(empty_column)
        self.assertEqual(empty_column['errors'][0]['line'], 1)

        # Row mode line numbers are implicit header line 1 + row index.
        row_mode = piv.validate_import_rows([
            {'site_id': 'site-a', 'site_name': ''},
            {'site_id': 'site-b', 'site_name': 'Beta'},
            'not-an-object',
            {'site_id': 'site-c', 'site_name': 'Gamma',
             'SECRET-FIELD-MARK': 'x'},
        ], kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(row_mode)
        row_errors = {item['line']: item['errors'] for item in row_mode['errors']}
        self.assertEqual(set(row_errors), {2, 4, 5})
        self.assertIn('site_name is missing', row_errors[2])
        self.assertEqual(row_errors[4], ['row must be an object'])
        self.assertEqual(row_errors[5], ['unknown field(s)'])
        self.assertNotIn('SECRET-FIELD-MARK', json.dumps(row_mode))
        self.assertEqual(row_mode['valid_row_count'], 1)
        no_rows = piv.validate_import_rows([], kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(no_rows)
        self.assertEqual(no_rows['errors'][0]['line'], 1)
        bad_rows = piv.validate_import_rows(
            {'site_id': 'site-a'}, kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(bad_rows)
        self.assertEqual(bad_rows['errors'][0]['line'], 0)
        self.assertEqual(bad_rows['errors'][0]['errors'],
                         ['rows must be an iterable of objects'])

    def test_corridor_site_fuel_field_constraints_and_abuse(self):
        corridor = piv.validate_import_rows([
            {'corridor_id': 'c1', 'corridor_name': 'Good', 'road_status': 'open',
             'corridor_latitude': 91},
            {'corridor_id': 'c2', 'corridor_name': 'Good2', 'road_status': 'open',
             'corridor_latitude': -10, 'corridor_longitude': 181},
            {'corridor_id': 'c3', 'corridor_name': 'Good3', 'road_status': 'open',
             'corridor_longitude': 120},
            {'corridor_id': 'c4', 'corridor_name': 'Good4', 'road_status': 'open',
             'effective_at': '2024-01-01T00:00:00'},
            {'corridor_id': 'c5', 'corridor_name': 'Good5', 'road_status': 'open',
             'effective_at': 'not-a-date'},
            {'corridor_id': 'c6', 'corridor_name': 'x' * 201,
             'road_status': 'open'},
            {'corridor_id': 'c7', 'corridor_name': 'Good7',
             'road_status': 'o' * 65},
        ], kind='corridor', tenant_id=TENANT_A)
        self.assert_invalid_result(corridor)
        errors = {item['line']: '; '.join(item['errors']) for item in corridor['errors']}
        self.assertEqual(set(errors), {2, 3, 4, 5, 6, 7, 8})
        self.assertIn('between -90 and 90', errors[2])
        self.assertIn('between -180 and 180', errors[3])
        self.assertIn('must be given together', errors[4])
        self.assertIn('ISO timestamp with timezone', errors[5])
        self.assertIn('ISO timestamp with timezone', errors[6])
        self.assertIn('at most 200', errors[7])
        self.assertIn('at most 64', errors[8])

        site = piv.validate_import_rows([
            {'site_id': 'site-a', 'site_name': 'Good'},
            {'site_id': 'x' * 129, 'site_name': 'Bad'},
            {'site_id': '=formula', 'site_name': 'Bad'},
            {'site_id': 'site-bad\x00', 'site_name': 'Bad'},
            {'site_id': 'site-c', 'site_name': 'Bad', 'site_address': 'a' * 301},
            {'site_id': 'site-d', 'site_name': 'Bad', 'site_region': 'r' * 101},
            {'site_id': 'site-e', 'site_name': 'Bad', 'site_latitude': True,
             'site_longitude': 119},
            {'site_id': 'site-f', 'site_name': 'Bad', 'site_latitude': float('nan'),
             'site_longitude': 119},
            {'site_id': 'site-g', 'site_name': 'Bad', 'tenant_id': TENANT_B},
        ], kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(site)
        site_errors = {item['line']: '; '.join(item['errors'])
                       for item in site['errors']}
        self.assertEqual(set(site_errors), {3, 4, 5, 6, 7, 8, 9, 10})
        self.assertIn('unknown field(s)', site_errors[10])
        self.assertNotIn('site-a', json.dumps(
            [item for item in site['errors'] if item['line'] != 2]))
        self.assertNotIn('=formula', json.dumps(site['errors']))

        # Fuel reuses fuel_ingestion.validate_reading constraints.
        fuel = piv.validate_import_rows([
            {'site_id': 'fuel-bad1', 'measured_at': '2024-01-01T00:00:00Z',
             'tank_capacity_l': 500000, 'fuel_level_l': 185000,
             'burn_lph': 0, 'reserve_l': 50000},
            {'site_id': 'fuel-bad2', 'measured_at': '2024-01-01T00:00:00',
             'tank_capacity_l': 500000, 'fuel_level_l': 185000,
             'burn_lph': 4200, 'reserve_l': 50000},
            {'site_id': 'fuel-bad3', 'measured_at': '2024-01-01T00:00:00Z',
             'tank_capacity_l': 500000, 'fuel_level_l': 600000,
             'burn_lph': 4200, 'reserve_l': 50000},
        ], kind='fuel', tenant_id=TENANT_A)
        self.assert_invalid_result(fuel)
        self.assertEqual({item['line'] for item in fuel['errors']}, {2, 3, 4})
        fuel_text = json.dumps(fuel['errors'])
        self.assertIn('burn_lph', fuel_text)
        self.assertIn('timezone', fuel_text)
        self.assertIn('fuel_level_l', fuel_text)

        # Non-finite, huge integers, control chars and validation errors never
        # leak arbitrary markers or non-JSON values.
        marker_row = {
            'site_id': 'site-a', 'site_name': PASSWORD_MARKER,
            'site_latitude': 10 ** 2000, 'site_longitude': 1,
        }
        marker_result = piv.validate_import_rows(
            [marker_row, {'site_id': 'site-b', 'site_name': 'Beta',
                          'site_latitude': float('inf'), 'site_longitude': 1}],
            kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(marker_result)
        self.assertNotIn(PASSWORD_MARKER, json.dumps(marker_result))
        json.dumps(marker_result, allow_nan=False)

    def test_in_file_duplicates_and_existing_tenant_scoped_duplicates(self):
        corridor = piv.validate_import_csv(corridor_csv([
            ['corr-a', 'North Haul', 'open', 'seg-1', 'open', 'low',
             '-21.1', '119.2', '2024-01-01T08:00:00+08:00'],  # line 2
            ['corr-b', 'South Haul', 'restricted', 'seg-2', '', '',
             '', '', ''],  # line 3
            ['corr-a', 'North Haul duplicate', 'closed', 'seg-1', '',
             '', '', '', '2024-01-01T00:00:00Z'],  # line 4
        ]), kind='corridor', tenant_id=TENANT_A)
        self.assert_invalid_result(corridor)
        self.assertEqual(corridor['valid_row_count'], 2)
        self.assertEqual(corridor['duplicate_count'], 1)
        self.assertEqual(corridor['duplicates'], [{
            'line': 4, 'duplicate_of_line': 2, 'existing': False,
            'identity': 'corridor_id+segment_id+effective_at',
        }])
        self.assertEqual(corridor['errors'][0]['line'], 4)
        self.assertIn('first at line 2', corridor['errors'][0]['errors'][0])
        self.assertEqual([row['corridor_id'] for row in corridor['valid_rows']],
                         ['corr-a', 'corr-b'])

        # Site: same-tenant existing record is duplicate; foreign/missing
        # tenant existing records are ignored, never exposed or counted.
        site = piv.validate_import_rows([
            {'site_id': 'site-a', 'site_name': 'Alpha'},  # line 2
            {'site_id': 'site-b', 'site_name': 'Beta'},  # line 3
            {'site_id': 'site-a', 'site_name': 'Alpha again'},  # line 4
        ], kind='site', tenant_id=TENANT_A, existing_records=[
            {'tenant_id': TENANT_A, 'site_id': 'site-b'},
            {'tenant_id': TENANT_B, 'site_id': 'site-a'},
            {'site_id': 'site-c'},
            'not-an-object',
        ])
        self.assert_invalid_result(site)
        self.assertEqual(site['valid_row_count'], 1)
        self.assertEqual(site['valid_rows'][0]['site_id'], 'site-a')
        self.assertEqual(site['duplicate_count'], 2)
        self.assertEqual([item['line'] for item in site['duplicates']], [3, 4])
        existing_dup, in_file_dup = site['duplicates']
        self.assertEqual((existing_dup['existing'],
                          existing_dup['duplicate_of_line']), (True, None))
        self.assertEqual((in_file_dup['existing'],
                          in_file_dup['duplicate_of_line']), (False, 2))
        self.assertEqual(existing_dup['identity'], 'site_id')
        self.assertEqual({item['line'] for item in site['errors']}, {3, 4})
        self.assertNotIn(TENANT_B, json.dumps(site))

        # Existing-record generator is consumed once and own tenant row flags
        # the fuel duplicate even when measured_at uses a different timezone.
        fuel_existing = (
            row for row in [
                {'tenant_id': TENANT_A, 'site_id': 'fuel-b',
                 'measured_at': '2024-01-01T00:00:00Z'},
                {'tenant_id': TENANT_B, 'site_id': 'fuel-a',
                 'measured_at': '2024-01-01T00:00:00Z'},
            ]
        )
        fuel = piv.validate_import_csv(fuel_csv([
            ['fuel-a', '2024-01-01T08:00:00+08:00', '500000', '185000',
             '4200', '50000', '', '', ''],
            ['fuel-b', '2024-01-01T00:00:00Z', '500000', '185000',
             '4200', '50000', '', '', ''],
        ]), kind='fuel', tenant_id=TENANT_A,
            existing_records=fuel_existing)
        self.assert_invalid_result(fuel)
        self.assertEqual(fuel['valid_row_count'], 1)
        self.assertEqual(fuel['valid_rows'][0]['site_id'], 'fuel-a')
        self.assertEqual(fuel['duplicate_count'], 1)
        self.assertEqual(fuel['duplicates'][0]['line'], 3)
        self.assertTrue(fuel['duplicates'][0]['existing'])
        self.assertEqual(fuel['duplicates'][0]['identity'],
                         'site_id+measured_at')
        self.assertNotIn(TENANT_B, json.dumps(fuel))

        # Same-tenant separate existing works under a different tenant id.
        other = piv.validate_import_rows([
            {'site_id': 'site-b', 'site_name': 'Beta'},
        ], kind='site', tenant_id=TENANT_B,
            existing_records=[{'tenant_id': TENANT_A, 'site_id': 'site-b'}])
        self.assertTrue(other['commit_ready'])
        self.assertEqual(other['tenant_id'], TENANT_B)

        self.assert_invalid_result(piv.validate_import_rows([], kind='site', tenant_id=TENANT_A))
        with self.assertRaises(piv.ImportValidationError):
            piv.validate_import_rows(
                [], kind='site', tenant_id=TENANT_A,
                existing_records='not-an-iterable-of-records')

    def test_hard_size_and_row_caps_lower_overrides_and_boundaries(self):
        self.assertEqual(piv.MAX_IMPORT_BYTES, 1_000_000)
        self.assertEqual(piv.MAX_IMPORT_ROWS, 500)
        self.assertEqual(piv.SUPPORTED_KINDS, ('corridor', 'site', 'fuel'))
        self.assertEqual(piv.SCHEMAS['site']['identity'], 'site_id')
        self.assertEqual(piv.SCHEMAS['corridor']['identity'],
                         'corridor_id+segment_id+effective_at')
        self.assertEqual(piv.SCHEMAS['fuel']['identity'],
                         'site_id+measured_at')

        two_rows = csv_text(['site_id', 'site_name'], [
            ['site-a', 'Alpha'], ['site-b', 'Beta'],
        ])
        exact_cap = piv.validate_import_csv(
            two_rows, kind='site', tenant_id=TENANT_A, max_rows=2)
        self.assertTrue(exact_cap['commit_ready'])
        self.assertEqual(exact_cap['limits']['max_rows'], 2)
        over_cap = piv.validate_import_csv(
            two_rows, kind='site', tenant_id=TENANT_A, max_rows=1)
        self.assert_invalid_result(over_cap)
        self.assertEqual(over_cap['row_count'], 2)
        self.assertEqual(over_cap['valid_row_count'], 1)
        self.assertEqual(over_cap['errors'][0]['line'], 3)
        self.assertIn('more than 1 rows', over_cap['errors'][0]['errors'][0])

        many_rows = csv_text(
            ['site_id', 'site_name'],
            [[f'site-{i}', f'Site {i}'] for i in range(501)])
        hard_row_cap = piv.validate_import_csv(
            many_rows, kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(hard_row_cap)
        self.assertEqual(hard_row_cap['row_count'], 501)
        self.assertEqual(hard_row_cap['valid_row_count'], 500)
        self.assertEqual(hard_row_cap['errors'][0]['line'], 502)
        self.assertIn('more than 500 rows',
                      hard_row_cap['errors'][0]['errors'][0])

        payload_bytes = len(two_rows.encode('utf-8'))
        byte_exact = piv.validate_import_csv(
            two_rows, kind='site', tenant_id=TENANT_A, max_bytes=payload_bytes)
        self.assertTrue(byte_exact['commit_ready'])
        self.assertEqual(byte_exact['file_bytes'], payload_bytes)
        byte_over = piv.validate_import_csv(
            two_rows, kind='site', tenant_id=TENANT_A, max_bytes=payload_bytes - 1)
        self.assert_invalid_result(byte_over)
        self.assertEqual(byte_over['errors'][0]['line'], 0)
        self.assertIn('file is larger than', byte_over['errors'][0]['errors'][0])
        self.assertEqual(byte_over['valid_rows'], [])
        self.assertEqual(byte_over['file_bytes'], payload_bytes)
        huge = 'x' * (piv.MAX_IMPORT_BYTES + 1)
        hard_byte_cap = piv.validate_import_csv(
            huge, kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(hard_byte_cap)
        self.assertEqual(hard_byte_cap['errors'][0]['line'], 0)
        self.assertEqual(hard_byte_cap['file_bytes'], len(huge))
        bad_utf8 = piv.validate_import_csv(
            b'\xff\xfe', kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(bad_utf8)
        self.assertEqual(bad_utf8['errors'][0]['errors'],
                         ['file must be valid UTF-8 text'])

        # Rows-mode cap is enforced by the same hard limit and byte estimate.
        row_cap = piv.validate_import_rows([
            {'site_id': 'site-a', 'site_name': 'Alpha'},
            {'site_id': 'site-b', 'site_name': 'Beta'},
        ], kind='site', tenant_id=TENANT_A, max_rows=1)
        self.assert_invalid_result(row_cap)
        self.assertEqual(row_cap['errors'][0]['line'], 3)
        row_byte_cap = piv.validate_import_rows([
            {'site_id': 'site-a', 'site_name': 'A' * 200},
        ], kind='site', tenant_id=TENANT_A, max_bytes=10)
        self.assert_invalid_result(row_byte_cap)
        self.assertEqual(row_byte_cap['errors'][0]['line'], 0)

        for bad_caps in (
            {'max_bytes': 0}, {'max_bytes': -1}, {'max_bytes': True},
            {'max_bytes': piv.MAX_IMPORT_BYTES + 1},
            {'max_rows': 0}, {'max_rows': -1}, {'max_rows': True},
            {'max_rows': piv.MAX_IMPORT_ROWS + 1},
        ):
            with self.subTest(bad_caps=bad_caps):
                with self.assertRaises(piv.ImportValidationError) as caught:
                    piv.validate_import_csv(
                        site_csv(), kind='site', tenant_id=TENANT_A,
                        **bad_caps)
                self.assertEqual(caught.exception.status, 422)
                self.assertNotIn(EMAIL_MARKER, str(caught.exception))

    def test_tenant_scope_is_required_and_file_cannot_select_tenant(self):
        for bad_tenant in (None, '', ' ten', 'ten ', 'ten a', 'ten\x00',
                           'a' * 201, 123, ['ten']):
            with self.subTest(bad_tenant=bad_tenant):
                with self.assertRaises(piv.ImportScopeError) as caught:
                    piv.validate_import_csv(
                        site_csv(), kind='site', tenant_id=bad_tenant)
                self.assertEqual(str(caught.exception),
                                 'A valid authenticated tenant_id is required')
                self.assertEqual(caught.exception.status, 403)
        with self.assertRaises(piv.ImportValidationError):
            piv.validate_import_csv(
                site_csv(), kind='unknown', tenant_id=TENANT_A)
        with self.assertRaises(piv.ImportValidationError):
            piv.validate_import_csv(
                site_csv(), kind=None, tenant_id=TENANT_A)

        # CSV header or row field named tenant_id is rejected as unknown and
        # never used to select scope.
        header_override = piv.validate_import_csv(
            'site_id,site_name,tenant_id\nsite-a,Alpha,' + TENANT_B + '\n',
            kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(header_override)
        self.assertEqual(header_override['tenant_id'], TENANT_A)
        self.assertNotIn(TENANT_B, json.dumps(header_override['errors']))
        row_override = piv.validate_import_rows([
            {'site_id': 'site-a', 'site_name': 'Alpha',
             'tenant_id': TENANT_B},
        ], kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(row_override)
        self.assertEqual(row_override['tenant_id'], TENANT_A)
        self.assertEqual(row_override['errors'][0]['errors'],
                         ['unknown field(s)'])

    def test_no_partial_commit_contract_for_mixed_valid_and_invalid_rows(self):
        mixed = piv.validate_import_csv(csv_text(
            ['site_id', 'site_name'], [
                ['site-ok', 'Good Site'],  # line 2 valid
                ['site-bad', ''],  # line 3 invalid
                ['site-ok2', 'Another Good Site'],  # line 4 valid
            ]), kind='site', tenant_id=TENANT_A)
        self.assert_invalid_result(mixed)
        self.assertEqual(mixed['row_count'], 3)
        self.assertEqual(mixed['valid_row_count'], 2)
        self.assertEqual([row['site_id'] for row in mixed['valid_rows']],
                         ['site-ok', 'site-ok2'])
        self.assertEqual(mixed['committable_rows'], [])
        self.assertEqual(len(mixed['errors']), 1)
        self.assertEqual(mixed['errors'][0]['line'], 3)
        self.assertEqual(mixed['errors'][0]['errors'], ['site_name is missing'])
        self.assertEqual(mixed['status'], 'invalid')
        self.assertTrue(mixed['dry_run'])
        self.assertFalse(mixed['commit_performed'])
        self.assertEqual(mixed['writes_performed'], 0)
        self.assertTrue(mixed['no_partial_commit'])

        clean = piv.validate_import_csv(csv_text(
            ['site_id', 'site_name'], [
                ['site-only', 'Only Site'],
            ]), kind='site', tenant_id=TENANT_A)
        self.assertTrue(clean['commit_ready'])
        self.assertEqual(clean['status'], 'valid')
        self.assertEqual(clean['valid_rows'], clean['committable_rows'])
        self.assertEqual(clean['errors'], [])
        self.assertEqual(clean['duplicates'], [])

        # Unknown fields/metadata never sneak into normalized valid rows.
        for kind_result in (clean, mixed):
            for row in kind_result['valid_rows']:
                self.assertNotIn('tenant_id', row)
            self.assertEqual(kind_result['dry_run'], True)
            self.assertTrue(kind_result['no_partial_commit'])


if __name__ == '__main__':
    unittest.main()
