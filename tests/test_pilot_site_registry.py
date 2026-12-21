"""A346 focused synthetic tests: pilot tenant site registry backend.

Disposable SQLite + injected clock + deterministic ids + synthetic actors/sites
only; no actual deployment, cloud/DNS/provider, network, email or external
calls. Covers tenant-scoped site records (name, configurable region allowlist,
validated IANA timezone, storage capacity litres, reserve floor, active/
decommissioned lifecycle), per-tenant uniqueness, strict tenant isolation,
injected-clock history, append-only audit triggers and clear secret-free errors
for ``corridor_lifeline/pilot_site_registry.py``.
"""
from datetime import date, datetime, timezone
import json
from pathlib import Path
import socket
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_site_registry as psr

UTC = timezone.utc
TENANT_A = 'ten_a346'
TENANT_B = 'ten_b346'
ACTOR = 'synthetic-a346-operator@example.invalid'
ACTOR_B = 'synthetic-a346-approver@example.invalid'
SECRET_MARKER = 'SYNTHETIC-A346-SECRET-MARKER-7c2e'
SECRET_TEXT = f'password={SECRET_MARKER}'
REGION = 'example-region-beta'
NAME = 'Synthetic Alpha Site'
TIMEZONE = 'Australia/Perth'
CAPACITY = 500000
RESERVE = 50000


class PilotSiteRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'site-registry.sqlite3'
        self.counter = [0]

        def next_id(prefix):
            self.counter[0] += 1
            return prefix + format(self.counter[0], '024x')

        self.id_generator = next_id
        self.clock = [datetime(2026, 8, 1, 9, 0, tzinfo=UTC)]
        self.store = psr.PilotSiteRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=self.id_generator)
        self.addCleanup(self.store.close)

    def create(self, tenant=TENANT_A, *, name=NAME, region=REGION,
               timezone=TIMEZONE, storage_capacity_litres=CAPACITY,
               reserve_floor_litres=RESERVE, actor=ACTOR, now=None):
        return self.store.create_site(
            tenant, name=name, region=region, timezone=timezone,
            storage_capacity_litres=storage_capacity_litres,
            reserve_floor_litres=reserve_floor_litres,
            actor=actor, now=now)

    def test_create_fields_default_allowlist_and_input_validation(self):
        self.assertEqual(self.store.allowed_regions,
                         tuple(sorted(psr.EXAMPLE_REGION_ALLOWLIST)))
        self.assertTrue(self.store.allowlist_is_example)
        self.assertEqual(self.store.allowlist_label, psr.EXAMPLE_ALLOWLIST_LABEL)
        self.assertEqual(self.store.allowlist_notice, psr.EXAMPLE_ALLOWLIST_NOTICE)

        site = self.create(
            name='  Synthetic Alpha Site  ', region='  Example-Region-Beta ',
            timezone=' Australia/Perth ', actor='  synthetic-a346-operator@example.invalid  ')
        self.assertEqual(site['tenant_id'], TENANT_A)
        self.assertEqual(site['site_id'], 'site_' + '0' * 23 + '1')
        self.assertEqual(site['name'], 'Synthetic Alpha Site')
        self.assertEqual(site['region'], 'example-region-beta')
        self.assertEqual(site['timezone'], 'Australia/Perth')
        self.assertAlmostEqual(site['storage_capacity_litres'], 500000.0)
        self.assertAlmostEqual(site['reserve_floor_litres'], 50000.0)
        self.assertEqual(site['status'], 'active')
        self.assertTrue(site['is_active'])
        self.assertFalse(site['is_decommissioned'])
        self.assertEqual(site['revision'], 1)
        self.assertEqual(site['created_by'], ACTOR)
        self.assertEqual(site['created_at'], '2026-08-01T09:00:00+00:00')
        self.assertEqual(site['updated_by'], ACTOR)
        self.assertEqual(site['updated_at'], '2026-08-01T09:00:00+00:00')
        self.assertIsNone(site['decommissioned_by'])
        self.assertIsNone(site['decommissioned_at'])
        self.assertIsNone(site['reactivated_by'])
        self.assertIsNone(site['reactivated_at'])
        self.assertTrue(site['region_allowlist_example_only'])
        self.assertEqual(site['region_allowlist_label'],
                         psr.EXAMPLE_ALLOWLIST_LABEL)
        self.assertEqual(site['region_allowlist_notice'],
                         psr.EXAMPLE_ALLOWLIST_NOTICE)
        self.assertEqual(site['external_calls'], 0)
        self.assertEqual(len(site['audit_events']), 1)
        event = site['audit_events'][0]
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['site_id'], site['site_id'])
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], '2026-08-01T09:00:00+00:00')
        self.assertEqual(event['detail'], {
            'name': 'Synthetic Alpha Site',
            'region': 'example-region-beta',
            'timezone': 'Australia/Perth',
            'storage_capacity_litres': 500000.0,
            'reserve_floor_litres': 50000.0,
            'status': 'active',
            'revision': 1,
        })
        self.assertEqual(self.store.get_site(TENANT_A, site['site_id']), site)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

        invalid_regions = [
            ('not-allowed', 'example-region-delta'),
            ('malformed_formula', '=REGION'),
            ('empty', ''),
            ('blank', '   '),
            ('too_long', 'r' * 65),
            ('non_text', 123),
            ('control', 'region\nnext'),
            ('secret_like', SECRET_TEXT),
        ]
        for label, region in invalid_regions:
            with self.subTest(kind='region', label=label):
                with self.assertRaises(psr.SiteRegionNotAllowedError
                                       if label == 'not-allowed'
                                       else psr.SiteValidationError) as caught:
                    self.create(region=region)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        for timezone_label in ('Mars/Olympus', 'UTC+8', '', '   ',
                               'A' * 65, 'Australia/Perth\n', 123,
                               SECRET_TEXT):
            with self.subTest(timezone=timezone_label):
                with self.assertRaises(psr.SiteValidationError) as caught:
                    self.create(timezone=timezone_label)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        bad_pairs = [
            (0, 0), (-1, 0), (True, 0), ('500000', 0),
            (float('nan'), 0), (float('inf'), 0), (10 ** 400, 0),
            (500000, -1), (500000, True), (500000, '50000'),
            (500000, float('nan')), (500000, float('inf')),
            (500000, 500000), (500000, 500001),
        ]
        for capacity, reserve in bad_pairs:
            with self.subTest(capacity=capacity, reserve=reserve):
                with self.assertRaises(psr.SiteValidationError):
                    self.create(storage_capacity_litres=capacity,
                                reserve_floor_litres=reserve)

        for bad_name in ('', '   ', None, 123, 'n' * 161, 'bad\nname',
                         SECRET_TEXT):
            with self.subTest(name=bad_name):
                with self.assertRaises(psr.SiteValidationError) as caught:
                    self.create(name=bad_name)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_tenant in (None, '', ' ten', 'ten ', 'ten a', 'ten\x00',
                           't' * 201, 123):
            with self.assertRaises(psr.SiteValidationError):
                self.create(tenant=bad_tenant)
        for bad_actor in ('', '   ', 123, 'a' * 255, 'bad\nactor',
                          SECRET_TEXT):
            with self.subTest(actor=bad_actor):
                with self.assertRaises(psr.SiteValidationError) as caught:
                    self.create(actor=bad_actor)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Rejected calls never create rows or events beyond the one good site.
        self.assertEqual(len(self.store.list_sites(TENANT_A)), 1)
        self.assertEqual(len(self.store.list_events(TENANT_A)), 1)
        self.assertEqual(len(self.store.list_sites(TENANT_B)), 0)

        custom_path = Path(self.tmp.name) / 'custom-regions.sqlite3'
        custom = psr.PilotSiteRegistry(
            custom_path, allowed_regions=['Site-Region-One', 'site-region-two'],
            allowlist_label='synthetic-custom-label',
            now=lambda: datetime(2026, 8, 1, 9, 0, tzinfo=UTC),
            id_generator=lambda prefix: prefix + '1' * 24)
        self.addCleanup(custom.close)
        self.assertEqual(custom.allowed_regions,
                         ('site-region-one', 'site-region-two'))
        self.assertFalse(custom.allowlist_is_example)
        self.assertEqual(custom.allowlist_label, 'synthetic-custom-label')
        self.assertEqual(custom.allowlist_notice, psr.CUSTOM_ALLOWLIST_NOTICE)
        custom_site = custom.create_site(
            TENANT_A, name='Synthetic Custom Region Site',
            region='SITE-REGION-ONE', timezone='UTC',
            storage_capacity_litres=1000, reserve_floor_litres=0,
            actor=ACTOR)
        self.assertEqual(custom_site['region'], 'site-region-one')
        self.assertFalse(custom_site['region_allowlist_example_only'])
        self.assertEqual(custom_site['region_allowlist_label'],
                         'synthetic-custom-label')
        self.assertEqual(custom_site['revision'], 1)
        with self.assertRaises(psr.SiteRegionNotAllowedError):
            custom.create_site(
                TENANT_A, name='Synthetic Example Region Not Allowed',
                region=REGION, timezone='UTC',
                storage_capacity_litres=1000, reserve_floor_litres=0,
                actor=ACTOR)

    def test_uniqueness_per_tenant_and_partial_updates(self):
        first = self.create()
        second = self.create(name='Synthetic Beta Site')
        self.assertEqual(first['revision'], 1)
        self.assertEqual(second['revision'], 1)
        before_events = self.store.list_events(TENANT_A)
        for variant in ('synthetic alpha site', '  Synthetic   ALPHA Site  ',
                        'SYNTHETIC ALPHA SITE'):
            with self.subTest(duplicate=variant):
                with self.assertRaises(psr.SiteConflictError) as caught:
                    self.create(name=variant)
                self.assertEqual(str(caught.exception),
                                 'Site name already exists in this tenant')
        self.assertEqual(len(self.store.list_sites(TENANT_A)), 2)
        self.assertEqual(self.store.list_events(TENANT_A), before_events)

        # Same name can exist independently in another tenant.
        foreign = self.create(TENANT_B, name='synthetic alpha site')
        self.assertEqual(foreign['tenant_id'], TENANT_B)
        self.assertEqual(foreign['status'], 'active')
        self.assertNotEqual(foreign['site_id'], first['site_id'])
        self.assertEqual(len(self.store.list_sites(TENANT_B)), 1)

        updated = self.store.update_site(
            TENANT_A, first['site_id'], actor=ACTOR_B,
            name='Synthetic Alpha Site Renamed',
            region='example-region-gamma', timezone='UTC',
            storage_capacity_litres=650000, reserve_floor_litres=70000,
            reason='Synthetic rename and capacity update',
            now='2026-08-01T10:00:00Z')
        self.assertEqual(updated['name'], 'Synthetic Alpha Site Renamed')
        self.assertEqual(updated['region'], 'example-region-gamma')
        self.assertEqual(updated['timezone'], 'UTC')
        self.assertAlmostEqual(updated['storage_capacity_litres'], 650000.0)
        self.assertAlmostEqual(updated['reserve_floor_litres'], 70000.0)
        self.assertEqual(updated['status'], 'active')
        self.assertEqual(updated['revision'], 2)
        self.assertEqual(updated['created_by'], ACTOR)
        self.assertEqual(updated['created_at'], '2026-08-01T09:00:00+00:00')
        self.assertEqual(updated['updated_by'], ACTOR_B)
        self.assertEqual(updated['updated_at'], '2026-08-01T10:00:00+00:00')
        self.assertEqual([e['action'] for e in updated['audit_events']],
                         ['created', 'updated'])
        update_event = updated['audit_events'][1]
        self.assertEqual(update_event['actor'], ACTOR_B)
        self.assertEqual(update_event['at'], '2026-08-01T10:00:00+00:00')
        self.assertEqual(update_event['detail'], {
            'changes': {
                'name': {'from': 'Synthetic Alpha Site',
                         'to': 'Synthetic Alpha Site Renamed'},
                'region': {'from': 'example-region-beta',
                           'to': 'example-region-gamma'},
                'timezone': {'from': 'Australia/Perth', 'to': 'UTC'},
                'storage_capacity_litres': {'from': 500000.0, 'to': 650000.0},
                'reserve_floor_litres': {'from': 50000.0, 'to': 70000.0},
            },
            'reason': 'Synthetic rename and capacity update',
            'revision': 2,
        })
        self.assertEqual(self.store.get_site(TENANT_A, second['site_id']),
                         second)
        self.assertEqual(self.store.get_site(TENANT_B, foreign['site_id']),
                         foreign)

        # Partial update changes only the supplied field and increments revision.
        partial = self.store.update_site(
            TENANT_A, first['site_id'], actor=ACTOR,
            reserve_floor_litres=75000, now='2026-08-01T10:05:00Z')
        self.assertAlmostEqual(partial['reserve_floor_litres'], 75000.0)
        self.assertAlmostEqual(partial['storage_capacity_litres'], 650000.0)
        self.assertEqual(partial['name'], 'Synthetic Alpha Site Renamed')
        self.assertEqual(partial['revision'], 3)
        self.assertEqual(partial['audit_events'][-1]['detail']['changes'], {
            'reserve_floor_litres': {'from': 70000.0, 'to': 75000.0}})
        self.assertIsNone(partial['audit_events'][-1]['detail']['reason'])

        # Name conflict on rename leaves the record and events unchanged.
        before = self.store.get_site(TENANT_A, first['site_id'])
        with self.assertRaises(psr.SiteConflictError) as caught:
            self.store.update_site(
                TENANT_A, first['site_id'], actor=ACTOR,
                name='  synthetic   BETA site  ', now='2026-08-01T10:06:00Z')
        self.assertEqual(str(caught.exception),
                         'Site name already exists in this tenant')
        self.assertEqual(self.store.get_site(TENANT_A, first['site_id']), before)

        # Cross-field capacity/reserve validation on partial updates.
        for kwargs in ({'reserve_floor_litres': 650000},
                       {'reserve_floor_litres': 700000},
                       {'storage_capacity_litres': 75000},
                       {'storage_capacity_litres': 1000},
                       {'storage_capacity_litres': 0},
                       {'reserve_floor_litres': -1}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(psr.SiteValidationError):
                    self.store.update_site(
                        TENANT_A, first['site_id'], actor=ACTOR, **kwargs)
        self.assertEqual(self.store.get_site(TENANT_A, first['site_id']), before)

        # No-op/empty updates and invalid ids are rejected without mutation.
        with self.assertRaises(psr.SiteValidationError):
            self.store.update_site(TENANT_A, first['site_id'], actor=ACTOR)
        with self.assertRaises(psr.SiteValidationError):
            self.store.update_site(
                TENANT_A, first['site_id'], actor=ACTOR,
                name=partial['name'], region=partial['region'],
                timezone=partial['timezone'],
                storage_capacity_litres=partial['storage_capacity_litres'],
                reserve_floor_litres=partial['reserve_floor_litres'])
        missing_id = 'site_' + 'f' * 24
        with self.assertRaises(psr.SiteNotFoundError) as caught:
            self.store.update_site(
                TENANT_A, missing_id, actor=ACTOR, name='Missing')
        self.assertEqual(str(caught.exception), 'Site not found')
        with self.assertRaises(psr.SiteValidationError):
            self.store.update_site(
                TENANT_A, 'not a site id', actor=ACTOR, name='Bad')
        self.assertEqual(self.store.get_site(TENANT_A, first['site_id']), before)

        # Decommissioned sites retain their name and cannot be updated.
        decommissioned = self.store.decommission_site(
            TENANT_A, first['site_id'], actor=ACTOR_B,
            reason='Synthetic retirement', now='2026-08-01T11:00:00Z')
        self.assertEqual(decommissioned['status'], 'decommissioned')
        with self.assertRaises(psr.SiteConflictError):
            self.create(name='synthetic alpha site renamed')
        with self.assertRaises(psr.SiteStateError) as caught:
            self.store.update_site(
                TENANT_A, first['site_id'], actor=ACTOR,
                name='Should Not Change', now='2026-08-01T11:05:00Z')
        self.assertEqual(
            str(caught.exception),
            'Decommissioned sites must be reactivated before update')
        self.assertEqual(self.store.get_site(TENANT_A, first['site_id']),
                         decommissioned)

        for bad_actor in ('', 'bad\nactor', SECRET_TEXT, 123):
            with self.assertRaises(psr.SiteValidationError) as caught:
                self.store.update_site(
                    TENANT_A, second['site_id'], actor=bad_actor,
                    name='No Change')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_reason in ('bad\nreason', SECRET_TEXT, 'r' * 501, 123):
            with self.assertRaises(psr.SiteValidationError) as caught:
                self.store.update_site(
                    TENANT_A, second['site_id'], actor=ACTOR,
                    name='Synthetic Second Rename', reason=bad_reason)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(self.store.get_site(TENANT_A, second['site_id']),
                         second)

    def test_lifecycle_filters_history_ordering_and_pagination(self):
        first = self.create(now='2026-08-01T09:00:00Z')
        second = self.create(
            name='Synthetic Beta Site', now='2026-08-01T09:01:00Z')
        foreign = self.create(
            TENANT_B, name='Synthetic Foreign Site', region='example-region-alpha',
            now='2026-08-01T09:02:00Z')
        decommissioned = self.store.decommission_site(
            TENANT_A, first['site_id'], actor=ACTOR_B,
            reason='Synthetic decommission', now='2026-08-01T10:00:00Z')
        self.assertEqual(decommissioned['status'], 'decommissioned')
        self.assertFalse(decommissioned['is_active'])
        self.assertTrue(decommissioned['is_decommissioned'])
        self.assertEqual(decommissioned['revision'], 2)
        self.assertEqual(decommissioned['updated_by'], ACTOR_B)
        self.assertEqual(decommissioned['updated_at'],
                         '2026-08-01T10:00:00+00:00')
        self.assertEqual(decommissioned['decommissioned_by'], ACTOR_B)
        self.assertEqual(decommissioned['decommissioned_at'],
                         '2026-08-01T10:00:00+00:00')
        self.assertIsNone(decommissioned['reactivated_by'])
        self.assertIsNone(decommissioned['reactivated_at'])
        self.assertEqual(decommissioned['external_calls'], 0)
        self.assertEqual([e['action'] for e in decommissioned['audit_events']],
                         ['created', 'decommissioned'])
        self.assertEqual(decommissioned['audit_events'][1]['detail'], {
            'from_status': 'active',
            'to_status': 'decommissioned',
            'reason': 'Synthetic decommission',
            'revision': 2,
        })
        with self.assertRaises(psr.SiteConflictError) as caught:
            self.store.decommission_site(
                TENANT_A, first['site_id'], actor=ACTOR_B)
        self.assertEqual(str(caught.exception),
                         'Site is already decommissioned')
        self.assertEqual(self.store.get_site(TENANT_A, first['site_id']),
                         decommissioned)

        reactivated = self.store.reactivate_site(
            TENANT_A, first['site_id'], actor=ACTOR,
            reason='Synthetic reactivation', now='2026-08-01T11:00:00Z')
        self.assertEqual(reactivated['status'], 'active')
        self.assertTrue(reactivated['is_active'])
        self.assertFalse(reactivated['is_decommissioned'])
        self.assertEqual(reactivated['revision'], 3)
        self.assertEqual(reactivated['updated_by'], ACTOR)
        self.assertEqual(reactivated['updated_at'],
                         '2026-08-01T11:00:00+00:00')
        self.assertEqual(reactivated['reactivated_by'], ACTOR)
        self.assertEqual(reactivated['reactivated_at'],
                         '2026-08-01T11:00:00+00:00')
        # Most recent decommission metadata stays visible with lifecycle events.
        self.assertEqual(reactivated['decommissioned_by'], ACTOR_B)
        self.assertEqual(reactivated['decommissioned_at'],
                         '2026-08-01T10:00:00+00:00')
        self.assertEqual([e['action'] for e in reactivated['audit_events']],
                         ['created', 'decommissioned', 'reactivated'])
        self.assertEqual(reactivated['audit_events'][2]['detail'], {
            'from_status': 'decommissioned',
            'to_status': 'active',
            'reason': 'Synthetic reactivation',
            'revision': 3,
        })
        with self.assertRaises(psr.SiteConflictError) as caught:
            self.store.reactivate_site(
                TENANT_A, first['site_id'], actor=ACTOR)
        self.assertEqual(str(caught.exception), 'Site is already active')
        self.assertEqual(self.store.get_site(TENANT_A, first['site_id']),
                         reactivated)
        # Active after reactivation can be updated again.
        updated = self.store.update_site(
            TENANT_A, first['site_id'], actor=ACTOR,
            storage_capacity_litres=550000,
            now='2026-08-01T11:05:00Z')
        self.assertEqual(updated['revision'], 4)
        self.assertAlmostEqual(updated['storage_capacity_litres'], 550000.0)
        self.assertEqual(updated['decommissioned_by'], ACTOR_B)

        # Decommission the second site to test lifecycle filters.
        second_out = self.store.decommission_site(
            TENANT_A, second['site_id'], actor=ACTOR,
            now='2026-08-01T12:00:00Z')
        self.assertEqual(second_out['status'], 'decommissioned')
        active = self.store.list_sites(TENANT_A, status='active')
        inactive = self.store.list_sites(TENANT_A, status='decommissioned')
        self.assertEqual([item['site_id'] for item in active],
                         [first['site_id']])
        self.assertEqual([item['site_id'] for item in inactive],
                         [second['site_id']])
        all_a = self.store.list_sites(TENANT_A)
        self.assertEqual([item['site_id'] for item in all_a],
                         [second['site_id'], first['site_id']])
        self.assertEqual(self.store.list_sites(TENANT_A,
                         region='example-region-beta'), all_a)
        self.assertEqual(self.store.list_sites(
            TENANT_A, region='example-region-alpha'), [])
        self.assertEqual(self.store.list_sites(TENANT_A, limit=1),
                         all_a[:1])
        self.assertEqual(self.store.list_sites(TENANT_A, limit=1, offset=1),
                         all_a[1:2])
        self.assertEqual(self.store.list_sites(TENANT_A, limit=0), all_a[:1])
        self.assertEqual(self.store.list_sites(TENANT_A, offset=999), [])
        for bad_status in ('archived', 'ACTIVE', '', 1):
            with self.assertRaises(psr.SiteValidationError):
                self.store.list_sites(TENANT_A, status=bad_status)
        with self.assertRaises(psr.SiteRegionNotAllowedError):
            self.store.list_sites(TENANT_A, region='example-region-unknown')
        with self.assertRaises(psr.SiteValidationError):
            self.store.list_sites(TENANT_A, region='=bad')

        # Chronological append-only history and own-tenant event filtering.
        events_a = self.store.list_events(TENANT_A)
        self.assertEqual([e['action'] for e in events_a], [
            'created', 'created', 'decommissioned', 'reactivated', 'updated',
            'decommissioned'])
        self.assertEqual(self.store.list_history(TENANT_A), events_a)
        self.assertEqual(
            self.store.list_events(TENANT_A, site_id=first['site_id']),
            reactivated['audit_events'] + [updated['audit_events'][-1]])
        self.assertEqual(
            self.store.list_events(TENANT_A, limit=2, offset=1),
            events_a[1:3])
        events_b = self.store.list_events(TENANT_B)
        self.assertEqual([e['action'] for e in events_b], ['created'])
        self.assertEqual(events_b[0]['tenant_id'], TENANT_B)
        self.assertEqual(self.store.list_events(
            TENANT_A, site_id=foreign['site_id']), [])
        self.assertEqual(self.store.list_sites(TENANT_B),
                         [self.store.get_site(TENANT_B, foreign['site_id'])])
        with self.assertRaises(psr.SiteValidationError):
            self.store.list_events(TENANT_B, site_id='bad id')

    def test_strict_tenant_isolation_foreign_missing_and_same_ids(self):
        isolated_path = Path(self.tmp.name) / 'tenant-isolation.sqlite3'
        ids = iter([
            'site_' + 'a' * 24,  # tenant A first
            'site_' + 'a' * 24,  # tenant B same id allowed
            'site_' + 'b' * 24,  # tenant A other
            'site_' + 'c' * 24,  # tenant B foreign-only
        ])
        store = psr.PilotSiteRegistry(
            isolated_path, now=lambda: datetime(2026, 8, 1, 9, 0, tzinfo=UTC),
            id_generator=lambda prefix: next(ids))
        self.addCleanup(store.close)
        a_first = store.create_site(
            TENANT_A, name='Synthetic Shared Name', region=REGION,
            timezone='UTC', storage_capacity_litres=1000,
            reserve_floor_litres=100, actor=ACTOR)
        b_first = store.create_site(
            TENANT_B, name='Synthetic Shared Name', region=REGION,
            timezone='UTC', storage_capacity_litres=2000,
            reserve_floor_litres=200, actor=ACTOR_B)
        a_other = store.create_site(
            TENANT_A, name='Synthetic Alpha Other', region=REGION,
            timezone='UTC', storage_capacity_litres=3000,
            reserve_floor_litres=300, actor=ACTOR)
        b_only = store.create_site(
            TENANT_B, name='Synthetic Beta Foreign Only', region=REGION,
            timezone='UTC', storage_capacity_litres=4000,
            reserve_floor_litres=400, actor=ACTOR_B)
        self.assertEqual(a_first['site_id'], b_first['site_id'])
        self.assertEqual(a_first['tenant_id'], TENANT_A)
        self.assertEqual(b_first['tenant_id'], TENANT_B)
        self.assertAlmostEqual(a_first['storage_capacity_litres'], 1000.0)
        self.assertAlmostEqual(b_first['storage_capacity_litres'], 2000.0)
        self.assertEqual([item['site_id'] for item in store.list_sites(TENANT_A)],
                         [a_other['site_id'], a_first['site_id']])
        self.assertEqual([item['site_id'] for item in store.list_sites(TENANT_B)],
                         [b_only['site_id'], b_first['site_id']])
        self.assertEqual(len(store.list_events(TENANT_A)), 2)
        self.assertEqual(len(store.list_events(TENANT_B)), 2)
        self.assertEqual(store.get_site(TENANT_A, b_only['site_id']), None)
        self.assertEqual(store.get_site(TENANT_B, a_other['site_id']), None)
        missing_id = 'site_' + 'f' * 24
        self.assertEqual(store.get_site(TENANT_A, missing_id), None)

        # Mutating tenant A's shared id never changes tenant B's same-id site.
        a_updated = store.update_site(
            TENANT_A, a_first['site_id'], actor=ACTOR_B,
            storage_capacity_litres=1500,
            now='2026-08-01T09:10:00Z')
        self.assertAlmostEqual(a_updated['storage_capacity_litres'], 1500.0)
        self.assertEqual(store.get_site(TENANT_B, b_first['site_id']), b_first)
        b_out = store.decommission_site(
            TENANT_B, b_first['site_id'], actor=ACTOR,
            now='2026-08-01T09:20:00Z')
        self.assertEqual(b_out['status'], 'decommissioned')
        self.assertEqual(store.get_site(TENANT_A, a_first['site_id']), a_updated)

        # Foreign and missing ids are indistinguishable for each mutation.
        for tenant, target in ((TENANT_A, b_only['site_id']),
                               (TENANT_A, missing_id)):
            label = 'foreign' if target == b_only['site_id'] else 'missing'
            with self.subTest(kind=label):
                before_b = store.get_site(TENANT_B, b_only['site_id'])
                with self.assertRaises(psr.SiteNotFoundError) as caught:
                    store.update_site(
                        tenant, target, actor=ACTOR, name='Should Not Apply')
                self.assertEqual(str(caught.exception), 'Site not found')
                self.assertEqual(caught.exception.status, 404)
                self.assertEqual(caught.exception.code, 'site_not_found')
                with self.assertRaises(psr.SiteNotFoundError) as caught:
                    store.decommission_site(tenant, target, actor=ACTOR)
                self.assertEqual(str(caught.exception), 'Site not found')
                with self.assertRaises(psr.SiteNotFoundError) as caught:
                    store.reactivate_site(tenant, target, actor=ACTOR)
                self.assertEqual(str(caught.exception), 'Site not found')
                self.assertEqual(store.get_site(TENANT_B, b_only['site_id']),
                                 before_b)
        self.assertEqual(store.get_site(TENANT_A, missing_id), None)
        self.assertEqual(store.get_site(TENANT_B, b_only['site_id']), b_only)
        self.assertEqual(store.list_events(TENANT_A, site_id=b_only['site_id']),
                         [])
        self.assertEqual(store.list_sites(TENANT_A, limit=999, offset=0),
                         [store.get_site(TENANT_A, a_other['site_id']),
                          a_updated])
        self.assertEqual(len(store.list_events(TENANT_A)), 3)
        self.assertEqual(len(store.list_events(TENANT_B)), 3)
        for bad_id in ('bad', '', ' site_' + 'a' * 24, 'site_' + 'G' * 24,
                       'site_a' + 'g' * 23):
            with self.assertRaises(psr.SiteValidationError) as caught:
                store.get_site(TENANT_A, bad_id)
            self.assertNotIn('bad', str(caught.exception))

    def test_injected_clock_no_external_calls_and_determinism(self):
        marker = Path(self.tmp.name) / 'synthetic-external-target.txt'
        marker.write_text('SYNTHETIC-A346-NO-EXTERNAL-CALLS', encoding='utf-8')
        with patch.object(socket, 'socket',
                          side_effect=AssertionError('no network')), \
             patch('http.client.HTTPConnection',
                   side_effect=AssertionError('no network')), \
             patch('urllib.request.urlopen',
                   side_effect=AssertionError('no network')), \
             patch('smtplib.SMTP',
                   side_effect=AssertionError('no smtp')):
            created = self.create()
            self.assertEqual(created['created_at'],
                             '2026-08-01T09:00:00+00:00')
            self.clock[0] = datetime(2026, 8, 1, 9, 5, tzinfo=UTC)
            updated = self.store.update_site(
                TENANT_A, created['site_id'], actor=ACTOR,
                reserve_floor_litres=55000,
                reason='Synthetic clock-driven update')
            self.assertEqual(updated['updated_at'],
                             '2026-08-01T09:05:00+00:00')
            # Explicit now overrides the injected clock.
            decommissioned = self.store.decommission_site(
                TENANT_A, created['site_id'], actor=ACTOR_B,
                reason='Synthetic explicit-time retirement',
                now='2026-08-01T10:00:00Z')
            self.assertEqual(decommissioned['decommissioned_at'],
                             '2026-08-01T10:00:00+00:00')
            self.clock[0] = datetime(2026, 8, 1, 10, 30, tzinfo=UTC)
            reactivated = self.store.reactivate_site(
                TENANT_A, created['site_id'], actor=ACTOR,
                reason='Synthetic explicit-time return',
                now='2026-08-01T11:00:00+00:00')
            self.assertEqual(reactivated['reactivated_at'],
                             '2026-08-01T11:00:00+00:00')
            self.assertEqual([e['at'] for e in reactivated['audit_events']], [
                '2026-08-01T09:00:00+00:00',
                '2026-08-01T09:05:00+00:00',
                '2026-08-01T10:00:00+00:00',
                '2026-08-01T11:00:00+00:00',
            ])
            for record in (created, updated, decommissioned, reactivated):
                self.assertEqual(record['external_calls'], 0)
                blob = json.dumps(record, allow_nan=False)
                self.assertNotIn(SECRET_MARKER, blob)
                self.assertNotIn(self.tmp.name, blob)
            self.assertEqual(
                self.store.get_site(TENANT_A, created['site_id']),
                reactivated)
            self.assertEqual(
                self.store.get_site(TENANT_A, created['site_id']),
                self.store.get_site(TENANT_A, created['site_id']))
        self.assertEqual(marker.read_text(encoding='utf-8'),
                         'SYNTHETIC-A346-NO-EXTERNAL-CALLS')

        # Identical deterministic inputs/date clocks produce identical output.
        def fixed_id(prefix):
            return prefix + '9' * 24

        with psr.PilotSiteRegistry(
                ':memory:', now=lambda: date(2026, 8, 1),
                id_generator=fixed_id) as one, \
             psr.PilotSiteRegistry(
                ':memory:', now=lambda: date(2026, 8, 1),
                id_generator=fixed_id) as two:
            a = one.create_site(
                TENANT_A, name='Synthetic Deterministic Site', region=REGION,
                timezone='UTC', storage_capacity_litres=1000,
                reserve_floor_litres=100, actor=ACTOR)
            b = two.create_site(
                TENANT_A, name='Synthetic Deterministic Site', region=REGION,
                timezone='UTC', storage_capacity_litres=1000,
                reserve_floor_litres=100, actor=ACTOR)
            self.assertEqual(a, b)
            self.assertEqual(a['site_id'], 'site_' + '9' * 24)
            self.assertEqual(a['created_at'], '2026-08-01T00:00:00+00:00')
            a2 = one.decommission_site(
                TENANT_A, a['site_id'], actor=ACTOR_B,
                now='2026-08-01T01:00:00Z')
            b2 = two.decommission_site(
                TENANT_A, b['site_id'], actor=ACTOR_B,
                now='2026-08-01T01:00:00Z')
            self.assertEqual(a2, b2)
        self.assertEqual(psr.LIFECYCLE_STATES, ('active', 'decommissioned'))
        self.assertEqual(psr.EVENT_ACTIONS, (
            'created', 'updated', 'decommissioned', 'reactivated'))

    def test_triggers_persistence_secret_free_errors_and_memory_custom(self):
        created = self.create(now='2026-08-01T09:00:00Z')
        updated = self.store.update_site(
            TENANT_A, created['site_id'], actor=ACTOR_B,
            name='Synthetic Persisted Site', region='example-region-gamma',
            storage_capacity_litres=600000,
            now='2026-08-01T09:30:00Z')
        events = self.store.list_events(TENANT_A)
        self.store.close()
        reopened = psr.PilotSiteRegistry(
            self.path, now=lambda: datetime(2026, 8, 1, 13, 0, tzinfo=UTC))
        self.addCleanup(reopened.close)
        self.assertEqual(
            reopened.get_site(TENANT_A, created['site_id']), updated)
        self.assertEqual(reopened.list_sites(TENANT_A), [updated])
        self.assertEqual(reopened.list_events(TENANT_A), events)
        self.assertEqual(reopened.list_history(TENANT_A), events)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

        # SQLite triggers retain records/events and block tampering/illegal state.
        with sqlite3.connect(self.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {psr.SITES_TABLE}')
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {psr.SITES_TABLE} SET tenant_id=? '
                    'WHERE tenant_id=? AND site_id=?',
                    ('tampered', TENANT_A, created['site_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {psr.SITES_TABLE} SET site_id=? '
                    'WHERE tenant_id=? AND site_id=?',
                    ('site_' + 'e' * 24, TENANT_A, created['site_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {psr.SITES_TABLE} SET created_by=? '
                    'WHERE tenant_id=? AND site_id=?',
                    ('tampered', TENANT_A, created['site_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {psr.SITES_TABLE} SET revision=? '
                    'WHERE tenant_id=? AND site_id=?',
                    (1, TENANT_A, created['site_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {psr.SITES_TABLE} SET status=? '
                    'WHERE tenant_id=? AND site_id=?',
                    ('active', TENANT_A, created['site_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {psr.EVENTS_TABLE}')
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {psr.EVENTS_TABLE} SET actor=? WHERE event_id=1',
                    ('tampered',))
        self.assertEqual(
            reopened.get_site(TENANT_A, created['site_id']), updated)
        self.assertEqual(reopened.list_events(TENANT_A), events)

        # Secret-free errors never echo markers/values/storage paths.
        bad_cases = [
            lambda: reopened.create_site(
                TENANT_A, name=SECRET_TEXT, region=REGION, timezone='UTC',
                storage_capacity_litres=1, reserve_floor_litres=0, actor=ACTOR),
            lambda: reopened.create_site(
                TENANT_A, name='Synthetic Secret Actor', region=REGION,
                timezone='UTC', storage_capacity_litres=1,
                reserve_floor_litres=0, actor=SECRET_TEXT),
            lambda: reopened.update_site(
                TENANT_A, created['site_id'], actor=SECRET_TEXT,
                name='No'),
            lambda: reopened.update_site(
                TENANT_A, created['site_id'], actor=ACTOR,
                region="bad region"),
            lambda: reopened.decommission_site(
                TENANT_A, created['site_id'], actor=ACTOR, reason=SECRET_TEXT),
            lambda: reopened.reactivate_site(
                TENANT_A, created['site_id'], actor=ACTOR, reason=SECRET_TEXT),
            lambda: reopened.create_site(
                TENANT_A, name='Synthetic Bad Timezone', region=REGION,
                timezone=SECRET_TEXT, storage_capacity_litres=1,
                reserve_floor_litres=0, actor=ACTOR),
        ]
        for index, action in enumerate(bad_cases):
            with self.subTest(index=index):
                with self.assertRaises(psr.SiteValidationError) as caught:
                    action()
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
                self.assertNotIn(self.tmp.name, str(caught.exception))

        bad_clock_factory = psr.PilotSiteRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock_factory.close)
        with self.assertRaises(psr.SiteValidationError) as caught:
            bad_clock_factory.create_site(
                TENANT_A, name='Synthetic Bad Clock', region=REGION,
                timezone='UTC', storage_capacity_litres=1,
                reserve_floor_litres=0, actor=ACTOR)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for clock_value in (None, True, 'not-a-date',
                            datetime(2026, 8, 1), float('nan')):
            store = psr.PilotSiteRegistry(':memory:', now=lambda: clock_value)
            self.addCleanup(store.close)
            with self.assertRaises(psr.SiteValidationError) as caught:
                store.create_site(
                    TENANT_A, name='Synthetic Invalid Clock Input',
                    region=REGION, timezone='UTC',
                    storage_capacity_litres=1, reserve_floor_litres=0,
                    actor=ACTOR)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        bad_generator = psr.PilotSiteRegistry(
            ':memory:', id_generator=lambda prefix: 123)
        self.addCleanup(bad_generator.close)
        with self.assertRaises(psr.SiteValidationError) as caught:
            bad_generator.create_site(
                TENANT_A, name='Synthetic Bad Generator', region=REGION,
                timezone='UTC', storage_capacity_litres=1,
                reserve_floor_litres=0, actor=ACTOR)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        raising_generator = psr.PilotSiteRegistry(
            ':memory:', id_generator=lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(raising_generator.close)
        with self.assertRaises(psr.SiteValidationError) as caught:
            raising_generator.create_site(
                TENANT_A, name='Synthetic Raising Generator', region=REGION,
                timezone='UTC', storage_capacity_litres=1,
                reserve_floor_litres=0, actor=ACTOR)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        bad_path = Path(self.tmp.name) / 'directory-not-a-db'
        bad_path.mkdir()
        with self.assertRaises(psr.SiteStorageError) as caught:
            psr.PilotSiteRegistry(bad_path).close()
        self.assertEqual(str(caught.exception),
                         'Site registry storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        closed = psr.PilotSiteRegistry(':memory:')
        closed.close()
        with self.assertRaises(psr.SiteStorageError):
            closed.get_site(TENANT_A, created['site_id'])
        with self.assertRaises(psr.SiteStorageError):
            closed.list_sites(TENANT_A)
        with self.assertRaises(psr.SiteStorageError):
            closed.create_site(
                TENANT_A, name='Synthetic Closed', region=REGION,
                timezone='UTC', storage_capacity_litres=1,
                reserve_floor_litres=0, actor=ACTOR)

        # Constructor validation for allowlists, labels, clocks and generators.
        for kwargs in (
            {'allowed_regions': []},
            {'allowed_regions': 'example-region-alpha'},
            {'allowed_regions': ['Duplicate', 'duplicate']},
            {'allowed_regions': ['bad region']},
            {'allowed_regions': [123]},
            {'allowed_regions': ['r%02d' % i for i in range(65)]},
            {'allowed_regions': ['custom-region'],
             'allowlist_label': psr.EXAMPLE_ALLOWLIST_LABEL},
            {'allowed_regions': ['custom-region'], 'allowlist_label': 'bad\nlabel'},
            {'now': 'not-callable'},
            {'id_generator': 'not-callable'},
        ):
            with self.subTest(constructor=kwargs):
                with self.assertRaises(psr.SiteValidationError):
                    psr.PilotSiteRegistry(':memory:', **kwargs)

        # Memory store with custom allowlist and context manager behavior.
        with psr.PilotSiteRegistry(
                ':memory:', allowed_regions=['Custom-Region-Only'],
                allowlist_label='synthetic-custom-label',
                now=lambda: date(2026, 8, 1),
                id_generator=lambda prefix: prefix + '5' * 24) as custom:
            record = custom.create_site(
                TENANT_A, name='Synthetic Memory Custom Site',
                region='CUSTOM-REGION-ONLY', timezone='UTC',
                storage_capacity_litres=2500, reserve_floor_litres=250,
                actor=ACTOR)
            self.assertEqual(record['site_id'], 'site_' + '5' * 24)
            self.assertEqual(record['region'], 'custom-region-only')
            self.assertFalse(record['region_allowlist_example_only'])
            self.assertEqual(record['region_allowlist_label'],
                             'synthetic-custom-label')
            self.assertEqual(record['region_allowlist_notice'],
                             psr.CUSTOM_ALLOWLIST_NOTICE)
            self.assertEqual(record['created_at'],
                             '2026-08-01T00:00:00+00:00')
            self.assertEqual(custom.list_events(TENANT_A)[0]['action'],
                             'created')
        self.assertTrue(custom._closed)


if __name__ == '__main__':
    unittest.main()
