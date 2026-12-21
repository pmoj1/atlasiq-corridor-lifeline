"""A341 deterministic synthetic tests for the import column-mapping registry.

Disposable temp SQLite files, injected deterministic clock/id generator and
synthetic tenant/actor/template/header/row fixtures only. Preview calls use
synthetic in-memory headers/rows and never persist raw data; no actual CSV
files, network/provider/deployment/email calls or real secrets are used.
"""
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_import_validation
from corridor_lifeline.pilot_import_mappings import (
    ImportMappingConflictError,
    ImportMappingCoverageError,
    ImportMappingError,
    ImportMappingNotFoundError,
    ImportMappingPreviewError,
    ImportMappingStorageError,
    ImportMappingValidationError,
    MAX_PREVIEW_COLUMNS,
    MAX_VERSION,
    PilotImportMappingRegistry,
    SUPPORTED_KINDS,
    TEMPLATE_ID_PATTERN,
    TEMPLATE_NAME_PATTERN,
    TEMPLATE_STATUSES,
    TEMPLATES_TABLE,
    check_required_coverage,
)

T0 = 1_800_000_000.0
TENANT_A = 'ten_a341_alpha'
TENANT_B = 'ten_a341_bravo'
TENANT_C = 'ten_a341_charlie'
TEMPLATE_ID_ONE = 'imt_' + '0' * 23 + '1'
SECRET_SENTINEL = 'SYNTHETIC-A341-SECRET-8f13'
TEMPLATE_RE = re.compile(TEMPLATE_ID_PATTERN)
TEMPLATE_KEYS = {
    'template_id', 'tenant_id', 'name', 'kind', 'version', 'status',
    'mapping', 'required_fields', 'coverage_complete', 'created_at',
    'created_by',
}
WRAPPER_KEYS = {'template', 'changed', 'superseded', 'previous_version'}
A313_RESULT_KEYS = {
    'dry_run', 'commit_performed', 'writes_performed', 'no_partial_commit',
    'commit_ready', 'status', 'schema_version', 'kind', 'tenant_id',
    'file_bytes', 'row_count', 'valid_row_count', 'error_count',
    'duplicate_count', 'valid_rows', 'committable_rows', 'errors',
    'duplicates', 'limits',
}
PREVIEW_KEYS = A313_RESULT_KEYS | {
    'preview_only', 'persisted', 'raw_data_persisted', 'template_id',
    'template_name', 'template_version', 'template_status', 'mapping',
    'source_column_count', 'mapped_column_count', 'ignored_column_count',
    'previewed_at',
}
FUEL_MAPPING = {
    'Site': 'site_id',
    'Reading Time': 'measured_at',
    'Capacity L': 'tank_capacity_l',
    'Level L': 'fuel_level_l',
    'Burn LPH': 'burn_lph',
    'Reserve L': 'reserve_l',
}
FUEL_HEADERS = ['Site', 'Reading Time', 'Capacity L', 'Level L', 'Burn LPH',
                'Reserve L', 'Notes']
FUEL_ROW = {
    'Site': 'synthetic-site-1',
    'Reading Time': '2026-12-19T06:00:00+08:00',
    'Capacity L': '500000',
    'Level L': '185000',
    'Burn LPH': '4200',
    'Reserve L': '50000',
    'Notes': 'synthetic raw ignored note marker',
}
SITE_MAPPING = {'Code': 'site_id', 'Name': 'site_name'}


class ImportMappingBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'import_mappings.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id():
            self._sequence += 1
            return 'imt_%024x' % self._sequence

        self.registry = PilotImportMappingRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def set_template(self, name='fuel_standard', *, tenant=TENANT_A,
                     kind='fuel', mapping=FUEL_MAPPING,
                     actor='tenant-admin-actor'):
        return self.registry.set_template(
            tenant, name, kind=kind, mapping=mapping, actor=actor)

    def preview(self, name='fuel_standard', headers=FUEL_HEADERS,
                rows=None, *, tenant=TENANT_A, version=None,
                existing_records=None, max_bytes=None, max_rows=None):
        if rows is None:
            rows = [FUEL_ROW]
        return self.registry.preview_mapping(
            tenant, name, headers, rows, version=version,
            existing_records=existing_records, max_bytes=max_bytes,
            max_rows=max_rows)

    def db_dump(self):
        with sqlite3.connect(self.path) as db:
            tables = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'")]
            rows = {}
            for table in tables:
                rows[table] = db.execute(
                    'SELECT * FROM ' + table).fetchall()
        return tables, json.dumps(rows).lower()


