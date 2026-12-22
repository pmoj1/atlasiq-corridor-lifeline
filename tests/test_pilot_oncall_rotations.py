"""A462 deterministic synthetic tests for the pilot on-call rotation registry.

Disposable temp SQLite / in-memory fixtures, injected clocks, deterministic id
generators and synthetic caller-supplied labels/times only. No real people,
contact details, paging, notification sending, network, provider, deployment,
secret, customer or pricing data is used or claimed.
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

from corridor_lifeline import pilot_oncall_rotations as ocr

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / 'corridor_lifeline' / 'pilot_oncall_rotations.py'
BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a462_alpha'
TENANT_B = 'ten_a462_bravo'
TENANT_C = 'ten_a462_charlie'
ACTOR = 'synthetic-dispatcher-a462'
ACTOR_TWO = 'synthetic-lead-a462'
SECRET_SENTINEL = 'SYNTHETIC-A462-SECRET-7a4c'

ROTATION_KEYS = {
    'rotation_id', 'tenant_id', 'rotation_label', 'member_labels',
    'member_count', 'shift_length_hours', 'rotation_start', 'created_at',
    'created_by', 'record_source', 'labels_only', 'real_people',
    'contact_details_used', 'paging_sent', 'notification_sent',
    'telemetry_connected', 'external_calls',
}
OVERRIDE_KEYS = {
    'override_id', 'tenant_id', 'rotation_id', 'member_label', 'starts_at',
    'ends_at', 'created_at', 'created_by', 'record_source', 'labels_only',
    'real_people', 'contact_details_used', 'paging_sent', 'notification_sent',
    'telemetry_connected', 'external_calls',
}
WHO_KEYS = {
    'rotation_id', 'tenant_id', 'rotation_label', 'rotation_start',
    'evaluated_at', 'shift_length_hours', 'member_count', 'record_source',
    'labels_only', 'real_people', 'contact_details_used', 'paging_sent',
    'notification_sent', 'telemetry_connected', 'external_calls', 'status',
    'member_label', 'member_index', 'scheduled_member_label',
    'scheduled_member_index', 'source', 'override_id', 'override_start',
    'override_end', 'shift_index', 'shift_start', 'shift_end',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'rotation_id', 'override_id', 'action', 'actor',
    'at', 'detail',
}
ROTATION_COLUMNS = {
    'tenant_id', 'rotation_id', 'rotation_label', 'rotation_label_key',
    'shift_length_hours', 'rotation_start', 'created_at', 'created_by',
}
MEMBER_COLUMNS = {
    'tenant_id', 'rotation_id', 'member_index', 'member_label', 'member_key',
}
OVERRIDE_COLUMNS = {
    'tenant_id', 'override_id', 'rotation_id', 'member_label', 'member_key',
    'starts_at', 'ends_at', 'created_at', 'created_by',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'rotation_id', 'override_id', 'action', 'actor',
    'at', 'detail',
}


class MutableClock:
    def __init__(self, now):
        self.now = now
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.now


class DeterministicIds:
    def __init__(self):
        self.counts = {}

    def __call__(self, prefix):
        self.counts[prefix] = self.counts.get(prefix, 0) + 1
        return prefix + '%024x' % self.counts[prefix]


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


def rotation_kwargs(**overrides):
    kwargs = {
        'rotation_label': 'synthetic_rotation_primary',
        'member_labels': [
            'synthetic_member_alpha',
            'synthetic_member_beta',
            'synthetic_member_gamma',
        ],
        'shift_length_hours': 8,
        'rotation_start': BASE,
        'actor': ACTOR,
        'at': None,
        'rotation_id': None,
    }
    kwargs.update(overrides)
    return kwargs


def override_kwargs(**overrides):
    kwargs = {
        'member_label': 'synthetic_member_beta',
        'starts_at': BASE + timedelta(hours=2),
        'ends_at': BASE + timedelta(hours=4),
        'actor': ACTOR,
        'at': None,
        'override_id': None,
    }
    kwargs.update(overrides)
    return kwargs


class OnCallRotationBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'oncall.sqlite3'
        self.clock = MutableClock(BASE)
        self.ids = DeterministicIds()
        self.registry = ocr.PilotOnCallRotationRegistry(
            self.path, now=self.clock, id_generator=self.ids)
        self.addCleanup(self.registry.close)

    def advance(self, **kwargs):
        self.clock.now += timedelta(**kwargs)

    def create_rotation(self, tenant=TENANT_A, registry=None, **overrides):
        return (registry or self.registry).create_rotation(
            tenant, **rotation_kwargs(**overrides))

    def create_override(self, rotation_id, tenant=TENANT_A, registry=None,
                        **overrides):
        return (registry or self.registry).create_override(
            tenant, rotation_id, **override_kwargs(**overrides))

    def on_call(self, rotation_id, tenant=TENANT_A, *, at=None, registry=None):
        return (registry or self.registry).who_is_on_call(
            tenant, rotation_id, at=at)


class RotationCreationTests(OnCallRotationBase):
    def test_create_rotation_fields_aliases_bounds_conflicts_and_extra(self):
        record = self.create_rotation()
        self.assertEqual(set(record), ROTATION_KEYS)
        self.assertEqual(record, {
            'rotation_id': 'rot_' + '%024x' % 1,
            'tenant_id': TENANT_A,
            'rotation_label': 'synthetic_rotation_primary',
            'member_labels': [
                'synthetic_member_alpha',
                'synthetic_member_beta',
                'synthetic_member_gamma',
            ],
            'member_count': 3,
            'shift_length_hours': 8,
            'rotation_start': iso(BASE),
            'created_at': iso(BASE),
            'created_by': ACTOR,
            'record_source': ocr.RECORD_SOURCE,
            'labels_only': True,
            'real_people': False,
            'contact_details_used': False,
            'paging_sent': False,
            'notification_sent': False,
            'telemetry_connected': False,
            'external_calls': 0,
        })
        self.assertEqual(self.registry.get_rotation(
            TENANT_A, record['rotation_id']), record)
        self.assertIsNone(self.registry.get_rotation(
            TENANT_A, 'rot_' + 'f' * 24))
        self.assertIsNone(self.registry.get_rotation(
            TENANT_B, record['rotation_id']))
        listed = self.registry.list_rotations(TENANT_A)
        self.assertEqual(set(listed), {'items', 'count'})
        self.assertEqual(listed, {'items': [record], 'count': 1})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        self.assertEqual(events['items'][0]['detail'], {
            'rotation_label': 'synthetic_rotation_primary',
            'member_labels': [
                'synthetic_member_alpha',
                'synthetic_member_beta',
                'synthetic_member_gamma',
            ],
            'shift_length_hours': 8,
            'rotation_start': iso(BASE),
        })
        # Whitespace is trimmed in display while order/keys preserve client input.
        second = self.create_rotation(
            rotation_label='  Synthetic Rotation Two  ',
            member_labels=(
                '  Synthetic Member Delta  ',
                'synthetic_member_epsilon',
            ),
            shift_length_hours=720,
            rotation_start='2026-12-22T08:00:00+08:00',
            actor=None,
            at=(BASE + timedelta(seconds=5)).timestamp(),
            rotation_id='rot_' + 'a' * 24,
        )
        self.assertEqual(second['rotation_label'], 'Synthetic Rotation Two')
        self.assertEqual(second['member_labels'], [
            'Synthetic Member Delta', 'synthetic_member_epsilon'])
        self.assertEqual(second['shift_length_hours'], 720)
        self.assertEqual(second['rotation_start'], iso(BASE))
        self.assertEqual(second['created_at'], iso(BASE + timedelta(seconds=5)))
        self.assertEqual(second['created_by'], 'system')
        self.assertIsInstance(second['member_labels'], list)
        third = self.create_rotation(
            rotation_label='Synthetic Rotation Three',
            member_labels=['synthetic_member_zeta'],
            shift_length_hours=1,
            rotation_start='2026-12-22T08:00:00Z',
            at=BASE,
        )
        self.assertEqual(third['shift_length_hours'], 1)
        self.assertEqual(third['member_count'], 1)
        self.assertEqual(third['rotation_start'],
                         iso(BASE + timedelta(hours=8)))
        # Explicit duplicate id in the same tenant conflicts with no mutation.
        before_rotations = self.registry.list_rotations(TENANT_A)
        before_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(ocr.OnCallRotationConflictError) as caught:
            self.create_rotation(rotation_id='rot_' + 'a' * 24)
        self.assertEqual(str(caught.exception),
                         'On-call rotation already exists')
        self.assertEqual(self.registry.list_rotations(TENANT_A),
                         before_rotations)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        # Same explicit id can exist independently in another tenant.
        other = self.create_rotation(TENANT_B, rotation_id='rot_' + 'a' * 24)
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(other['rotation_id'], 'rot_' + 'a' * 24)
        # Extra fields are rejected fixed without mutation.
        with self.assertRaises(ocr.OnCallRotationValidationError) as caught:
            self.create_rotation(contact_email='synthetic@example.invalid')
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        # Constants, aliases, notice and honesty framing.
        self.assertEqual(ocr.ROTATION_TABLE, 'pilot_oncall_rotations')
        self.assertEqual(ocr.MEMBERS_TABLE,
                         'pilot_oncall_rotation_members')
        self.assertEqual(ocr.OVERRIDES_TABLE, 'pilot_oncall_overrides')
        self.assertEqual(ocr.EVENTS_TABLE,
                         'pilot_oncall_rotation_events')
        self.assertEqual(ocr.ROTATION_ID_PREFIX, 'rot_')
        self.assertEqual(ocr.OVERRIDE_ID_PREFIX, 'ovr_')
        self.assertEqual(ocr.ROTATION_ID_PATTERN, r'^rot_[0-9a-f]{24}$')
        self.assertEqual(ocr.OVERRIDE_ID_PATTERN, r'^ovr_[0-9a-f]{24}$')
        self.assertEqual(ocr.EVENT_ACTIONS,
                         ('rotation_created', 'override_created'))
        self.assertEqual(ocr.ROTATION_FORMAT,
                         'atlasiq-pilot-oncall-rotation')
        self.assertEqual(ocr.ROTATION_VERSION, 1)
        self.assertEqual(ocr.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(ocr.MIN_SHIFT_LENGTH_HOURS, 1)
        self.assertEqual(ocr.MAX_SHIFT_LENGTH_HOURS, 720)
        self.assertEqual(ocr.MAX_ROTATION_MEMBERS, 100)
        self.assertEqual(ocr.MAX_LABEL_CHARS, 160)
        self.assertEqual(ocr.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(ocr.MAX_LIST_LIMIT, 500)
        self.assertEqual(ocr.MAX_LIST_OFFSET, 100000)
        self.assertEqual(ocr.REDACTED, '[REDACTED]')
        self.assertIs(ocr.OnCallRotationRegistry,
                      ocr.PilotOnCallRotationRegistry)
        self.assertIs(ocr.PilotOnCallRotationStore,
                      ocr.PilotOnCallRotationRegistry)
        self.assertIs(ocr.OnCallRotationStore,
                      ocr.PilotOnCallRotationRegistry)
        self.assertIs(ocr.PilotOnCallRotationRegistry.who_is_on_call_at,
                      ocr.PilotOnCallRotationRegistry.who_is_on_call)
        self.assertIs(ocr.PilotOnCallRotationRegistry.list_history,
                      ocr.PilotOnCallRotationRegistry.list_events)
        self.assertIs(ocr.PilotOnCallRotationRegistry.list_audit,
                      ocr.PilotOnCallRotationRegistry.list_events)
        self.assertIn('NOT YET READY FOR PILOTS', ocr.__doc__)
        self.assertIn('labels only', ocr.__doc__.lower())
        self.assertIn('no real people', ocr.LABEL_ONLY_NOTICE.lower())
        self.assertIn('paging', ocr.LABEL_ONLY_NOTICE.lower())
        for name in ocr.__all__:
            self.assertTrue(hasattr(ocr, name), name)
        for name in (
                'PilotOnCallRotationRegistry', 'OnCallRotationRegistry',
                'OnCallRotationError', 'OnCallRotationValidationError',
                'OnCallRotationSecretError', 'OnCallRotationPIIError',
                'OnCallRotationConflictError', 'OnCallOverrideOverlapError',
                'OnCallRotationNotFoundError', 'OnCallRotationStorageError',
                'LABEL_ONLY_NOTICE', 'ROTATION_TABLE', 'MEMBERS_TABLE',
                'OVERRIDES_TABLE', 'EVENTS_TABLE', 'ROTATION_FORMAT',
                'ROTATION_VERSION', 'RECORD_SOURCE'):
            self.assertIn(name, ocr.__all__)

    def test_high_member_boundary_order_and_max_message(self):
        labels = ['member_label_%03d' % index for index in range(100)]
        record = self.create_rotation(
            rotation_label='Synthetic Hundert Members', member_labels=labels,
            shift_length_hours=1, rotation_start=BASE)
        self.assertEqual(record['member_count'], 100)
        self.assertEqual(record['member_labels'], labels)
        self.assertEqual(record['member_labels'][0], 'member_label_000')
        self.assertEqual(record['member_labels'][-1], 'member_label_099')
        before = self.registry.list_events(TENANT_A)
        with self.assertRaises(ocr.OnCallRotationValidationError) as caught:
            self.create_rotation(member_labels=labels + ['member_label_100'])
        self.assertEqual(
            str(caught.exception),
            'member_labels must contain at most 100 labels')
        self.assertEqual(self.registry.list_events(TENANT_A), before)

    def test_rotation_validation_labels_members_shift_time_actor_redaction(self):
        before_rotations = self.registry.list_rotations(TENANT_A)
        before_events = self.registry.list_events(TENANT_A)
        bad_labels = (
            None, '', '   ', 'member@example.test', 'https://example.test',
            '+61400000000', '1234567890', 'a' * 161, 3, True, ['x'],
            'bad\nlabel', 'token=' + SECRET_SENTINEL, 'sk-SYNTHETIC7a4c',
        )
        for field in ('rotation_label', 'member_label'):
            for bad in bad_labels:
                with self.subTest(field=field, value=repr(bad)):
                    kwargs = {'rotation_label': bad} if field == 'rotation_label' \
                        else {'member_labels': [bad]}
                    with self.assertRaises(
                            ocr.OnCallRotationValidationError) as caught:
                        self.create_rotation(**kwargs)
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(ocr.OnCallRotationSecretError) as caught:
            self.create_rotation(rotation_label='token=' + SECRET_SENTINEL)
        self.assertEqual(
            str(caught.exception),
            'rotation_label must not contain secret-like values')
        with self.assertRaises(ocr.OnCallRotationPIIError) as caught:
            self.create_rotation(
                member_labels=['synthetic-member@example.test'])
        self.assertEqual(
            str(caught.exception),
            'member_label must not contain personal or contact-like values')
        # Member containers and duplicates.
        for bad_members in (
                None, 'not-a-list', [], (), 3, True, ['ok', ''], ['ok', 3],
                ['Member Alpha', '  member   alpha '],
                ['member_alpha', 'MEMBER_ALPHA'],
                ['bad\x00member']):
            with self.subTest(members=repr(bad_members)):
                with self.assertRaises(ocr.OnCallRotationValidationError):
                    self.create_rotation(member_labels=bad_members)
        # Shift length bounds/types.
        for bad_length in ('bad', 0, -1, 721, 1.0, True, False, [], None,
                           float('nan')):
            with self.subTest(length=repr(bad_length)):
                with self.assertRaises(
                        ocr.OnCallRotationValidationError) as caught:
                    self.create_rotation(shift_length_hours=bad_length)
                self.assertEqual(
                    str(caught.exception),
                    'shift_length_hours must be an integer from 1 to 720')
        # Rotation start must be an aware timestamp.
        for bad_start in (
                'bad', '2026-12-22', datetime(2026, 12, 22, 0, 0),
                True, [], float('nan'), SECRET_SENTINEL, None):
            with self.subTest(start=repr(bad_start)):
                with self.assertRaises(
                        ocr.OnCallRotationValidationError) as caught:
                    self.create_rotation(rotation_start=bad_start)
                self.assertEqual(
                    str(caught.exception),
                    'rotation_start must be a timezone-aware timestamp')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        # Actor validation/redaction.
        for bad_actor in (3, [], '', '   ', 'a' * 255, 'bad\nactor'):
            with self.subTest(actor=repr(bad_actor)):
                with self.assertRaises(ocr.OnCallRotationValidationError) as caught:
                    self.create_rotation(actor=bad_actor)
                self.assertEqual(str(caught.exception), 'actor is invalid')
        redacted = self.create_rotation(
            rotation_label='Synthetic Redacted Actor Rotation',
            actor='dispatcher sk-SYNTHETIC7a4c')
        self.assertEqual(redacted['created_by'], ocr.REDACTED)
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['items'][-1]['actor'], ocr.REDACTED)
        redacted_email = self.create_rotation(
            rotation_label='Synthetic Redacted Email Actor Rotation',
            actor='synthetic-actor@example.test')
        self.assertEqual(redacted_email['created_by'], ocr.REDACTED)
        # Bad tenant ids.
        for bad_tenant in (
                None, '', '   ', ' ten_a462', 'ten\x00a462', 'a' * 201,
                'tenant@example.test', 'secret=' + SECRET_SENTINEL):
            with self.subTest(tenant=repr(bad_tenant)):
                with self.assertRaises(
                        ocr.OnCallRotationValidationError) as caught:
                    self.registry.create_rotation(
                        bad_tenant, **rotation_kwargs())
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        # Invalid at / ids keep state unchanged.
        before_now_rotations = self.registry.list_rotations(TENANT_A)
        before_now_events = self.registry.list_events(TENANT_A)
        for bad_at in ('bad', True, [], datetime(2026, 12, 22),
                       float('nan'), SECRET_SENTINEL):
            with self.assertRaises(
                    ocr.OnCallRotationValidationError) as caught:
                self.create_rotation(at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in ('', 'rot_bad', 'ovr_' + 'a' * 24, 'rot_' + 'g' * 24,
                       ' rot_' + 'a' * 24, 3, True, SECRET_SENTINEL):
            with self.assertRaises(
                    ocr.OnCallRotationValidationError) as caught:
                self.create_rotation(rotation_id=bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in (None, '', 'rot_bad', 'rot_' + 'g' * 24, 3, True):
            with self.assertRaises(ocr.OnCallRotationValidationError):
                self.registry.get_rotation(TENANT_A, bad_id)
        self.assertEqual(self.registry.list_rotations(TENANT_A),
                         before_now_rotations)
        self.assertEqual(self.registry.list_events(TENANT_A),
                         before_now_events)
        self.assertEqual(before_rotations['count'], 0)
        self.assertEqual(before_events['count'], 0)

    def test_list_rotations_filters_order_pagination_and_invalid_queries(self):
        first = self.create_rotation(
            rotation_label='  Rotation  Alpha  ',
            shift_length_hours=4,
            rotation_id='rot_' + '0' * 24)
        self.advance(seconds=10)
        second = self.create_rotation(
            rotation_label='Rotation Beta',
            member_labels=['member_one'],
            shift_length_hours=6,
            rotation_id='rot_' + '1' * 24)
        self.advance(seconds=10)
        third = self.create_rotation(
            rotation_label='ROTATION   ALPHA',
            member_labels=['member_two'],
            shift_length_hours=8,
            rotation_id='rot_' + '2' * 24)
        listed = self.registry.list_rotations(TENANT_A)
        self.assertEqual([item['rotation_id'] for item in listed['items']],
                         [third['rotation_id'], second['rotation_id'],
                          first['rotation_id']])
        self.assertEqual(listed['count'], 3)
        filtered = self.registry.list_rotations(
            TENANT_A, rotation_label=' rotation alpha ')
        self.assertEqual([item['rotation_id'] for item in filtered['items']],
                         [third['rotation_id'], first['rotation_id']])
        self.assertEqual(filtered['count'], 2)
        page = self.registry.list_rotations(TENANT_A, limit=1, offset=1)
        self.assertEqual([item['rotation_id'] for item in page['items']],
                         [second['rotation_id']])
        self.assertEqual(page['count'], 1)
        empty_page = self.registry.list_rotations(TENANT_A, limit=5, offset=10)
        self.assertEqual(empty_page, {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_rotations(TENANT_C)['count'], 0)
        self.assertEqual(
            self.registry.list_rotations(TENANT_A, rotation_label='none'),
            {'items': [], 'count': 0})
        for kwargs in (
                {'rotation_label': 'member@example.test'},
                {'rotation_label': 'token=' + SECRET_SENTINEL},
                {'rotation_label': ''},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'offset': -1}, {'offset': 100001}, {'offset': '1'},
                {'limit': 1.0}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ocr.OnCallRotationValidationError) as caught:
                    self.registry.list_rotations(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))


class OverrideCreationTests(OnCallRotationBase):
    def test_create_override_fields_canonical_member_overlap_and_list(self):
        rotation = self.create_rotation()
        rotation_id = rotation['rotation_id']
        first = self.create_override(
            rotation_id, member_label='  SYNTHETIC_MEMBER_BETA  ')
        self.assertEqual(set(first), OVERRIDE_KEYS)
        self.assertEqual(first, {
            'override_id': 'ovr_' + '%024x' % 1,
            'tenant_id': TENANT_A,
            'rotation_id': rotation_id,
            'member_label': 'synthetic_member_beta',
            'starts_at': iso(BASE + timedelta(hours=2)),
            'ends_at': iso(BASE + timedelta(hours=4)),
            'created_at': iso(BASE),
            'created_by': ACTOR,
            'record_source': ocr.RECORD_SOURCE,
            'labels_only': True,
            'real_people': False,
            'contact_details_used': False,
            'paging_sent': False,
            'notification_sent': False,
            'telemetry_connected': False,
            'external_calls': 0,
        })
        self.assertEqual(self.registry.get_override(
            TENANT_A, first['override_id']), first)
        self.assertIsNone(self.registry.get_override(
            TENANT_B, first['override_id']))
        self.assertEqual(self.registry.list_overrides(TENANT_A), {
            'items': [first], 'count': 1})
        self.assertEqual(self.registry.list_overrides(
            TENANT_A, rotation_id=rotation_id)['count'], 1)
        self.assertEqual(self.registry.list_overrides(
            TENANT_C, rotation_id=rotation_id), {'items': [], 'count': 0})
        # Touching half-open window is allowed.
        self.advance(seconds=5)
        second = self.create_override(
            rotation_id,
            member_label='synthetic_member_gamma',
            starts_at=BASE + timedelta(hours=4),
            ends_at=BASE + timedelta(hours=6),
        )
        self.assertEqual(second['member_label'], 'synthetic_member_gamma')
        listed = self.registry.list_overrides(TENANT_A, rotation_id=rotation_id)
        self.assertEqual([item['override_id'] for item in listed['items']],
                         [first['override_id'], second['override_id']])
        self.assertEqual(listed['count'], 2)
        page = self.registry.list_overrides(
            TENANT_A, rotation_id=rotation_id, limit=1, offset=1)
        self.assertEqual([item['override_id'] for item in page['items']],
                         [second['override_id']])
        # Overlapping window (even with different member) fails with no event.
        before_overrides = self.registry.list_overrides(TENANT_A)
        before_events = self.registry.list_events(TENANT_A)
        for starts, ends in (
                (BASE + timedelta(hours=2, minutes=30),
                 BASE + timedelta(hours=3, minutes=30)),
                (BASE + timedelta(hours=3, minutes=59),
                 BASE + timedelta(hours=4, minutes=1)),
                (BASE + timedelta(hours=2),
                 BASE + timedelta(hours=4)),
                (BASE + timedelta(hours=1),
                 BASE + timedelta(hours=7))):
            with self.subTest(starts=starts, ends=ends):
                with self.assertRaises(ocr.OnCallOverrideOverlapError) as caught:
                    self.create_override(
                        rotation_id, member_label='synthetic_member_alpha',
                        starts_at=starts, ends_at=ends)
                self.assertEqual(
                    str(caught.exception),
                    'Override window overlaps an existing override for this '
                    'rotation')
        self.assertEqual(self.registry.list_overrides(TENANT_A),
                         before_overrides)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        # Window at rotation_start works; different rotation/tenant independent.
        at_start = self.create_override(
            rotation_id, member_label='synthetic_member_alpha',
            starts_at=BASE, ends_at=BASE + timedelta(minutes=30),
            override_id='ovr_' + 'c' * 24)
        self.assertEqual(at_start['starts_at'], iso(BASE))
        other_rotation = self.create_rotation(
            rotation_label='Synthetic Rotation Other',
            rotation_id='rot_' + 'd' * 24)
        self.create_override(
            other_rotation['rotation_id'],
            member_label='synthetic_member_gamma',
            starts_at=BASE + timedelta(hours=2),
            ends_at=BASE + timedelta(hours=4),
            override_id='ovr_' + 'e' * 24)
        other_tenant_rotation = self.create_rotation(
            TENANT_B, rotation_id=rotation_id)
        other_tenant_override = self.create_override(
            rotation_id, tenant=TENANT_B,
            member_label='synthetic_member_alpha',
            starts_at=BASE + timedelta(hours=2),
            ends_at=BASE + timedelta(hours=4),
            override_id=first['override_id'])
        self.assertEqual(other_tenant_override['tenant_id'], TENANT_B)
        self.assertEqual(other_tenant_rotation['tenant_id'], TENANT_B)
        # Explicit duplicate override id conflicts with no mutation.
        before_a = self.registry.list_overrides(TENANT_A)
        with self.assertRaises(ocr.OnCallRotationConflictError) as caught:
            self.create_override(
                rotation_id, member_label='synthetic_member_alpha',
                starts_at=BASE + timedelta(hours=7),
                ends_at=BASE + timedelta(hours=8),
                override_id=first['override_id'])
        self.assertEqual(str(caught.exception),
                         'On-call override already exists')
        self.assertEqual(self.registry.list_overrides(TENANT_A), before_a)
        with self.assertRaises(ocr.OnCallRotationValidationError) as caught:
            self.create_override(rotation_id, extra_note='x')
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')

    def test_override_validation_missing_rotation_and_no_mutation(self):
        rotation = self.create_rotation()
        rotation_id = rotation['rotation_id']
        existing = self.create_override(rotation_id)
        before_overrides = self.registry.list_overrides(TENANT_A)
        before_events = self.registry.list_events(TENANT_A)
        for bad_member in (
                None, '', '   ', 'not_a_member', 'synthetic_member@example.test',
                'token=' + SECRET_SENTINEL, 3):
            with self.subTest(member=repr(bad_member)):
                with self.assertRaises(
                        ocr.OnCallRotationValidationError) as caught:
                    self.create_override(
                        rotation_id, member_label=bad_member,
                        starts_at=BASE + timedelta(hours=5),
                        ends_at=BASE + timedelta(hours=6))
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_time, label in (
                (BASE + timedelta(hours=5), 'ends_at'),
                (BASE + timedelta(hours=1), 'starts_at')):
            with self.subTest(label=label):
                kwargs = {'starts_at': BASE + timedelta(hours=5),
                          'ends_at': BASE + timedelta(hours=6)}
                if label == 'ends_at':
                    kwargs['ends_at'] = kwargs['starts_at']
                else:
                    kwargs['starts_at'] = kwargs['ends_at']
                with self.assertRaises(
                        ocr.OnCallRotationValidationError) as caught:
                    self.create_override(rotation_id, **kwargs)
                self.assertEqual(
                    str(caught.exception),
                    'ends_at must be after starts_at')
        with self.assertRaises(ocr.OnCallRotationValidationError) as caught:
            self.create_override(
                rotation_id, starts_at=BASE - timedelta(microseconds=1),
                ends_at=BASE + timedelta(hours=1))
        self.assertEqual(
            str(caught.exception),
            'starts_at must be on or after rotation_start')
        for bad_start in (
                'bad', datetime(2026, 12, 22), True, [], float('nan'),
                SECRET_SENTINEL, None):
            with self.assertRaises(
                    ocr.OnCallRotationValidationError) as caught:
                self.create_override(
                    rotation_id, starts_at=bad_start,
                    ends_at=BASE + timedelta(hours=10))
            self.assertEqual(str(caught.exception),
                             'starts_at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_end in ('bad', datetime(2026, 12, 22), True, SECRET_SENTINEL):
            with self.assertRaises(
                    ocr.OnCallRotationValidationError) as caught:
                self.create_override(
                    rotation_id, starts_at=BASE + timedelta(hours=10),
                    ends_at=bad_end)
            self.assertEqual(str(caught.exception),
                             'ends_at must be a timezone-aware timestamp')
        for bad_actor in (3, [], '', '   ', 'a' * 255, 'bad\nactor'):
            with self.assertRaises(ocr.OnCallRotationValidationError):
                self.create_override(
                    rotation_id, starts_at=BASE + timedelta(hours=10),
                    ends_at=BASE + timedelta(hours=11), actor=bad_actor)
        for bad_id in ('', 'ovr_bad', 'rot_' + 'a' * 24, 'ovr_' + 'g' * 24,
                       3, True, SECRET_SENTINEL):
            with self.assertRaises(
                    ocr.OnCallRotationValidationError) as caught:
                self.create_override(
                    rotation_id, starts_at=BASE + timedelta(hours=10),
                    ends_at=BASE + timedelta(hours=11), override_id=bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(ocr.OnCallRotationNotFoundError) as caught:
            self.create_override(
                'rot_' + 'f' * 24, starts_at=BASE + timedelta(hours=10),
                ends_at=BASE + timedelta(hours=11))
        self.assertEqual(str(caught.exception),
                         'On-call rotation not found')
        with self.assertRaises(ocr.OnCallRotationNotFoundError):
            self.create_override(
                rotation_id, tenant=TENANT_B,
                starts_at=BASE + timedelta(hours=10),
                ends_at=BASE + timedelta(hours=11))
        with self.assertRaises(ocr.OnCallRotationValidationError):
            self.create_override(
                'bad-rotation-id', starts_at=BASE + timedelta(hours=10),
                ends_at=BASE + timedelta(hours=11))
        for bad_at in ('bad', datetime(2026, 12, 22), True, SECRET_SENTINEL):
            with self.assertRaises(ocr.OnCallRotationValidationError):
                self.create_override(
                    rotation_id, starts_at=BASE + timedelta(hours=10),
                    ends_at=BASE + timedelta(hours=11), at=bad_at)
        self.assertEqual(self.registry.list_overrides(TENANT_A),
                         before_overrides)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.assertEqual(self.registry.list_overrides(TENANT_B),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)
        # Query validation.
        for kwargs in (
                {'rotation_id': 'bad'}, {'rotation_id': 'rot_' + 'g' * 24},
                {'limit': 0}, {'limit': 501}, {'offset': -1},
                {'offset': 100001}):
            with self.assertRaises(ocr.OnCallRotationValidationError):
                self.registry.list_overrides(TENANT_A, **kwargs)
        for bad_id in (None, '', 'ovr_bad', 'rot_' + 'a' * 24, 3, True):
            with self.assertRaises(ocr.OnCallRotationValidationError):
                self.registry.get_override(TENANT_A, bad_id)
        self.assertEqual(existing['tenant_id'], TENANT_A)


class ScheduleQueryTests(OnCallRotationBase):
    def test_who_is_on_call_start_boundaries_wrap_clock_and_instant_formats(self):
        rotation = self.create_rotation(
            rotation_label='Synthetic 24x8 Rotation', shift_length_hours=8)
        rotation_id = rotation['rotation_id']
        self.assertEqual(set(self.on_call(rotation_id, at=BASE)), WHO_KEYS)
        self.assertEqual(set(self.on_call(rotation_id, at=BASE)), WHO_KEYS)
        # Before rotation start is explicit not_started with no schedule.
        early = BASE - timedelta(seconds=1)
        self.clock.now = early
        self.assertEqual(self.on_call(rotation_id), {
            'rotation_id': rotation_id,
            'tenant_id': TENANT_A,
            'rotation_label': 'Synthetic 24x8 Rotation',
            'rotation_start': iso(BASE),
            'evaluated_at': iso(early),
            'shift_length_hours': 8,
            'member_count': 3,
            'record_source': ocr.RECORD_SOURCE,
            'labels_only': True,
            'real_people': False,
            'contact_details_used': False,
            'paging_sent': False,
            'notification_sent': False,
            'telemetry_connected': False,
            'external_calls': 0,
            'status': 'not_started',
            'member_label': None,
            'member_index': None,
            'scheduled_member_label': None,
            'scheduled_member_index': None,
            'source': 'none',
            'override_id': None,
            'override_start': None,
            'override_end': None,
            'shift_index': None,
            'shift_start': None,
            'shift_end': None,
        })
        self.clock.now = BASE + timedelta(days=1)
        self.assertEqual(self.on_call(rotation_id, at=BASE - timedelta(
            microseconds=1))['status'], 'not_started')
        # Exact shift boundaries and wrap-around.
        expected = [
            (BASE, 0, 'synthetic_member_alpha', 0, BASE,
             BASE + timedelta(hours=8)),
            (BASE + timedelta(hours=8) - timedelta(microseconds=1), 0,
             'synthetic_member_alpha', 0, BASE, BASE + timedelta(hours=8)),
            (BASE + timedelta(hours=8), 1, 'synthetic_member_beta', 1,
             BASE + timedelta(hours=8), BASE + timedelta(hours=16)),
            (BASE + timedelta(hours=16), 2, 'synthetic_member_gamma', 2,
             BASE + timedelta(hours=16), BASE + timedelta(hours=24)),
            (BASE + timedelta(hours=24), 3, 'synthetic_member_alpha', 0,
             BASE + timedelta(hours=24), BASE + timedelta(hours=32)),
            (BASE + timedelta(hours=25, microseconds=5), 3,
             'synthetic_member_alpha', 0, BASE + timedelta(hours=24),
             BASE + timedelta(hours=32)),
        ]
        for instant, shift_index, member, member_index, shift_start, shift_end in expected:
            with self.subTest(instant=iso(instant)):
                result = self.on_call(rotation_id, at=instant)
                self.assertEqual(set(result), WHO_KEYS)
                self.assertEqual(result['status'], 'on_call')
                self.assertEqual(result['source'], 'rotation')
                self.assertEqual(result['member_label'], member)
                self.assertEqual(result['member_index'], member_index)
                self.assertEqual(result['scheduled_member_label'], member)
                self.assertEqual(result['scheduled_member_index'], member_index)
                self.assertEqual(result['shift_index'], shift_index)
                self.assertEqual(result['shift_start'], iso(shift_start))
                self.assertEqual(result['shift_end'], iso(shift_end))
                self.assertEqual(result['evaluated_at'], iso(instant))
                self.assertEqual(result['rotation_start'], iso(BASE))
                self.assertEqual(result['shift_length_hours'], 8)
                self.assertEqual(result['member_count'], 3)
                self.assertIsNone(result['override_id'])
                self.assertIsNone(result['override_start'])
                self.assertIsNone(result['override_end'])
                self.assertIs(result['labels_only'], True)
                for flag in (
                        'real_people', 'contact_details_used', 'paging_sent',
                        'notification_sent', 'telemetry_connected'):
                    self.assertIs(result[flag], False)
                self.assertEqual(result['external_calls'], 0)
        # Explicit formats normalize to the same instant and override clock.
        plus_eight = BASE + timedelta(hours=8)
        for value in (
                plus_eight,
                datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc),
                datetime(2026, 12, 22, 16, 0,
                         tzinfo=timezone(timedelta(hours=8))),
                '2026-12-22T08:00:00Z',
                '2026-12-22T16:00:00+08:00',
                plus_eight.timestamp()):
            with self.subTest(instant=repr(value)):
                result = self.on_call(rotation_id, at=value)
                self.assertEqual(result['member_label'], 'synthetic_member_beta')
                self.assertEqual(result['evaluated_at'], iso(plus_eight))
        self.clock.now = plus_eight
        self.assertEqual(self.on_call(rotation_id)['member_label'],
                         'synthetic_member_beta')
        self.assertEqual(self.on_call(rotation_id, at=BASE)['member_label'],
                         'synthetic_member_alpha')
        # Invalid or foreign queries.
        for bad_at in (
                'bad', '2026-12-22', datetime(2026, 12, 22), True, [],
                float('nan'), SECRET_SENTINEL, object()):
            with self.assertRaises(ocr.OnCallRotationValidationError) as caught:
                self.on_call(rotation_id, at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in (None, '', 'rot_bad', 'ovr_' + 'a' * 24, 3, True):
            with self.assertRaises(ocr.OnCallRotationValidationError):
                self.on_call(bad_id, at=BASE)
        self.assertIsNone(self.on_call('rot_' + 'f' * 24, at=BASE))
        self.assertIsNone(self.on_call(rotation_id, tenant=TENANT_B, at=BASE))
        # Clamped/unsupported rotation start boundaries and shift 720.
        huge = self.create_rotation(
            rotation_label='Synthetic Max Shift',
            member_labels=['member_first', 'member_second'],
            shift_length_hours=720,
            rotation_start='2026-01-01T00:00:00+00:00')
        at_max = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(
            hours=720) - timedelta(microseconds=1)
        self.assertEqual(self.on_call(huge['rotation_id'], at=at_max)[
            'member_index'], 0)
        self.assertEqual(self.on_call(
            huge['rotation_id'], at=at_max + timedelta(microseconds=1))[
            'member_index'], 1)

    def test_override_windows_affect_who_is_on_call_half_open(self):
        rotation = self.create_rotation(shift_length_hours=8)
        rotation_id = rotation['rotation_id']
        first = self.create_override(
            rotation_id, member_label='synthetic_member_gamma',
            starts_at=BASE + timedelta(hours=2),
            ends_at=BASE + timedelta(hours=10))
        second = self.create_override(
            rotation_id, member_label='synthetic_member_alpha',
            starts_at=BASE + timedelta(hours=10),
            ends_at=BASE + timedelta(hours=11))
        early_override = self.create_override(
            rotation_id, member_label='synthetic_member_beta',
            starts_at=BASE, ends_at=BASE + timedelta(minutes=30))
        cases = (
            (BASE - timedelta(microseconds=1), 'not_started', None, None,
             'none', None, None, None),
            (BASE, 'on_call', 'synthetic_member_beta', 1, 'override',
             early_override['override_id'], 'synthetic_member_alpha', 0),
            (BASE + timedelta(minutes=30), 'on_call',
             'synthetic_member_alpha', 0, 'rotation', None,
             'synthetic_member_alpha', 0),
            (BASE + timedelta(hours=2) - timedelta(microseconds=1), 'on_call',
             'synthetic_member_alpha', 0, 'rotation', None,
             'synthetic_member_alpha', 0),
            (BASE + timedelta(hours=2), 'on_call',
             'synthetic_member_gamma', 2, 'override', first['override_id'],
             'synthetic_member_alpha', 0),
            (BASE + timedelta(hours=7), 'on_call',
             'synthetic_member_gamma', 2, 'override', first['override_id'],
             'synthetic_member_alpha', 0),
            (BASE + timedelta(hours=8), 'on_call',
             'synthetic_member_gamma', 2, 'override', first['override_id'],
             'synthetic_member_beta', 1),
            (BASE + timedelta(hours=9, minutes=59,
                              seconds=59, microseconds=999999),
             'on_call', 'synthetic_member_gamma', 2, 'override',
             first['override_id'], 'synthetic_member_beta', 1),
            (BASE + timedelta(hours=10), 'on_call',
             'synthetic_member_alpha', 0, 'override', second['override_id'],
             'synthetic_member_beta', 1),
            (BASE + timedelta(hours=11), 'on_call',
             'synthetic_member_beta', 1, 'rotation', None,
             'synthetic_member_beta', 1),
            (BASE + timedelta(hours=16), 'on_call',
             'synthetic_member_gamma', 2, 'rotation', None,
             'synthetic_member_gamma', 2),
        )
        for instant, status, member, member_index, source, override_id, \
                scheduled_member, scheduled_index in cases:
            with self.subTest(instant=iso(instant)):
                result = self.on_call(rotation_id, at=instant)
                self.assertEqual(result['status'], status)
                self.assertEqual(result['member_label'], member)
                self.assertEqual(result['member_index'], member_index)
                self.assertEqual(result['source'], source)
                self.assertEqual(result['override_id'], override_id)
                self.assertEqual(result['scheduled_member_label'],
                                 scheduled_member)
                self.assertEqual(result['scheduled_member_index'],
                                 scheduled_index)
                if source == 'override':
                    override = next(o for o in self.registry.list_overrides(
                        TENANT_A)['items']
                        if o['override_id'] == override_id)
                    self.assertEqual(result['override_start'],
                                     override['starts_at'])
                    self.assertEqual(result['override_end'],
                                     override['ends_at'])
                else:
                    self.assertIsNone(result['override_start'])
                    self.assertIsNone(result['override_end'])
                if status == 'not_started':
                    self.assertIsNone(result['shift_index'])
                    self.assertIsNone(result['shift_start'])
                    self.assertIsNone(result['shift_end'])
                self.assertIs(result['paging_sent'], False)
                self.assertIs(result['notification_sent'], False)
                self.assertEqual(result['external_calls'], 0)
        # Scheduled shift window stays accurate under an override.
        under = self.on_call(rotation_id, at=BASE + timedelta(hours=9))
        self.assertEqual(under['shift_index'], 1)
        self.assertEqual(under['shift_start'], iso(BASE + timedelta(hours=8)))
        self.assertEqual(under['shift_end'], iso(BASE + timedelta(hours=16)))
        self.assertEqual(under['override_start'],
                         iso(BASE + timedelta(hours=2)))
        self.assertEqual(under['override_end'],
                         iso(BASE + timedelta(hours=10)))

    def test_tenant_isolation_same_ids_labels_times_overrides_events(self):
        rotation_id = 'rot_' + 'a' * 24
        override_id = 'ovr_' + 'b' * 24
        a = self.create_rotation(
            TENANT_A, rotation_id=rotation_id, shift_length_hours=8,
            member_labels=['member_alpha', 'member_beta', 'member_gamma'])
        b = self.create_rotation(
            TENANT_B, rotation_id=rotation_id, shift_length_hours=12,
            rotation_label='Synthetic Rotation Primary',
            member_labels=['member_alpha', 'member_beta'])
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(a['member_count'], 3)
        self.assertEqual(b['member_count'], 2)
        self.assertEqual(self.registry.get_rotation(
            TENANT_A, rotation_id), a)
        self.assertEqual(self.registry.get_rotation(
            TENANT_B, rotation_id), b)
        self.assertIsNone(self.registry.get_rotation(TENANT_C, rotation_id))
        self.assertIsNone(self.on_call(rotation_id, tenant=TENANT_C, at=BASE))
        override_a = self.create_override(
            rotation_id, tenant=TENANT_A, member_label='member_gamma',
            starts_at=BASE + timedelta(hours=2),
            ends_at=BASE + timedelta(hours=4), override_id=override_id)
        override_b = self.create_override(
            rotation_id, tenant=TENANT_B, member_label='member_beta',
            starts_at=BASE + timedelta(hours=2),
            ends_at=BASE + timedelta(hours=4), override_id=override_id)
        self.assertEqual(override_a['tenant_id'], TENANT_A)
        self.assertEqual(override_b['tenant_id'], TENANT_B)
        self.assertEqual(override_a['member_label'], 'member_gamma')
        self.assertEqual(override_b['member_label'], 'member_beta')
        self.assertEqual(self.registry.get_override(
            TENANT_A, override_id), override_a)
        self.assertEqual(self.registry.get_override(
            TENANT_B, override_id), override_b)
        self.assertIsNone(self.registry.get_override(TENANT_C, override_id))
        self.assertEqual(self.registry.list_rotations(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_rotations(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_rotations(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_overrides(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_overrides(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_overrides(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        query_a = self.on_call(rotation_id, tenant=TENANT_A,
                               at=BASE + timedelta(hours=2))
        query_b = self.on_call(rotation_id, tenant=TENANT_B,
                               at=BASE + timedelta(hours=2))
        self.assertEqual(query_a['member_label'], 'member_gamma')
        self.assertEqual(query_a['source'], 'override')
        self.assertEqual(query_b['member_label'], 'member_beta')
        self.assertEqual(query_b['source'], 'override')
        self.assertEqual(query_a['shift_length_hours'], 8)
        self.assertEqual(query_b['shift_length_hours'], 12)
        # Foreign rotation action does not leak or create data in third tenant.
        with self.assertRaises(ocr.OnCallRotationNotFoundError) as caught:
            self.create_override(
                rotation_id, tenant=TENANT_C, member_label='member_alpha',
                starts_at=BASE + timedelta(hours=5),
                ends_at=BASE + timedelta(hours=6))
        self.assertEqual(str(caught.exception),
                         'On-call rotation not found')
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_overrides(TENANT_C)['count'], 0)
        # A conflicting overlap in A does not affect B.
        with self.assertRaises(ocr.OnCallOverrideOverlapError):
            self.create_override(
                rotation_id, tenant=TENANT_A, member_label='member_alpha',
                starts_at=BASE + timedelta(hours=3),
                ends_at=BASE + timedelta(hours=5))
        self.assertEqual(self.registry.list_overrides(TENANT_B)['count'], 1)
        self.assertEqual(self.on_call(
            rotation_id, tenant=TENANT_B, at=BASE + timedelta(hours=3))[
            'member_label'], 'member_beta')


class AuditAndPersistenceTests(OnCallRotationBase):
    def test_events_history_audit_detail_filters_pagination_and_append_only(self):
        rotation = self.create_rotation(
            rotation_label='Synthetic Audit Rotation',
            member_labels=['audit_member_one', 'audit_member_two'],
            shift_length_hours=6)
        rotation_id = rotation['rotation_id']
        self.advance(seconds=30)
        first = self.create_override(
            rotation_id, member_label='audit_member_two',
            starts_at=BASE + timedelta(hours=2),
            ends_at=BASE + timedelta(hours=4), actor=ACTOR_TWO)
        self.advance(seconds=30)
        second = self.create_override(
            rotation_id, member_label='audit_member_one',
            starts_at=BASE + timedelta(hours=5),
            ends_at=BASE + timedelta(hours=7),
            actor='synthetic-actor@example.test')
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(set(events), {'items', 'count'})
        self.assertEqual(events['count'], 3)
        self.assertEqual([item['event_id'] for item in events['items']],
                         [1, 2, 3])
        self.assertEqual([item['action'] for item in events['items']],
                         ['rotation_created', 'override_created',
                          'override_created'])
        self.assertEqual([item['actor'] for item in events['items']],
                         [ACTOR, ACTOR_TWO, ocr.REDACTED])
        for item in events['items']:
            self.assertEqual(set(item), EVENT_KEYS)
        self.assertEqual(events['items'][0]['override_id'], None)
        self.assertEqual(events['items'][0]['rotation_id'], rotation_id)
        self.assertEqual(events['items'][0]['at'], iso(BASE))
        self.assertEqual(events['items'][0]['detail'], {
            'rotation_label': 'Synthetic Audit Rotation',
            'member_labels': ['audit_member_one', 'audit_member_two'],
            'shift_length_hours': 6,
            'rotation_start': iso(BASE),
        })
        self.assertEqual(events['items'][1]['override_id'],
                         first['override_id'])
        self.assertEqual(events['items'][1]['at'],
                         iso(BASE + timedelta(seconds=30)))
        self.assertEqual(events['items'][1]['detail'], {
            'member_label': 'audit_member_two',
            'starts_at': iso(BASE + timedelta(hours=2)),
            'ends_at': iso(BASE + timedelta(hours=4)),
        })
        self.assertEqual(events['items'][2]['override_id'],
                         second['override_id'])
        self.assertEqual(events['items'][2]['at'],
                         iso(BASE + timedelta(seconds=60)))
        self.assertEqual(self.registry.list_history(TENANT_A), events)
        self.assertEqual(self.registry.list_audit(TENANT_A), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, rotation_id=rotation_id)['count'], 3)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='override_created')['count'], 2)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='rotation_created')['count'], 1)
        self.assertEqual(self.registry.list_events(
            TENANT_A, override_id=first['override_id'])['count'], 1)
        self.assertEqual(self.registry.list_events(
            TENANT_A, override_id=first['override_id'],
            action='override_created')['count'], 1)
        self.assertEqual(self.registry.list_events(
            TENANT_A, rotation_id='rot_' + 'f' * 24)['count'], 0)
        page = self.registry.list_events(TENANT_A, limit=1, offset=1)
        self.assertEqual([item['event_id'] for item in page['items']], [2])
        self.assertEqual(page['count'], 1)
        self.assertEqual(self.registry.list_events(
            TENANT_A, limit=2, offset=10)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)
        for kwargs in (
                {'rotation_id': 'bad'}, {'override_id': 'bad'},
                {'action': 'deleted'}, {'action': 'pass'}, {'action': 3},
                {'action': True}, {'limit': 0}, {'limit': 501},
                {'offset': -1}, {'offset': 100001}, {'limit': True}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ocr.OnCallRotationValidationError):
                    self.registry.list_events(TENANT_A, **kwargs)
        dumped = json.dumps(events, sort_keys=True)
        self.assertNotIn(SECRET_SENTINEL, dumped)
        self.assertNotIn('synthetic-actor@example.test', dumped)
        # Direct SQLite UPDATE/DELETE on every table aborts.
        with sqlite3.connect(self.path) as db:
            for statement in (
                    'DELETE FROM ' + ocr.ROTATION_TABLE,
                    "UPDATE " + ocr.ROTATION_TABLE +
                    " SET rotation_label='tamper'",
                    'DELETE FROM ' + ocr.MEMBERS_TABLE,
                    "UPDATE " + ocr.MEMBERS_TABLE +
                    " SET member_label='tamper'",
                    'DELETE FROM ' + ocr.OVERRIDES_TABLE,
                    "UPDATE " + ocr.OVERRIDES_TABLE +
                    " SET member_label='tamper'",
                    'DELETE FROM ' + ocr.EVENTS_TABLE,
                    "UPDATE " + ocr.EVENTS_TABLE + " SET actor='tamper'"):
                with self.subTest(sql=statement):
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(statement)
        self.assertEqual(self.registry.list_events(TENANT_A), events)
        self.assertEqual(self.registry.list_rotations(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_overrides(TENANT_A)['count'], 2)

    def test_private_persistence_schema_modes_memory_closed_store_and_ast(self):
        nested_dir = self.root / 'nested' / 'private'
        path = nested_dir / 'pilot.sqlite3'
        clock = MutableClock(BASE)
        ids = DeterministicIds()
        registry = ocr.PilotOnCallRotationRegistry(
            path, now=clock, id_generator=ids)
        try:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            rotation = registry.create_rotation(TENANT_A, **rotation_kwargs())
            override = registry.create_override(
                TENANT_A, rotation['rotation_id'], **override_kwargs())
            self.assertEqual(rotation['rotation_id'], 'rot_' + '%024x' % 1)
            self.assertEqual(override['override_id'], 'ovr_' + '%024x' % 1)
        finally:
            registry.close()
        with ocr.PilotOnCallRotationRegistry(path, now=lambda: BASE) as reopened:
            self.assertIsInstance(reopened, ocr.OnCallRotationRegistry)
            self.assertEqual(reopened.get_rotation(
                TENANT_A, rotation['rotation_id']), rotation)
            self.assertEqual(reopened.get_override(
                TENANT_A, override['override_id']), override)
            self.assertEqual(reopened.list_rotations(TENANT_A)['count'], 1)
            self.assertEqual(reopened.list_overrides(TENANT_A)['count'], 1)
            self.assertEqual(reopened.list_events(TENANT_A)['count'], 2)
            reopened.close()
            reopened.close()
            for call in (
                    lambda: reopened.get_rotation(
                        TENANT_A, rotation['rotation_id']),
                    lambda: reopened.get_override(
                        TENANT_A, override['override_id']),
                    lambda: reopened.list_rotations(TENANT_A),
                    lambda: reopened.list_overrides(TENANT_A),
                    lambda: reopened.list_events(TENANT_A),
                    lambda: reopened.who_is_on_call(
                        TENANT_A, rotation['rotation_id'], at=BASE),
                    lambda: reopened.create_rotation(
                        TENANT_A, **rotation_kwargs()),
                    lambda: reopened.create_override(
                        TENANT_A, rotation['rotation_id'],
                        **override_kwargs())):
                with self.assertRaises(ocr.OnCallRotationStorageError) as caught:
                    call()
                self.assertEqual(
                    str(caught.exception),
                    'On-call rotation storage unavailable')
        with sqlite3.connect(path) as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
                " AND name NOT LIKE 'sqlite_%'")}
            self.assertEqual(tables, {
                ocr.ROTATION_TABLE, ocr.MEMBERS_TABLE,
                ocr.OVERRIDES_TABLE, ocr.EVENTS_TABLE})
            columns = {
                table: {row[1] for row in db.execute(
                    'PRAGMA table_info(' + table + ')')}
                for table in tables
            }
            self.assertEqual(columns[ocr.ROTATION_TABLE], ROTATION_COLUMNS)
            self.assertEqual(columns[ocr.MEMBERS_TABLE], MEMBER_COLUMNS)
            self.assertEqual(columns[ocr.OVERRIDES_TABLE], OVERRIDE_COLUMNS)
            self.assertEqual(columns[ocr.EVENTS_TABLE], EVENT_COLUMNS)
            forbidden = (
                'email', 'phone', 'contact', 'person', 'pager', 'page',
                'notify', 'notification', 'sms', 'telegram', 'slack',
                'secret', 'token', 'password', 'pricing', 'price', 'cost',
                'customer', 'notes', 'description', 'free_text', 'employee',
                'wearer', 'licence', 'gps', 'telemetry')
            for table_columns in columns.values():
                for column in table_columns:
                    for marker in forbidden:
                        self.assertNotIn(marker, column.lower())
        raw = path.read_bytes().lower()
        self.assertNotIn(b'secret', raw)
        self.assertNotIn(b'password', raw)
        self.assertNotIn(b'synthetic-a462-secret', raw)
        # In-memory registry supports the same contract and closes idempotently.
        with ocr.PilotOnCallRotationRegistry(
                ':memory:', now=MutableClock(BASE)) as memory:
            self.assertIsInstance(memory, ocr.OnCallRotationStore)
            created = memory.create_rotation(TENANT_A, **rotation_kwargs())
            done = memory.create_override(
                TENANT_A, created['rotation_id'], **override_kwargs())
            self.assertEqual(done['rotation_id'], created['rotation_id'])
            self.assertEqual(memory.list_events(TENANT_A)['count'], 2)
        for call in (
                lambda: memory.get_rotation(TENANT_A, created['rotation_id']),
                lambda: memory.list_rotations(TENANT_A),
                lambda: memory.list_overrides(TENANT_A),
                lambda: memory.list_events(TENANT_A),
                lambda: memory.who_is_on_call(
                    TENANT_A, created['rotation_id'], at=BASE),
                lambda: memory.create_rotation(
                    TENANT_A, **rotation_kwargs()),
                lambda: memory.create_override(
                    TENANT_A, created['rotation_id'], **override_kwargs())):
            with self.assertRaises(ocr.OnCallRotationStorageError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'On-call rotation storage unavailable')
        # Path / storage failures.
        with self.assertRaises(ocr.OnCallRotationValidationError) as caught:
            ocr.PilotOnCallRotationRegistry(None)
        self.assertEqual(str(caught.exception), 'path is invalid')
        as_dir = self.root / 'as_dir'
        as_dir.mkdir(mode=0o700)
        with self.assertRaises(ocr.OnCallRotationStorageError) as caught:
            ocr.PilotOnCallRotationRegistry(as_dir)
        self.assertEqual(str(caught.exception),
                         'On-call rotation storage unavailable')
        link = self.root / 'link.sqlite3'
        link.symlink_to(self.root / 'target.sqlite3')
        with self.assertRaises(ocr.OnCallRotationStorageError):
            ocr.PilotOnCallRotationRegistry(link)
        for bad_clock in (3, 'not-callable', [], {}):
            with self.assertRaises(ocr.OnCallRotationValidationError) as caught:
                ocr.PilotOnCallRotationRegistry(':memory:', now=bad_clock)
            self.assertEqual(str(caught.exception), 'now must be callable')
        for bad_gen in (3, 'not-callable', [], {}):
            with self.assertRaises(ocr.OnCallRotationValidationError) as caught:
                ocr.PilotOnCallRotationRegistry(
                    ':memory:', now=lambda: BASE, id_generator=bad_gen)
            self.assertEqual(str(caught.exception),
                             'id_generator must be callable')

    def test_clock_generator_and_storage_failures_fail_closed_secret_free(self):
        bad_clocks = (
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
            lambda: datetime(2026, 12, 22, 0, 0),
            lambda: float('nan'),
            lambda: SECRET_SENTINEL,
            lambda: True,
            lambda: 10 ** 20,
        )
        for bad_clock in bad_clocks:
            reg = ocr.PilotOnCallRotationRegistry(
                ':memory:', now=bad_clock)
            try:
                with self.assertRaises(ocr.OnCallRotationError) as caught:
                    reg.create_rotation(TENANT_A, **rotation_kwargs())
                self.assertEqual(
                    str(caught.exception),
                    'On-call rotation clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
                self.assertEqual(reg.list_rotations(TENANT_A)['count'], 0)
                self.assertEqual(reg.list_events(TENANT_A)['count'], 0)
            finally:
                reg.close()
        good_clock = MutableClock(BASE)
        bad_generators = (
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_SENTINEL)),
            lambda prefix: SECRET_SENTINEL,
            lambda prefix: SECRET_SENTINEL + prefix,
            lambda prefix: 'ovr_' + '0' * 24 if prefix == 'rot_'
            else 'rot_' + '0' * 24,
            lambda prefix: 'rot_bad',
            lambda prefix: 123,
            lambda prefix: None,
        )
        for bad_gen in bad_generators:
            reg = ocr.PilotOnCallRotationRegistry(
                ':memory:', now=good_clock, id_generator=bad_gen)
            try:
                with self.assertRaises(ocr.OnCallRotationError) as caught:
                    reg.create_rotation(TENANT_A, **rotation_kwargs())
                self.assertEqual(
                    str(caught.exception),
                    'On-call id generator is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
                self.assertEqual(reg.list_events(TENANT_A)['count'], 0)
            finally:
                reg.close()
        # Exhausted deterministic collision retries fail fixed with no duplicates.
        fixed_id = 'rot_' + '7' * 24
        reg = ocr.PilotOnCallRotationRegistry(
            ':memory:', now=good_clock,
            id_generator=lambda prefix: fixed_id if prefix == 'rot_'
            else 'ovr_' + '7' * 24)
        try:
            first = reg.create_rotation(TENANT_A, **rotation_kwargs())
            self.assertEqual(first['rotation_id'], fixed_id)
            with self.assertRaises(ocr.OnCallRotationStorageError) as caught:
                reg.create_rotation(TENANT_A, **rotation_kwargs(
                    rotation_label='Synthetic Rotation Collision'))
            self.assertEqual(str(caught.exception),
                             'Could not allocate on-call rotation id')
            self.assertEqual(reg.list_rotations(TENANT_A)['count'], 1)
            self.assertEqual(reg.list_events(TENANT_A)['count'], 1)
        finally:
            reg.close()
        # AST import guard and no network/paging/logging/print/open calls.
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
                    imported.update(alias.name.split('.')[0]
                                    for alias in node.names)
        allowed = {
            '__future__', 'datetime', 'json', 'math', 'os', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        for forbidden in (
                'socket', 'urllib', 'http', 'requests', 'smtplib', 'logging',
                'subprocess', 'ssl', 'ftplib', 'paramiko', 'boto3',
                'pilot_shift_roster', 'pilot_shift_handovers',
                'pilot_escalation_policies', 'mining_server'):
            self.assertNotIn(forbidden, imported)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotEqual(node.func.id, 'print')
                self.assertNotEqual(node.func.id, 'open')
        self.assertNotIn('smtplib', source)
        self.assertNotIn('logging.', source)
        self.assertIn('NOT YET READY FOR PILOTS', ocr.__doc__)
        self.assertIn('labels only', ocr.__doc__.lower())
        self.assertIn('no real people', ocr.__doc__.lower())
        self.assertIn('paging', ocr.__doc__.lower())


if __name__ == '__main__':
    unittest.main()
