"""A303 focused synthetic tests: pilot API pagination + filtering backend.

Pure stdlib/in-memory fixtures only; no network, database, real customer data
or secrets. Exercises schema allowlists, strict query parsing, hard page-size
caps, deterministic ordering, tenant-safe total/has_next metadata, cursor
walking/binding/tamper refusal and abuse/boundary cases for the new
``corridor_lifeline/pilot_pagination.py`` module. No existing server/store
file is edited by this lane.
"""
import base64
import json
import unittest

from corridor_lifeline import pilot_pagination as pp

TENANT_A = 'ten_a303'
TENANT_B = 'ten_b303'
FOREIGN_SECRET = 'SYNTHETIC-A303-FOREIGN-SECRET-91ad'


def make_schema(**overrides):
    options = dict(
        name='pilot_readings',
        filter_fields={
            'site_id': pp.FieldSpec(
                'str',
                operators=('eq', 'ne', 'in', 'contains', 'startswith',
                           'gt', 'gte', 'lt', 'lte'),
            ),
            'source': pp.FieldSpec('str', operators=('eq', 'ne', 'in'),
                                   choices=('manual', 'csv')),
            'measured_at': pp.FieldSpec('instant'),
            'fuel_level_l': pp.FieldSpec('int'),
            'delivery_confirmed': pp.FieldSpec('bool'),
        },
        sort_fields={
            'measured_at': pp.FieldSpec('instant'),
            'fuel_level_l': pp.FieldSpec('int'),
            'site_id': pp.FieldSpec('str'),
        },
        default_sort='measured_at',
        default_order='desc',
    )
    options.update(overrides)
    return pp.ResourceSchema(**options)


def make_rows():
    return [
        {'id': 'rd_06', 'tenant_id': TENANT_A, 'site_id': 'site-south',
         'source': 'csv', 'measured_at': '2026-01-03T00:00:00Z',
         'fuel_level_l': 300, 'delivery_confirmed': True},
        {'id': 'rd_01', 'tenant_id': TENANT_A, 'site_id': 'site-north',
         'source': 'manual', 'measured_at': '2026-01-01T00:00:00Z',
         'fuel_level_l': 100, 'delivery_confirmed': False},
        {'id': 'rd_04', 'tenant_id': TENANT_A, 'site_id': 'site-north',
         'source': 'manual', 'measured_at': '2026-01-02T00:00:00Z',
         'fuel_level_l': 250, 'delivery_confirmed': True},
        {'id': 'rd_02', 'tenant_id': TENANT_A, 'site_id': 'site-south',
         'source': 'csv', 'measured_at': '2026-01-01T00:00:00Z',
         'fuel_level_l': 200, 'delivery_confirmed': True},
        {'id': 'rd_05', 'tenant_id': TENANT_A, 'site_id': 'site-south',
         'source': 'manual', 'measured_at': '2026-01-02T00:00:00Z',
         'fuel_level_l': 300, 'delivery_confirmed': False},
        {'id': 'rd_03', 'tenant_id': TENANT_A, 'site_id': 'site-north',
         'source': 'csv', 'measured_at': '2026-01-01T00:00:00Z',
         'fuel_level_l': 150, 'delivery_confirmed': False},
        {'id': 'rd_foreign', 'tenant_id': TENANT_B, 'site_id': FOREIGN_SECRET,
         'source': 'manual', 'measured_at': '2026-01-04T00:00:00Z',
         'fuel_level_l': 999, 'delivery_confirmed': True},
        {'id': 'rd_foreign2', 'tenant_id': TENANT_B, 'site_id': 'site-north',
         'source': 'manual', 'measured_at': '2026-01-03T00:00:00Z',
         'fuel_level_l': 300, 'delivery_confirmed': True},
    ]


def ids(result):
    return [row['id'] for row in result['items']]


def b64_json(value):
    if isinstance(value, str):
        raw = value.encode('utf-8')
    else:
        raw = json.dumps(value, separators=(',', ':'), sort_keys=True).encode('utf-8')
    return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


