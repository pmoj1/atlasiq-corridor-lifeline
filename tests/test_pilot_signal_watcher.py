"""Deterministic synthetic tests for pilot corridor signal watcher (A499).

Temp private SQLite files/in-memory fixtures and injected deterministic clocks/
fake in-process transport only; no real road/BOM/provider data, customers,
contacts, licences, secrets, network, email or deployment calls. Covers:
- deterministic parser for Main Roads WA closure fixtures, BOM warning
  fixtures (dict + RSS XML) and unstructured notices (escorted-only, shoulder
  scouring, closures), corridor label lexicon matching, source/licence labels,
  fingerprint stability and honesty fields;
- injected-transport LLM extraction interface (called once, no network,
  schema-validated response, fake transport JSON/dict response, bad responses,
  disallowed corridor labels, extra keys, transport failure, bounded prompt);
- tenant-scoped private SQLite ingestion, exact fingerprint dedupe (no second
  row/event), source/licence labels, append-only audit, lifecycle
  detected->active->resolved/cancelled, severity updates, fixed errors, strict
  tenant isolation, list/filter/pagination/matching, persistence/reopen,
  0600/0700 permissions, triggers/no-delete, caps/id generator/clock failure
  paths and a pure-stdlib/no-network AST import guard.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_signal_watcher as watcher
from corridor_lifeline.pilot_signal_watcher import (
    DEFAULT_MAX_SIGNALS_PER_TENANT,
    EVENT_ACTIONS,
    EVENTS_TABLE,
    EXTRACTION_BASES,
    HARD_MAX_SIGNALS_PER_TENANT,
    HONESTY_NOTICE,
    LIFECYCLE_STATES,
    RESTRICTION_LABELS,
    SEVERITIES,
    SIGNALS_TABLE,
    SIGNAL_ID_PATTERN,
    SIGNAL_ID_PREFIX,
    SOURCE_TYPES,
    PilotSignalWatcherRegistry,
    PilotSignalWatcherStore,
    SignalConflictError,
    SignalLimitError,
    SignalNotFoundError,
    SignalStateError,
    SignalStorageError,
    SignalValidationError,
    SignalWatcherError,
    SignalWatcherRegistry,
    SignalWatcherStore,
    build_llm_extraction_request,
    compute_fingerprint,
    extract_with_llm,
    match_corridors,
    parse_deterministic,
)

UTC = timezone.utc
T0 = datetime(2026, 12, 23, 1, 0, tzinfo=UTC)
TENANT_A = 'ten_a499_alpha'
TENANT_B = 'ten_a499_beta'
SOURCE = 'Synthetic Main Roads WA fixture'
LICENCE = 'Synthetic fixture licence (not verified)'
NOTICE = 'Synthetic transport notice fixture'


def iso(dt):
    return dt.astimezone(UTC).isoformat(timespec='microseconds')


def next_id_generator():
    counter = [0]

    def generate(prefix):
        assert prefix == SIGNAL_ID_PREFIX
        counter[0] += 1
        return prefix + format(counter[0], '024x')

    return generate


def make_registry(path=':memory:', **kwargs):
    kwargs.setdefault('now', lambda: T0.timestamp())
    return PilotSignalWatcherRegistry(path, **kwargs)


def mrwa_payload(**overrides):
    payload = {
        'id': 'MRWA-9001',
        'road': 'Great Northern Highway',
        'location': 'Synthetic section near Meekatharra',
        'incident_type': 'Road closure',
        'closure_type': 'Closed in both directions',
        'status': 'Active',
        'traffic_impact': 'Heavy',
        'updated_at': '23/12/2026 08:30:00',
        'detail': 'Synthetic fixture: closure reported for testing only.',
    }
    payload.update(overrides)
    return payload


def bom_xml():
    return (
        '<rss version="2.0"><channel><title>Synthetic BOM fixture</title>'
        '<item><guid>BOM-SYN-0001</guid>'
        '<title>Severe weather warning for synthetic Kimberley area</title>'
        '<description><![CDATA[<p>Heavy rain and flood risk.</p>]]></description>'
        '<pubDate>Tue, 23 Dec 2026 00:30:00 +0000</pubDate>'
        '<area>Synthetic Kimberley</area></item></channel></rss>'
    )


def parse_mrwa():
    return parse_deterministic('main_roads_wa_closure', mrwa_payload())


def parse_notice(text='Escorted-only travel on Great Northern Highway due to '
                      'shoulder scouring.', **extra):
    payload = {'text': text, 'title': 'Synthetic notice'}
    payload.update(extra)
    return parse_deterministic(
        'unstructured_notice', payload,
        corridor_labels=['Great Northern Highway', 'Brand Highway'])


class SignalParserTests(unittest.TestCase):
    def test_deterministic_mrwa_parser_labels_fingerprint_and_honesty(self):
        self.assertEqual(SOURCE_TYPES, (
            'main_roads_wa_closure', 'bom_warning', 'unstructured_notice'))
        self.assertEqual(SEVERITIES, (
            'unknown', 'advisory', 'watch', 'warning', 'severe'))
        self.assertEqual(LIFECYCLE_STATES, (
            'detected', 'active', 'resolved', 'cancelled'))
        self.assertEqual(EVENT_ACTIONS, (
            'ingested', 'state_changed', 'severity_changed'))
        extraction = parse_mrwa()
        self.assertEqual(extraction['source_type'], 'main_roads_wa_closure')
        self.assertEqual(extraction['source_id'], 'MRWA-9001')
        self.assertEqual(extraction['corridor_label'], 'Great Northern Highway')
        self.assertEqual(extraction['route_label'],
                         'Synthetic section near Meekatharra')
        self.assertEqual(extraction['restriction_label'], 'road_closure')
        self.assertEqual(extraction['severity'], 'severe')
        self.assertEqual(extraction['observed_at'],
                         '2026-12-23T00:30:00.000000+00:00')
        self.assertEqual(extraction['extraction_basis'],
                         'deterministic_parser')
        self.assertEqual(extraction['extractor_label'], 'rules_v1')
        self.assertEqual(extraction['transport_calls'], 0)
        self.assertEqual(set(extraction), {
            'source_type', 'source_id', 'title', 'detail', 'corridor_label',
            'route_label', 'restriction_label', 'severity', 'observed_at',
            'extraction_basis', 'extractor_label', 'transport_calls'})
        # Deterministic repeat and attribute-wrapped fixture.
        self.assertEqual(extraction, parse_mrwa())
        wrapped = parse_deterministic(
            'main_roads_wa_closure', {'attributes': {
                'Id': 'MRWA-9002', 'Road': 'Brand Highway',
                'IncidentType': 'Shoulder scouring',
            }})
        self.assertEqual(wrapped['restriction_label'], 'shoulder_scouring')
        self.assertEqual(wrapped['severity'], 'advisory')
        self.assertEqual(wrapped['observed_at'], None)
        fp1 = compute_fingerprint(extraction)
        fp2 = compute_fingerprint(extraction)
        self.assertRegex(fp1, r'^[0-9a-f]{64}$')
        self.assertEqual(fp1, fp2)
        self.assertNotEqual(
            fp1, compute_fingerprint(parse_deterministic(
                'main_roads_wa_closure', mrwa_payload(id='MRWA-9003'))))

    def test_deterministic_bom_and_unstructured_notice_parsers(self):
        for payload in (bom_xml(), {
            'id': 'BOM-SYN-0002', 'title': 'Flood watch for synthetic area',
            'description': 'Synthetic heavy rain and flood risk.',
            'pubDate': 'Tue, 23 Dec 2026 01:00:00 +0800',
            'area': 'Synthetic North West',
        }):
            parsed = parse_deterministic('bom_warning', payload)
            self.assertEqual(parsed['source_type'], 'bom_warning')
            self.assertEqual(parsed['restriction_label'], 'flood_warning')
            self.assertIn(parsed['severity'], SEVERITIES)
            self.assertEqual(parsed['extraction_basis'],
                             'deterministic_parser')
            self.assertEqual(parsed['transport_calls'], 0)
            self.assertIsNotNone(parsed['title'])
        xml = parse_deterministic('bom_warning', bom_xml())
        self.assertEqual(xml['source_id'], 'BOM-SYN-0001')
        self.assertEqual(xml['corridor_label'], 'Synthetic Kimberley')
        self.assertEqual(xml['severity'], 'severe')
        self.assertEqual(xml['restriction_label'], 'flood_warning')
        self.assertEqual(xml['detail'], 'Heavy rain and flood risk.')

        escorted = parse_notice(
            'Escorted-only travel on Great Northern Highway due to '
            'shoulder scouring.')
        self.assertEqual(escorted['restriction_label'], 'escorted_only')
        self.assertEqual(escorted['severity'], 'warning')
        self.assertEqual(escorted['corridor_label'],
                         'Great Northern Highway')
        self.assertEqual(escorted['detail'],
                         'Escorted-only travel on Great Northern Highway due '
                         'to shoulder scouring.')
        scouring = parse_notice(
            'Shoulder scouring on Brand Highway; proceed with care.')
        self.assertEqual(scouring['restriction_label'], 'shoulder_scouring')
        self.assertEqual(scouring['severity'], 'advisory')
        self.assertEqual(scouring['corridor_label'], 'Brand Highway')
        closed = parse_notice('Great Northern Highway closed in both directions.')
        self.assertEqual(closed['restriction_label'], 'road_closure')
        self.assertEqual(closed['severity'], 'severe')
        generic = parse_notice('General synthetic notice with no keyword.')
        self.assertEqual(generic['restriction_label'], 'general_notice')
        self.assertEqual(generic['severity'], 'unknown')
        self.assertIsNone(generic['corridor_label'])
        # Normalized case/whitespace lexicon match.
        spaced = parse_notice(
            'escorted-only travel on  great   northern highway ')
        self.assertEqual(spaced['corridor_label'], 'Great Northern Highway')
        self.assertNotEqual(
            compute_fingerprint(escorted), compute_fingerprint(scouring))
        for value in (
                '', '   ', 'x' * 4001,
                'Escorted-only token=SyntheticFixtureToken',
                'Escorted-only synthetic.person@example.test',
                'Escorted-only +61 400 000 000'):
            with self.assertRaises(SignalValidationError):
                parse_deterministic('unstructured_notice', value)
        with self.assertRaises(SignalValidationError):
            parse_deterministic('bom_warning', '<not-xml>')
        with self.assertRaises(SignalValidationError):
            parse_deterministic('unstructured_notice', 'x',
                                corridor_labels='not-a-sequence')
        with self.assertRaises(SignalValidationError):
            parse_deterministic('unknown_source', {})

    def test_llm_extraction_interface_uses_injected_fake_transport_only(self):
        calls = []

        def fake_transport(request):
            calls.append(request)
            self.assertEqual(request['task'],
                             'extract_transport_signal_fields')
            self.assertEqual(request['source_type'], 'unstructured_notice')
            self.assertEqual(request['allowed_corridor_labels'],
                             ['Great Northern Highway', 'Brand Highway'])
            self.assertIn('Escorted-only', request['fixture_text'])
            self.assertLessEqual(
                len(json.dumps(request)), watcher.MAX_PROMPT_CHARS)
            return {
                'source_id': 'LLM-SYN-1',
                'title': 'Synthetic extracted escorted-only notice',
                'detail': 'Synthetic extracted fixture text.',
                'corridor_label': 'Great Northern Highway',
                'route_label': 'Synthetic route section',
                'restriction_label': 'escorted_only',
                'severity': 'warning',
                'observed_at': '2026-12-23T01:05:00Z',
            }

        extraction = extract_with_llm(
            'unstructured_notice',
            {'text': 'Escorted-only on Great Northern Highway synthetic.',
             'corridor_label': 'Great Northern Highway'},
            transport=fake_transport,
            corridor_labels=['Great Northern Highway', 'Brand Highway'],
            model_label='fake-model-v1')
        self.assertEqual(len(calls), 1)
        self.assertEqual(extraction['extraction_basis'],
                         'llm_injected_transport')
        self.assertEqual(extraction['extractor_label'], 'fake-model-v1')
        self.assertEqual(extraction['transport_calls'], 1)
        self.assertEqual(extraction['restriction_label'], 'escorted_only')
        self.assertEqual(extraction['source_id'], 'LLM-SYN-1')
        self.assertEqual(extraction['observed_at'],
                         '2026-12-23T01:05:00.000000+00:00')

        # JSON string response also accepted; transport still called once.
        calls.clear()

        def json_transport(request):
            calls.append(request)
            return json.dumps({
                'title': 'Synthetic shoulder scouring notice',
                'restriction_label': 'shoulder_scouring',
                'corridor_label': 'Brand Highway',
            })

        parsed = extract_with_llm(
            'unstructured_notice', 'Shoulder scouring on Brand Highway.',
            transport=json_transport,
            corridor_labels=['Brand Highway'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(parsed['severity'], 'unknown')
        self.assertEqual(parsed['restriction_label'], 'shoulder_scouring')

        # Bad transport outputs fail closed with fixed errors, never network.
        bad_outputs = [
            lambda request: (_ for _ in ()).throw(RuntimeError('boom')),
            lambda request: 'not-json',
            lambda request: [],
            lambda request: {'title': 'x', 'restriction_label': 'escorted_only',
                             'unexpected': 'x'},
            lambda request: {'title': 'x',
                             'restriction_label': 'not_allowed'},
            lambda request: {'title': 'x', 'restriction_label': 'escorted_only',
                             'corridor_label': 'Not In Lexicon'},
            lambda request: {'title': 'x', 'restriction_label': 'escorted_only',
                             'severity': 'invented'},
            lambda request: {'title': 'x', 'restriction_label': 'escorted_only',
                             'observed_at': 'no-timezone'},
            lambda request: {'restriction_label': 'escorted_only'},
        ]
        for transport in bad_outputs:
            with self.assertRaises(SignalValidationError):
                extract_with_llm(
                    'unstructured_notice', 'Synthetic notice text.',
                    transport=transport,
                    corridor_labels=['Brand Highway'])
        with self.assertRaises(SignalValidationError):
            extract_with_llm(
                'unstructured_notice', 'Synthetic notice text.',
                transport=None)
        with self.assertRaises(SignalValidationError):
            build_llm_extraction_request(
                'unstructured_notice', 'token=SyntheticSecretValue',
                corridor_labels=None)
        with self.assertRaises(SignalValidationError):
            extract_with_llm(
                'unstructured_notice', 'Synthetic notice.',
                transport=fake_transport, model_label='x' * 161)
        # Deterministic parser path still has zero transport calls.
        self.assertNotIn('urlopen', Path(watcher.__file__).read_text())


class SignalRegistryTests(unittest.TestCase):
    def test_ingest_schema_dedupe_source_licence_and_append_only_audit(self):
        reg = make_registry()
        self.assertIs(reg, reg.__enter__())
        extraction = parse_mrwa()
        record = reg.ingest_signal(
            TENANT_A, extraction, source_label=SOURCE, licence_label=LICENCE,
            actor=NOTICE)
        self.assertEqual(record['tenant_id'], TENANT_A)
        self.assertEqual(record['signal_id'][:4], 'sig_')
        self.assertRegex(record['signal_id'], SIGNAL_ID_PATTERN)
        self.assertEqual(record['source_type'], 'main_roads_wa_closure')
        self.assertEqual(record['source_id'], 'MRWA-9001')
        self.assertEqual(record['source_label'], SOURCE)
        self.assertEqual(record['licence_label'], LICENCE)
        self.assertEqual(record['corridor_label'], 'Great Northern Highway')
        self.assertEqual(record['route_label'],
                         'Synthetic section near Meekatharra')
        self.assertEqual(record['restriction_label'], 'road_closure')
        self.assertEqual(record['severity'], 'severe')
        self.assertEqual(record['state'], 'detected')
        self.assertTrue(record['is_detected'])
        self.assertFalse(record['is_active'])
        self.assertFalse(record['is_resolved'])
        self.assertFalse(record['is_cancelled'])
        self.assertFalse(record['is_terminal'])
        self.assertEqual(record['observed_at'],
                         '2026-12-23T00:30:00.000000+00:00')
        self.assertEqual(record['fingerprint'], compute_fingerprint(extraction))
        self.assertEqual(record['extraction_basis'], 'deterministic_parser')
        self.assertEqual(record['extractor_label'], 'rules_v1')
        self.assertEqual(record['transport_calls'], 0)
        self.assertEqual(record['revision'], 1)
        self.assertEqual(record['created_at'], iso(T0))
        self.assertEqual(record['created_by'], NOTICE)
        self.assertEqual(record['updated_at'], iso(T0))
        self.assertEqual(record['state_changed_at'], iso(T0))
        self.assertEqual(record['severity_changed_at'], iso(T0))
        self.assertTrue(record['caller_supplied_labels_only'])
        self.assertFalse(record['licence_verified'])
        self.assertFalse(record['live_feed_verified'])
        self.assertEqual(record['external_calls'], 0)
        self.assertEqual(record['honesty_notice'], HONESTY_NOTICE)
        self.assertEqual(set(record), {
            'tenant_id', 'signal_id', 'source_type', 'source_id',
            'source_label', 'licence_label', 'title', 'detail',
            'corridor_label', 'route_label', 'restriction_label', 'severity',
            'state', 'is_detected', 'is_active', 'is_resolved',
            'is_cancelled', 'is_terminal', 'observed_at', 'fingerprint',
            'extraction_basis', 'extractor_label', 'transport_calls',
            'revision', 'created_at', 'created_by', 'updated_at',
            'updated_by', 'state_changed_at', 'state_changed_by',
            'severity_changed_at', 'severity_changed_by',
            'caller_supplied_labels_only', 'licence_verified',
            'live_feed_verified', 'external_calls', 'honesty_notice'})
        # Exact duplicate fingerprint is skipped with no second row/event.
        duplicate = reg.ingest_signal(
            TENANT_A, extraction, source_label=SOURCE, licence_label=LICENCE,
            actor='another-synthetic-actor', at=T0 + timedelta(minutes=5))
        self.assertEqual(duplicate, record)
        self.assertEqual(reg.list_signals(TENANT_A), [record])
        events = reg.list_history(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['action'], 'ingested')
        self.assertEqual(events[0]['actor'], NOTICE)
        self.assertEqual(events[0]['at'], iso(T0))
        self.assertEqual(events[0]['signal_id'], record['signal_id'])
        self.assertEqual(events[0]['detail']['fingerprint'],
                         record['fingerprint'])
        self.assertEqual(events[0]['detail']['source_label'], SOURCE)
        self.assertEqual(events[0]['detail']['licence_label'], LICENCE)
        self.assertEqual(events[0]['detail']['state'], 'detected')
        self.assertEqual(events[0]['detail']['revision'], 1)
        # Fingerprint lookup is tenant-scoped and exact.
        self.assertEqual(
            reg.get_by_fingerprint(TENANT_A, record['fingerprint']), record)
        self.assertIsNone(
            reg.get_by_fingerprint(TENANT_B, record['fingerprint']))
        # Same fixture in tenant B is independent.
        other = reg.ingest_signal(
            TENANT_B, extraction, source_label=SOURCE, licence_label=LICENCE)
        self.assertEqual(other['fingerprint'], record['fingerprint'])
        self.assertNotEqual(other['signal_id'], record['signal_id'])
        self.assertEqual(reg.get_signal(TENANT_B, other['signal_id']), other)
        self.assertIsNone(reg.get_signal(TENANT_A, other['signal_id']))
        self.assertEqual(len(reg.list_history(TENANT_B)), 1)
        # Convenience deterministic ingest for notice + BOM.
        bom = reg.ingest_deterministic(
            TENANT_A, 'bom_warning', bom_xml(), source_label=SOURCE,
            licence_label=LICENCE, actor='fixture-loader')
        self.assertEqual(bom['source_type'], 'bom_warning')
        self.assertEqual(bom['state'], 'detected')
        notice = reg.ingest_deterministic(
            TENANT_A, 'unstructured_notice',
            {'text': 'Escorted-only travel on Great Northern Highway.'},
            corridor_labels=['Great Northern Highway'],
            source_label=SOURCE, licence_label=LICENCE)
        self.assertEqual(notice['restriction_label'], 'escorted_only')
        self.assertEqual(notice['severity'], 'warning')
        self.assertEqual(len(reg.list_signals(TENANT_A)), 3)
        self.assertEqual(len(reg.list_history(TENANT_A)), 3)
        self.assertEqual(
            len(reg.list_history(TENANT_A, action='ingested')), 3)
        # LLM+ingest convenience records basis/extractor/transport honestly.
        llm_record = reg.ingest_with_llm(
            TENANT_B, 'unstructured_notice',
            {'text': 'Synthetic shoulder scouring on Brand Highway.'},
            transport=lambda request: {
                'title': 'Synthetic extracted shoulder scouring',
                'restriction_label': 'shoulder_scouring',
                'corridor_label': 'Brand Highway',
                'severity': 'advisory',
            },
            corridor_labels=['Brand Highway'], source_label=SOURCE,
            licence_label=LICENCE, model_label='fake-model-v1')
        self.assertEqual(llm_record['extraction_basis'],
                         'llm_injected_transport')
        self.assertEqual(llm_record['extractor_label'], 'fake-model-v1')
        self.assertEqual(llm_record['transport_calls'], 1)
        self.assertEqual(llm_record['restriction_label'],
                         'shoulder_scouring')
        reg.close()
        self.assertFalse(reg.__exit__(None, None, None))

    def test_validation_errors_fixed_no_input_echo(self):
        reg = make_registry()
        extraction = parse_mrwa()
        secret_text = 'token=SYNTHETIC-A499-SECRET-MARKER'
        bad_calls = [
            lambda: reg.ingest_signal(
                TENANT_A, extraction, source_label=secret_text,
                licence_label=LICENCE),
            lambda: reg.ingest_signal(
                TENANT_A, extraction, source_label=SOURCE,
                licence_label='synthetic.person@example.test'),
            lambda: reg.ingest_signal(
                TENANT_A, extraction, source_label=SOURCE,
                licence_label='+61 400 000 000'),
            lambda: reg.ingest_signal(
                TENANT_A, extraction, source_label=SOURCE,
                licence_label=LICENCE, actor='x' * 255),
            lambda: reg.ingest_signal(
                TENANT_A, extraction, source_label='',
                licence_label=LICENCE),
            lambda: reg.ingest_signal(
                ' tenant', extraction, source_label=SOURCE,
                licence_label=LICENCE),
            lambda: reg.ingest_signal(
                TENANT_A, extraction, source_label=SOURCE,
                licence_label=LICENCE, extra='x'),
            lambda: reg.ingest_signal(
                TENANT_A, dict(extraction, source_type='bad'),
                source_label=SOURCE, licence_label=LICENCE),
            lambda: reg.ingest_signal(
                TENANT_A, dict(extraction, title=''),
                source_label=SOURCE, licence_label=LICENCE),
            lambda: reg.ingest_signal(
                TENANT_A, dict(extraction, restriction_label='bad'),
                source_label=SOURCE, licence_label=LICENCE),
            lambda: reg.ingest_signal(
                TENANT_A, dict(extraction, severity='bad'),
                source_label=SOURCE, licence_label=LICENCE),
            lambda: reg.ingest_signal(
                TENANT_A, dict(extraction, transport_calls=1),
                source_label=SOURCE, licence_label=LICENCE),
            lambda: reg.ingest_signal(
                TENANT_A, dict(extraction, observed_at='naive-time'),
                source_label=SOURCE, licence_label=LICENCE),
            lambda: reg.ingest_signal(
                TENANT_A, dict(extraction, extra_field='x'),
                source_label=SOURCE, licence_label=LICENCE),
            lambda: reg.ingest_signal(
                TENANT_A, extraction, source_label=SOURCE,
                licence_label=LICENCE, at=datetime(2026, 12, 23, 1, 0)),
            lambda: reg.ingest_signal(
                TENANT_A, extraction, source_label=SOURCE,
                licence_label=LICENCE, signal_id='not-a-signal-id'),
        ]
        for call in bad_calls:
            with self.assertRaises(SignalWatcherError) as caught:
                call()
            self.assertGreaterEqual(caught.exception.status, 400)
            self.assertNotIn('SYNTHETIC-A499-SECRET-MARKER',
                             str(caught.exception))
            self.assertNotIn('synthetic.person@example.test',
                             str(caught.exception))
            self.assertNotIn('+61 400 000 000', str(caught.exception))
        self.assertEqual(reg.list_signals(TENANT_A), [])
        self.assertEqual(reg.list_history(TENANT_A), [])
        # Invalid query/clock/id generator inputs fail safely.
        for call in (
            lambda: reg.list_signals(TENANT_A, state='bad'),
            lambda: reg.list_signals(TENANT_A, severity='bad'),
            lambda: reg.list_signals(TENANT_A, source_type='bad'),
            lambda: reg.list_signals(TENANT_A, corridor_label='x' * 161),
            lambda: reg.list_signals(TENANT_A, limit=0),
            lambda: reg.list_signals(TENANT_A, limit=501),
            lambda: reg.list_signals(TENANT_A, offset=-1),
            lambda: reg.list_signals(
                TENANT_A, matched_corridor_labels=[]),
            lambda: reg.list_history(TENANT_A, action='bad'),
            lambda: reg.get_by_fingerprint(TENANT_A, 'bad'),
            lambda: reg.set_state(TENANT_A, 'sig_' + '0' * 24, 'bad'),
            lambda: reg.set_severity(TENANT_A, 'sig_' + '0' * 24, 'bad'),
        ):
            with self.assertRaises(SignalValidationError):
                call()
        bad_clock = PilotSignalWatcherRegistry(
            ':memory:', now=lambda: datetime(2026, 1, 1))
        with self.assertRaises(SignalValidationError):
            bad_clock.ingest_signal(
                TENANT_A, extraction, source_label=SOURCE,
                licence_label=LICENCE)
        bad_clock.close()
        bad_generator = PilotSignalWatcherRegistry(
            ':memory:', now=lambda: T0.timestamp(),
            id_generator=lambda prefix: 'wrong-id')
        with self.assertRaises(SignalValidationError):
            bad_generator.ingest_signal(
                TENANT_A, extraction, source_label=SOURCE,
                licence_label=LICENCE)
        bad_generator.close()
        for kwargs in (
            {'now': 'not-callable'},
            {'id_generator': 'not-callable'},
            {'max_signals_per_tenant': 0},
            {'max_signals_per_tenant': HARD_MAX_SIGNALS_PER_TENANT + 1},
            {'max_signals_per_tenant': True},
        ):
            with self.assertRaises(ValueError):
                PilotSignalWatcherRegistry(':memory:', **kwargs)
        reg.close()

    def test_lifecycle_severity_history_and_missing_foreign_errors(self):
        reg = make_registry()
        record = reg.ingest_deterministic(
            TENANT_A, 'unstructured_notice',
            {'text': 'Escorted-only travel on Brand Highway.'},
            corridor_labels=['Brand Highway'], source_label=SOURCE,
            licence_label=LICENCE)
        sid = record['signal_id']
        self.assertEqual(record['state'], 'detected')
        active = reg.activate_signal(
            TENANT_A, sid, actor='operator-1', at=T0 + timedelta(minutes=1))
        self.assertEqual(active['state'], 'active')
        self.assertTrue(active['is_active'])
        self.assertEqual(active['revision'], 2)
        self.assertEqual(active['state_changed_at'], iso(T0 + timedelta(minutes=1)))
        self.assertEqual(active['state_changed_by'], 'operator-1')
        updated_sev = reg.set_severity(
            TENANT_A, sid, 'severe', actor='operator-1',
            at=T0 + timedelta(minutes=2))
        self.assertEqual(updated_sev['severity'], 'severe')
        self.assertEqual(updated_sev['revision'], 3)
        self.assertEqual(updated_sev['severity_changed_by'], 'operator-1')
        self.assertEqual(updated_sev['state'], 'active')
        resolved = reg.resolve_signal(
            TENANT_A, sid, actor='operator-2', at=T0 + timedelta(minutes=3))
        self.assertEqual(resolved['state'], 'resolved')
        self.assertTrue(resolved['is_resolved'])
        self.assertTrue(resolved['is_terminal'])
        self.assertEqual(resolved['revision'], 4)
        self.assertEqual(resolved['updated_at'], iso(T0 + timedelta(minutes=3)))
        for call, message in (
            (lambda: reg.activate_signal(TENANT_A, sid), 'terminal'),
            (lambda: reg.resolve_signal(TENANT_A, sid), 'terminal'),
            (lambda: reg.cancel_signal(TENANT_A, sid), 'terminal'),
            (lambda: reg.set_severity(TENANT_A, sid, 'warning'), 'terminal'),
            (lambda: reg.activate_signal(TENANT_B, sid), 'missing'),
            (lambda: reg.set_severity(TENANT_B, sid, 'warning'), 'missing'),
        ):
            with self.assertRaises(SignalWatcherError):
                call()
        self.assertNotIn('Brand Highway', str(SignalStateError('x')))
        # Second signal: detected -> active -> resolved terminal; same-state
        # and illegal transitions fixed 409 without mutation/event.
        second = reg.ingest_deterministic(
            TENANT_A, 'main_roads_wa_closure', mrwa_payload(id='MRWA-9009'),
            source_label=SOURCE, licence_label=LICENCE)
        sid2 = second['signal_id']
        with self.assertRaises(SignalStateError):
            reg.resolve_signal(TENANT_A, sid2)
        self.assertEqual(
            reg.get_signal(TENANT_A, sid2)['state'], 'detected')
        reg.activate_signal(TENANT_A, sid2)
        direct_resolve = reg.resolve_signal(TENANT_A, sid2)
        self.assertEqual(direct_resolve['state'], 'resolved')
        with self.assertRaises(SignalStateError):
            reg.resolve_signal(TENANT_A, sid2)
        third = reg.ingest_deterministic(
            TENANT_A, 'main_roads_wa_closure', mrwa_payload(id='MRWA-9010'),
            source_label=SOURCE, licence_label=LICENCE)
        sid3 = third['signal_id']
        with self.assertRaises(SignalStateError):
            reg.set_severity(TENANT_A, sid3, third['severity'])
        with self.assertRaises(SignalStateError):
            reg.set_state(TENANT_A, sid3, 'detected')
        cancelled = reg.cancel_signal(
            TENANT_A, sid3, actor='operator-3',
            at=T0 + timedelta(minutes=4))
        self.assertEqual(cancelled['state'], 'cancelled')
        self.assertTrue(cancelled['is_cancelled'])
        with self.assertRaises(SignalStateError):
            reg.resolve_signal(TENANT_A, sid3)
        events = reg.list_history(TENANT_A, sid)
        self.assertEqual([e['action'] for e in events], [
            'ingested', 'state_changed', 'severity_changed',
            'state_changed'])
        self.assertEqual(events[1]['detail'], {
            'from_state': 'detected', 'to_state': 'active', 'revision': 2})
        self.assertEqual(events[2]['detail'], {
            'from_severity': 'warning', 'to_severity': 'severe',
            'revision': 3})
        self.assertEqual(events[3]['detail'], {
            'from_state': 'active', 'to_state': 'resolved', 'revision': 4})
        state_events = reg.list_history(TENANT_A, action='state_changed')
        self.assertEqual([e['action'] for e in state_events],
                         ['state_changed'] * 5)
        self.assertIn(events[1], state_events)
        self.assertIn(events[3], state_events)
        self.assertEqual(reg.list_audit(TENANT_A, sid), events)
        self.assertEqual(reg.get_history(TENANT_A, sid), events)
        self.assertEqual(reg.list_events(TENANT_A, sid), events)
        self.assertIsNone(reg.get_signal(TENANT_A, 'sig_' + 'f' * 24))
        reg.close()

    def test_list_filters_pagination_and_corridor_route_matching(self):
        reg = make_registry(id_generator=next_id_generator())
        first = reg.ingest_deterministic(
            TENANT_A, 'main_roads_wa_closure',
            mrwa_payload(id='MRWA-100', road='Great Northern Highway',
                         location='Synthetic North'),
            source_label=SOURCE, licence_label=LICENCE, at=T0)
        second = reg.ingest_deterministic(
            TENANT_A, 'bom_warning', bom_xml(), source_label=SOURCE,
            licence_label=LICENCE, at=T0 + timedelta(minutes=1))
        third = reg.ingest_deterministic(
            TENANT_A, 'unstructured_notice',
            {'text': 'Shoulder scouring on Brand Highway.',
             'route_label': 'Synthetic Route 2'},
            corridor_labels=['Brand Highway'], source_label=SOURCE,
            licence_label=LICENCE, at=T0 + timedelta(minutes=2))
        reg.activate_signal(TENANT_A, first['signal_id'],
                            at=T0 + timedelta(minutes=3))
        reg.activate_signal(TENANT_A, third['signal_id'],
                            at=T0 + timedelta(minutes=4))
        self.assertEqual(
            [r['signal_id'] for r in reg.list_signals(TENANT_A)],
            [third['signal_id'], second['signal_id'], first['signal_id']])
        self.assertEqual(
            [r['signal_id'] for r in reg.list_signals(
                TENANT_A, state='active')],
            [third['signal_id'], first['signal_id']])
        self.assertEqual(
            [r['signal_id'] for r in reg.list_signals(
                TENANT_A, severity='severe')],
            [second['signal_id'], first['signal_id']])
        self.assertEqual(
            [r['signal_id'] for r in reg.list_signals(
                TENANT_A, source_type='bom_warning')],
            [second['signal_id']])
        self.assertEqual(
            [r['signal_id'] for r in reg.list_signals(
                TENANT_A, corridor_label='  great   northern HIGHWAY ')],
            [first['signal_id']])
        self.assertTrue(match_corridors(
            first, ['  great northern highway ', 'Brand Highway']))
        self.assertTrue(match_corridors(
            third, ['Synthetic Route 2']))
        self.assertFalse(match_corridors(first, ['Brand Highway']))
        self.assertFalse(match_corridors(first, []))
        self.assertEqual(
            [r['signal_id'] for r in reg.match_signals(
                TENANT_A, ['Great Northern Highway', 'Brand Highway'])],
            [third['signal_id'], first['signal_id']])
        self.assertEqual(
            [r['signal_id'] for r in reg.match_signals(
                TENANT_A, ['Synthetic Kimberley'])],
            [second['signal_id']])
        self.assertEqual(
            [r['signal_id'] for r in reg.active_signals(
                TENANT_A, matched_corridor_labels=['Brand Highway'])],
            [third['signal_id']])
        self.assertEqual(
            [r['signal_id'] for r in reg.list_signals(
                TENANT_A, limit=1, offset=1)],
            [second['signal_id']])
        self.assertEqual(reg.list_signals(TENANT_B), [])
        with self.assertRaises(SignalValidationError):
            match_corridors([], ['Brand Highway'])
        with self.assertRaises(SignalValidationError):
            reg.match_signals(TENANT_A, 'Brand Highway')
        reg.close()

    def test_tenant_caps_ids_private_storage_persistence_and_triggers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'private' / 'pilot.sqlite3'
            reg = make_registry(str(path), id_generator=next_id_generator(),
                                max_signals_per_tenant=2)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            first = reg.ingest_deterministic(
                TENANT_A, 'main_roads_wa_closure', mrwa_payload(id='M1'),
                source_label=SOURCE, licence_label=LICENCE)
            self.assertEqual(first['signal_id'],
                             SIGNAL_ID_PREFIX + format(1, '024x'))
            # Re-ingest duplicate at cap succeeds (dedupe check first).
            dup = reg.ingest_deterministic(
                TENANT_A, 'main_roads_wa_closure', mrwa_payload(id='M1'),
                source_label=SOURCE, licence_label=LICENCE)
            self.assertEqual(dup['signal_id'], first['signal_id'])
            second = reg.ingest_deterministic(
                TENANT_A, 'main_roads_wa_closure', mrwa_payload(id='M2'),
                source_label=SOURCE, licence_label=LICENCE)
            self.assertNotEqual(second['signal_id'], first['signal_id'])
            with self.assertRaises(SignalLimitError):
                reg.ingest_deterministic(
                    TENANT_A, 'main_roads_wa_closure', mrwa_payload(id='M3'),
                    source_label=SOURCE, licence_label=LICENCE)
            # Tenant B still has its own quota.
            other = reg.ingest_deterministic(
                TENANT_B, 'main_roads_wa_closure', mrwa_payload(id='M1'),
                source_label=SOURCE, licence_label=LICENCE)
            self.assertEqual(other['signal_id'][:4], 'sig_')
            # Explicit id conflict is fixed 409; unique signal ids/generator
            # collisions are rejected/retried without leaking raw IDs.
            with self.assertRaises(SignalConflictError):
                reg.ingest_signal(
                    TENANT_B, parse_mrwa(), source_label=SOURCE,
                    licence_label=LICENCE, signal_id=other['signal_id'])
            # Direct triggers protect retained records/events.
            db = sqlite3.connect(str(path))
            try:
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(f'DELETE FROM {SIGNALS_TABLE}')
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(
                        f"UPDATE {SIGNALS_TABLE} SET title='tampered'"
                        ' WHERE tenant_id=?', (TENANT_A,))
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(f'DELETE FROM {EVENTS_TABLE}')
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(
                        f"UPDATE {EVENTS_TABLE} SET actor='tampered'")
                self.assertEqual(db.execute(
                    f'SELECT COUNT(*) FROM {SIGNALS_TABLE}').fetchone()[0], 3)
            finally:
                db.close()
            reg.close()
            # Reopen persistence and private perms.
            reopened = make_registry(str(path))
            self.assertEqual(reopened.get_signal(TENANT_A, first['signal_id']),
                             first)
            self.assertEqual(len(reopened.list_history(TENANT_A)), 2)
            self.assertTrue(reopened.get_signal(
                TENANT_A, first['signal_id'])['caller_supplied_labels_only'])
            reopened.close()
            # Symlink/directory paths fail with fixed storage error.
            link = Path(tmp) / 'link.sqlite3'
            link.symlink_to(path)
            with self.assertRaises(SignalStorageError):
                PilotSignalWatcherRegistry(link, now=lambda: T0.timestamp())
            with self.assertRaises(SignalStorageError):
                PilotSignalWatcherRegistry(
                    tmp, now=lambda: T0.timestamp())
        # Memory store, context manager, closed-store fixed 503.
        mem = make_registry()
        for alias in (PilotSignalWatcherStore, SignalWatcherRegistry,
                      SignalWatcherStore):
            self.assertTrue(issubclass(alias, PilotSignalWatcherRegistry))
        mem.close()
        mem.close()
        with self.assertRaises(SignalStorageError):
            mem.list_signals(TENANT_A)
        with self.assertRaises(SignalStorageError):
            mem.get_signal(TENANT_A, 'sig_' + '0' * 24)
        with self.assertRaises(SignalStorageError):
            mem.ingest_signal(
                TENANT_A, parse_mrwa(), source_label=SOURCE,
                licence_label=LICENCE)

    def test_clock_forms_honesty_and_no_network_imports(self):
        # Aware datetime/ISO/epoch clock forms and explicit at.
        moments = [
            T0,
            iso(T0),
            T0.timestamp(),
            T0.astimezone(timezone(timedelta(hours=8))),
        ]
        for index, moment in enumerate(moments):
            reg = PilotSignalWatcherRegistry(
                ':memory:', now=lambda moment=moment: moment)
            rec = reg.ingest_deterministic(
                TENANT_A, 'main_roads_wa_closure',
                mrwa_payload(id=f'CLOCK-{index}'),
                source_label=SOURCE, licence_label=LICENCE)
            self.assertEqual(rec['created_at'], iso(T0))
            reg.close()
        reg = make_registry()
        rec = reg.ingest_deterministic(
            TENANT_A, 'main_roads_wa_closure', mrwa_payload(id='EXPLICIT'),
            source_label=SOURCE, licence_label=LICENCE,
            at=T0 + timedelta(hours=1))
        self.assertEqual(rec['created_at'], iso(T0 + timedelta(hours=1)))
        reg.activate_signal(
            TENANT_A, rec['signal_id'], at=T0 + timedelta(hours=2))
        self.assertEqual(
            reg.get_signal(TENANT_A, rec['signal_id'])['state'], 'active')
        # No email/network/oracle claims in module source or imported deps.
        source = Path(watcher.__file__).read_text()
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0]
                                for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported.add(node.module.split('.')[0])
        forbidden = {
            'urllib', 'http', 'socket', 'requests', 'httpx', 'ftplib',
            'smtplib', 'subprocess', 'asyncio', 'aiohttp', 'ssl',
        }
        self.assertFalse(imported & forbidden)
        self.assertNotIn('urlopen', source)
        self.assertNotIn('create_connection', source)
        self.assertNotIn('SYNTHETIC-A499-SECRET-MARKER', source)
        self.assertTrue(issubclass(SignalWatcherError, ValueError))
        self.assertEqual(DEFAULT_MAX_SIGNALS_PER_TENANT, 5000)
        self.assertEqual(HARD_MAX_SIGNALS_PER_TENANT, 20000)
        self.assertEqual(set(EXTRACTION_BASES), {
            'deterministic_parser', 'llm_injected_transport'})
        self.assertIn('road_closure', RESTRICTION_LABELS)
        self.assertIn('escorted_only', RESTRICTION_LABELS)
        self.assertIn('shoulder_scouring', RESTRICTION_LABELS)
        reg.close()


if __name__ == '__main__':
    unittest.main()
