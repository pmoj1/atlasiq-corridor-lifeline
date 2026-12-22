"""A455 deterministic synthetic tests for tenant SSO config metadata backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real identity
provider, certificates, keys, secrets, credentials, network, email,
deployment or external calls. Covers tenant-scoped SSO metadata configs:
provider label (saml/oidc), issuer/entity label, enabled/disabled lifecycle,
caller-supplied attribute-mapping labels, strict tenant isolation,
append-only audit events, private SQLite 0600/0700 via prepare_private_sqlite,
aware UTC/injected clock, fixed secret-free errors, rejected certificate/key/
secret/URL inputs, honesty flags, and deterministic no-external-call output.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import http.client
import io
import json
from pathlib import Path
from unittest.mock import patch
import smtplib
import socket
import sqlite3
import stat
import tempfile
import threading
import unittest

from corridor_lifeline import pilot_sso_config as sso

UTC = timezone.utc
T0 = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
T1 = T0 + timedelta(hours=1)
T2 = T0 + timedelta(hours=2)
T3 = T0 + timedelta(hours=3)
TENANT_A = 'ten_a455_alpha'
TENANT_B = 'ten_a455_beta'
ACTOR = 'synthetic-sso-admin'
ACTOR_B = 'synthetic-sso-operator'
SECRET_MARKER = 'SYNTHETIC-A455-SECRET-MARKER-9d3f'
SECRET_TEXT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://idp.example.test/synthetic'

CONFIG_KEYS = {
    'config_id', 'tenant_id', 'provider_label', 'issuer_label',
    'attribute_mappings', 'attribute_mapping_count', 'status',
    'is_enabled', 'is_disabled', 'created_at', 'created_by', 'updated_at',
    'updated_by', 'status_changed_at', 'enabled_at', 'disabled_at',
    'revision', 'record_source', 'metadata_only', 'labels_only',
    'certificates_stored', 'secret_material_stored', 'real_idp_calls',
    'real_sso_claimed', 'external_calls', 'notice',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'config_id', 'action', 'actor', 'at', 'detail',
}


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def generated_id(number):
    return sso.CONFIG_ID_PREFIX + format(number, '024x')


def next_id_generator():
    counter = [0]

    def generate(prefix):
        counter[0] += 1
        return prefix + format(counter[0], '024x')

    return generate


class PilotSSOConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'sso-config.sqlite3'
        self.clock = [T0]
        self.store = sso.PilotSSOConfigRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id_generator())
        self.addCleanup(self.store.close)

    def valid_mappings(self):
        return {
            'Email': '  mail  ',
            'display name': 'displayName',
            'role': 'role',
        }

    def cleaned_mappings(self):
        return {
            'Email': 'mail',
            'display name': 'displayName',
            'role': 'role',
        }

    def create(self, tenant=TENANT_A, store=None, **overrides):
        target = self.store if store is None else store
        kwargs = {
            'provider_label': 'saml',
            'issuer_label': 'Synthetic-SAML-Entity',
            'attribute_mappings': self.valid_mappings(),
            'actor': ACTOR,
            'at': None,
            'config_id': None,
        }
        kwargs.update(overrides)
        return target.create_config(tenant, **kwargs)

    def expected_config(self, **overrides):
        values = {
            'config_id': generated_id(1),
            'tenant_id': TENANT_A,
            'provider_label': 'saml',
            'issuer_label': 'Synthetic-SAML-Entity',
            'attribute_mappings': self.cleaned_mappings(),
            'attribute_mapping_count': 3,
            'status': 'disabled',
            'is_enabled': False,
            'is_disabled': True,
            'created_at': iso(T0),
            'created_by': ACTOR,
            'updated_at': iso(T0),
            'updated_by': ACTOR,
            'status_changed_at': iso(T0),
            'enabled_at': None,
            'disabled_at': None,
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'metadata_only': True,
            'labels_only': True,
            'certificates_stored': False,
            'secret_material_stored': False,
            'real_idp_calls': 0,
            'real_sso_claimed': False,
            'external_calls': 0,
            'notice': sso.SSO_CONFIG_NOTICE,
        }
        values.update(overrides)
        return values

    def test_create_exact_fields_metadata_labels_and_events(self):
        config = self.create(
            issuer_label='  Synthetic-SAML-Entity  ',
            actor='  synthetic-sso-admin  ',
        )
        self.assertEqual(set(config), CONFIG_KEYS)
        self.assertEqual(len(config), 26)
        self.assertEqual(config, self.expected_config())
        self.assertEqual(list(config['attribute_mappings']), [
            'Email', 'display name', 'role'])
        self.assertEqual(
            self.store.get_config(TENANT_A, config['config_id']), config)
        self.assertEqual(
            self.store.get(TENANT_A, config['config_id']), config)
        self.assertEqual(self.store.list_configs(TENANT_A), {
            'items': [config], 'count': 1,
        })
        self.assertEqual(self.store.list(TENANT_A), {
            'items': [config], 'count': 1,
        })
        events = self.store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0], {
            'event_id': 1,
            'tenant_id': TENANT_A,
            'config_id': generated_id(1),
            'action': 'created',
            'actor': ACTOR,
            'at': iso(T0),
            'detail': {
                'provider_label': 'saml',
                'issuer_label': 'Synthetic-SAML-Entity',
                'attribute_mappings': self.cleaned_mappings(),
                'status': 'disabled',
                'revision': 1,
            },
        })
        self.assertEqual(self.store.list_history(TENANT_A), events)
        self.assertEqual(self.store.list_audit(TENANT_A), events)
        self.assertFalse(config['certificates_stored'])
        self.assertFalse(config['secret_material_stored'])
        self.assertEqual(config['real_idp_calls'], 0)
        self.assertFalse(config['real_sso_claimed'])
        for forbidden_field in (
            'certificate', 'certificates', 'private_key', 'public_key',
            'client_secret', 'secret', 'password', 'token', 'metadata_url',
            'idp_url', 'saml_assertion', 'oidc_tokens',
        ):
            self.assertNotIn(forbidden_field, config)

    def test_provider_issuer_mapping_and_input_validation(self):
        oidc = self.create(
            provider_label='oidc', issuer_label='Synthetic-OIDC-Issuer',
            attribute_mappings=None)
        self.assertEqual(oidc['provider_label'], 'oidc')
        self.assertEqual(oidc['issuer_label'], 'Synthetic-OIDC-Issuer')
        self.assertEqual(oidc['attribute_mappings'], {})
        self.assertEqual(oidc['attribute_mapping_count'], 0)
        empty_mapping = self.create(
            provider_label='saml', issuer_label='Empty-Mapping',
            attribute_mappings={})
        self.assertEqual(empty_mapping['attribute_mappings'], {})

        before = self.store.list_configs(TENANT_A, limit=500)
        before_events = self.store.list_events(TENANT_A, limit=500)

        def invalid(**overrides):
            kwargs = {
                'provider_label': 'saml',
                'issuer_label': 'Synthetic-Valid-Entity',
                'attribute_mappings': {'role': 'role'},
                'actor': ACTOR,
                'at': None,
                'config_id': None,
            }
            kwargs.update(overrides)
            with self.assertRaises(sso.SSOConfigValidationError) as caught:
                self.store.create_config(TENANT_A, **kwargs)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        for provider in (
            '', 'SAML', 'OIDC', 'ldap', 'google', None, 123, True,
            SECRET_TEXT, URL_FIXTURE,
        ):
            with self.subTest(provider=provider):
                invalid(provider_label=provider)

        for issuer in (
            '', '   ', None, 123, 'i' * 161, 'bad\nissuer',
            SECRET_TEXT, EMAIL_FIXTURE, PHONE_FIXTURE, URL_FIXTURE,
            '\ud800',
        ):
            with self.subTest(issuer=issuer):
                invalid(issuer_label=issuer)

        invalid_mappings = [
            [], 'role=role', ('role', 'role'), 123,
            {1: 'role'}, {'role': 123}, {'': 'role'},
            {'role': '   '}, {'k' * 81: 'role'},
            {'role': 'v' * 161}, {'bad\nkey': 'role'},
            {'role': 'bad\nvalue'},
            {'role': SECRET_TEXT},
            {'key' + SECRET_MARKER: 'role'},
            {'role': SECRET_TEXT},
            {'Email': EMAIL_FIXTURE},
            {'Website': URL_FIXTURE},
            {'Phone': PHONE_FIXTURE},
            {'Email': 'mail', ' email ': 'mail2'},
            {f'attr{index}': 'claim'
             for index in range(sso.MAX_ATTRIBUTE_MAPPINGS + 1)},
        ]
        for key in (
            'certificate', 'cert', 'private_key', 'public_key',
            'signing_key', 'encryption_key', 'api_key', 'client_secret',
            'secret', 'password', 'token', 'credential', 'key',
            'SAML_Certificate',
        ):
            invalid_mappings.append({key: 'claim'})
        for mapping in invalid_mappings:
            with self.subTest(mapping=mapping):
                invalid(attribute_mappings=mapping)

        invalid_tenants = (
            '', '   ', ' bad', 'bad tenant', 'x' * 201, None, 123,
            SECRET_TEXT, EMAIL_FIXTURE, PHONE_FIXTURE, True,
        )
        for tenant in invalid_tenants:
            with self.subTest(tenant=tenant):
                with self.assertRaises(
                        sso.SSOConfigValidationError) as caught:
                    self.create(tenant=tenant)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        for actor in (
            '', '   ', 123, 'a' * 255, 'bad\nactor', True,
        ):
            with self.subTest(actor=actor):
                invalid(actor=actor)
        for config_id in (
            'bad', sso.CONFIG_ID_PREFIX + 'A' * 24,
            sso.CONFIG_ID_PREFIX + 'a' * 23, 123, SECRET_TEXT,
        ):
            with self.subTest(config_id=config_id):
                invalid(config_id=config_id)

        for extra_key, extra_value in (
            ('certificate', EMAIL_FIXTURE),
            ('certificates', ['synthetic-cert']),
            ('private_key', SECRET_TEXT),
            ('client_secret', SECRET_TEXT),
            ('secret', SECRET_TEXT),
            ('metadata_url', URL_FIXTURE),
            ('idp_url', URL_FIXTURE),
            ('signing_key', SECRET_TEXT),
            ('token', SECRET_TEXT),
            ('real_sso', True),
            ('email', EMAIL_FIXTURE),
            ('phone', PHONE_FIXTURE),
            ('raw_idp_response', SECRET_TEXT),
            ('saml_assertion', SECRET_TEXT),
        ):
            with self.subTest(extra_key=extra_key):
                kwargs = {
                    'provider_label': 'saml',
                    'issuer_label': 'Synthetic-Valid-Entity',
                    'attribute_mappings': {'role': 'role'},
                    'actor': ACTOR, 'at': None, 'config_id': None,
                }
                kwargs[extra_key] = extra_value
                with self.assertRaises(
                        sso.SSOConfigValidationError) as caught:
                    self.store.create_config(TENANT_A, **kwargs)
                self.assertEqual(str(caught.exception),
                                 'Unsupported fields are not accepted')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        self.assertEqual(
            self.store.list_configs(TENANT_A, limit=500), before)
        self.assertEqual(
            self.store.list_events(TENANT_A, limit=500), before_events)

        squashed = self.create(
            provider_label='saml', issuer_label='Squashed-Entity',
            attribute_mappings={
                ' role ': '  role  ',
                'Email': '  mail ',
                'display name': ' displayName ',
            })
        self.assertEqual(squashed['attribute_mappings'], {
            'display name': 'displayName',
            'Email': 'mail',
            'role': 'role',
        })
        self.assertEqual(squashed['attribute_mapping_count'], 3)

        redacted = self.create(
            provider_label='oidc', issuer_label='Redacted-Actor',
            attribute_mappings={}, actor=SECRET_TEXT)
        self.assertEqual(redacted['created_by'], sso.REDACTED)
        redacted_event = self.store.list_events(
            TENANT_A, redacted['config_id'])[0]
        self.assertEqual(redacted_event['actor'], sso.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(redacted))

    def test_enabled_disabled_lifecycle_idempotency_events(self):
        config = self.create()
        same_disabled = self.store.disable_config(
            TENANT_A, config['config_id'], actor=ACTOR_B, at=T1)
        self.assertEqual(same_disabled, config)
        self.assertEqual(len(self.store.list_events(TENANT_A)), 1)

        enabled = self.store.enable_config(
            TENANT_A, config['config_id'], actor=ACTOR_B, at=T1)
        self.assertEqual(enabled['status'], 'enabled')
        self.assertTrue(enabled['is_enabled'])
        self.assertFalse(enabled['is_disabled'])
        self.assertEqual(enabled['revision'], 2)
        self.assertEqual(enabled['enabled_at'], iso(T1))
        self.assertIsNone(enabled['disabled_at'])
        self.assertEqual(enabled['updated_at'], iso(T1))
        self.assertEqual(enabled['updated_by'], ACTOR_B)
        self.assertEqual(enabled['status_changed_at'], iso(T1))
        self.assertEqual(enabled['created_at'], iso(T0))
        events = self.store.list_events(TENANT_A)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[1], {
            'event_id': 2, 'tenant_id': TENANT_A,
            'config_id': config['config_id'],
            'action': 'status_changed', 'actor': ACTOR_B, 'at': iso(T1),
            'detail': {
                'from_status': 'disabled', 'to_status': 'enabled',
                'revision': 2,
            },
        })
        self.assertEqual(
            self.store.get_config(TENANT_A, config['config_id']), enabled)

        same_enabled = self.store.set_status(
            TENANT_A, config['config_id'], 'enabled', actor=ACTOR, at=T2)
        self.assertEqual(same_enabled, enabled)
        self.assertEqual(len(self.store.list_events(TENANT_A)), 2)

        disabled = self.store.set_status(
            TENANT_A, config['config_id'], 'disabled', actor=ACTOR, at=T2)
        self.assertEqual(disabled['status'], 'disabled')
        self.assertFalse(disabled['is_enabled'])
        self.assertTrue(disabled['is_disabled'])
        self.assertEqual(disabled['revision'], 3)
        self.assertEqual(disabled['enabled_at'], iso(T1))
        self.assertEqual(disabled['disabled_at'], iso(T2))
        self.assertEqual(disabled['updated_at'], iso(T2))
        self.assertEqual(disabled['updated_by'], ACTOR)
        self.assertEqual(disabled['status_changed_at'], iso(T2))
        events = self.store.list_events(TENANT_A)
        self.assertEqual(len(events), 3)
        self.assertEqual(events[2]['detail'], {
            'from_status': 'enabled', 'to_status': 'disabled',
            'revision': 3,
        })

        reenabled = self.store.set_status(
            TENANT_A, config['config_id'], 'enabled', actor=ACTOR_B, at=T3)
        self.assertEqual(reenabled['revision'], 4)
        self.assertEqual(reenabled['enabled_at'], iso(T3))
        self.assertEqual(reenabled['disabled_at'], iso(T2))
        self.assertEqual(len(self.store.list_events(TENANT_A)), 4)

        final_disabled = self.store.update_status(
            TENANT_A, config['config_id'], 'disabled', actor=ACTOR,
            at=T3 + timedelta(minutes=5))
        self.assertEqual(final_disabled['revision'], 5)
        self.assertEqual(final_disabled['enabled_at'], iso(T3))
        self.assertEqual(
            final_disabled['disabled_at'],
            iso(T3 + timedelta(minutes=5)))
        self.assertEqual(len(self.store.list_events(TENANT_A)), 5)

        for bad_status in ('paused', '', None, SECRET_TEXT):
            with self.assertRaises(sso.SSOConfigValidationError) as caught:
                self.store.set_status(
                    TENANT_A, config['config_id'], bad_status)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        missing = sso.CONFIG_ID_PREFIX + 'f' * 24
        for action in (
            lambda: self.store.set_status(
                TENANT_A, missing, 'enabled'),
            lambda: self.store.enable_config(TENANT_A, missing),
            lambda: self.store.disable_config(TENANT_A, missing),
        ):
            with self.assertRaises(sso.SSOConfigNotFoundError) as caught:
                action()
            self.assertEqual(str(caught.exception),
                             'SSO configuration not found')
            self.assertEqual(caught.exception.status, 404)
            self.assertEqual(caught.exception.code, 'sso_config_not_found')
        self.assertIsNone(self.store.get_config(TENANT_A, missing))
        self.assertIsNone(self.store.get(TENANT_A, missing))

        second = self.create(
            provider_label='oidc', issuer_label='Second-IdP',
            attribute_mappings={'sub': 'subject'})
        history = self.store.list_events(TENANT_A)
        self.assertEqual(len(history), 6)
        self.assertEqual(
            len(self.store.list_events(TENANT_A, action='created')), 2)
        self.assertEqual(
            len(self.store.list_events(TENANT_A, action='status_changed')),
            4)
        self.assertEqual(
            len(self.store.list_events(
                TENANT_A, config_id=config['config_id'])), 5)
        self.assertEqual(
            len(self.store.list_events(
                TENANT_A, config_id=second['config_id'])), 1)
        self.assertEqual(
            self.store.list_events(TENANT_A, limit=2, offset=1),
            history[1:3])
        self.assertEqual(self.store.list_events(TENANT_A, offset=6), [])
        self.assertNotEqual(
            self.store.get_config(TENANT_A, second['config_id']),
            config)

    def test_list_filters_pagination_and_validation(self):
        c1 = self.create(
            provider_label='saml', issuer_label='Shared-IdP',
            attribute_mappings={'role': 'role'}, at=T0)
        c2 = self.create(
            provider_label='oidc', issuer_label='Other-IdP',
            attribute_mappings={'role': 'role'}, at=T0 + timedelta(minutes=1))
        c3 = self.create(
            provider_label='saml', issuer_label='  shared-idp  ',
            attribute_mappings={}, at=T0 + timedelta(minutes=2))
        c4 = self.create(
            provider_label='oidc', issuer_label='Third-IdP',
            attribute_mappings={}, at=T0 + timedelta(minutes=3))
        c2_enabled = self.store.enable_config(
            TENANT_A, c2['config_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=4))
        c4_enabled = self.store.enable_config(
            TENANT_A, c4['config_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=5))

        def ids(result):
            return [item['config_id'] for item in result['items']]

        all_configs = self.store.list_configs(TENANT_A)
        self.assertEqual(ids(all_configs), [
            c4['config_id'], c3['config_id'], c2['config_id'],
            c1['config_id'],
        ])
        self.assertEqual(all_configs['count'], 4)
        self.assertEqual(
            ids(self.store.list_configs(TENANT_A, provider_label='saml')),
            [c3['config_id'], c1['config_id']])
        self.assertEqual(
            ids(self.store.list_configs(TENANT_A, provider_label='oidc')),
            [c4['config_id'], c2['config_id']])
        self.assertEqual(
            ids(self.store.list_configs(TENANT_A, status='enabled')),
            [c4['config_id'], c2['config_id']])
        self.assertEqual(
            ids(self.store.list_configs(TENANT_A, status='disabled')),
            [c3['config_id'], c1['config_id']])
        self.assertEqual(
            ids(self.store.list_configs(TENANT_A, enabled=True)),
            [c4['config_id'], c2['config_id']])
        self.assertEqual(
            ids(self.store.list_configs(TENANT_A, enabled=False)),
            [c3['config_id'], c1['config_id']])
        self.assertEqual(
            ids(self.store.list_configs(
                TENANT_A, issuer_label='  shared-idp  ')),
            [c3['config_id'], c1['config_id']])
        self.assertEqual(
            ids(self.store.list_configs(
                TENANT_A, provider_label='saml', status='disabled',
                issuer_label='shared-idp')),
            [c3['config_id'], c1['config_id']])
        self.assertEqual(
            ids(self.store.list_configs(
                TENANT_A, provider_label='saml', enabled=True)), [])
        self.assertEqual(
            ids(self.store.list_configs(
                TENANT_A, limit=2)), [c4['config_id'], c3['config_id']])
        self.assertEqual(
            ids(self.store.list_configs(
                TENANT_A, limit=2, offset=2)),
            [c2['config_id'], c1['config_id']])
        self.assertEqual(
            self.store.list_configs(TENANT_A, limit=2, offset=4),
            {'items': [], 'count': 0})
        self.assertEqual(
            self.store.list(TENANT_A), all_configs)
        self.assertEqual(
            self.store.get_config(TENANT_A, c2['config_id']), c2_enabled)
        self.assertEqual(
            self.store.get_config(TENANT_A, c4['config_id']), c4_enabled)

        for kwargs in (
            {'provider_label': 'ldap'},
            {'provider_label': 'SAML'},
            {'provider_label': SECRET_TEXT},
            {'status': 'paused'},
            {'status': ''},
            {'status': SECRET_TEXT},
            {'enabled': 'yes'}, {'enabled': 1}, {'enabled': 0},
            {'issuer_label': ''}, {'issuer_label': EMAIL_FIXTURE},
            {'issuer_label': SECRET_TEXT},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'limit': '2'}, {'offset': -1}, {'offset': 100001},
            {'offset': True}, {'offset': '0'},
        ):
            with self.subTest(list_configs=kwargs):
                with self.assertRaises(
                        sso.SSOConfigValidationError) as caught:
                    self.store.list_configs(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'config_id': 'bad'}, {'config_id': SECRET_TEXT},
            {'action': 'deleted'}, {'action': SECRET_TEXT},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'limit': '2'}, {'offset': -1}, {'offset': 100001},
            {'offset': True}, {'offset': '0'},
        ):
            with self.subTest(list_events=kwargs):
                with self.assertRaises(
                        sso.SSOConfigValidationError) as caught:
                    self.store.list_events(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_strict_tenant_isolation_same_ids_status_and_events(self):
        shared_id = sso.CONFIG_ID_PREFIX + 'a' * 24
        b_only_id = sso.CONFIG_ID_PREFIX + 'b' * 24
        a = self.create(
            config_id=shared_id, at=T0, actor=ACTOR,
            provider_label='saml', issuer_label='Shared-IdP',
            attribute_mappings={'role': 'role'})
        b = self.create(
            tenant=TENANT_B, config_id=shared_id, at=T0, actor=ACTOR_B,
            provider_label='oidc', issuer_label='Shared-IdP',
            attribute_mappings={'role': 'other-role'})
        b_only = self.create(
            tenant=TENANT_B, config_id=b_only_id,
            at=T0 + timedelta(hours=1), actor=ACTOR_B,
            provider_label='saml', issuer_label='B-Only-IdP',
            attribute_mappings={})
        self.assertEqual(a['config_id'], shared_id)
        self.assertEqual(b['config_id'], shared_id)
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(self.store.get_config(TENANT_A, shared_id), a)
        self.assertEqual(self.store.get_config(TENANT_B, shared_id), b)
        self.assertEqual(self.store.get_config(TENANT_B, b_only_id), b_only)
        self.assertIsNone(self.store.get_config(TENANT_A, b_only_id))
        self.assertIsNone(self.store.get_config(TENANT_B, generated_id(1)))
        self.assertEqual(
            [item['config_id'] for item in self.store.list_configs(
                TENANT_A)['items']], [shared_id])
        self.assertEqual(
            [item['config_id'] for item in self.store.list_configs(
                TENANT_B)['items']], [b_only_id, shared_id])
        self.assertEqual(
            self.store.list_configs(TENANT_A, issuer_label='B-Only-IdP'),
            {'items': [], 'count': 0})
        self.assertEqual(
            [item['config_id'] for item in self.store.list_configs(
                TENANT_B, provider_label='saml')['items']], [b_only_id])

        a_enabled = self.store.enable_config(
            TENANT_A, shared_id, actor=ACTOR_B, at=T1)
        self.assertEqual(a_enabled['status'], 'enabled')
        self.assertEqual(
            self.store.get_config(TENANT_A, shared_id), a_enabled)
        self.assertEqual(self.store.get_config(TENANT_B, shared_id), b)
        b_enabled = self.store.set_status(
            TENANT_B, shared_id, 'enabled', actor=ACTOR, at=T2)
        self.assertEqual(b_enabled['status'], 'enabled')
        self.assertEqual(b_enabled['enabled_at'], iso(T2))
        self.assertEqual(a_enabled['enabled_at'], iso(T1))
        self.assertEqual(
            self.store.get_config(TENANT_A, shared_id), a_enabled)
        self.assertEqual(
            self.store.get_config(TENANT_B, shared_id), b_enabled)
        with self.assertRaises(sso.SSOConfigNotFoundError) as caught:
            self.store.enable_config(TENANT_A, b_only_id, at=T2)
        self.assertEqual(str(caught.exception),
                         'SSO configuration not found')
        self.assertEqual(caught.exception.status, 404)
        self.assertIsNone(self.store.get_config(TENANT_A, b_only_id))
        self.assertEqual(self.store.get_config(TENANT_B, b_only_id), b_only)

        events_a = self.store.list_events(TENANT_A)
        events_b = self.store.list_events(TENANT_B)
        self.assertEqual(len(events_a), 2)
        self.assertEqual(len(events_b), 3)
        self.assertEqual([event['tenant_id'] for event in events_a],
                         [TENANT_A, TENANT_A])
        self.assertEqual([event['tenant_id'] for event in events_b],
                         [TENANT_B, TENANT_B, TENANT_B])
        self.assertEqual(events_a[1]['detail'], {
            'from_status': 'disabled', 'to_status': 'enabled',
            'revision': 2,
        })
        self.assertEqual(
            self.store.list_events(TENANT_A, config_id=b_only_id), [])
        self.assertEqual(
            self.store.list_events(TENANT_B, config_id=shared_id),
            [events_b[0], events_b[2]])
        self.assertEqual(
            self.store.list_events(TENANT_A, config_id=shared_id),
            events_a)
        self.assertEqual(
            self.store.list_configs(TENANT_A, provider_label='oidc'),
            {'items': [], 'count': 0})

        before_a = self.store.list_configs(TENANT_A, limit=500)
        before_events_a = self.store.list_events(TENANT_A, limit=500)
        with self.assertRaises(sso.SSOConfigConflictError) as caught:
            self.create(config_id=shared_id)
        self.assertEqual(str(caught.exception),
                         'SSO configuration already exists')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, 'sso_config_conflict')
        self.assertEqual(
            self.store.list_configs(TENANT_A, limit=500), before_a)
        self.assertEqual(
            self.store.list_events(TENANT_A, limit=500), before_events_a)
        self.assertEqual(
            self.store.get_config(TENANT_A, shared_id), a_enabled)
        self.assertEqual(
            self.store.get_config(TENANT_B, shared_id), b_enabled)

    def test_private_sqlite_perms_persistence_triggers_schema_ast_guard(self):
        first = self.create(
            provider_label='saml', issuer_label='Persist-SAML',
            attribute_mappings={'Email': 'mail'}, at=T0, actor=ACTOR)
        second = self.create(
            provider_label='oidc', issuer_label='Persist-OIDC',
            attribute_mappings={'role': 'role'}, at=T1, actor=SECRET_TEXT)
        third = self.create(
            provider_label='saml', issuer_label='Email-Actor',
            attribute_mappings={}, at=T2, actor=EMAIL_FIXTURE)
        fourth = self.create(
            provider_label='oidc', issuer_label='Phone-Actor',
            attribute_mappings={}, at=T3, actor=PHONE_FIXTURE)
        first_enabled = self.store.enable_config(
            TENANT_A, first['config_id'], actor=ACTOR_B,
            at=T3 + timedelta(hours=1))
        self.assertEqual(second['created_by'], sso.REDACTED)
        self.assertEqual(third['created_by'], sso.REDACTED)
        self.assertEqual(fourth['created_by'], sso.REDACTED)
        self.assertEqual(first_enabled['status'], 'enabled')
        history = self.store.list_events(TENANT_A)
        self.assertEqual(len(history), 5)
        self.assertEqual(
            [event['actor'] for event in history],
            [ACTOR, sso.REDACTED, sso.REDACTED, sso.REDACTED, ACTOR_B])
        configs = self.store.list_configs(TENANT_A)
        self.assertEqual(configs['count'], 4)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(
            stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.store.close()
        raw = self.path.read_bytes()
        self.assertNotIn(SECRET_MARKER.encode(), raw)
        self.assertNotIn(EMAIL_FIXTURE.encode(), raw)
        self.assertNotIn(PHONE_FIXTURE.encode(), raw)

        reopened = sso.PilotSSOConfigRegistry(self.path, now=lambda: T0)
        self.addCleanup(reopened.close)
        self.assertEqual(
            reopened.get_config(TENANT_A, first['config_id']),
            first_enabled)
        self.assertEqual(
            reopened.get_config(TENANT_A, second['config_id']), second)
        self.assertEqual(
            reopened.get_config(TENANT_A, third['config_id']), third)
        self.assertEqual(
            reopened.get_config(TENANT_A, fourth['config_id']), fourth)
        self.assertEqual(reopened.list_configs(TENANT_A), configs)
        self.assertEqual(reopened.list_events(TENANT_A), history)

        with sqlite3.connect(self.path) as db:
            tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")
                if not row[0].startswith('sqlite_')}
            self.assertEqual(tables, {
                sso.CONFIGS_TABLE, sso.EVENTS_TABLE})
            trigger_names = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertEqual(trigger_names, {
                'trg_pilot_sso_configs_no_delete',
                'trg_pilot_sso_configs_immutable',
                'trg_pilot_sso_config_events_no_update',
                'trg_pilot_sso_config_events_no_delete',
            })
            config_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({sso.CONFIGS_TABLE})')}
            event_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({sso.EVENTS_TABLE})')}
            self.assertEqual(config_columns, {
                'tenant_id', 'config_id', 'provider_label', 'issuer_label',
                'issuer_key', 'attribute_mappings_json', 'status',
                'created_at', 'created_by', 'updated_at', 'updated_by',
                'status_changed_at', 'enabled_at', 'disabled_at', 'revision',
            })
            self.assertEqual(event_columns, {
                'event_id', 'tenant_id', 'config_id', 'action', 'actor',
                'at', 'detail',
            })
            forbidden = {
                'certificate', 'cert', 'private_key', 'public_key',
                'signing_key', 'encryption_key', 'client_secret',
                'secret', 'password', 'token', 'metadata_url', 'idp_url',
                'saml_assertion', 'oidc_tokens', 'raw_idp_response',
            }
            self.assertFalse(
                (config_columns | event_columns) & forbidden)
            self.assertEqual(
                db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            raw_bad = [
                (f'DELETE FROM {sso.CONFIGS_TABLE}'
                 ' WHERE tenant_id=? AND config_id=?',
                 (TENANT_A, first['config_id'])),
                (f'UPDATE {sso.CONFIGS_TABLE} SET provider_label=?'
                 ' WHERE tenant_id=? AND config_id=?',
                 ('oidc', TENANT_A, first['config_id'])),
                (f'UPDATE {sso.CONFIGS_TABLE} SET issuer_label=?'
                 ' WHERE tenant_id=? AND config_id=?',
                 ('Tampered', TENANT_A, first['config_id'])),
                (f'UPDATE {sso.CONFIGS_TABLE} SET issuer_key=?'
                 ' WHERE tenant_id=? AND config_id=?',
                 ('tampered', TENANT_A, first['config_id'])),
                (f'UPDATE {sso.CONFIGS_TABLE} SET attribute_mappings_json=?'
                 ' WHERE tenant_id=? AND config_id=?',
                 ('{}', TENANT_A, first['config_id'])),
                (f'UPDATE {sso.CONFIGS_TABLE} SET created_at=?'
                 ' WHERE tenant_id=? AND config_id=?',
                 ('2030-01-01T00:00:00.000000+00:00', TENANT_A,
                  first['config_id'])),
                (f'UPDATE {sso.CONFIGS_TABLE} SET created_by=?'
                 ' WHERE tenant_id=? AND config_id=?',
                 ('Tampered', TENANT_A, first['config_id'])),
                (f'UPDATE {sso.CONFIGS_TABLE} SET status=?'
                 ' WHERE tenant_id=? AND config_id=?',
                 ('enabled', TENANT_A, second['config_id'])),
                (f'UPDATE {sso.CONFIGS_TABLE} SET revision=revision+1'
                 ' WHERE tenant_id=? AND config_id=?',
                 (TENANT_A, second['config_id'])),
                (f'UPDATE {sso.CONFIGS_TABLE} SET enabled_at=?'
                 ' WHERE tenant_id=? AND config_id=?',
                 ('2030-01-01T00:00:00.000000+00:00', TENANT_A,
                  second['config_id'])),
                (f'UPDATE {sso.EVENTS_TABLE} SET actor=? WHERE event_id=1',
                 ('Tampered',)),
                (f'UPDATE {sso.EVENTS_TABLE} SET detail=? WHERE event_id=1',
                 ('{}',)),
                (f'DELETE FROM {sso.EVENTS_TABLE}', ()),
            ]
            for sql, params in raw_bad:
                with self.subTest(sql=sql, params=params):
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(sql, params)
        self.assertEqual(reopened.list_configs(TENANT_A), configs)
        self.assertEqual(reopened.list_events(TENANT_A), history)
        self.assertEqual(
            reopened.get_config(TENANT_A, first['config_id']),
            first_enabled)

        source = Path(sso.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    imports.add(node.module.split('.')[0])
                elif node.level == 1 and node.module:
                    imports.add('.' + node.module.split('.')[0])
        self.assertEqual(imports, {
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            '.tenant_auth',
        })
        for forbidden_module in (
            'socket', 'urllib', 'http', 'requests', 'httpx', 'aiohttp',
            'smtplib', 'subprocess', 'email',
        ):
            self.assertNotIn(forbidden_module, imports)
        self.assertEqual(sso.CONFIGS_TABLE, 'pilot_sso_configs')
        self.assertEqual(sso.EVENTS_TABLE, 'pilot_sso_config_events')
        self.assertEqual(sso.CONFIG_ID_PREFIX, 'sso_')
        self.assertEqual(sso.CONFIG_ID_PATTERN, r'^sso_[0-9a-f]{24}$')
        self.assertEqual(sso.PROVIDER_LABELS, ('saml', 'oidc'))
        self.assertEqual(sso.STATUSES, ('enabled', 'disabled'))
        self.assertEqual(sso.LEGAL_TRANSITIONS, {
            'disabled': ('enabled',), 'enabled': ('disabled',),
        })
        self.assertEqual(sso.EVENT_ACTIONS,
                         ('created', 'status_changed'))
        self.assertEqual(sso.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(sso.DEFAULT_MAX_CONFIGS_PER_TENANT, 1000)
        self.assertEqual(sso.HARD_MAX_CONFIGS_PER_TENANT, 5000)
        self.assertEqual(sso.MAX_TENANT_ID_LENGTH, 200)
        self.assertEqual(sso.MAX_ISSUER_LABEL_CHARS, 160)
        self.assertEqual(sso.MAX_ATTRIBUTE_MAPPINGS, 64)
        self.assertEqual(sso.MAX_ATTRIBUTE_KEY_CHARS, 80)
        self.assertEqual(sso.MAX_ATTRIBUTE_VALUE_CHARS, 160)
        self.assertEqual(sso.MAX_ACTOR_CHARS, 254)
        self.assertEqual(sso.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(sso.MAX_LIST_LIMIT, 500)
        self.assertEqual(sso.MAX_LIST_OFFSET, 100000)
        self.assertEqual(sso.ID_ALLOCATION_ATTEMPTS, 8)
        self.assertEqual(sso.REDACTED, '[REDACTED]')
        self.assertIn('metadata labels only',
                      sso.SSO_CONFIG_NOTICE.lower())
        self.assertIn('no certificate', sso.SSO_CONFIG_NOTICE.lower())
        self.assertEqual(sso.SSOConfigStorageError.status, 503)
        self.assertEqual(sso.SSOConfigStorageError.code,
                         'sso_config_storage_unavailable')
        self.assertEqual(sso.SSOConfigLimitError.status, 409)
        self.assertEqual(sso.SSOConfigLimitError.code, 'sso_config_limit')
        self.assertEqual(sso.SSOConfigConflictError.status, 409)
        self.assertEqual(sso.SSOConfigConflictError.code,
                         'sso_config_conflict')
        self.assertEqual(sso.SSOConfigNotFoundError.status, 404)
        self.assertEqual(sso.SSOConfigNotFoundError.code,
                         'sso_config_not_found')
        self.assertEqual(sso.SSOConfigValidationError.status, 422)
        self.assertEqual(sso.SSOConfigValidationError.code,
                         'sso_config_validation_error')
        self.assertIs(sso.SSOConfigRegistry, sso.PilotSSOConfigRegistry)
        self.assertIs(sso.PilotSSOConfigStore, sso.PilotSSOConfigRegistry)
        self.assertIs(sso.SSOConfigStore, sso.PilotSSOConfigRegistry)

    def test_clock_ids_quota_paths_closed_and_concurrency(self):
        for kwargs in (
            {'now': 'not-callable'}, {'id_generator': 'not-callable'},
            {'max_configs_per_tenant': 0},
            {'max_configs_per_tenant': 5001},
            {'max_configs_per_tenant': True},
            {'max_configs_per_tenant': '10'},
            {'max_configs_per_tenant': None},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(sso.SSOConfigValidationError):
                    sso.PilotSSOConfigRegistry(':memory:', **kwargs)

        for clock_value in (
            T0, iso(T0), '2026-12-22T08:00:00Z', T0.timestamp(),
        ):
            with self.subTest(clock_value=clock_value):
                with sso.PilotSSOConfigRegistry(
                        ':memory:', now=lambda value=clock_value: value,
                        id_generator=next_id_generator()) as clock_store:
                    made = self.create(
                        store=clock_store, attribute_mappings={},
                        actor=None)
                    self.assertEqual(made['config_id'], generated_id(1))
                    self.assertEqual(made['created_at'], iso(T0))
                    self.assertEqual(made['updated_at'], iso(T0))
                    self.assertEqual(made['status_changed_at'], iso(T0))
                    self.assertEqual(made['created_by'], 'system')
                    self.assertEqual(
                        clock_store.list_events(TENANT_A)[0]['at'], iso(T0))

        with sso.PilotSSOConfigRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as at_store:
            aware = self.create(
                store=at_store, attribute_mappings={},
                at=T0 + timedelta(hours=2))
            offset = self.create(
                store=at_store, attribute_mappings={}, issuer_label='Offset',
                at='2026-12-22T12:30:00+02:00')
            epoch = self.create(
                store=at_store, attribute_mappings={}, issuer_label='Epoch',
                at=datetime(2027, 1, 1, 0, 0, tzinfo=UTC).timestamp())
            self.assertEqual(aware['created_at'],
                             iso(T0 + timedelta(hours=2)))
            self.assertEqual(offset['created_at'],
                             iso(datetime(2026, 12, 22, 10, 30,
                                          tzinfo=UTC)))
            self.assertEqual(epoch['created_at'],
                             iso(datetime(2027, 1, 1, 0, 0, tzinfo=UTC)))
            enable_offset = at_store.enable_config(
                TENANT_A, aware['config_id'], actor=ACTOR_B,
                at='2026-12-22T12:30:00+02:00')
            self.assertEqual(enable_offset['enabled_at'],
                             iso(datetime(2026, 12, 22, 10, 30,
                                          tzinfo=UTC)))

        bad_clock = sso.PilotSSOConfigRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(sso.SSOConfigValidationError) as caught:
            self.create(store=bad_clock)
        self.assertEqual(
            str(caught.exception),
            'SSO config registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(bad_clock.list_events(TENANT_A), [])

        for generator in (
            lambda prefix: 123,
            lambda prefix: 'bad',
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)),
        ):
            gen_store = sso.PilotSSOConfigRegistry(
                ':memory:', now=lambda: T0, id_generator=generator)
            self.addCleanup(gen_store.close)
            with self.assertRaises(sso.SSOConfigValidationError) as caught:
                self.create(store=gen_store)
            self.assertEqual(
                str(caught.exception),
                'SSO config id generator is invalid')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(
                gen_store.list_configs(TENANT_A)['items'], [])
            self.assertEqual(gen_store.list_events(TENANT_A), [])

        seen_prefixes = []

        def prefix_generator(prefix):
            seen_prefixes.append(prefix)
            return prefix + 'b' * 24

        with sso.PilotSSOConfigRegistry(
                ':memory:', now=lambda: T0,
                id_generator=prefix_generator) as prefix_store:
            prefixed = self.create(
                store=prefix_store, attribute_mappings={})
        self.assertEqual(seen_prefixes, [sso.CONFIG_ID_PREFIX])
        self.assertEqual(
            prefixed['config_id'], sso.CONFIG_ID_PREFIX + 'b' * 24)

        calls = [0]

        def same_id(prefix):
            calls[0] += 1
            return sso.CONFIG_ID_PREFIX + 'a' * 24

        with sso.PilotSSOConfigRegistry(
                ':memory:', now=lambda: T0,
                id_generator=same_id) as collision:
            first_collision = self.create(
                store=collision, attribute_mappings={})
            self.assertEqual(
                first_collision['config_id'],
                sso.CONFIG_ID_PREFIX + 'a' * 24)
            calls_before = calls[0]
            with self.assertRaises(sso.SSOConfigStorageError) as caught:
                self.create(store=collision, attribute_mappings={})
            self.assertEqual(
                str(caught.exception),
                'Could not allocate SSO configuration id')
            self.assertEqual(caught.exception.status, 503)
            self.assertEqual(caught.exception.code,
                             'sso_config_storage_unavailable')
            self.assertEqual(
                calls[0], calls_before + sso.ID_ALLOCATION_ATTEMPTS)
            self.assertEqual(
                collision.list_configs(TENANT_A)['count'], 1)
            self.assertEqual(len(collision.list_events(TENANT_A)), 1)

        with sso.PilotSSOConfigRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator(),
                max_configs_per_tenant=2) as quota:
            q1 = self.create(store=quota, attribute_mappings={})
            q2 = self.create(store=quota, attribute_mappings={})
            with self.assertRaises(sso.SSOConfigLimitError) as caught:
                self.create(store=quota, attribute_mappings={})
            self.assertEqual(
                str(caught.exception),
                'SSO configuration limit reached for this tenant')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, 'sso_config_limit')
            self.assertEqual(
                [item['config_id'] for item in quota.list_configs(
                    TENANT_A)['items']],
                [q1['config_id'], q2['config_id']])
            self.assertEqual(len(quota.list_events(TENANT_A)), 2)
            other = self.create(
                tenant=TENANT_B, store=quota,
                attribute_mappings={})
            self.assertEqual(other['tenant_id'], TENANT_B)
            self.assertEqual(other['config_id'], generated_id(3))
            self.assertEqual(
                quota.list_configs(TENANT_B)['count'], 1)
            self.assertEqual(len(quota.list_events(TENANT_B)), 1)

        bad_dir = Path(self.tmp.name) / 'not-a-db'
        bad_dir.mkdir()
        for bad_path in (bad_dir, None, ''):
            with self.subTest(bad_path=bad_path):
                with self.assertRaises(sso.SSOConfigStorageError) as caught:
                    sso.PilotSSOConfigRegistry(bad_path)
                self.assertEqual(
                    str(caught.exception),
                    'SSO config registry storage unavailable')
                self.assertNotIn(self.tmp.name, str(caught.exception))
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        real_path = Path(self.tmp.name) / 'real-target.sqlite3'
        real_path.write_bytes(b'')
        link_path = Path(self.tmp.name) / 'link.sqlite3'
        link_path.symlink_to(real_path)
        with self.assertRaises(sso.SSOConfigStorageError) as caught:
            sso.PilotSSOConfigRegistry(link_path)
        self.assertEqual(
            str(caught.exception),
            'SSO config registry storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        self.assertEqual(real_path.read_bytes(), b'')

        closed = sso.PilotSSOConfigRegistry(':memory:', now=lambda: T0)
        closed.close()
        closed.close()
        for action in (
            lambda: self.create(store=closed, attribute_mappings={}),
            lambda: closed.get_config(TENANT_A, generated_id(1)),
            lambda: closed.list_configs(TENANT_A),
            lambda: closed.list_events(TENANT_A),
            lambda: closed.set_status(
                TENANT_A, generated_id(1), 'enabled'),
            lambda: closed.enable_config(TENANT_A, generated_id(1)),
            lambda: closed.disable_config(TENANT_A, generated_id(1)),
        ):
            with self.assertRaises(sso.SSOConfigStorageError) as caught:
                action()
            self.assertEqual(
                str(caught.exception),
                'SSO config registry storage unavailable')
        with sso.PilotSSOConfigRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as ctx_store:
            made_ctx = self.create(
                store=ctx_store, attribute_mappings={})
            self.assertEqual(made_ctx['config_id'], generated_id(1))
        with self.assertRaises(sso.SSOConfigStorageError):
            ctx_store.list_configs(TENANT_A)

        lock = threading.Lock()
        counter = [0]

        def thread_safe_generator(prefix):
            with lock:
                counter[0] += 1
                return prefix + format(counter[0], '024x')

        with sso.PilotSSOConfigRegistry(
                ':memory:', now=lambda: T0,
                id_generator=thread_safe_generator) as concurrent:
            def worker(index):
                return concurrent.create_config(
                    TENANT_A,
                    provider_label='saml' if index % 2 else 'oidc',
                    issuer_label=f'Synthetic-IdP-{index}',
                    attribute_mappings={'role': f'role-{index}'},
                    actor=ACTOR, at=T0)

            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(worker, range(6)))
            self.assertEqual(len(results), 6)
            self.assertEqual(len({
                result['config_id'] for result in results}), 6)
            self.assertTrue(all(
                result['config_id'].startswith(sso.CONFIG_ID_PREFIX)
                for result in results))
            self.assertEqual(
                concurrent.list_configs(TENANT_A, limit=500)['count'], 6)
            self.assertEqual(
                len(concurrent.list_events(TENANT_A, limit=500)), 6)

    def test_determinism_no_external_calls_no_secrets_no_real_sso(self):
        marker = Path(self.tmp.name) / 'synthetic-a455-target.txt'
        marker.write_text('SYNTHETIC-A455-NO-EXTERNAL-CALLS',
                          encoding='utf-8')
        stdout = io.StringIO()
        stderr = io.StringIO()

        def run(store):
            first = self.create(
                store=store, provider_label='saml',
                issuer_label='  Deterministic-IdP  ',
                attribute_mappings={
                    'Email': '  mail  ', 'role': 'role'},
                at=T0, actor=ACTOR)
            enabled = store.enable_config(
                TENANT_A, first['config_id'], actor=ACTOR_B,
                at=T0 + timedelta(minutes=1))
            second = self.create(
                store=store, provider_label='oidc',
                issuer_label='Deterministic-OIDC',
                attribute_mappings={'display name': 'displayName'},
                at=T0 + timedelta(minutes=2), actor=SECRET_TEXT)
            return (
                first, enabled, second,
                store.list_configs(TENANT_A),
                store.list_events(TENANT_A),
            )

        with patch.object(socket, 'socket',
                          side_effect=AssertionError('no network')), \
             patch.object(socket, 'create_connection',
                          side_effect=AssertionError('no network')), \
             patch.object(http.client, 'HTTPConnection',
                          side_effect=AssertionError('no network')), \
             patch('urllib.request.urlopen',
                   side_effect=AssertionError('no network')), \
             patch.object(smtplib, 'SMTP',
                          side_effect=AssertionError('no smtp')), \
             redirect_stdout(stdout), redirect_stderr(stderr):
            with sso.PilotSSOConfigRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as one, \
                 sso.PilotSSOConfigRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as two:
                result_one = run(one)
                result_two = run(two)
            self.assertEqual(result_one, result_two)
            first, enabled, second, listed, events = result_one
            self.assertEqual(first['config_id'], generated_id(1))
            self.assertEqual(second['config_id'], generated_id(2))
            self.assertEqual(first['status'], 'disabled')
            self.assertEqual(enabled['status'], 'enabled')
            self.assertEqual(enabled['revision'], 2)
            self.assertEqual(second['created_by'], sso.REDACTED)
            self.assertEqual(listed['items'], [second, enabled])
            self.assertEqual(len(events), 3)
            self.assertEqual(
                [event['action'] for event in events],
                ['created', 'status_changed', 'created'])
            self.assertEqual(events[1]['actor'], ACTOR_B)
            self.assertEqual(events[2]['actor'], sso.REDACTED)
            for record in (first, enabled, second):
                self.assertTrue(record['metadata_only'])
                self.assertTrue(record['labels_only'])
                self.assertFalse(record['certificates_stored'])
                self.assertFalse(record['secret_material_stored'])
                self.assertEqual(record['real_idp_calls'], 0)
                self.assertFalse(record['real_sso_claimed'])
                self.assertEqual(record['external_calls'], 0)
                self.assertEqual(record['notice'], sso.SSO_CONFIG_NOTICE)
            blob = json.dumps(
                result_one, allow_nan=False, ensure_ascii=False)
            self.assertNotIn(SECRET_MARKER, blob)
            self.assertNotIn(EMAIL_FIXTURE, blob)
            self.assertNotIn(PHONE_FIXTURE, blob)
            self.assertNotIn(URL_FIXTURE, blob)
            self.assertNotIn(self.tmp.name, blob)
        self.assertEqual(stdout.getvalue(), '')
        self.assertEqual(stderr.getvalue(), '')
        self.assertEqual(
            marker.read_text(encoding='utf-8'),
            'SYNTHETIC-A455-NO-EXTERNAL-CALLS')

    def test_no_secret_or_certificate_material_in_public_output(self):
        # Every accepted label is opaque metadata; secret/certificate/URL
        # material is rejected before storage and never echoed.
        for value in (
            '-----BEGIN CERTIFICATE-----',
            '-----BEGIN PRIVATE KEY-----',
            'client_secret=synthetic',
            'password=synthetic',
            'Bearer synthetic-token',
            SECRET_TEXT, EMAIL_FIXTURE, PHONE_FIXTURE, URL_FIXTURE,
        ):
            with self.subTest(value=value):
                with self.assertRaises(
                        sso.SSOConfigValidationError) as caught:
                    self.create(issuer_label=value)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
                self.assertNotIn(EMAIL_FIXTURE, str(caught.exception))
                self.assertNotIn(PHONE_FIXTURE, str(caught.exception))
                self.assertNotIn(URL_FIXTURE, str(caught.exception))
        valid = self.create(
            provider_label='saml', issuer_label='Opaque-Metadata-Label',
            attribute_mappings={'mail': 'mail_claim', 'role': 'role_claim'})
        self.assertEqual(valid['attribute_mappings'], {
            'mail': 'mail_claim', 'role': 'role_claim'})
        self.assertEqual(valid['attribute_mapping_count'], 2)
        self.assertEqual(self.store.list_events(TENANT_A)[-1]['action'],
                         'created')
        for flag in (
            'metadata_only', 'labels_only',
        ):
            self.assertTrue(valid[flag])
        for flag in (
            'certificates_stored', 'secret_material_stored',
            'real_sso_claimed',
        ):
            self.assertFalse(valid[flag])
        self.assertEqual(valid['record_source'],
                         'caller_supplied_synthetic')


if __name__ == '__main__':
    unittest.main()