class PaginationRequestAndSchemaTests(unittest.TestCase):
    def setUp(self):
        self.schema = make_schema()
        self.rows = make_rows()

    def assert_pagination_error(self, fragment, function, *args, **kwargs):
        with self.assertRaises(pp.PaginationError) as caught:
            function(*args, **kwargs)
        self.assertIn(fragment, str(caught.exception))
        return caught.exception

    def test_defaults_and_hard_limit_offset_caps(self):
        request = pp.build_page_request(schema=self.schema)
        self.assertEqual(request.limit, pp.DEFAULT_PAGE_SIZE)
        self.assertEqual(request.offset, 0)
        self.assertIsNone(request.cursor)
        self.assertEqual(request.sort, 'measured_at')
        self.assertEqual(request.order, 'desc')
        self.assertEqual(request.filters, ())
        self.assertEqual(request.mode, 'offset')
        self.assertEqual(pp.parse_page_params({}, schema=self.schema), request)

        for bad_limit in (0, -1, True, '5', 1.5, 501):
            with self.subTest(bad_limit=bad_limit):
                self.assert_pagination_error(
                    'Invalid limit', pp.build_page_request,
                    schema=self.schema, limit=bad_limit)
        for bad_offset in (-1, True, '0', 1.5, 100001):
            with self.subTest(bad_offset=bad_offset):
                self.assert_pagination_error(
                    'Invalid offset', pp.build_page_request,
                    schema=self.schema, offset=bad_offset)
        self.assertEqual(
            pp.build_page_request(schema=self.schema, limit=500, offset=100000).offset,
            100000)

        # Custom schema max_limit cannot exceed the global hard page cap 500.
        wide = make_schema(max_limit=10000, max_offset=500000)
        self.assertEqual(
            pp.parse_page_params({'limit': ['500'], 'offset': ['100000']},
                                 schema=wide).limit, 500)
        for raw in ('0', '-1', '+5', '5.0', '', '501', '9999999999999'):
            with self.subTest(raw_limit=raw):
                self.assert_pagination_error(
                    'Invalid limit', pp.parse_page_params,
                    {'limit': [raw]}, schema=wide)
        with self.assertRaises(pp.PaginationError) as caught:
            pp.parse_page_params({'limit': ['501']}, schema=wide)
        self.assertEqual(str(caught.exception), 'Invalid limit')
        for raw in ('-1', '+0', '0.0', '', '100001', '1000000000000'):
            with self.subTest(raw_offset=raw):
                self.assert_pagination_error(
                    'Invalid offset', pp.parse_page_params,
                    {'offset': [raw]}, schema=wide)
        self.assert_pagination_error(
            'Invalid pagination schema', pp.build_page_request,
            schema=make_schema(default_limit=501, max_limit=10000))

    def test_schema_rejects_forbidden_and_invalid_definitions(self):
        def bad_schema(**changes):
            options = dict(
                name='pilot_readings',
                filter_fields={
                    'site_id': pp.FieldSpec('str'),
                    'source': pp.FieldSpec('str', choices=('manual', 'csv')),
                    'measured_at': pp.FieldSpec('instant'),
                    'fuel_level_l': pp.FieldSpec('int'),
                    'delivery_confirmed': pp.FieldSpec('bool'),
                },
                sort_fields={
                    'measured_at': pp.FieldSpec('instant'),
                    'fuel_level_l': pp.FieldSpec('int'),
                },
                default_sort='measured_at',
                default_order='desc',
            )
            options.update(changes)
            return pp.ResourceSchema(**options)

        invalid_cases = [
            {'filter_fields': {'tenant_id': pp.FieldSpec('str')}},
            {'filter_fields': {'Bad': pp.FieldSpec('str')}},
            {'filter_fields': {'a__b': pp.FieldSpec('str')}},
            {'filter_fields': {'order': pp.FieldSpec('str')}},
            {'filter_fields': {'filter': pp.FieldSpec('str')}},
            {'filter_fields': {'site_id': pp.FieldSpec('float')}},
            {'filter_fields': {'site_id': pp.FieldSpec('str', operators=('eq', 'regex'))}},
            {'filter_fields': {'fuel_level_l': pp.FieldSpec('int', operators=('contains',))}},
            {'filter_fields': {'site_id': pp.FieldSpec('str', operators=('eq', 'eq'))}},
            {'filter_fields': {'site_id': pp.FieldSpec('str', operators=())}},
            {'filter_fields': {'source': pp.FieldSpec('str', choices=())}},
            {'filter_fields': {'source': pp.FieldSpec('str', choices=('manual', 3))}},
            {'filter_fields': {'source': pp.FieldSpec('str', choices=('manual', 'manual'))}},
            {'filter_fields': {'site_id': pp.FieldSpec('str', max_length=0)}},
            {'filter_fields': {'site_id': pp.FieldSpec('str', max_length=2001)}},
            {'filter_fields': {'site_id': pp.FieldSpec('str', max_length=True)}},
            {'sort_fields': {'tenant_id': pp.FieldSpec('str')}},
            {'sort_fields': {'order': pp.FieldSpec('str')}},
            {'default_sort': 'missing'},
            {'default_order': 'sideways'},
            {'id_field': 'order'},
            {'id_field': 'tenant_id'},
            {'id_kind': 'bool'},
            {'id_field': 'id', 'id_kind': 'str',
             'sort_fields': {'measured_at': pp.FieldSpec('instant'),
                             'id': pp.FieldSpec('int')}},
            {'max_limit': 0},
            {'max_limit': True},
            {'default_limit': 0},
            {'default_limit': 501, 'max_limit': 500},
            {'max_offset': -1},
            {'max_offset': True},
            {'name': ''},
            {'name': 'bad\x00name'},
            {'sort_fields': {}},
        ]
        for index, changes in enumerate(invalid_cases):
            with self.subTest(index=index, changes=changes):
                self.assert_pagination_error(
                    'Invalid pagination schema', pp.build_page_request,
                    schema=bad_schema(**changes))
        self.assert_pagination_error(
            'Invalid pagination schema', pp.build_page_request, schema=None)

    def test_query_parsing_single_values_unknown_keys_and_scope(self):
        request = pp.parse_page_params({
            'limit': ['25'], 'offset': ['5'], 'sort': ['fuel_level_l'],
            'order': ['asc'], 'site_id': ['site-north'],
            'source__in': ['manual,csv'], 'fuel_level_l__gte': ['100'],
        }, schema=self.schema)
        self.assertEqual((request.limit, request.offset), (25, 5))
        self.assertEqual((request.sort, request.order), ('fuel_level_l', 'asc'))
        by_key = {(item.field, item.op): item.value for item in request.filters}
        self.assertEqual(by_key, {
            ('site_id', 'eq'): 'site-north',
            ('source', 'in'): ('csv', 'manual'),
            ('fuel_level_l', 'gte'): 100,
        })
        self.assertEqual(
            pp.parse_page_params({'site_id': 'site-north'}, schema=self.schema).filters[0],
            pp.Filter('site_id', 'eq', 'site-north'))
        self.assertEqual(
            pp.parse_page_params({'site_id__contains': ['south']}, schema=self.schema).filters[0],
            pp.Filter('site_id', 'contains', 'south'))
        self.assertEqual(
            pp.parse_page_params({'site_id__startswith': ['site-n']}, schema=self.schema).filters[0],
            pp.Filter('site_id', 'startswith', 'site-n'))
        self.assertEqual(
            pp.parse_page_params({'delivery_confirmed': ['true']}, schema=self.schema).filters[0],
            pp.Filter('delivery_confirmed', 'eq', True))
        self.assertEqual(
            pp.parse_page_params({'delivery_confirmed__ne': ['false']}, schema=self.schema).filters[0],
            pp.Filter('delivery_confirmed', 'ne', False))
        self.assertEqual(
            pp.parse_page_params(
                {'measured_at__gte': ['2026-01-02T08:00:00+08:00']},
                schema=self.schema).filters[0].value,
            '2026-01-02T00:00:00.000000+00:00')

        for bad_params, fragment in [
            ({'limit': ['1', '2']}, 'Multiple values are not allowed'),
            ({'offset': ['0', '1']}, 'Multiple values are not allowed'),
            ({'sort': ['measured_at', 'fuel_level_l']}, 'Multiple values are not allowed'),
            ({'site_id': ['a', 'b']}, 'Multiple values are not allowed'),
            ({'site_id': [3]}, 'Invalid query parameter'),
            ({'limit': [5]}, 'Invalid query parameter'),
            ({'limit': None}, 'Invalid query parameter'),
            ({'sort': ['secret_column']}, 'Unsupported sort field'),
            ({'order': ['ASC']}, 'Invalid sort order'),
            ({'order': ['up']}, 'Invalid sort order'),
            ({'cursor': ['bad!']}, 'Invalid pagination cursor'),
            ({'cursor': ['A' * 1025]}, 'Invalid pagination cursor'),
            ({'cursor': ['']}, 'Invalid pagination cursor'),
            ({'cursor': ['A'], 'offset': ['0']}, 'Use either cursor or offset, not both'),
            ({'unknown': ['1']}, 'Unknown query parameter'),
            ({'sort_by': ['id']}, 'Unknown query parameter'),
            ({'filter': ['site_id:eq:x']}, 'Unknown query parameter'),
            ({'site_id__regex': ['x']}, 'Unsupported filter operator'),
            ({'budget': ['1']}, 'Unknown query parameter'),
            ({'site_id': ['a' * 2001]}, 'Filter value is too long'),
        ]:
            with self.subTest(bad_params=bad_params):
                error = self.assert_pagination_error(
                    fragment, pp.parse_page_params, bad_params, schema=self.schema)
                self.assertEqual(error.status, 422)
        with self.assertRaises(pp.PaginationScopeError) as caught:
            pp.parse_page_params({'tenant_id': ['ten_b303']}, schema=self.schema)
        self.assertEqual(str(caught.exception), 'Filtering by tenant scope is not allowed')
        self.assertEqual(caught.exception.status, 403)
        self.assert_pagination_error(
            'Query parameters must be a mapping', pp.parse_page_params,
            [('limit', '1')], schema=self.schema)
        self.assert_pagination_error(
            'Too many query parameters', pp.parse_page_params,
            {f'k{i}': ['x'] for i in range(pp.MAX_QUERY_PARAMS + 1)},
            schema=self.schema)

    def test_filter_allowlists_native_validation_and_abuse(self):
        normalized = pp.normalise_filters({
            'site_id': 'site-north',
            'source__in': ['manual', 'csv'],
            'fuel_level_l__gte': 200,
            'measured_at__gte': '2026-01-02T08:00:00+08:00',
            'delivery_confirmed': True,
        }, schema=self.schema)
        self.assertEqual(normalized[0], pp.Filter('site_id', 'eq', 'site-north'))
        self.assertEqual(normalized[1], pp.Filter('source', 'in', ('csv', 'manual')))
        self.assertEqual(normalized[2], pp.Filter('fuel_level_l', 'gte', 200))
        self.assertEqual(normalized[3].value, '2026-01-02T00:00:00.000000+00:00')
        self.assertEqual(normalized[4], pp.Filter('delivery_confirmed', 'eq', True))

        request = pp.build_page_request(
            schema=self.schema, limit=2,
            filters=(pp.Filter('site_id', 'eq', 'site-north'),
                     pp.Filter('source', 'in', ['manual', 'csv'])))
        self.assertEqual(len(request.filters), 2)
        self.assertEqual(request.filters[1].value, ('csv', 'manual'))

        bad_values = [
            ({'budget': '1'}, 'Unsupported filter field', pp.PaginationError),
            ({'site_id__regex': 'x'}, 'Unsupported filter operator', pp.PaginationError),
            ({'source__contains': 'man'}, 'Unsupported filter operator', pp.PaginationError),
            ({'source': 'other'}, 'Invalid filter value', pp.PaginationError),
            ({'site_id': ['site-north']}, 'Invalid filter value', pp.PaginationError),
            ({'site_id': ''}, 'Invalid filter value', pp.PaginationError),
            ({'site_id': 'a' * 501}, 'Invalid filter value', pp.PaginationError),
            ({'site_id__contains': ''}, 'Invalid filter value', pp.PaginationError),
            ({'fuel_level_l': '5'}, 'Invalid filter value', pp.PaginationError),
            ({'fuel_level_l': True}, 'Invalid filter value', pp.PaginationError),
            ({'fuel_level_l__gte': 2 ** 63}, 'Invalid filter value', pp.PaginationError),
            ({'delivery_confirmed': 1}, 'Invalid filter value', pp.PaginationError),
            ({'measured_at__gte': '2026-01-01T00:00:00'}, 'Invalid filter value', pp.PaginationError),
            ({'measured_at__gte': 'not-a-date'}, 'Invalid filter value', pp.PaginationError),
            ({'site_id__in': []}, 'Invalid filter value', pp.PaginationError),
            ({'site_id__in': ['a'] * (pp.MAX_IN_VALUES + 1)}, 'Invalid filter value', pp.PaginationError),
            ({'site_id__in': 'site-north'}, 'Invalid filter value', pp.PaginationError),
            ({'site_id__in': ['site-north', '']}, 'Invalid filter value', pp.PaginationError),
            ({'site_id__contains': 5}, 'Invalid filter value', pp.PaginationError),
            ({'source__in': ['manual', 'other']}, 'Invalid filter value', pp.PaginationError),
            ('not-a-mapping', 'Invalid filter specification', pp.PaginationError),
            ([('site_id', 'eq', 'x')], 'Invalid filter specification', pp.PaginationError),
        ]
        for filters, fragment, exception_type in bad_values:
            with self.subTest(filters=filters):
                with self.assertRaises(exception_type) as caught:
                    pp.normalise_filters(filters, schema=self.schema)
                self.assertIn(fragment, str(caught.exception))
        for bad_query in [
            {'site_id': ['']},
            {'site_id__contains': ['']},
            {'fuel_level_l__gte': ['abc']},
            {'fuel_level_l__gte': ['1 OR 1=1 SECRET-MARK-303']},
            {'delivery_confirmed': ['1']},
            {'delivery_confirmed': ['TRUE']},
            {'source': ['other']},
            {'source__in': ['manual,']},
            {'source__in': ['manual,other']},
            {'site_id__in': [','.join(['a'] * (pp.MAX_IN_VALUES + 1))]},
            {'measured_at__gte': ['2026-01-01T00:00:00']},
            {'measured_at__gte': ['2026-01-01T00:00:00+08:00 ']},
            {'site_id': ['a' * 501]},
        ]:
            with self.subTest(bad_query=bad_query):
                with self.assertRaises(pp.PaginationError) as caught:
                    pp.parse_page_params(bad_query, schema=self.schema)
                self.assertNotIn('SECRET-MARK-303', str(caught.exception))

        with self.assertRaises(pp.PaginationScopeError):
            pp.normalise_filters({'tenant_id': TENANT_B}, schema=self.schema)
        with self.assertRaises(pp.PaginationScopeError):
            pp.normalise_filters({'tenant_id__eq': TENANT_B}, schema=self.schema)
        with self.assertRaises(pp.PaginationScopeError):
            pp.parse_page_params({'tenant_id__eq': [TENANT_B]}, schema=self.schema)

        many_filters_query = {
            'site_id': ['site-north'], 'site_id__ne': ['site-south'],
            'site_id__in': ['site-north'], 'site_id__contains': ['site'],
            'site_id__startswith': ['site'], 'site_id__gt': ['a'],
            'site_id__gte': ['a'], 'site_id__lt': ['z'], 'site_id__lte': ['z'],
            'source': ['manual'], 'source__ne': ['csv'], 'source__in': ['manual'],
            'measured_at__gte': ['2026-01-01T00:00:00Z'],
        }
        self.assertGreater(len(many_filters_query), pp.MAX_FILTERS)
        self.assert_pagination_error(
            'Too many filters', pp.parse_page_params,
            many_filters_query, schema=self.schema)
        self.assert_pagination_error(
            'Too many filters', pp.normalise_filters,
            [pp.Filter('site_id', 'eq', 'x')] * (pp.MAX_FILTERS + 1),
            schema=self.schema)

        # Abuse markers in keys/values are never echoed by static errors.
        for params in ({'SECRET-FIELD-MARK': ['x']},
                       {'site_id__SECRET-OP-MARK': ['x']},
                       {'site_id': ['<script>SECRET-VALUE-MARK</script>']}):
            try:
                pp.parse_page_params(params, schema=self.schema)
            except pp.PaginationError as error:
                self.assertNotIn('SECRET-FIELD-MARK', str(error))
                self.assertNotIn('SECRET-OP-MARK', str(error))
                self.assertNotIn('SECRET-VALUE-MARK', str(error))

    def test_tenant_scope_validation_and_precedence(self):
        for bad_tenant in (None, '', ' ten', 'ten ', 'ten\x00', 'a' * 201,
                           'ten a', 123):
            with self.subTest(bad_tenant=bad_tenant):
                with self.assertRaises(pp.PaginationScopeError) as caught:
                    pp.paginate_query(self.rows, tenant_id=bad_tenant,
                                      schema=self.schema)
                self.assertEqual(str(caught.exception),
                                 'Authenticated tenant scope is required')
        # Auth/scope validation runs before query parameter validation.
        with self.assertRaises(pp.PaginationScopeError):
            pp.paginate_query(self.rows, tenant_id='', schema=self.schema,
                              params={'limit': ['0']})