class ImportMappingLifecycleTests(ImportMappingBase):
    def test_template_create_versioning_superseded_noop_and_exact_fields(self):
        created = self.set_template()
        self.assertEqual(set(created), WRAPPER_KEYS)
        self.assertIs(created['changed'], True)
        self.assertIsNone(created['superseded'])
        self.assertIsNone(created['previous_version'])
        template = created['template']
        self.assertEqual(set(template), TEMPLATE_KEYS)
        self.assertRegex(template['template_id'], TEMPLATE_RE)
        self.assertEqual(template['template_id'], TEMPLATE_ID_ONE)
        self.assertEqual(template['tenant_id'], TENANT_A)
        self.assertEqual(template['name'], 'fuel_standard')
        self.assertEqual(template['kind'], 'fuel')
        self.assertEqual(template['version'], 1)
        self.assertEqual(template['status'], 'active')
        self.assertEqual(template['mapping'], FUEL_MAPPING)
        self.assertEqual(
            template['required_fields'],
            list(pilot_import_validation.SCHEMAS['fuel']['required']))
        self.assertIs(template['coverage_complete'], True)
        self.assertEqual(template['created_at'], T0)
        self.assertEqual(template['created_by'], 'tenant-admin-actor')
        for forbidden in ('price', 'currency', 'cost', 'billing', 'customer',
                          'commitment', 'secret', 'password', 'token',
                          'raw_rows', 'rows', 'headers'):
            self.assertNotIn(forbidden, json.dumps(created).lower())
        self.assertEqual(self.registry.get_template(TENANT_A, 'fuel_standard'),
                         template)
        self.assertEqual(
            self.registry.get_template(TENANT_A, 'fuel_standard', version=1),
            template)
        self.assertEqual(self.registry.list_templates(TENANT_A),
                         {'items': [template], 'count': 1})
        self.assertEqual(
            self.registry.list_templates(TENANT_A, kind='fuel')['count'], 1)
        self.assertEqual(
            self.registry.list_templates(TENANT_A, kind='site')['count'], 0)
        self.assertEqual(self.registry.list_versions(TENANT_A, 'fuel_standard'),
                         {'items': [template], 'count': 1})
        self.assertIsNone(self.registry.get_template(TENANT_A, 'missing_template'))
        self.assertEqual(
            self.registry.list_versions(TENANT_A, 'missing_template'),
            {'items': [], 'count': 0})
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'import_mappings.sqlite3'})

        # Identical kind+mapping: idempotent no-op, no version/timestamp churn.
        repeated = self.set_template(actor='different-actor')
        self.assertEqual(set(repeated), WRAPPER_KEYS)
        self.assertIs(repeated['changed'], False)
        self.assertIsNone(repeated['superseded'])
        self.assertIsNone(repeated['previous_version'])
        self.assertEqual(repeated['template'], template)
        self.assertEqual(
            self.registry.list_versions(TENANT_A, 'fuel_standard')['count'], 1)

        self.advance(100)
        mapping_v2 = dict(FUEL_MAPPING)
        mapping_v2.pop('Reading Time')
        mapping_v2['Measured At'] = 'measured_at'
        updated = self.set_template(mapping=mapping_v2,
                                    actor='tenant-admin-updater')
        self.assertIs(updated['changed'], True)
        self.assertEqual(updated['previous_version'], 1)
        template_v2 = updated['template']
        self.assertEqual(template_v2['template_id'], TEMPLATE_ID_ONE)
        self.assertEqual(template_v2['version'], 2)
        self.assertEqual(template_v2['status'], 'active')
        self.assertEqual(template_v2['mapping'], mapping_v2)
        self.assertEqual(template_v2['created_at'], T0 + 100)
        self.assertEqual(template_v2['created_by'], 'tenant-admin-updater')
        superseded_v1 = updated['superseded']
        self.assertEqual(superseded_v1['version'], 1)
        self.assertEqual(superseded_v1['status'], 'superseded')
        self.assertEqual(superseded_v1['mapping'], FUEL_MAPPING)
        self.assertEqual(superseded_v1['created_at'], T0)
        self.assertEqual(superseded_v1['created_by'], 'tenant-admin-actor')
        self.assertEqual(
            self.registry.get_template(TENANT_A, 'fuel_standard'),
            template_v2)
        self.assertEqual(
            self.registry.get_template(TENANT_A, 'fuel_standard', version=1),
            superseded_v1)
        self.assertEqual(
            self.registry.get_template(TENANT_A, 'fuel_standard', version=2),
            template_v2)
        self.assertEqual(self.registry.list_templates(TENANT_A)['count'], 1)
        self.assertEqual(
            self.registry.list_templates(TENANT_A)['items'][0], template_v2)
        versions = self.registry.list_versions(TENANT_A, 'fuel_standard')
        self.assertEqual(versions['count'], 2)
        self.assertEqual([item['version'] for item in versions['items']],
                         [1, 2])
        self.assertEqual([item['status'] for item in versions['items']],
                         ['superseded', 'active'])
        self.assertEqual(
            {item['template_id'] for item in versions['items']},
            {TEMPLATE_ID_ONE})

        self.advance(50)
        mapping_v3 = dict(mapping_v2)
        mapping_v3['Confirmed'] = 'delivery_confirmed'
        updated2 = self.set_template(mapping=mapping_v3,
                                     actor='tenant-admin-v3')
        self.assertIs(updated2['changed'], True)
        self.assertEqual(updated2['previous_version'], 2)
        template_v3 = updated2['template']
        self.assertEqual(template_v3['template_id'], TEMPLATE_ID_ONE)
        self.assertEqual(template_v3['version'], 3)
        self.assertEqual(template_v3['status'], 'active')
        self.assertEqual(template_v3['mapping'], mapping_v3)
        self.assertEqual(template_v3['created_at'], T0 + 150)
        self.assertEqual(template_v3['created_by'], 'tenant-admin-v3')
        self.assertEqual(updated2['superseded']['version'], 2)
        self.assertEqual(updated2['superseded']['status'], 'superseded')
        self.assertEqual(updated2['superseded']['mapping'], mapping_v2)
        versions = self.registry.list_versions(TENANT_A, 'fuel_standard')
        self.assertEqual(versions['count'], 3)
        self.assertEqual([item['version'] for item in versions['items']],
                         [1, 2, 3])
        self.assertEqual([item['status'] for item in versions['items']],
                         ['superseded', 'superseded', 'active'])
        self.assertEqual([item['mapping'] for item in versions['items']],
                         [FUEL_MAPPING, mapping_v2, mapping_v3])
        self.assertEqual(
            [item['created_at'] for item in versions['items']],
            [T0, T0 + 100, T0 + 150])

        repeated_v3 = self.set_template(mapping=mapping_v3, actor='another')
        self.assertIs(repeated_v3['changed'], False)
        self.assertEqual(repeated_v3['template'], template_v3)
        self.assertEqual(
            self.registry.list_versions(TENANT_A, 'fuel_standard')['count'], 3)
        page = self.registry.list_versions(TENANT_A, 'fuel_standard',
                                           limit=1, offset=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['version'], 2)
        self.assertEqual(self.registry.list_versions(
            TENANT_A, 'fuel_standard', offset=10)['count'], 0)
        self.assertEqual(set(TEMPLATE_STATUSES), {'active', 'superseded'})
        self.assertEqual(set(SUPPORTED_KINDS), {'corridor', 'site', 'fuel'})
        self.assertTrue(re.fullmatch(TEMPLATE_NAME_PATTERN, 'fuel_standard'))

    def test_required_coverage_and_conflict_detection_pure_and_save_errors(self):
        corridor_mapping = {
            'CID': 'corridor_id',
            'CName': 'corridor_name',
            'Status': 'road_status',
        }
        coverage = check_required_coverage('corridor', corridor_mapping)
        self.assertEqual(set(coverage), {
            'kind', 'required_fields', 'covered_fields', 'missing_fields',
            'complete'})
        self.assertEqual(coverage['kind'], 'corridor')
        self.assertEqual(
            coverage['required_fields'],
            ['corridor_id', 'corridor_name', 'road_status'])
        self.assertEqual(coverage['covered_fields'],
                         ['corridor_id', 'corridor_name', 'road_status'])
        self.assertEqual(coverage['missing_fields'], [])
        self.assertIs(coverage['complete'], True)
        partial = check_required_coverage('corridor', {'CID': 'corridor_id'})
        self.assertIs(partial['complete'], False)
        self.assertEqual(partial['covered_fields'], ['corridor_id'])
        self.assertEqual(partial['missing_fields'],
                         ['corridor_name', 'road_status'])
        optional = check_required_coverage(
            'site', {'Addr': 'site_address', 'Region': 'site_region'})
        self.assertIs(optional['complete'], False)
        self.assertEqual(optional['missing_fields'], ['site_id', 'site_name'])
        self.assertIs(check_required_coverage('site', SITE_MAPPING)['complete'],
                      True)
        self.assertIs(check_required_coverage('fuel', FUEL_MAPPING)['complete'],
                      True)

        with self.assertRaises(ImportMappingConflictError) as caught:
            check_required_coverage(
                'site', {'A': 'site_id', 'B': 'site_id',
                         'C': 'site_name'})
        self.assertEqual(
            str(caught.exception),
            'mapping conflicts: multiple source columns map to the same '
            'canonical field')
        self.assertNotIn('A', str(caught.exception))
        self.assertNotIn('B', str(caught.exception))
        for bad_mapping, expected in (
                (None, 'mapping must be an object of source columns to '
                       'canonical fields'),
                (['site_id'], 'mapping must be an object of source columns '
                              'to canonical fields'),
                ('site_id', 'mapping must be an object of source columns to '
                            'canonical fields'),
                ({'': 'site_id'}, 'mapping contains an invalid source column'),
                ({' Code': 'site_id'}, 'mapping contains an invalid source column'),
                ({'Code\n': 'site_id'}, 'mapping contains an invalid source column'),
                ({123: 'site_id'}, 'mapping contains an invalid source column'),
                ({'x' * 129: 'site_id'},
                 'mapping contains an invalid source column'),
                ({'Code': 'unknown_field'},
                 'mapping contains an invalid canonical field'),
                ({'Code': 'tenant_id'},
                 'mapping contains an invalid canonical field'),
                ({'Code': SECRET_SENTINEL},
                 'mapping contains an invalid canonical field'),
                ({SECRET_SENTINEL + ' ': 'site_id'},
                 'mapping contains an invalid source column')):
            with self.assertRaises(ImportMappingValidationError) as caught:
                check_required_coverage('site', bad_mapping)
            self.assertEqual(str(caught.exception), expected)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(ImportMappingValidationError) as caught:
            check_required_coverage('unknown', SITE_MAPPING)
        self.assertEqual(str(caught.exception),
                         'kind must be one of: corridor, site, fuel')

        with self.assertRaises(ImportMappingCoverageError) as caught:
            self.set_template('site_missing', kind='site',
                              mapping={'Addr': 'site_address'})
        self.assertEqual(
            str(caught.exception),
            'mapping does not cover required fields: site_id, site_name')
        with self.assertRaises(ImportMappingCoverageError) as caught:
            self.set_template('corridor_missing', kind='corridor',
                              mapping={'CID': 'corridor_id'})
        self.assertEqual(
            str(caught.exception),
            'mapping does not cover required fields: corridor_name, road_status')
        with self.assertRaises(ImportMappingConflictError) as caught:
            self.set_template('site_conflict', kind='site',
                              mapping={'A': 'site_id', 'B': 'site_id',
                                       'N': 'site_name'})
        self.assertEqual(
            str(caught.exception),
            'mapping conflicts: multiple source columns map to the same '
            'canonical field')
        self.assertNotIn(TENANT_A, str(caught.exception))
        with self.assertRaises(ImportMappingValidationError) as caught:
            self.set_template('site_bad_target', kind='site',
                              mapping={'A': 'site_id', 'B': 'site_name',
                                       'C': SECRET_SENTINEL})
        self.assertEqual(str(caught.exception),
                         'mapping contains an invalid canonical field')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(ImportMappingValidationError) as caught:
            self.set_template('site_bad_source', kind='site',
                              mapping={SECRET_SENTINEL + '\n': 'site_id',
                                       'B': 'site_name'})
        self.assertEqual(str(caught.exception),
                         'mapping contains an invalid source column')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(ImportMappingValidationError) as caught:
            self.set_template('site_bad_kind', kind=SECRET_SENTINEL,
                              mapping=SITE_MAPPING)
        self.assertEqual(str(caught.exception),
                         'kind must be one of: corridor, site, fuel')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_templates(TENANT_A),
                         {'items': [], 'count': 0})
        tables, _ = self.db_dump()
        self.assertEqual(tables, [TEMPLATES_TABLE])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + TEMPLATES_TABLE).fetchone()[0], 0)

    def test_preview_mapping_fuel_reuses_a313_validation_and_no_persistence(self):
        created = self.set_template()
        template = created['template']
        before_templates = self.registry.list_templates(TENANT_A)
        before_versions = self.registry.list_versions(TENANT_A, 'fuel_standard')
        preview = self.preview()
        self.assertEqual(set(preview), PREVIEW_KEYS)
        self.assertIs(preview['dry_run'], True)
        self.assertIs(preview['commit_performed'], False)
        self.assertEqual(preview['writes_performed'], 0)
        self.assertIs(preview['no_partial_commit'], True)
        self.assertIs(preview['preview_only'], True)
        self.assertIs(preview['persisted'], False)
        self.assertIs(preview['raw_data_persisted'], False)
        self.assertIs(preview['commit_ready'], True)
        self.assertEqual(preview['status'], 'valid')
        self.assertEqual(preview['kind'], 'fuel')
        self.assertEqual(preview['tenant_id'], TENANT_A)
        self.assertEqual(preview['row_count'], 1)
        self.assertEqual(preview['valid_row_count'], 1)
        self.assertEqual(preview['error_count'], 0)
        self.assertEqual(preview['duplicate_count'], 0)
        self.assertEqual(preview['template_id'], template['template_id'])
        self.assertEqual(preview['template_name'], 'fuel_standard')
        self.assertEqual(preview['template_version'], 1)
        self.assertEqual(preview['template_status'], 'active')
        self.assertEqual(preview['mapping'], FUEL_MAPPING)
        self.assertEqual(preview['source_column_count'], len(FUEL_HEADERS))
        self.assertEqual(preview['mapped_column_count'], len(FUEL_MAPPING))
        self.assertEqual(preview['ignored_column_count'], 1)
        self.assertEqual(preview['previewed_at'], T0)
        self.assertEqual(len(preview['valid_rows']), 1)
        normalized = preview['valid_rows'][0]
        self.assertEqual(normalized['site_id'], 'synthetic-site-1')
        self.assertEqual(normalized['tank_capacity_l'], 500000.0)
        self.assertEqual(normalized['fuel_level_l'], 185000.0)
        self.assertEqual(normalized['burn_lph'], 4200.0)
        self.assertEqual(normalized['reserve_l'], 50000.0)
        self.assertTrue(normalized['measured_at'].startswith(
            '2026-12-19T06:00:00'))
        self.assertIsInstance(normalized.get('runway'), dict)
        self.assertEqual(preview['committable_rows'], preview['valid_rows'])

        # No template/version/raw-row persistence occurred during preview.
        self.assertEqual(self.registry.list_templates(TENANT_A),
                         before_templates)
        self.assertEqual(self.registry.list_versions(TENANT_A, 'fuel_standard'),
                         before_versions)
        tables, raw = self.db_dump()
        self.assertEqual(tables, [TEMPLATES_TABLE])
        self.assertNotIn('synthetic-site-1', raw)
        self.assertNotIn('synthetic raw ignored note marker', raw)
        self.assertNotIn('500000', raw)
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'import_mappings.sqlite3'})

        # Sequence rows aligned to headers produce the same synthetic preview.
        sequence_rows = [[
            'synthetic-site-1', '2026-12-19T06:00:00+08:00', '500000',
            '185000', '4200', '50000', 'ignored extra value',
        ]]
        sequence_preview = self.preview(rows=sequence_rows)
        self.assertEqual(sequence_preview['status'], 'valid')
        self.assertEqual(sequence_preview['valid_rows'][0]['site_id'],
                         'synthetic-site-1')
        self.assertEqual(sequence_preview['ignored_column_count'], 1)
        self.assertIs(sequence_preview['raw_data_persisted'], False)

        # Invalid field values are reported by the reused A313/fuel validator.
        invalid_row = dict(FUEL_ROW)
        invalid_row.pop('Site')
        invalid_preview = self.preview(rows=[invalid_row])
        self.assertEqual(invalid_preview['status'], 'invalid')
        self.assertIs(invalid_preview['commit_ready'], False)
        self.assertEqual(invalid_preview['valid_rows'], [])
        self.assertEqual(invalid_preview['committable_rows'], [])
        self.assertEqual(invalid_preview['errors'][0]['line'], 2)
        self.assertIn('site_id is missing',
                      invalid_preview['errors'][0]['errors'])
        self.assertIs(invalid_preview['preview_only'], True)
        self.assertIs(invalid_preview['persisted'], False)

        # Duplicate rows within the synthetic preview are detected by A313.
        duplicate_preview = self.preview(rows=[FUEL_ROW, dict(FUEL_ROW)])
        self.assertEqual(duplicate_preview['status'], 'invalid')
        self.assertEqual(duplicate_preview['duplicate_count'], 1)
        self.assertEqual(duplicate_preview['duplicates'][0]['line'], 3)
        self.assertEqual(duplicate_preview['duplicates'][0]['duplicate_of_line'], 2)
        self.assertIs(duplicate_preview['duplicates'][0]['existing'], False)
        self.assertEqual(duplicate_preview['committable_rows'], [])
        self.assertEqual(len(duplicate_preview['valid_rows']), 1)

        # Row cap from A313 is reused and valid subset is not committable.
        capped = self.preview(rows=[FUEL_ROW, dict(FUEL_ROW)], max_rows=1)
        self.assertEqual(capped['status'], 'invalid')
        self.assertEqual(capped['valid_row_count'], 1)
        self.assertEqual(capped['committable_rows'], [])
        self.assertIn('more than 1 rows; split the file',
                      capped['errors'][0]['errors'])

        # Versioned preview: default uses active v2; v1 superseded remains
        # previewable only when explicitly requested, with its own source name.
        mapping_v2 = dict(FUEL_MAPPING)
        mapping_v2.pop('Reading Time')
        mapping_v2['Measured At'] = 'measured_at'
        self.advance(10)
        updated = self.set_template(mapping=mapping_v2, actor='updater')
        self.assertEqual(updated['template']['version'], 2)
        v2_headers = ['Site', 'Measured At', 'Capacity L', 'Level L',
                      'Burn LPH', 'Reserve L']
        v2_row = dict(FUEL_ROW)
        v2_row.pop('Reading Time')
        v2_row['Measured At'] = '2026-12-19T06:00:00+08:00'
        v2_preview = self.preview(headers=v2_headers, rows=[v2_row])
        self.assertEqual(v2_preview['status'], 'valid')
        self.assertEqual(v2_preview['template_version'], 2)
        self.assertEqual(v2_preview['template_status'], 'active')
        self.assertEqual(v2_preview['previewed_at'], T0 + 10)
        self.assertEqual(v2_preview['mapping'], mapping_v2)
        v1_preview = self.preview(version=1)
        self.assertEqual(v1_preview['status'], 'valid')
        self.assertEqual(v1_preview['template_version'], 1)
        self.assertEqual(v1_preview['template_status'], 'superseded')
        self.assertEqual(v1_preview['mapping'], FUEL_MAPPING)
        with self.assertRaises(ImportMappingPreviewError) as caught:
            self.preview()
        self.assertEqual(str(caught.exception),
                         'header is missing mapped source columns')
        self.assertNotIn('Measured At', str(caught.exception))
        self.assertNotIn('Reading Time', str(caught.exception))
        self.assertEqual(self.registry.list_versions(
            TENANT_A, 'fuel_standard')['count'], 2)

    def test_preview_site_sequence_rows_duplicates_existing_records_and_errors(self):
        created = self.set_template('site_standard', kind='site',
                                    mapping=SITE_MAPPING)
        headers = ['Code', 'Name', 'Notes']
        rows = [
            ['site-alpha', 'Synthetic Depot Alpha', 'ignored note'],
            ['site-beta', 'Synthetic Depot Beta', 'ignored note'],
        ]
        preview = self.preview('site_standard', headers, rows)
        self.assertEqual(set(preview), PREVIEW_KEYS)
        self.assertEqual(preview['status'], 'valid')
        self.assertIs(preview['commit_ready'], True)
        self.assertEqual(preview['kind'], 'site')
        self.assertEqual(preview['row_count'], 2)
        self.assertEqual(preview['valid_row_count'], 2)
        self.assertEqual(preview['ignored_column_count'], 1)
        self.assertEqual(preview['template_id'],
                         created['template']['template_id'])
        self.assertEqual(preview['mapping'], SITE_MAPPING)
        self.assertEqual(
            [item['site_id'] for item in preview['valid_rows']],
            ['site-alpha', 'site-beta'])
        self.assertEqual(
            [item['site_name'] for item in preview['valid_rows']],
            ['Synthetic Depot Alpha', 'Synthetic Depot Beta'])
        self.assertEqual(preview['previewed_at'], T0)

        # Mapping-keyed rows and sequence rows both work deterministically.
        dict_rows = [{'Code': 'site-alpha', 'Name': 'Synthetic Depot Alpha',
                      'Ignored': 'x'}]
        dict_preview = self.preview('site_standard', ['Code', 'Name'],
                                    dict_rows)
        self.assertEqual(dict_preview['status'], 'valid')
        self.assertEqual(dict_preview['valid_rows'][0]['site_id'],
                         'site-alpha')
        self.assertEqual(dict_preview['ignored_column_count'], 0)
        self.assertEqual(dict_preview['error_count'], 0)
        self.assertEqual(dict_preview['valid_rows'][0]['site_name'],
                         'Synthetic Depot Alpha')

        # Duplicate row detection from A313.
        duplicate = self.preview('site_standard', ['Code', 'Name'], [
            {'Code': 'site-alpha', 'Name': 'Alpha'},
            {'Code': 'site-alpha', 'Name': 'Alpha Again'},
        ])
        self.assertEqual(duplicate['status'], 'invalid')
        self.assertEqual(duplicate['duplicate_count'], 1)
        self.assertEqual(duplicate['duplicates'][0]['identity'], 'site_id')
        self.assertEqual(duplicate['duplicates'][0]['line'], 3)
        self.assertEqual(duplicate['duplicates'][0]['duplicate_of_line'], 2)
        self.assertEqual(duplicate['committable_rows'], [])

        # Existing-record duplicate checks remain tenant-scoped via A313.
        own_duplicate = self.preview(
            'site_standard', ['Code', 'Name'], dict_rows,
            existing_records=[{'tenant_id': TENANT_B, 'site_id': 'site-alpha'},
                              {'tenant_id': TENANT_A, 'site_id': 'site-alpha'}])
        self.assertEqual(own_duplicate['status'], 'invalid')
        self.assertEqual(own_duplicate['duplicate_count'], 1)
        self.assertIs(own_duplicate['duplicates'][0]['existing'], True)
        self.assertEqual(own_duplicate['errors'][0]['line'], 2)
        self.assertIn('duplicate site record already exists for this tenant',
                      own_duplicate['errors'][0]['errors'])
        foreign_only = self.preview(
            'site_standard', ['Code', 'Name'], dict_rows,
            existing_records=[{'tenant_id': TENANT_B, 'site_id': 'site-alpha'}])
        self.assertEqual(foreign_only['status'], 'valid')
        self.assertEqual(foreign_only['duplicate_count'], 0)

        # Structural errors are fixed/fail closed and never mutate templates.
        with self.assertRaises(ImportMappingPreviewError) as caught:
            self.preview('site_standard', ['Code'], dict_rows)
        self.assertEqual(str(caught.exception),
                         'header is missing mapped source columns')
        with self.assertRaises(ImportMappingPreviewError) as caught:
            self.preview('site_standard', ['Code', 'Name'],
                         [['site-alpha']])
        self.assertEqual(str(caught.exception),
                         'row length does not match header')
        for bad_headers in (
                'Code,Name', {'Code': 'Name'}, [], ['Code', 'Code'],
                ['', 'Name'], [' Code', 'Name'], ['Code\n' + SECRET_SENTINEL, 'Name'],
                ['Code', 'x' * 129], [123, 'Name'], None):
            with self.assertRaises(ImportMappingValidationError) as caught:
                self.preview('site_standard', bad_headers, dict_rows)
            self.assertIn(str(caught.exception), (
                'headers must be a list of unique non-empty column names',
                'headers contains too many columns',
                'headers must be a list of unique non-empty column names'))
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        too_many_headers = ['h%d' % index for index in range(
            MAX_PREVIEW_COLUMNS + 1)]
        with self.assertRaises(ImportMappingValidationError) as caught:
            self.preview('site_standard', too_many_headers, [])
        self.assertEqual(str(caught.exception),
                         'headers contains too many columns')
        for bad_rows in ({'Code': 'site-alpha'}, 'row', None, 5):
            with self.assertRaises(ImportMappingValidationError) as caught:
                self.registry.preview_mapping(
                    TENANT_A, 'site_standard', ['Code', 'Name'], bad_rows)
            self.assertEqual(str(caught.exception),
                             'rows must be a list of row objects or value lists')
        with self.assertRaises(ImportMappingValidationError) as caught:
            self.registry.preview_mapping(
                TENANT_A, 'site_standard', ['Code', 'Name'], ['row-string'])
        self.assertEqual(str(caught.exception),
                         'rows must be a list of row objects or value lists')
        with self.assertRaises(ImportMappingValidationError) as caught:
            self.registry.preview_mapping(
                TENANT_A, 'site_standard', ['Code', 'Name'], [123])
        self.assertEqual(str(caught.exception),
                         'rows must be a list of row objects or value lists')
        empty = self.preview('site_standard', ['Code', 'Name'], [])
        self.assertEqual(empty['status'], 'invalid')
        self.assertIs(empty['commit_ready'], False)
        self.assertIs(empty['preview_only'], True)
        self.assertEqual(empty['row_count'], 0)
        self.assertEqual(empty['valid_rows'], [])
        self.assertEqual(empty['errors'][0]['line'], 1)
        with self.assertRaises(ImportMappingNotFoundError) as caught:
            self.preview('missing_site_template', ['Code', 'Name'], dict_rows)
        self.assertEqual(str(caught.exception),
                         'Import mapping template not found')
        self.assertNotIn('missing_site_template', str(caught.exception))
        self.assertNotIn(TENANT_A, str(caught.exception))
        with self.assertRaises(ImportMappingNotFoundError) as caught:
            self.preview('site_standard', ['Code', 'Name'], dict_rows,
                         tenant=TENANT_B)
        self.assertEqual(str(caught.exception),
                         'Import mapping template not found')
        self.assertEqual(
            self.registry.list_versions(TENANT_A, 'site_standard')['count'], 1)
        self.assertIsNone(self.registry.get_template(TENANT_B, 'site_standard'))
        self.assertEqual(self.registry.list_templates(TENANT_B)['count'], 0)
        self.assertEqual(self.registry.list_templates(TENANT_A)['count'], 1)
        _, raw = self.db_dump()
        for marker in ('site-alpha', 'synthetic depot alpha',
                       'ignored note', 'ignored extra value'):
            self.assertNotIn(marker, raw)

    def test_tenant_isolation_templates_versions_preview_and_same_ids(self):
        fuel_mapping = dict(FUEL_MAPPING)
        site_mapping = dict(SITE_MAPPING)
        policy_a = self.set_template(
            'shared_standard', tenant=TENANT_A, kind='fuel',
            mapping=fuel_mapping, actor='a-actor')['template']
        policy_b = self.set_template(
            'shared_standard', tenant=TENANT_B, kind='site',
            mapping=site_mapping, actor='b-actor')['template']
        self.assertNotEqual(policy_a['template_id'], policy_b['template_id'])
        self.assertEqual(self.registry.get_template(TENANT_A, 'shared_standard'),
                         policy_a)
        self.assertEqual(self.registry.get_template(TENANT_B, 'shared_standard'),
                         policy_b)
        self.assertEqual(
            [item['name'] for item in self.registry.list_templates(
                TENANT_A)['items']], ['shared_standard'])
        self.assertEqual(
            [item['name'] for item in self.registry.list_templates(
                TENANT_B)['items']], ['shared_standard'])
        self.assertEqual(self.registry.list_templates(TENANT_B)['items'][0],
                         policy_b)
        preview_a = self.preview('shared_standard', FUEL_HEADERS, [FUEL_ROW],
                                 tenant=TENANT_A)
        self.assertEqual(preview_a['status'], 'valid')
        self.assertEqual(preview_a['kind'], 'fuel')
        self.assertEqual(preview_a['tenant_id'], TENANT_A)
        site_headers = ['Code', 'Name']
        site_row = [{'Code': 'site-alpha', 'Name': 'Synthetic Depot Alpha'}]
        preview_b = self.preview('shared_standard', site_headers, site_row,
                                 tenant=TENANT_B)
        self.assertEqual(preview_b['status'], 'valid')
        self.assertEqual(preview_b['kind'], 'site')
        self.assertEqual(preview_b['tenant_id'], TENANT_B)
        self.assertEqual(preview_b['template_id'], policy_b['template_id'])

        # Updating A versions only A; B stays version 1 active and unchanged.
        fuel_mapping_v2 = dict(fuel_mapping)
        fuel_mapping_v2.pop('Reading Time')
        fuel_mapping_v2['Measured At'] = 'measured_at'
        updated_a = self.set_template(
            'shared_standard', tenant=TENANT_A, kind='fuel',
            mapping=fuel_mapping_v2, actor='a-updater')
        self.assertIs(updated_a['changed'], True)
        self.assertEqual(updated_a['template']['version'], 2)
        self.assertEqual(updated_a['template']['template_id'],
                         policy_a['template_id'])
        self.assertEqual(self.registry.get_template(TENANT_B, 'shared_standard'),
                         policy_b)
        self.assertEqual(
            self.registry.list_versions(TENANT_B, 'shared_standard'),
            {'items': [policy_b], 'count': 1})
        self.assertEqual(
            self.registry.list_versions(TENANT_A, 'shared_standard')['count'], 2)
        self.assertEqual(self.registry.list_templates(TENANT_B, kind='site'),
                         {'items': [policy_b], 'count': 1})
        self.assertEqual(self.registry.list_templates(TENANT_B, kind='fuel'),
                         {'items': [], 'count': 0})
        self.assertEqual(preview_b['template_version'], 1)
        self.assertEqual(
            self.registry.list_versions(TENANT_A, 'shared_standard')['items'][0]
            ['status'], 'superseded')

        # A-only template name is invisible/missing for B; B can reuse the
        # same name independently with its own kind/mapping/version history.
        only_a = self.set_template(
            'only_a_template', tenant=TENANT_A, kind='site',
            mapping=site_mapping, actor='a-actor')['template']
        self.assertIsNone(self.registry.get_template(TENANT_B, 'only_a_template'))
        with self.assertRaises(ImportMappingNotFoundError) as caught:
            self.preview('only_a_template', site_headers, site_row,
                         tenant=TENANT_B)
        self.assertEqual(str(caught.exception),
                         'Import mapping template not found')
        self.assertNotIn('only_a_template', str(caught.exception))
        self.assertNotIn(TENANT_A, str(caught.exception))
        self.assertNotIn(TENANT_B, str(caught.exception))
        only_b = self.set_template(
            'only_a_template', tenant=TENANT_B, kind='fuel',
            mapping=fuel_mapping, actor='b-actor')['template']
        self.assertNotEqual(only_a['template_id'], only_b['template_id'])
        self.assertEqual(self.registry.get_template(TENANT_A, 'only_a_template'),
                         only_a)
        self.assertEqual(self.registry.get_template(TENANT_B, 'only_a_template'),
                         only_b)
        self.assertEqual(
            sorted(item['name'] for item in self.registry.list_templates(
                TENANT_A)['items']), ['only_a_template', 'shared_standard'])
        self.assertEqual(
            sorted(item['name'] for item in self.registry.list_templates(
                TENANT_B)['items']), ['only_a_template', 'shared_standard'])
        self.assertEqual(self.registry.list_templates(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_templates(TENANT_C, kind='fuel'),
                         {'items': [], 'count': 0})

        # Same generated template_id may exist independently per tenant.
        fixed_id = 'imt_' + 'c' * 24
        shared = PilotImportMappingRegistry(
            self.path, now=lambda: self.clock[0], id_generator=lambda: fixed_id)
        self.addCleanup(shared.close)
        shared_a = shared.set_template(
            TENANT_A, 'fixed_id_template', kind='site',
            mapping=site_mapping, actor='shared-a-actor')
        shared_b = shared.set_template(
            TENANT_B, 'fixed_id_template', kind='fuel',
            mapping=fuel_mapping, actor='shared-b-actor')
        self.assertEqual(shared_a['template']['template_id'], fixed_id)
        self.assertEqual(shared_b['template']['template_id'], fixed_id)
        shared.set_template(
            TENANT_A, 'fixed_id_template', kind='site',
            mapping={'Code': 'site_id', 'Name': 'site_name',
                     'Region': 'site_region'},
            actor='shared-a-updater')
        self.assertEqual(
            shared.get_template(TENANT_A, 'fixed_id_template')['version'], 2)
        self.assertEqual(
            shared.get_template(TENANT_A, 'fixed_id_template')['kind'], 'site')
        self.assertEqual(
            shared.get_template(TENANT_B, 'fixed_id_template')['version'], 1)
        self.assertEqual(
            shared.get_template(TENANT_B, 'fixed_id_template')['kind'], 'fuel')
        self.assertEqual(
            shared.get_template(TENANT_B, 'fixed_id_template'),
            shared_b['template'])
        self.assertEqual(
            [item['status'] for item in shared.list_versions(
                TENANT_A, 'fixed_id_template')['items']],
            ['superseded', 'active'])
        self.assertEqual(
            [item['status'] for item in shared.list_versions(
                TENANT_B, 'fixed_id_template')['items']],
            ['active'])
        self.assertEqual(shared.get_template(TENANT_A, 'shared_standard'),
                         updated_a['template'])
        self.assertEqual(shared.get_template(TENANT_B, 'shared_standard'),
                         policy_b)


class ImportMappingValidationAndDurabilityTests(ImportMappingBase):
    def test_validation_clear_errors_secret_free_no_secret_storage_and_unknown_kwargs(self):
        bad_tenants = (
            None, '', 123, 'bad tenant ' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * 201, 'bad\t' + SECRET_SENTINEL)
        for bad in bad_tenants:
            with self.assertRaises(ImportMappingValidationError) as caught:
                self.registry.set_template(
                    bad, 'fuel_standard', kind='fuel', mapping=FUEL_MAPPING,
                    actor='actor')
            self.assertEqual(str(caught.exception), 'tenant_id is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_names = (
            None, '', 123, 'Fuel Standard', 'fuel standard',
            'fuel\n' + SECRET_SENTINEL, SECRET_SENTINEL, 'x' * 65, '1fuel')
        for bad in bad_names:
            with self.assertRaises(ImportMappingValidationError) as caught:
                self.registry.set_template(
                    TENANT_A, bad, kind='fuel', mapping=FUEL_MAPPING,
                    actor='actor')
            self.assertEqual(str(caught.exception), 'name is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ('', '   ', 123, 'bad\n' + SECRET_SENTINEL,
                    'y' * 255, SECRET_SENTINEL + ' '):
            with self.assertRaises(ImportMappingValidationError) as caught:
                self.registry.set_template(
                    TENANT_A, 'fuel_standard', kind='fuel', mapping=FUEL_MAPPING,
                    actor=bad)
            self.assertEqual(str(caught.exception), 'actor is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in (None, 'yaml', True, 1, SECRET_SENTINEL):
            with self.assertRaises(ImportMappingValidationError) as caught:
                self.registry.set_template(
                    TENANT_A, 'fuel_standard', kind=bad, mapping=FUEL_MAPPING,
                    actor='actor')
            self.assertEqual(str(caught.exception),
                             'kind must be one of: corridor, site, fuel')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ('mapping-string', ['site_id'], 5, None):
            with self.assertRaises(ImportMappingValidationError) as caught:
                self.set_template('bad_mapping', kind='site', mapping=bad)
            self.assertEqual(
                str(caught.exception),
                'mapping must be an object of source columns to canonical fields')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_templates(TENANT_A),
                         {'items': [], 'count': 0})

        created = self.set_template()
        valid_template = created['template']
        for bad_tenant in bad_tenants:
            for operation in (
                    lambda: self.registry.get_template(bad_tenant, 'fuel_standard'),
                    lambda: self.registry.list_templates(bad_tenant),
                    lambda: self.registry.list_versions(bad_tenant, 'fuel_standard'),
                    lambda: self.preview('fuel_standard', tenant=bad_tenant)):
                with self.assertRaises(ImportMappingValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception), 'tenant_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_name in bad_names:
            for operation in (
                    lambda: self.registry.get_template(TENANT_A, bad_name),
                    lambda: self.registry.list_versions(TENANT_A, bad_name),
                    lambda: self.preview(bad_name)):
                with self.assertRaises(ImportMappingValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception), 'name is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_versions = (0, -1, True, False, 1.5, '1', MAX_VERSION + 1, None)
        for bad_version in bad_versions:
            if bad_version is None:
                continue
            for operation in (
                    lambda: self.registry.get_template(
                        TENANT_A, 'fuel_standard', version=bad_version),
                    lambda: self.preview('fuel_standard', version=bad_version)):
                with self.assertRaises(ImportMappingValidationError) as caught:
                    operation()
                self.assertEqual(
                    str(caught.exception),
                    'version must be an integer from 1 to %d' % MAX_VERSION)
        for bad_kind in ('yaml', True, 1, SECRET_SENTINEL):
            with self.assertRaises(ImportMappingValidationError) as caught:
                self.registry.list_templates(TENANT_A, kind=bad_kind)
            self.assertEqual(str(caught.exception),
                             'kind must be one of: corridor, site, fuel')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ({'limit': 0}, {'limit': 501}, {'limit': True},
                    {'limit': '1'}, {'offset': -1}, {'offset': 100001},
                    {'offset': False}):
            with self.assertRaises(ImportMappingValidationError) as caught:
                self.registry.list_templates(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            with self.assertRaises(ImportMappingValidationError) as caught:
                self.registry.list_versions(TENANT_A, 'fuel_standard', **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        with self.assertRaises(TypeError):
            self.registry.set_template(
                TENANT_A, 'fuel_standard', kind='fuel', mapping=FUEL_MAPPING,
                actor='actor', secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.get_template(
                TENANT_A, 'fuel_standard', secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_templates(TENANT_A, secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_versions(
                TENANT_A, 'fuel_standard', secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.preview_mapping(
                TENANT_A, 'fuel_standard', FUEL_HEADERS, [FUEL_ROW],
                secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            check_required_coverage('fuel', FUEL_MAPPING,
                                    secret=SECRET_SENTINEL)
        self.assertEqual(self.registry.get_template(TENANT_A, 'fuel_standard'),
                         valid_template)
        self.assertEqual(
            self.registry.list_versions(TENANT_A, 'fuel_standard')['count'], 1)

        tables, raw = self.db_dump()
        self.assertEqual(tables, [TEMPLATES_TABLE])
        with sqlite3.connect(self.path) as db:
            columns = [row[1] for row in db.execute(
                'PRAGMA table_info(' + TEMPLATES_TABLE + ')')]
        forbidden_terms = (
            'secret', 'password', 'token', 'cookie', 'credential', 'api_key',
            'apikey', 'price', 'currency', 'cost', 'billing', 'commitment',
            'customer', 'tier', 'raw_row', 'raw_data', 'headers')
        for forbidden in forbidden_terms:
            self.assertFalse(any(forbidden in column.lower()
                                 for column in columns))
            self.assertNotIn(forbidden, raw)
        self.assertNotIn(SECRET_SENTINEL.lower(), raw)
        self.assertNotIn('synthetic-site-1', raw)

    def test_bad_clock_id_generator_duplicate_closed_memory_and_storage(self):
        with self.assertRaises(ImportMappingValidationError) as caught:
            PilotImportMappingRegistry(self.path, now='not-callable')
        self.assertEqual(str(caught.exception), 'now must be callable')
        with self.assertRaises(ImportMappingValidationError) as caught:
            PilotImportMappingRegistry(self.path, id_generator='not-callable')
        self.assertEqual(str(caught.exception),
                         'id_generator must be callable')

        for bad_now in (None, True, '0', float('inf'), float('nan')):
            store = PilotImportMappingRegistry(
                self.path, now=lambda value=bad_now: value)
            self.addCleanup(store.close)
            for operation in (
                    lambda: store.set_template(
                        TENANT_A, 'fuel_standard', kind='fuel',
                        mapping=FUEL_MAPPING, actor='actor'),
                    lambda: store.preview_mapping(
                        TENANT_A, 'fuel_standard', FUEL_HEADERS, [FUEL_ROW])):
                with self.assertRaises(ImportMappingError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'Import mapping clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_clock():
            raise RuntimeError(SECRET_SENTINEL)

        raising_store = PilotImportMappingRegistry(self.path, now=raising_clock)
        self.addCleanup(raising_store.close)
        for operation in (
                lambda: raising_store.set_template(
                    TENANT_A, 'fuel_standard', kind='fuel',
                    mapping=FUEL_MAPPING, actor='actor'),
                lambda: raising_store.preview_mapping(
                    TENANT_A, 'fuel_standard', FUEL_HEADERS, [FUEL_ROW])):
            with self.assertRaises(ImportMappingError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Import mapping clock is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_templates(TENANT_A)['count'], 0)

        bad_generators = (
            lambda: SECRET_SENTINEL,
            lambda: 123,
            lambda: 'imt_short',
            lambda: 'IMT_' + 'a' * 24,
            lambda: 'imt_' + 'g' * 24,
            lambda: 'imt_' + 'a' * 23,
        )
        for generator in bad_generators:
            store = PilotImportMappingRegistry(
                self.path, now=lambda: T0, id_generator=generator)
            self.addCleanup(store.close)
            with self.assertRaises(ImportMappingError) as caught:
                store.set_template(
                    TENANT_A, 'fuel_standard', kind='fuel',
                    mapping=FUEL_MAPPING, actor='actor')
            self.assertEqual(str(caught.exception),
                             'Import mapping id generator is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_generator():
            raise RuntimeError(SECRET_SENTINEL)

        raising_gen_store = PilotImportMappingRegistry(
            self.path, now=lambda: T0, id_generator=raising_generator)
        self.addCleanup(raising_gen_store.close)
        with self.assertRaises(ImportMappingError) as caught:
            raising_gen_store.set_template(
                TENANT_A, 'fuel_standard', kind='fuel', mapping=FUEL_MAPPING,
                actor='actor')
        self.assertEqual(str(caught.exception),
                         'Import mapping id generator is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        duplicate_path = self.root / 'duplicate.sqlite3'
        duplicate = PilotImportMappingRegistry(
            duplicate_path, now=lambda: self.clock[0],
            id_generator=lambda: 'imt_' + 'a' * 24)
        self.addCleanup(duplicate.close)
        first = duplicate.set_template(
            TENANT_A, 'first_template', kind='site', mapping=SITE_MAPPING,
            actor='actor')
        self.assertEqual(first['template']['template_id'], 'imt_' + 'a' * 24)
        with self.assertRaises(ImportMappingStorageError) as caught:
            duplicate.set_template(
                TENANT_A, 'second_template', kind='site', mapping=SITE_MAPPING,
                actor='actor')
        self.assertEqual(str(caught.exception),
                         'Could not allocate import mapping template id')
        self.assertEqual(duplicate.list_templates(TENANT_A)['count'], 1)
        self.assertEqual(
            duplicate.list_versions(TENANT_A, 'first_template')['count'], 1)
        updated = duplicate.set_template(
            TENANT_A, 'first_template', kind='site',
            mapping={'Code': 'site_id', 'Name': 'site_name',
                     'Addr': 'site_address'},
            actor='updater')
        self.assertIs(updated['changed'], True)
        self.assertEqual(updated['template']['template_id'],
                         'imt_' + 'a' * 24)
        self.assertEqual(updated['template']['version'], 2)
        self.assertEqual(
            duplicate.list_versions(TENANT_A, 'first_template')['count'], 2)
        self.assertIsNone(duplicate.get_template(TENANT_A, 'second_template'))

        closed = PilotImportMappingRegistry(
            self.root / 'closed.sqlite3', now=lambda: self.clock[0])
        closed.close()
        for operation in (
                lambda: closed.list_templates(TENANT_A),
                lambda: closed.list_versions(TENANT_A, 'first_template'),
                lambda: closed.get_template(TENANT_A, 'first_template'),
                lambda: closed.set_template(
                    TENANT_A, 'first_template', kind='site',
                    mapping=SITE_MAPPING, actor='actor'),
                lambda: closed.preview_mapping(
                    TENANT_A, 'first_template', ['Code', 'Name'],
                    [['site-alpha', 'Alpha']])):
            with self.assertRaises(ImportMappingStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Import mapping storage unavailable')

        with PilotImportMappingRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda: 'imt_' + 'b' * 24) as memory_store:
            stored = memory_store.set_template(
                TENANT_A, 'memory_template', kind='site', mapping=SITE_MAPPING,
                actor='memory-actor')
            self.assertEqual(stored['template']['template_id'],
                             'imt_' + 'b' * 24)
            self.assertEqual(
                memory_store.get_template(TENANT_A, 'memory_template'),
                stored['template'])
            memory_preview = memory_store.preview_mapping(
                TENANT_A, 'memory_template', ['Code', 'Name'],
                [['site-alpha', 'Synthetic Depot Alpha']])
            self.assertEqual(memory_preview['status'], 'valid')
            self.assertIs(memory_preview['persisted'], False)
            self.assertEqual(
                memory_store.list_versions(TENANT_A, 'memory_template')['count'], 1)
        with self.assertRaises(ImportMappingStorageError):
            memory_store.list_templates(TENANT_A)

    def test_persistence_reopen_permissions_immutability_triggers_and_restart_isolation(self):
        mapping_v2 = dict(FUEL_MAPPING)
        mapping_v2.pop('Reading Time')
        mapping_v2['Measured At'] = 'measured_at'
        created_a = self.set_template(
            'fuel_standard', tenant=TENANT_A, kind='fuel',
            mapping=FUEL_MAPPING, actor='a-actor')
        updated_a = self.set_template(
            'fuel_standard', tenant=TENANT_A, kind='fuel',
            mapping=mapping_v2, actor='a-updater')
        created_b = self.set_template(
            'site_standard', tenant=TENANT_B, kind='site',
            mapping=SITE_MAPPING, actor='b-actor')
        versions_a = self.registry.list_versions(TENANT_A, 'fuel_standard')
        versions_b = self.registry.list_versions(TENANT_B, 'site_standard')
        self.assertEqual(versions_a['count'], 2)
        self.assertEqual(versions_b['count'], 1)
        self.registry.close()

        self.advance(120)
        reopened = PilotImportMappingRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=lambda: 'imt_' + 'b' * 24)
        self.addCleanup(reopened.close)
        self.assertEqual(
            reopened.get_template(TENANT_A, 'fuel_standard'),
            updated_a['template'])
        self.assertEqual(
            reopened.get_template(TENANT_A, 'fuel_standard', version=1),
            updated_a['superseded'])
        self.assertEqual(
            reopened.get_template(TENANT_B, 'site_standard'),
            created_b['template'])
        self.assertEqual(
            reopened.list_versions(TENANT_A, 'fuel_standard'), versions_a)
        self.assertEqual(
            reopened.list_versions(TENANT_B, 'site_standard'), versions_b)
        self.assertEqual(
            reopened.list_templates(TENANT_A)['items'], [updated_a['template']])
        self.assertEqual(
            reopened.list_templates(TENANT_B)['items'], [created_b['template']])
        self.assertEqual(reopened.list_templates(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(
            reopened.list_versions(TENANT_C, 'fuel_standard'),
            {'items': [], 'count': 0})
        self.assertIsNone(reopened.get_template(TENANT_B, 'fuel_standard'))

        v2_headers = ['Site', 'Measured At', 'Capacity L', 'Level L',
                      'Burn LPH', 'Reserve L']
        v2_row = dict(FUEL_ROW)
        v2_row.pop('Reading Time')
        v2_row['Measured At'] = '2026-12-19T06:00:00+08:00'
        preview = reopened.preview_mapping(
            TENANT_A, 'fuel_standard', v2_headers, [v2_row])
        self.assertEqual(preview['status'], 'valid')
        self.assertEqual(preview['template_version'], 2)
        self.assertEqual(preview['template_status'], 'active')
        self.assertEqual(preview['previewed_at'], T0 + 120)
        self.assertEqual(preview['tenant_id'], TENANT_A)
        v1_preview = reopened.preview_mapping(
            TENANT_A, 'fuel_standard', FUEL_HEADERS, [FUEL_ROW], version=1)
        self.assertEqual(v1_preview['status'], 'valid')
        self.assertEqual(v1_preview['template_version'], 1)
        self.assertEqual(v1_preview['template_status'], 'superseded')

        fresh = reopened.set_template(
            TENANT_A, 'fresh_template', kind='site', mapping=SITE_MAPPING,
            actor='fresh-actor')
        self.assertEqual(fresh['template']['template_id'], 'imt_' + 'b' * 24)
        self.assertEqual(fresh['template']['version'], 1)
        self.assertEqual(reopened.list_templates(TENANT_A)['count'], 2)
        self.assertEqual(
            reopened.list_templates(TENANT_B)['count'], 1)
        self.assertEqual(
            reopened.list_versions(TENANT_A, 'fuel_standard'), versions_a)
        self.assertEqual(
            reopened.list_versions(TENANT_B, 'site_standard'), versions_b)
        self.assertEqual(
            reopened.get_template(TENANT_A, 'fuel_standard'),
            updated_a['template'])
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode) & 0o077, 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode) & 0o077, 0)

        before_versions = reopened.list_versions(TENANT_A, 'fuel_standard')
        with sqlite3.connect(self.path) as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + TEMPLATES_TABLE)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    "UPDATE " + TEMPLATES_TABLE +
                    " SET mapping_json='{}' WHERE tenant_id=? AND name=?"
                    " AND version=2", (TENANT_A, 'fuel_standard'))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    "UPDATE " + TEMPLATES_TABLE +
                    " SET status='active' WHERE tenant_id=? AND name=?"
                    " AND version=1", (TENANT_A, 'fuel_standard'))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    "UPDATE " + TEMPLATES_TABLE +
                    " SET created_by='tamper' WHERE tenant_id=? AND name=?"
                    " AND version=2", (TENANT_A, 'fuel_standard'))
        self.assertEqual(
            reopened.list_versions(TENANT_A, 'fuel_standard'), before_versions)
        self.assertEqual(
            reopened.get_template(TENANT_A, 'fuel_standard'),
            updated_a['template'])
        self.assertEqual(
            reopened.get_template(TENANT_A, 'fuel_standard', version=1),
            updated_a['superseded'])
        tables, raw = self.db_dump()
        self.assertEqual(tables, [TEMPLATES_TABLE])
        for marker in ('synthetic-site-1', 'synthetic depot', '185000'):
            self.assertNotIn(marker, raw)
        reopened.close()
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'import_mappings.sqlite3'})
        self.assertEqual(created_a['template']['version'], 1)
        self.assertEqual(created_a['superseded'], None)
        self.assertEqual(created_b['template']['version'], 1)


if __name__ == '__main__':
    unittest.main()