class PaginationBehaviorTests(unittest.TestCase):
    def setUp(self):
        self.schema = make_schema()
        self.rows = make_rows()

    def page(self, params=None, *, rows=None, tenant=TENANT_A, schema=None):
        return pp.paginate_query(
            self.rows if rows is None else rows,
            tenant_id=tenant,
            schema=schema or self.schema,
            params=params,
        )

    def test_offset_pagination_deterministic_order_tiebreak_and_metadata(self):
        expected_default = ['rd_06', 'rd_05', 'rd_04', 'rd_03', 'rd_02', 'rd_01']
        self.assertEqual(ids(self.page()), expected_default)
        self.assertEqual(ids(self.page(rows=list(reversed(self.rows)))), expected_default)
        self.assertEqual(
            ids(self.page({'sort': ['measured_at'], 'order': ['asc']})),
            list(reversed(expected_default)))
        self.assertEqual(
            ids(self.page({'sort': ['fuel_level_l'], 'order': ['desc']})),
            ['rd_06', 'rd_05', 'rd_04', 'rd_02', 'rd_03', 'rd_01'])

        first = self.page({'limit': ['2']})
        self.assertEqual(ids(first), ['rd_06', 'rd_05'])
        self.assertEqual(first['count'], 2)
        self.assertEqual(first['total'], 6)
        self.assertEqual(first['limit'], 2)
        self.assertEqual(first['offset'], 0)
        self.assertTrue(first['has_next'])
        self.assertFalse(first['has_previous'])
        self.assertEqual(first['next_offset'], 2)
        self.assertIsNotNone(first['next_cursor'])
        self.assertEqual((first['sort'], first['order'], first['mode']),
                         ('measured_at', 'desc', 'offset'))
        self.assertNotIn(FOREIGN_SECRET, json.dumps(first))

        second = self.page({'limit': ['2'], 'offset': ['2']})
        self.assertEqual(ids(second), ['rd_04', 'rd_03'])
        self.assertTrue(second['has_next'])
        self.assertTrue(second['has_previous'])
        self.assertEqual(second['next_offset'], 4)
        self.assertEqual(second['total'], 6)

        third = self.page({'limit': ['2'], 'offset': ['4']})
        self.assertEqual(ids(third), ['rd_02', 'rd_01'])
        self.assertFalse(third['has_next'])
        self.assertTrue(third['has_previous'])
        self.assertIsNone(third['next_offset'])
        self.assertIsNone(third['next_cursor'])

        beyond = self.page({'limit': ['2'], 'offset': ['6']})
        self.assertEqual(beyond['items'], [])
        self.assertEqual((beyond['count'], beyond['total']), (0, 6))
        self.assertFalse(beyond['has_next'])
        self.assertTrue(beyond['has_previous'])
        self.assertIsNone(beyond['next_offset'])
        self.assertIsNone(beyond['next_cursor'])

        exact = self.page({'limit': ['6']})
        self.assertEqual(exact['count'], 6)
        self.assertFalse(exact['has_next'])
        self.assertIsNone(exact['next_cursor'])

        # Offset-mode next_cursor can continue without overlap.
        continued = self.page({
            'limit': ['2'], 'cursor': [first['next_cursor']],
            'sort': ['measured_at'], 'order': ['desc'],
        })
        self.assertEqual(ids(continued), ['rd_04', 'rd_03'])
        self.assertEqual(continued['mode'], 'cursor')
        self.assertEqual(continued['offset'], 0)
        self.assertIsNone(continued['next_offset'])

        # Returned items are deep copies and do not mutate source rows.
        original_site = self.rows[0]['site_id']
        first['items'][0]['site_id'] = 'mutated'
        self.assertEqual(self.rows[0]['site_id'], original_site)

    def test_cursor_pagination_walk_sort_filter_binding_and_empty_end(self):
        base = {'limit': ['2'], 'sort': ['fuel_level_l'], 'order': ['asc'],
                'site_id__startswith': ['site']}
        expected = ['rd_01', 'rd_03', 'rd_02', 'rd_04', 'rd_05', 'rd_06']
        first = self.page(base)
        self.assertEqual(ids(first), expected[:2])
        self.assertEqual((first['total'], first['has_next'], first['has_previous']),
                         (6, True, False))
        self.assertIsNotNone(first['next_cursor'])
        page2_params = dict(base)
        page2_params['cursor'] = [first['next_cursor']]
        second = self.page(page2_params)
        self.assertEqual(ids(second), expected[2:4])
        self.assertEqual((second['total'], second['has_next'], second['has_previous']),
                         (6, True, True))
        self.assertEqual(second['mode'], 'cursor')
        self.assertEqual(second['offset'], 0)
        self.assertIsNone(second['next_offset'])
        page3_params = dict(page2_params)
        page3_params['cursor'] = [second['next_cursor']]
        third = self.page(page3_params)
        self.assertEqual(ids(third), expected[4:])
        self.assertEqual((third['total'], third['has_next'], third['has_previous']),
                         (6, False, True))
        self.assertIsNone(third['next_cursor'])

        # Cursor is bound to tenant, sort, order and normalized filters.
        cursor = first['next_cursor']
        self.assertEqual(ids(self.page({'cursor': [cursor], 'limit': ['5'],
                                        'sort': ['fuel_level_l'], 'order': ['asc'],
                                        'site_id__startswith': ['site']})),
                         expected[2:])
        for changed_params in (
            {'limit': ['2'], 'cursor': [cursor], 'sort': ['measured_at'], 'order': ['desc']},
            {'limit': ['2'], 'cursor': [cursor], 'sort': ['fuel_level_l'], 'order': ['desc']},
            {'limit': ['2'], 'cursor': [cursor], 'sort': ['fuel_level_l'], 'order': ['asc'],
             'site_id__eq': ['site-north']},
            {'limit': ['2'], 'cursor': [cursor]},  # defaults differ from bound sort/filter
            {'limit': ['2'], 'cursor': [cursor], 'offset': ['0'],
             'sort': ['fuel_level_l'], 'order': ['asc'], 'site_id__startswith': ['site']},
        ):
            with self.subTest(changed_params=changed_params):
                with self.assertRaises(pp.PaginationError) as caught:
                    self.page(changed_params)
                self.assertIn(str(caught.exception),
                              ('Invalid pagination cursor',
                               'Use either cursor or offset, not both'))
        with self.assertRaises(pp.PaginationError) as caught:
            self.page(page2_params, tenant=TENANT_B)
        self.assertEqual(str(caught.exception), 'Invalid pagination cursor')

        # Cursor reaches a clean empty end when fewer rows remain than limit.
        tail_cursor = second['next_cursor']
        tail = self.page({'limit': ['2'], 'cursor': [tail_cursor],
                          'sort': ['fuel_level_l'], 'order': ['asc'],
                          'site_id__startswith': ['site']})
        self.assertEqual(ids(tail), expected[4:])
        self.assertFalse(tail['has_next'])
        # A cursor whose row is last yields an empty page if more cursor calls are forced.
        before_last = self.page({
            'limit': ['2'], 'cursor': [first['next_cursor']],
            'sort': ['fuel_level_l'], 'order': ['asc'],
            'site_id__startswith': ['site']})
        self.assertTrue(before_last['has_next'])
        before_last_cursor = before_last['next_cursor']
        middle = self.page({
            'limit': ['2'], 'cursor': [before_last_cursor],
            'sort': ['fuel_level_l'], 'order': ['asc'],
            'site_id__startswith': ['site']})
        self.assertEqual(ids(middle), expected[4:])
        self.assertFalse(middle['has_next'])
        self.assertIsNone(middle['next_cursor'])

    def test_cursor_payload_shape_no_tenant_leak_and_deep_tamper_refusal(self):
        first = self.page({'limit': ['2']})
        cursor = first['next_cursor']
        padded = cursor + '=' * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode('ascii')).decode('utf-8')
        payload = json.loads(raw)
        self.assertEqual(set(payload), {'v', 'q', 'k', 'i'})
        self.assertEqual(payload['v'], 1)
        self.assertRegex(payload['q'], r'^[0-9a-f]{32}$')
        self.assertEqual(payload['k'], '2026-01-02T00:00:00.000000+00:00')
        self.assertEqual(payload['i'], 'rd_05')
        self.assertNotIn(TENANT_A, raw)
        self.assertNotIn(TENANT_B, raw)
        self.assertNotIn('tenant_id', raw)

        tampered = cursor[:-1] + ('A' if cursor[-1] != 'A' else 'B')
        malformed = [
            tampered,
            cursor + 'x',
            'not-a-valid-cursor!',
            'A' * (pp.MAX_CURSOR_LENGTH + 1),
            b64_json('not json'),
            b64_json('{"v":1,"v":1,"q":"' + payload['q'] + '","k":"x","i":"y"}'),
            b64_json({'v': 1}),
            b64_json({'v': 1, 'q': payload['q'], 'k': payload['k'],
                      'i': payload['i'], 'extra': 'x'}),
            b64_json({'v': 2, 'q': payload['q'], 'k': payload['k'],
                      'i': payload['i']}),
            b64_json({'v': True, 'q': payload['q'], 'k': payload['k'],
                      'i': payload['i']}),
            b64_json({'v': 1, 'q': '0' * 32, 'k': payload['k'],
                      'i': payload['i']}),
            b64_json({'v': 1, 'q': payload['q'], 'k': 123,
                      'i': payload['i']}),
            b64_json({'v': 1, 'q': payload['q'], 'k': payload['k'], 'i': 123}),
            b64_json({'v': 1, 'q': payload['q'], 'k': payload['k'],
                      'i': 'rd_\x00bad'}),
            b64_json('{"v":1,"q":"' + payload['q'] + '","k":"x","i":"y","n":NaN}'),
        ]
        for token in malformed:
            with self.subTest(token=token[:40]):
                with self.assertRaises(pp.PaginationError) as caught:
                    self.page({'limit': ['2'], 'cursor': [token]})
                self.assertEqual(str(caught.exception), 'Invalid pagination cursor')
                self.assertNotIn(token[:20], str(caught.exception))

    def test_filters_evaluate_after_tenant_scope_and_metadata_counts(self):
        cases = [
            ({'site_id': ['site-north']}, ['rd_04', 'rd_03', 'rd_01']),
            ({'site_id__contains': ['south']}, ['rd_06', 'rd_05', 'rd_02']),
            ({'site_id__startswith': ['site-n']}, ['rd_04', 'rd_03', 'rd_01']),
            ({'source__in': ['manual,csv']}, ['rd_06', 'rd_05', 'rd_04', 'rd_03', 'rd_02', 'rd_01']),
            ({'source__in': ['csv']}, ['rd_06', 'rd_03', 'rd_02']),
            ({'fuel_level_l__gte': ['200']}, ['rd_06', 'rd_05', 'rd_04', 'rd_02']),
            ({'fuel_level_l__gt': ['200']}, ['rd_06', 'rd_05', 'rd_04']),
            ({'fuel_level_l__lt': ['200']}, ['rd_03', 'rd_01']),
            ({'fuel_level_l__lte': ['200']}, ['rd_03', 'rd_02', 'rd_01']),
            ({'fuel_level_l__ne': ['300']}, ['rd_04', 'rd_03', 'rd_02', 'rd_01']),
            ({'delivery_confirmed': ['true']}, ['rd_06', 'rd_04', 'rd_02']),
            ({'measured_at__gte': ['2026-01-02T08:00:00+08:00']}, ['rd_06', 'rd_05', 'rd_04']),
            ({'measured_at__eq': ['2026-01-02T00:00:00.000000Z']}, ['rd_05', 'rd_04']),
        ]
        for params, expected in cases:
            with self.subTest(params=params):
                page = self.page(params)
                self.assertEqual(ids(page), expected)
                self.assertEqual(page['total'], len(expected))
                self.assertEqual(page['count'], len(expected))
                self.assertNotIn(FOREIGN_SECRET, json.dumps(page))
        empty = self.page({'site_id': ['site-nowhere']})
        self.assertEqual(empty['items'], [])
        self.assertEqual((empty['count'], empty['total'], empty['has_next']),
                         (0, 0, False))
        self.assertIsNone(empty['next_cursor'])
        # Injection text is treated as a literal filter value, never SQL.
        injection = self.page({'site_id': ["site-north' OR 1=1 --"]})
        self.assertEqual(injection['total'], 0)
        self.assertEqual(injection['items'], [])

        # ne does not match rows where the field is missing; missing fields do
        # not leak into foreign counts either.
        sparse = [
            {'id': 'own-missing', 'tenant_id': TENANT_A,
             'measured_at': '2026-01-01T00:00:00Z'},
            {'id': 'own-manual', 'tenant_id': TENANT_A, 'source': 'manual',
             'measured_at': '2026-01-01T00:00:00Z'},
            {'id': 'own-csv', 'tenant_id': TENANT_A, 'source': 'csv',
             'measured_at': '2026-01-01T00:00:00Z'},
            {'id': 'foreign-csv', 'tenant_id': TENANT_B, 'source': 'csv',
             'measured_at': '2026-01-01T00:00:00Z'},
        ]
        ne_page = self.page({'source__ne': ['manual']}, rows=sparse)
        self.assertEqual(ids(ne_page), ['own-csv'])
        self.assertEqual(ne_page['total'], 1)

        # Tenant B sees only its own rows and its own total/has_next counts.
        rows = self.rows + [
            {'id': f'b-{i}', 'tenant_id': TENANT_B, 'site_id': 'site-b',
             'source': 'manual', 'measured_at': '2026-01-01T00:00:00Z',
             'fuel_level_l': i, 'delivery_confirmed': False}
            for i in range(4)
        ]
        a_page = self.page({'limit': ['2']}, rows=rows)
        self.assertEqual((a_page['total'], a_page['has_next']), (6, True))
        b_page = self.page({'limit': ['1']}, rows=rows, tenant=TENANT_B)
        self.assertEqual(b_page['total'], 6)  # rd_foreign + rd_foreign2 + 4 b rows
        self.assertTrue(b_page['has_next'])
        self.assertTrue(all(row['tenant_id'] == TENANT_B for row in b_page['items']))
        self.assertNotIn(FOREIGN_SECRET, json.dumps(self.page({'limit': ['50']}, rows=rows)))
        b_only = [row for row in rows if row['tenant_id'] == TENANT_B]
        b_page_all = self.page({'limit': ['10']}, rows=b_only, tenant=TENANT_B)
        self.assertEqual(b_page_all['total'], 6)
        # A tenant's rows never affect another tenant's total, even with same ids.
        rows_with_same_id = [
            {'id': 'shared-id', 'tenant_id': TENANT_A, 'site_id': 'a',
             'measured_at': '2026-01-01T00:00:00Z'},
            {'id': 'shared-id', 'tenant_id': TENANT_B, 'site_id': 'b',
             'measured_at': '2026-01-01T00:00:00Z'},
        ]
        self.assertEqual(self.page({'limit': ['10']}, rows=rows_with_same_id)['total'], 1)
        self.assertEqual(
            self.page({'limit': ['10']}, rows=rows_with_same_id,
                      tenant=TENANT_B)['total'], 1)

    def test_hard_max_page_cap_and_page_boundaries(self):
        rows = [
            {'id': f'rd_{i:04d}', 'tenant_id': TENANT_A,
             'site_id': 'site-bulk', 'source': 'manual',
             'measured_at': '2026-01-01T00:00:00Z',
             'fuel_level_l': i, 'delivery_confirmed': False}
            for i in range(510)
        ]
        page1 = self.page({'limit': ['500']}, rows=rows)
        self.assertEqual(page1['count'], 500)
        self.assertEqual(page1['total'], 510)
        self.assertTrue(page1['has_next'])
        self.assertEqual(page1['next_offset'], 500)
        self.assertIsNotNone(page1['next_cursor'])
        page2 = self.page({'limit': ['500'], 'offset': ['500']}, rows=rows)
        self.assertEqual(page2['count'], 10)
        self.assertEqual(page2['total'], 510)
        self.assertFalse(page2['has_next'])
        self.assertIsNone(page2['next_cursor'])
        self.assert_pagination_error_for('Invalid limit', {'limit': ['501']}, rows)
        wide = make_schema(max_limit=1000)
        self.assertEqual(
            self.page({'limit': ['500']}, rows=rows, schema=wide)['count'], 500)
        with self.assertRaises(pp.PaginationError):
            self.page({'limit': ['501']}, rows=rows, schema=wide)

        # Exact boundary: limit == remaining rows -> has_next false.
        boundary_rows = rows[:4]
        first = self.page({'limit': ['2']}, rows=boundary_rows)
        self.assertTrue(first['has_next'])
        second = self.page({'limit': ['2'], 'offset': ['2']}, rows=boundary_rows)
        self.assertFalse(second['has_next'])
        self.assertIsNone(second['next_cursor'])
        self.assertEqual(self.page({'limit': ['4']}, rows=boundary_rows)['count'], 4)
        self.assertFalse(self.page({'limit': ['4']}, rows=boundary_rows)['has_next'])
        # Empty data still returns safe metadata.
        empty = self.page({'limit': ['2']}, rows=[])
        self.assertEqual(empty, {
            'items': [], 'count': 0, 'limit': 2, 'offset': 0, 'total': 0,
            'has_next': False, 'has_previous': False, 'next_offset': None,
            'next_cursor': None, 'sort': 'measured_at', 'order': 'desc',
            'mode': 'offset',
        })
        none_page = pp.paginate_query(
            None, tenant_id=TENANT_A, schema=self.schema,
            params={'limit': ['2']})
        self.assertEqual(none_page['total'], 0)
        gen_page = self.page({'limit': ['2']}, rows=(row for row in self.rows))
        self.assertEqual(gen_page['total'], 6)

    def assert_pagination_error_for(self, fragment, params, rows):
        with self.assertRaises(pp.PaginationError) as caught:
            self.page(params, rows=rows)
        self.assertIn(fragment, str(caught.exception))

    def test_record_and_request_shape_fail_closed(self):
        for bad_records in ('not-a-list', {'a': 1}, b'bytes', 42):
            with self.subTest(bad_records=type(bad_records).__name__):
                with self.assertRaises(pp.PaginationError):
                    self.page(rows=bad_records)
        for rows, fragment in [
            ([None], 'Record must be an object'),
            ([{'tenant_id': TENANT_A, 'id': 'x'}], 'Record is missing sort field'),
            ([{'tenant_id': TENANT_A, 'id': 'x', 'measured_at': 'bad'}],
             'Record sort value is invalid'),
            ([{'tenant_id': TENANT_A, 'measured_at': '2026-01-01T00:00:00Z'}],
             'Invalid record identifier'),
            ([{'tenant_id': TENANT_A, 'id': '', 'measured_at': '2026-01-01T00:00:00Z'}],
             'Invalid record identifier'),
            ([{'tenant_id': TENANT_A, 'id': 'bad\x00id',
               'measured_at': '2026-01-01T00:00:00Z'}], 'Invalid record identifier'),
            ([{'tenant_id': TENANT_A, 'id': 'a' * 129,
               'measured_at': '2026-01-01T00:00:00Z'}], 'Invalid record identifier'),
            ([{'tenant_id': TENANT_A, 'id': 'dup', 'measured_at': '2026-01-01T00:00:00Z'},
              {'tenant_id': TENANT_A, 'id': 'dup', 'measured_at': '2026-01-02T00:00:00Z'}],
             'Duplicate record identifier'),
        ]:
            with self.subTest(rows=rows):
                with self.assertRaises(pp.PaginationError) as caught:
                    self.page(rows=rows)
                self.assertIn(fragment, str(caught.exception))

        # Malformed foreign rows are ignored, never validated/leaked/counted.
        rows = self.rows + [{'tenant_id': TENANT_B, 'id': None},
                            {'tenant_id': TENANT_B, 'measured_at': 'bad'},
                            {'tenant_id': TENANT_B, 'id': 'x' * 500}]
        foreign_malformed = self.page({'limit': ['2']}, rows=rows)
        self.assertEqual(foreign_malformed['total'], 6)

        valid = pp.build_page_request(schema=self.schema, limit=2)
        first_cursor = self.page({'limit': ['2']})['next_cursor']
        bad_requests = [
            pp.PageRequest(limit=0, sort='measured_at', order='desc'),
            pp.PageRequest(limit=501, sort='measured_at', order='desc'),
            pp.PageRequest(limit=True, sort='measured_at', order='desc'),
            pp.PageRequest(limit=2, offset=-1, sort='measured_at', order='desc'),
            pp.PageRequest(limit=2, offset=1, cursor=first_cursor,
                           sort='measured_at', order='desc'),
            pp.PageRequest(limit=2, sort='unknown', order='desc'),
            pp.PageRequest(limit=2, sort='measured_at', order='sideways'),
            pp.PageRequest(limit=2, cursor='bad!', sort='measured_at', order='desc'),
            pp.PageRequest(limit=2, sort='measured_at', order='desc',
                           filters=('not-a-filter',)),
        ]
        for bad_request in bad_requests:
            with self.subTest(bad_request=bad_request):
                with self.assertRaises(pp.PaginationError):
                    pp.paginate_records(self.rows, tenant_id=TENANT_A,
                                        schema=self.schema, request=bad_request)
        with self.assertRaises(pp.PaginationError):
            pp.paginate_records(self.rows, tenant_id=TENANT_A,
                                schema=self.schema, request={'limit': 2})

        # Programmatic instant normalization, valid filtered request, and
        # cursor/offset build guards.
        self.assertEqual(valid.mode, 'offset')
        normalized_request = pp.build_page_request(
            schema=self.schema, limit=3,
            filters={'site_id': 'site-north',
                     'measured_at__gte': '2026-01-02T08:00:00+08:00'})
        result = pp.paginate_records(
            self.rows, tenant_id=TENANT_A, schema=self.schema,
            request=normalized_request)
        self.assertEqual(ids(result), ['rd_04'])
        self.assertEqual(result['total'], 1)
        with self.assertRaises(pp.PaginationError) as caught:
            pp.build_page_request(
                schema=self.schema, offset=1, cursor=first_cursor)
        self.assertIn('Use either cursor or offset, not both', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
