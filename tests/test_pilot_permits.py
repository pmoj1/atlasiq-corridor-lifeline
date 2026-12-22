"""A373 deterministic synthetic tests for pilot tenant permit label registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real permits,
licences, authorities, jurisdictions, customers, fees, prices, network, email,
provider, deployment, secrets or package calls. Covers tenant-scoped permit
records (permit type label, site/vehicle/driver subject label, issued/expiry
dates, active/suspended/expired/revoked lifecycle with derived expiry and
illegal-transition errors), expiry-due listing, strict tenant isolation,
append-only audit history, bounded counts/queries, secret-free non-echoing
errors, private persistence/reopen, concurrency, and import/schema/commercial
label-only honesty hygiene.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_permits as permits

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
HOUR = timedelta(hours=1)
SECRET_MARKER = 'SYNTHETIC-A373-SECRET-MARKER-63'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
PMT_A = 'pmt_' + 'a' * 24
PMT_B = 'pmt_' + 'b' * 24


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class DeterministicIds:
    def __init__(self, values=None):
        self._values = list(values) if values is not None else None
        self._index = 0
        self._counts = {}

    def __call__(self, prefix):
        if self._values is not None:
            value = self._values[self._index]
            self._index += 1
            assert value.startswith(prefix)
            return value
        index = self._counts.get(prefix, 0)
        self._counts[prefix] = index + 1
        return prefix + f'{index:024x}'


def iso(instant):
    return instant.isoformat(timespec='microseconds')


def permit_payload(**overrides):
    value = {
        'permit_type_label': 'Synthetic Permit Type A',
        'subject_kind': 'site',
        'subject_label': 'Synthetic Site A',
        'issued_date': '2026-12-01',
        'expiry_date': '2026-12-25',
    }
    value.update(overrides)
    return value


class ConstructorStorageValidationTests(unittest.TestCase):
    def test_constants_constructor_private_storage_context_aliases_bounds(self):
        self.assertEqual(permits.PERMIT_ID_PREFIX, 'pmt_')
        self.assertEqual(permits.SUBJECT_KINDS,
                         ('site', 'vehicle', 'driver'))
        self.assertEqual(permits.PERMIT_STATUSES, (
            'active', 'suspended', 'expired', 'revoked'))
        self.assertEqual(permits.RAW_STATUSES,
                         ('active', 'suspended', 'revoked'))
        self.assertEqual(permits.EVENT_ACTIONS,
                         ('created', 'status_changed'))
        self.assertEqual(permits.DEFAULT_MAX_PERMITS_PER_TENANT, 500)
        self.assertEqual(permits.HARD_MAX_PERMITS_PER_TENANT, 1000)
        self.assertEqual(permits.DEFAULT_WARNING_DAYS, 30)
        self.assertEqual(permits.MAX_WARNING_DAYS, 3650)
        self.assertIn('not evidence', permits.LABEL_ONLY_NOTICE)
        self.assertIn('real licence or permit', permits.LABEL_ONLY_NOTICE)
        self.assertIs(permits.PermitRegistry,
                      permits.PilotPermitRegistry)
        self.assertIs(permits.PilotPermitStore,
                      permits.PilotPermitRegistry)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(permits.PermitValidationError):
                permits.PilotPermitRegistry(':memory:', now=bad_now)
        for bad_generator in (42, 'ids', []):
            with self.assertRaises(permits.PermitValidationError):
                permits.PilotPermitRegistry(
                    ':memory:', id_generator=bad_generator)
        for bad_max in (None, 0, -1, True, 1.5, '2', 1001):
            with self.assertRaises(permits.PermitValidationError):
                permits.PilotPermitRegistry(
                    ':memory:', max_permits_per_tenant=bad_max)

        limited = permits.PilotPermitRegistry(
            ':memory:', now=FakeClock(BASE), max_permits_per_tenant=1)
        self.addCleanup(limited.close)
        self.assertEqual(limited.max_permits_per_tenant, 1)
        first = limited.create_permit(TENANT_A, **permit_payload())
        self.assertEqual(first['revision'], 1)
        with self.assertRaises(permits.PermitLimitError) as caught:
            limited.create_permit(
                TENANT_A, **permit_payload(
                    permit_type_label='Synthetic Permit Type B'))
        self.assertEqual(str(caught.exception),
                         'Permit limit reached for this tenant')
        self.assertEqual(len(limited.list_permits(TENANT_A)), 1)
        self.assertEqual(len(limited.list_history(TENANT_A)), 1)

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-permits' / 'pilot.sqlite3'
            with permits.PilotPermitRegistry(
                    path, now=FakeClock(BASE)) as disk:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(
                    stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                created = disk.create_permit(TENANT_A, **permit_payload())
                self.assertRegex(created['permit_id'],
                                 permits.PERMIT_ID_PATTERN)
            disk.close()
            for call in (
                    lambda: disk.create_permit(TENANT_A, **permit_payload()),
                    lambda: disk.get_permit(TENANT_A, PMT_A),
                    lambda: disk.list_permits(TENANT_A),
                    lambda: disk.set_status(TENANT_A, PMT_A, 'suspended'),
                    lambda: disk.suspend_permit(TENANT_A, PMT_A),
                    lambda: disk.activate_permit(TENANT_A, PMT_A),
                    lambda: disk.reactivate_permit(TENANT_A, PMT_A),
                    lambda: disk.revoke_permit(TENANT_A, PMT_A),
                    lambda: disk.expiry_due_permits(TENANT_A),
                    lambda: disk.expiry_due(TENANT_A),
                    lambda: disk.list_history(TENANT_A),
                    lambda: disk.list_audit(TENANT_A)):
                with self.assertRaises(
                        permits.PermitStorageError) as caught:
                    call()
                self.assertEqual(str(caught.exception),
                                 'Permit registry storage is closed')

        with permits.PermitRegistry(
                ':memory:', now=lambda: BASE) as memory:
            alias_record = memory.create_permit(
                TENANT_A, **permit_payload())
            self.assertEqual(alias_record['status'], 'active')
        with self.assertRaises(permits.PermitStorageError):
            memory.list_permits(TENANT_A)

        for bad_path in (123, '', '.', None):
            with self.assertRaises(
                    permits.PermitStorageError) as caught:
                permits.PilotPermitRegistry(bad_path)
            self.assertEqual(str(caught.exception),
                             'Permit registry storage unavailable')
        with tempfile.TemporaryDirectory() as raw_tmp:
            directory_as_db = Path(raw_tmp) / 'is-a-directory'
            directory_as_db.mkdir()
            with self.assertRaises(permits.PermitStorageError):
                permits.PilotPermitRegistry(directory_as_db)
            symlink_path = Path(raw_tmp) / 'link.sqlite3'
            target = Path(raw_tmp) / 'target.sqlite3'
            target.write_text('', encoding='utf-8')
            try:
                symlink_path.symlink_to(target)
            except (OSError, NotImplementedError):
                pass
            else:
                with self.assertRaises(permits.PermitStorageError):
                    permits.PilotPermitRegistry(symlink_path)

    def test_create_validation_secret_free_errors_and_extra_fields(self):
        store = permits.PilotPermitRegistry(
            ':memory:', now=FakeClock(BASE))
        self.addCleanup(store.close)
        for tenant in (None, '', ' ten_a', 'ten_a ', 'ten a', 'ten\x00a',
                       'ten\nb', 't' * 201, 7, []):
            with self.assertRaises(permits.PermitValidationError):
                store.create_permit(tenant, **permit_payload())
            with self.assertRaises(permits.PermitValidationError):
                store.get_permit(tenant, PMT_A)
            with self.assertRaises(permits.PermitValidationError):
                store.list_permits(tenant)
            with self.assertRaises(permits.PermitValidationError):
                store.expiry_due_permits(tenant)
            with self.assertRaises(permits.PermitValidationError):
                store.list_history(tenant)
        for bad_id in (None, '', 'bad id', 'pmt_SHORT', 7, [],
                       'pmt_' + 'A' * 24, SECRET_MARKER):
            with self.assertRaises(permits.PermitValidationError) as caught:
                store.get_permit(TENANT_A, bad_id)
            self.assertEqual(str(caught.exception), 'Permit id is invalid')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            if bad_id is not None:
                with self.assertRaises(
                        permits.PermitValidationError) as caught:
                    store.list_history(TENANT_A, bad_id)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertIsNone(store.get_permit(TENANT_A, PMT_A))
        for call in (
                lambda: store.suspend_permit(TENANT_A, PMT_A),
                lambda: store.activate_permit(TENANT_A, PMT_A),
                lambda: store.revoke_permit(TENANT_A, PMT_A),
                lambda: store.set_status(TENANT_A, PMT_A, 'suspended')):
            with self.assertRaises(
                    permits.PermitNotFoundError) as caught:
                call()
            self.assertEqual(str(caught.exception), 'Permit not found')

        for bad_label in (None, 7, [], '', '   ', 'x' * 161,
                          'line\nbreak', 'del\x7flabel',
                          'token=' + SECRET_MARKER,
                          'password: ' + SECRET_MARKER,
                          'sk-' + SECRET_MARKER):
            with self.assertRaises(permits.PermitValidationError) as caught:
                store.create_permit(
                    TENANT_A, **permit_payload(permit_type_label=bad_label))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(permits.PermitValidationError) as caught:
                store.create_permit(
                    TENANT_A, **permit_payload(subject_label=bad_label))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_kind in (None, 7, [], '', 'Site', 'facility',
                         'site ', 'token=' + SECRET_MARKER):
            with self.assertRaises(permits.PermitValidationError) as caught:
                store.create_permit(
                    TENANT_A, **permit_payload(subject_kind=bad_kind))
            self.assertEqual(
                str(caught.exception),
                'subject_kind must be one of: site, vehicle, driver')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for label in ('issued_date', 'expiry_date'):
            for bad_date in (
                    None, 7, [], '', '2026-12-21T00:00:00',
                    datetime(2026, 12, 21, tzinfo=timezone.utc),
                    '2026-02-30', '2026-1-1', '2026-12-21 ', '21-12-2026',
                    'bad\n' + SECRET_MARKER):
                payload = permit_payload()
                payload[label] = bad_date
                with self.assertRaises(
                        permits.PermitValidationError) as caught:
                    store.create_permit(TENANT_A, **payload)
                self.assertEqual(
                    str(caught.exception),
                    f'{label} must be a valid YYYY-MM-DD date')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(
                permits.PermitValidationError) as caught:
            store.create_permit(
                TENANT_A, **permit_payload(
                    issued_date='2026-12-25', expiry_date='2026-12-24'))
        self.assertEqual(str(caught.exception),
                         'expiry_date must not be before issued_date')
        for bad_actor in (1, [], '', '   ', 'x' * 255, 'bad\nactor'):
            with self.assertRaises(permits.PermitValidationError):
                store.create_permit(
                    TENANT_A, **permit_payload(actor=bad_actor))
        for extra_field in (
                'authority', 'jurisdiction', 'authority_number',
                'authority_name', 'permit_number', 'licence_number',
                'license_number', 'fee', 'price', 'cost', 'currency',
                'customer', 'contact', 'email', 'phone', 'address',
                'secret', 'password', 'token', 'credentials'):
            with self.assertRaises(
                    permits.PermitValidationError) as caught:
                store.create_permit(
                    TENANT_A, **permit_payload(
                        **{extra_field: SECRET_MARKER}))
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(store.list_permits(TENANT_A), [])
        self.assertEqual(store.list_history(TENANT_A), [])
        self.assertEqual(store.expiry_due_permits(TENANT_A)['total_due'], 0)

        # Labels trimmed; all subject kinds and date object / leap date work.
        created = store.create_permit(
            TENANT_A,
            permit_type_label='  Synthetic Permit Type A  ',
            subject_kind='vehicle', subject_label='  Synthetic Vehicle 1  ',
            issued_date=date(2028, 2, 29), expiry_date=date(2028, 3, 1))
        self.assertEqual(created['permit_type_label'],
                         'Synthetic Permit Type A')
        self.assertEqual(created['subject_kind'], 'vehicle')
        self.assertEqual(created['subject_label'], 'Synthetic Vehicle 1')
        self.assertEqual(created['issued_date'], '2028-02-29')
        self.assertEqual(created['expiry_date'], '2028-03-01')
        driver_permit = store.create_permit(
            TENANT_A, **permit_payload(
                permit_type_label='P' * 160,
                subject_kind='driver', subject_label='D' * 160,
                issued_date='2026-12-25', expiry_date='2026-12-25'))
        self.assertEqual(len(driver_permit['permit_type_label']), 160)
        self.assertEqual(len(driver_permit['subject_label']), 160)
        self.assertEqual(driver_permit['issued_date'], '2026-12-25')
        self.assertEqual(driver_permit['expiry_date'], '2026-12-25')


class LifecycleExpiryAndListingTests(unittest.TestCase):
    def test_active_suspended_expired_revoked_lifecycle_and_exact_boundaries(self):
        clock = FakeClock(BASE)
        store = permits.PilotPermitRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        created = store.create_permit(
            TENANT_A, permit_type_label='  Synthetic Permit Type A  ',
            subject_kind='site', subject_label='  Synthetic Site A  ',
            issued_date='2026-12-01', expiry_date='2026-12-25',
            actor='alice')
        self.assertEqual(created, {
            'tenant_id': TENANT_A,
            'permit_id': 'pmt_' + '0' * 24,
            'permit_type_label': 'Synthetic Permit Type A',
            'subject_kind': 'site',
            'subject_label': 'Synthetic Site A',
            'issued_date': '2026-12-01',
            'expiry_date': '2026-12-25',
            'status': 'active',
            'is_active': True,
            'is_suspended': False,
            'is_expired': False,
            'is_revoked': False,
            'days_until_expiry': 4,
            'evaluated_at': iso(BASE),
            'revision': 1,
            'created_by': 'alice',
            'created_at': iso(BASE),
            'updated_by': 'alice',
            'updated_at': iso(BASE),
            'status_changed_by': None,
            'status_changed_at': None,
            'labels_only': True,
            'real_permit_verified': False,
            'label_only_notice': permits.LABEL_ONLY_NOTICE,
            'external_calls': 0,
        })
        self.assertEqual(store.get_permit(TENANT_A, created['permit_id']),
                         created)
        self.assertIsNone(store.get_permit(TENANT_B, created['permit_id']))
        self.assertEqual(store.list_history(TENANT_A)[0]['detail'], {
            'permit_type_label': 'Synthetic Permit Type A',
            'subject_kind': 'site',
            'subject_label': 'Synthetic Site A',
            'issued_date': '2026-12-01',
            'expiry_date': '2026-12-25',
            'status': 'active',
            'revision': 1,
        })

        # Exact expiry boundary: expiry day active, next UTC date expired.
        clock.value = datetime(2026, 12, 25, 23, 59, 59, tzinfo=timezone.utc)
        expiry_day = store.get_permit(TENANT_A, created['permit_id'])
        self.assertEqual(expiry_day['status'], 'active')
        self.assertTrue(expiry_day['is_active'])
        self.assertEqual(expiry_day['days_until_expiry'], 0)
        clock.value = datetime(2026, 12, 26, 0, 0, 0, tzinfo=timezone.utc)
        after_expiry = store.get_permit(TENANT_A, created['permit_id'])
        self.assertEqual(after_expiry['status'], 'expired')
        self.assertTrue(after_expiry['is_expired'])
        self.assertFalse(after_expiry['is_active'])
        self.assertEqual(after_expiry['days_until_expiry'], -1)
        # Explicit aware at overrides clock; offset normalized to UTC.
        plus8 = timezone(timedelta(hours=8))
        explicit = store.get_permit(
            TENANT_A, created['permit_id'],
            at=datetime(2026, 12, 26, 8, 0, 0, tzinfo=plus8))
        self.assertEqual(explicit, after_expiry)

        # Reset clock and exercise active <-> suspended, revoked terminal/idempotent.
        clock.value = BASE
        clock.value = BASE + HOUR
        suspended = store.suspend_permit(
            TENANT_A, created['permit_id'], actor='bob',
            reason='Synthetic suspension review')
        self.assertEqual(suspended['status'], 'suspended')
        self.assertTrue(suspended['is_suspended'])
        self.assertFalse(suspended['is_active'])
        self.assertEqual(suspended['revision'], 2)
        self.assertEqual(suspended['status_changed_by'], 'bob')
        self.assertEqual(suspended['status_changed_at'], iso(BASE + HOUR))
        self.assertEqual(suspended['updated_by'], 'bob')
        self.assertEqual(suspended['updated_at'], iso(BASE + HOUR))
        self.assertEqual(store.list_history(TENANT_A)[-1]['detail'], {
            'previous_status': 'active', 'status': 'suspended',
            'reason': 'Synthetic suspension review', 'revision': 2,
        })
        history_before_noop = store.list_history(TENANT_A)
        clock.value = BASE + 2 * HOUR
        same_suspend = store.suspend_permit(
            TENANT_A, created['permit_id'], actor='other-actor')
        self.assertEqual(same_suspend['status'], 'suspended')
        self.assertEqual(same_suspend['revision'], 2)
        self.assertEqual(same_suspend['updated_at'], iso(BASE + HOUR))
        self.assertEqual(same_suspend['status_changed_at'], iso(BASE + HOUR))
        self.assertEqual(
            {key: value for key, value in same_suspend.items()
             if key != 'evaluated_at'},
            {key: value for key, value in suspended.items()
             if key != 'evaluated_at'})
        self.assertEqual(store.list_history(TENANT_A), history_before_noop)

        clock.value = BASE + 3 * HOUR
        activated = store.activate_permit(
            TENANT_A, created['permit_id'], actor='carol',
            reason='Synthetic clearance')
        self.assertEqual(activated['status'], 'active')
        self.assertEqual(activated['revision'], 3)
        self.assertEqual(activated['status_changed_by'], 'carol')
        self.assertEqual(store.list_history(TENANT_A)[-1]['detail'], {
            'previous_status': 'suspended', 'status': 'active',
            'reason': 'Synthetic clearance', 'revision': 3,
        })
        history_before_noop = store.list_history(TENANT_A)
        self.assertEqual(store.activate_permit(
            TENANT_A, created['permit_id'])['revision'], 3)
        self.assertEqual(store.list_history(TENANT_A), history_before_noop)

        clock.value = BASE + 4 * HOUR
        revoked = store.revoke_permit(
            TENANT_A, created['permit_id'], actor='dave',
            reason='Synthetic revocation')
        self.assertEqual(revoked['status'], 'revoked')
        self.assertTrue(revoked['is_revoked'])
        self.assertEqual(revoked['revision'], 4)
        self.assertEqual(store.list_history(TENANT_A)[-1]['detail'], {
            'previous_status': 'active', 'status': 'revoked',
            'reason': 'Synthetic revocation', 'revision': 4,
        })
        history_before_noop = store.list_history(TENANT_A)
        self.assertEqual(store.revoke_permit(
            TENANT_A, created['permit_id'])['revision'], 4)
        self.assertEqual(store.list_history(TENANT_A), history_before_noop)
        for call in (
                lambda: store.activate_permit(TENANT_A, created['permit_id']),
                lambda: store.reactivate_permit(
                    TENANT_A, created['permit_id']),
                lambda: store.suspend_permit(TENANT_A, created['permit_id']),
                lambda: store.set_status(
                    TENANT_A, created['permit_id'], 'active')):
            with self.assertRaises(
                    permits.PermitTransitionError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Revoked permit cannot change status')
        self.assertEqual(store.get_permit(TENANT_A, created['permit_id']),
                         revoked)
        self.assertEqual(store.list_history(TENANT_A), history_before_noop)

        # Expired computed permit is terminal for status mutation.
        expired_permit = store.create_permit(
            TENANT_A, **permit_payload(
                permit_type_label='Expired Type',
                expiry_date='2026-12-22'))
        clock.value = datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(store.get_permit(
            TENANT_A, expired_permit['permit_id'])['status'], 'expired')
        expired_history = store.list_history(TENANT_A)
        for call in (
                lambda: store.suspend_permit(
                    TENANT_A, expired_permit['permit_id']),
                lambda: store.activate_permit(
                    TENANT_A, expired_permit['permit_id']),
                lambda: store.revoke_permit(
                    TENANT_A, expired_permit['permit_id']),
                lambda: store.set_status(
                    TENANT_A, expired_permit['permit_id'], 'active')):
            with self.assertRaises(
                    permits.PermitTransitionError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Expired permit cannot change status')
        self.assertEqual(store.list_history(TENANT_A), expired_history)

        # A manual suspended permit past expiry date cannot be reactivated,
        # but same-status suspend is idempotent and revoke remains possible.
        clock.value = BASE
        suspended_permit = store.create_permit(
            TENANT_A, **permit_payload(
                permit_type_label='Suspended Past Expiry',
                expiry_date='2026-12-22'))
        clock.value = BASE
        clock.value = BASE + 10 * SECOND
        suspended_manual = store.suspend_permit(
            TENANT_A, suspended_permit['permit_id'])
        self.assertEqual(suspended_manual['status'], 'suspended')
        clock.value = datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc)
        still_suspended = store.get_permit(
            TENANT_A, suspended_permit['permit_id'])
        self.assertEqual(still_suspended['status'], 'suspended')
        self.assertEqual(still_suspended['days_until_expiry'], -1)
        with self.assertRaises(permits.PermitTransitionError) as caught:
            store.activate_permit(
                TENANT_A, suspended_permit['permit_id'])
        self.assertEqual(str(caught.exception),
                         'Expired permit cannot be reactivated')
        history_before = store.list_history(TENANT_A)
        self.assertEqual(store.suspend_permit(
            TENANT_A, suspended_permit['permit_id'])['status'], 'suspended')
        self.assertEqual(store.list_history(TENANT_A), history_before)

        # Manual expired target always refused; invalid/extra/secret inputs
        # fail static secret-free without mutation.
        clock.value = BASE
        active_permit = store.create_permit(
            TENANT_A, **permit_payload(
                permit_type_label='Manual Expired Target'))
        history_before = store.list_history(TENANT_A)
        with self.assertRaises(permits.PermitTransitionError) as caught:
            store.set_status(
                TENANT_A, active_permit['permit_id'], 'expired')
        self.assertEqual(str(caught.exception),
                         'Expired status is derived from expiry date')
        with self.assertRaises(permits.PermitValidationError) as caught:
            store.set_status(
                TENANT_A, active_permit['permit_id'], 'bad-status')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for call in (
                lambda: store.suspend_permit(
                    TENANT_A, active_permit['permit_id'],
                    authority='token=' + SECRET_MARKER),
                lambda: store.activate_permit(
                    TENANT_A, active_permit['permit_id'],
                    permit_number=SECRET_MARKER),
                lambda: store.revoke_permit(
                    TENANT_A, active_permit['permit_id'],
                    fee=SECRET_MARKER),
                lambda: store.set_status(
                    TENANT_A, active_permit['permit_id'], 'suspended',
                    reason='password=' + SECRET_MARKER)):
            with self.assertRaises(permits.PermitValidationError) as caught:
                call()
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(store.get_permit(
            TENANT_A, active_permit['permit_id'])['revision'], 1)
        self.assertEqual(store.list_history(TENANT_A), history_before)

        actions = [item['action'] for item in
                   store.list_history(TENANT_A, created['permit_id'])]
        self.assertEqual(actions, [
            'created', 'status_changed', 'status_changed',
            'status_changed'])

        # SQLite retention/immutability/transition/append-only triggers.
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'DELETE FROM pilot_permits'
                ' WHERE tenant_id=? AND permit_id=?',
                (TENANT_A, created['permit_id']))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_permits SET permit_type_label=?'
                ' WHERE tenant_id=? AND permit_id=?',
                ('Tampered', TENANT_A, created['permit_id']))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_permits SET revision=4'
                ' WHERE tenant_id=? AND permit_id=?',
                (TENANT_A, created['permit_id']))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                "UPDATE pilot_permits SET raw_status='revoked', revision=5"
                ' WHERE tenant_id=? AND permit_id=?',
                (TENANT_A, created['permit_id']))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                "UPDATE pilot_permits SET raw_status='suspended', revision=3"
                ' WHERE tenant_id=? AND permit_id=?',
                (TENANT_A, suspended_permit['permit_id']))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_permit_events SET actor=? WHERE event_id=1',
                ('mallory',))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'DELETE FROM pilot_permit_events WHERE event_id=1')
        store._db.rollback()
        final_revoked = store.get_permit(
            TENANT_A, created['permit_id'])
        self.assertEqual(
            {key: value for key, value in final_revoked.items()
             if key != 'evaluated_at'},
            {key: value for key, value in revoked.items()
             if key != 'evaluated_at'})
        self.assertEqual(store.list_history(TENANT_A), history_before)
        self.assertEqual(store._db.execute(
            'SELECT COUNT(*) FROM pilot_permit_events').fetchone()[0],
            len(store.list_history(TENANT_A)))

    def test_expiry_due_listing_filters_boundaries_and_clock(self):
        clock = FakeClock(BASE)
        store = permits.PilotPermitRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        # Seven records across statuses/subjects/types/expiry dates at BASE
        # 2026-12-21 (today). Issued dates all <= expiry dates.
        p1 = store.create_permit(
            TENANT_A, permit_type_label='Type A', subject_kind='site',
            subject_label='Site A', issued_date='2026-12-01',
            expiry_date='2026-12-21')
        p2 = store.create_permit(
            TENANT_A, permit_type_label='Type A', subject_kind='vehicle',
            subject_label='Vehicle A', issued_date='2026-12-01',
            expiry_date='2026-12-15')
        p3 = store.create_permit(
            TENANT_A, permit_type_label='Type B', subject_kind='driver',
            subject_label='Driver A', issued_date='2026-12-01',
            expiry_date='2027-01-25')
        p4 = store.create_permit(
            TENANT_A, permit_type_label='Type B', subject_kind='vehicle',
            subject_label='Vehicle B', issued_date='2026-12-01',
            expiry_date='2026-12-22')
        store.suspend_permit(TENANT_A, p4['permit_id'])
        clock.value = datetime(2026, 12, 1, tzinfo=timezone.utc)
        p5 = store.create_permit(
            TENANT_A, permit_type_label='Type A', subject_kind='driver',
            subject_label='Driver B', issued_date='2026-12-01',
            expiry_date='2026-12-10')
        store.suspend_permit(TENANT_A, p5['permit_id'])
        clock.value = datetime(2026, 12, 19, tzinfo=timezone.utc)
        p6 = store.create_permit(
            TENANT_A, permit_type_label='Type A', subject_kind='site',
            subject_label='Site A', issued_date='2026-12-01',
            expiry_date='2026-12-20')
        store.revoke_permit(TENANT_A, p6['permit_id'])
        clock.value = BASE
        p7 = store.create_permit(
            TENANT_A, permit_type_label='Type B', subject_kind='site',
            subject_label='Site B', issued_date='2026-12-01',
            expiry_date='2026-12-25')

        default = store.expiry_due_permits(TENANT_A)
        self.assertEqual(default['tenant_id'], TENANT_A)
        self.assertEqual(default['as_of_date'], '2026-12-21')
        self.assertEqual(default['horizon_date'], '2027-01-20')
        self.assertEqual(default['warning_days'], 30)
        self.assertEqual(default['checked_at'], iso(BASE))
        self.assertFalse(default['include_suspended'])
        self.assertEqual(default['considered_count'], 4)
        self.assertEqual(default['total_due'], 3)
        self.assertEqual(default['expired_count'], 1)
        self.assertEqual(default['expiring_soon_count'], 2)
        self.assertEqual(default['count'], 3)
        due_items = default['items']
        self.assertEqual([item['permit']['expiry_date']
                          for item in due_items],
                         ['2026-12-15', '2026-12-21', '2026-12-25'])
        self.assertEqual([item['permit']['permit_id'] for item in due_items],
                         [p2['permit_id'], p1['permit_id'], p7['permit_id']])
        self.assertEqual([item['days_until_expiry'] for item in due_items],
                         [-6, 0, 4])
        self.assertEqual([item['is_expired_expiry'] for item in due_items],
                         [True, False, False])
        self.assertEqual([item['warning'] for item in due_items],
                         ['expired', 'expiring_soon', 'expiring_soon'])
        self.assertEqual(due_items[0]['permit']['status'], 'expired')
        self.assertTrue(due_items[0]['permit']['is_expired'])
        self.assertEqual(due_items[1]['permit']['status'], 'active')
        self.assertEqual(due_items[1]['permit']['days_until_expiry'], 0)
        self.assertEqual(due_items[2]['permit']['status'], 'active')
        self.assertEqual(store.expiry_due(TENANT_A), default)

        # Horizon boundary includes permits expiring exactly on horizon date.
        wide = store.expiry_due_permits(TENANT_A, warning_days=35)
        self.assertEqual(wide['horizon_date'], '2027-01-25')
        self.assertEqual(wide['total_due'], 4)
        self.assertEqual(wide['expiring_soon_count'], 3)
        self.assertEqual(wide['items'][-1]['permit']['permit_id'],
                         p3['permit_id'])
        self.assertEqual(wide['items'][-1]['days_until_expiry'], 35)
        self.assertEqual(wide['items'][-1]['warning'], 'expiring_soon')
        # warning_days=0 includes only today/past expiry.
        zero = store.expiry_due_permits(TENANT_A, warning_days=0)
        self.assertEqual(zero['horizon_date'], '2026-12-21')
        self.assertEqual([item['permit']['permit_id']
                          for item in zero['items']],
                         [p2['permit_id'], p1['permit_id']])
        self.assertEqual((zero['expired_count'], zero['expiring_soon_count']),
                         (1, 1))

        # Suspended records included only with include_suspended=True; revoked
        # records are always excluded.
        with_suspended = store.expiry_due_permits(
            TENANT_A, include_suspended=True)
        self.assertTrue(with_suspended['include_suspended'])
        self.assertEqual(with_suspended['considered_count'], 6)
        self.assertEqual(with_suspended['total_due'], 5)
        self.assertEqual(with_suspended['expired_count'], 2)
        self.assertEqual(with_suspended['expiring_soon_count'], 3)
        self.assertEqual(
            [item['permit']['permit_id'] for item in
             with_suspended['items']],
            [p5['permit_id'], p2['permit_id'], p1['permit_id'],
             p4['permit_id'], p7['permit_id']])
        first = with_suspended['items'][0]
        self.assertEqual(first['permit']['status'], 'suspended')
        self.assertEqual(first['days_until_expiry'], -11)
        self.assertTrue(first['is_expired_expiry'])
        self.assertEqual(first['warning'], 'expired')
        p4_item = with_suspended['items'][3]
        self.assertEqual(p4_item['permit']['status'], 'suspended')
        self.assertEqual(p4_item['days_until_expiry'], 1)
        self.assertEqual(p4_item['warning'], 'expiring_soon')
        self.assertNotIn(p6['permit_id'],
                         [item['permit']['permit_id']
                          for item in with_suspended['items']])

        # Explicit future at changes as_of/horizon and expires active permits.
        future_at = datetime(2027, 1, 26, tzinfo=timezone.utc)
        future = store.expiry_due_permits(
            TENANT_A, warning_days=0, at=future_at)
        self.assertEqual(future['as_of_date'], '2027-01-26')
        self.assertEqual(future['checked_at'], iso(future_at))
        self.assertEqual(future['considered_count'], 4)
        self.assertEqual(future['total_due'], 4)
        self.assertEqual(future['expired_count'], 4)
        self.assertEqual(future['expiring_soon_count'], 0)
        self.assertEqual([item['permit']['permit_id']
                          for item in future['items']],
                         [p2['permit_id'], p1['permit_id'], p7['permit_id'],
                          p3['permit_id']])
        self.assertTrue(all(item['warning'] == 'expired'
                            for item in future['items']))
        self.assertTrue(all(item['permit']['status'] == 'expired'
                            for item in future['items']))

        # list_permits deterministic expiry-date/order, filters, pagination.
        listed = store.list_permits(TENANT_A)
        self.assertEqual([item['permit_id'] for item in listed], [
            p5['permit_id'], p2['permit_id'], p6['permit_id'],
            p1['permit_id'], p4['permit_id'], p7['permit_id'],
            p3['permit_id'],
        ])
        self.assertEqual([item['permit_id'] for item in
                          store.list_permits(TENANT_A, status='expired')],
                         [p2['permit_id']])
        self.assertEqual([item['permit_id'] for item in
                          store.list_permits(TENANT_A, status='active')],
                         [p1['permit_id'], p7['permit_id'], p3['permit_id']])
        self.assertEqual([item['permit_id'] for item in
                          store.list_permits(TENANT_A, status='suspended')],
                         [p5['permit_id'], p4['permit_id']])
        self.assertEqual([item['permit_id'] for item in
                          store.list_permits(TENANT_A, status='revoked')],
                         [p6['permit_id']])
        self.assertEqual([item['permit_id'] for item in
                          store.list_permits(TENANT_A, subject_kind='site')],
                         [p6['permit_id'], p1['permit_id'], p7['permit_id']])
        self.assertEqual([item['permit_id'] for item in
                          store.list_permits(
                              TENANT_A, subject_kind='driver')],
                         [p5['permit_id'], p3['permit_id']])
        self.assertEqual([item['permit_id'] for item in
                          store.list_permits(
                              TENANT_A, subject_label='Site A')],
                         [p6['permit_id'], p1['permit_id']])
        self.assertEqual([item['permit_id'] for item in
                          store.list_permits(
                              TENANT_A, permit_type_label='Type B')],
                         [p4['permit_id'], p7['permit_id'], p3['permit_id']])
        self.assertEqual([item['permit_id'] for item in
                          store.list_permits(
                              TENANT_A, subject_kind='site',
                              permit_type_label='Type B')],
                         [p7['permit_id']])
        self.assertEqual([item['permit_id'] for item in
                          store.list_permits(
                              TENANT_A, subject_kind='vehicle',
                              status='suspended')],
                         [p4['permit_id']])
        self.assertEqual([item['permit_id'] for item in
                          store.list_permits(TENANT_A, limit=2, offset=1)],
                         [p2['permit_id'], p6['permit_id']])
        future_list = store.list_permits(TENANT_A, status='expired', at=future_at)
        self.assertEqual([item['permit_id'] for item in future_list],
                         [p2['permit_id'], p1['permit_id'], p7['permit_id'],
                          p3['permit_id']])
        # Explicit offset timezone also normalized.
        plus8 = timezone(timedelta(hours=8))
        offset_check = store.get_permit(
            TENANT_A, p1['permit_id'],
            at=datetime(2026, 12, 26, 8, 0, tzinfo=plus8))
        self.assertEqual(offset_check['status'], 'expired')
        self.assertEqual(offset_check['evaluated_at'],
                         '2026-12-26T00:00:00.000000+00:00')

        # Query validation errors never echo raw inputs.
        for bad_status in ('open', '', 'ACTIVE', 7, []):
            with self.assertRaises(permits.PermitValidationError):
                store.list_permits(TENANT_A, status=bad_status)
        for bad_kind in ('facility', '', 7):
            with self.assertRaises(permits.PermitValidationError):
                store.list_permits(TENANT_A, subject_kind=bad_kind)
        for bad_label in ('', '   ', 'token=' + SECRET_MARKER):
            with self.assertRaises(permits.PermitValidationError) as caught:
                store.list_permits(TENANT_A, subject_label=bad_label)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(permits.PermitValidationError) as caught:
                store.list_permits(TENANT_A, permit_type_label=bad_label)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_warning in (None, True, False, -1, 3651, 1.5, '30', []):
            with self.assertRaises(permits.PermitValidationError):
                store.expiry_due_permits(
                    TENANT_A, warning_days=bad_warning)
        for bad_include in (None, 1, 0, 'true', [], {}):
            with self.assertRaises(permits.PermitValidationError):
                store.expiry_due_permits(
                    TENANT_A, include_suspended=bad_include)
        for bad_limit in (0, 501, True, 1.5, '2'):
            with self.assertRaises(permits.PermitValidationError):
                store.list_permits(TENANT_A, limit=bad_limit)
            with self.assertRaises(permits.PermitValidationError):
                store.expiry_due_permits(TENANT_A, limit=bad_limit)
            with self.assertRaises(permits.PermitValidationError):
                store.list_history(TENANT_A, limit=bad_limit)
        for bad_offset in (-1, 100001, True, 1.5, '0'):
            with self.assertRaises(permits.PermitValidationError):
                store.list_permits(TENANT_A, offset=bad_offset)
            with self.assertRaises(permits.PermitValidationError):
                store.expiry_due_permits(TENANT_A, offset=bad_offset)
            with self.assertRaises(permits.PermitValidationError):
                store.list_history(TENANT_A, offset=bad_offset)
        # Pagination and unknown tenant expiry-due report.
        paged = store.expiry_due_permits(TENANT_A, limit=1, offset=1)
        self.assertEqual(paged['total_due'], 3)
        self.assertEqual(paged['count'], 1)
        self.assertEqual(paged['items'][0]['permit']['permit_id'],
                         p1['permit_id'])
        unknown = store.expiry_due_permits('tenant_unknown')
        self.assertEqual(unknown['tenant_id'], 'tenant_unknown')
        self.assertEqual(unknown['considered_count'], 0)
        self.assertEqual(unknown['total_due'], 0)
        self.assertEqual(unknown['items'], [])
        self.assertEqual(unknown['count'], 0)


class IsolationPersistenceHygieneTests(unittest.TestCase):
    def test_tenant_isolation_history_filters_redaction_and_pagination(self):
        clock = FakeClock(BASE)
        store = permits.PilotPermitRegistry(
            ':memory:', now=clock,
            id_generator=DeterministicIds([PMT_A, PMT_A, PMT_B]))
        self.addCleanup(store.close)
        a1 = store.create_permit(
            TENANT_A, permit_type_label='Type A', subject_kind='site',
            subject_label='Site A', issued_date='2026-12-01',
            expiry_date='2026-12-25',
            actor='token=' + SECRET_MARKER)
        b1 = store.create_permit(
            TENANT_B, permit_type_label='Type A', subject_kind='vehicle',
            subject_label='Vehicle B', issued_date='2026-12-01',
            expiry_date='2026-12-22')
        a2 = store.create_permit(
            TENANT_A, permit_type_label='Type B', subject_kind='driver',
            subject_label='Driver A', issued_date='2026-12-01',
            expiry_date='2026-12-22')
        self.assertEqual(a1['permit_id'], PMT_A)
        self.assertEqual(b1['permit_id'], PMT_A)
        self.assertEqual(a2['permit_id'], PMT_B)
        self.assertEqual(a1['created_by'], permits.REDACTED)
        self.assertEqual(store.list_history(TENANT_A, PMT_A)[0]['actor'],
                         permits.REDACTED)
        self.assertEqual(store.get_permit(TENANT_A, PMT_A), a1)
        self.assertEqual(store.get_permit(TENANT_B, PMT_A), b1)
        self.assertIsNone(store.get_permit(TENANT_B, PMT_B))
        self.assertIsNone(store.get_permit('tenant_gamma', PMT_A))
        self.assertEqual(len(store.list_permits(TENANT_A)), 2)
        self.assertEqual(len(store.list_permits(TENANT_B)), 1)
        self.assertEqual(len(store.expiry_due_permits(TENANT_A)['items']), 2)
        self.assertEqual(len(store.expiry_due_permits(TENANT_B)['items']), 1)

        # Mutating tenant A's same-id permit never changes tenant B's record.
        store.suspend_permit(
            TENANT_A, PMT_A, actor='operator-a',
            reason='Synthetic tenant A suspension')
        self.assertEqual(store.get_permit(TENANT_B, PMT_A), b1)
        self.assertEqual(store.get_permit(TENANT_A, PMT_A)['status'],
                         'suspended')
        self.assertEqual(store.get_permit(TENANT_B, PMT_A)['status'],
                         'active')
        clock.value = BASE + 10 * SECOND
        b_revoked = store.revoke_permit(
            TENANT_B, PMT_A, actor='password=' + SECRET_MARKER)
        self.assertEqual(b_revoked['status'], 'revoked')
        self.assertEqual(b_revoked['status_changed_by'], permits.REDACTED)
        self.assertEqual(store.get_permit(TENANT_A, PMT_A)['status'],
                         'suspended')
        self.assertEqual(store.expiry_due_permits(TENANT_A)['total_due'], 1)
        self.assertEqual(store.expiry_due_permits(TENANT_B)['total_due'], 0)

        # History filtering, tenancy, action/permit/pagination validation.
        history_a = store.list_history(TENANT_A)
        history_b = store.list_history(TENANT_B)
        self.assertEqual(len(history_a), 3)
        self.assertEqual(len(history_b), 2)
        self.assertTrue(all(item['tenant_id'] == TENANT_A
                            for item in history_a))
        self.assertTrue(all(item['tenant_id'] == TENANT_B
                            for item in history_b))
        self.assertEqual(store.list_audit(TENANT_A), history_a)
        self.assertEqual([item['action'] for item in
                          store.list_history(TENANT_A, PMT_A)],
                         ['created', 'status_changed'])
        self.assertEqual([item['action'] for item in
                          store.list_history(TENANT_A, PMT_B)],
                         ['created'])
        self.assertEqual(len(store.list_history(
            TENANT_A, action='status_changed')), 1)
        self.assertEqual(len(store.list_history(
            TENANT_A, action='created')), 2)
        self.assertEqual(store.list_history(
            TENANT_A, limit=1, offset=1)[0]['event_id'],
            history_a[1]['event_id'])
        self.assertEqual(store.list_history(TENANT_A, PMT_A, action='created'),
                         [history_a[0]])
        self.assertEqual(store.list_history(TENANT_B, PMT_A),
                         history_b)
        for bad_action in ('deleted', '', 'CREATED', 7, SECRET_MARKER):
            with self.assertRaises(
                    permits.PermitValidationError) as caught:
                store.list_history(TENANT_A, action=bad_action)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(store.list_history('tenant_gamma'), [])
        self.assertEqual(store.list_audit('tenant_gamma'), [])

        # Cross-tenant missing mutations are generic not-found/non-mutating.
        a2_before = store.get_permit(TENANT_A, PMT_B)
        for call in (
                lambda: store.suspend_permit(TENANT_B, PMT_B),
                lambda: store.activate_permit(TENANT_B, PMT_B),
                lambda: store.revoke_permit(TENANT_B, PMT_B),
                lambda: store.set_status(TENANT_B, PMT_B, 'suspended')):
            with self.assertRaises(
                    permits.PermitNotFoundError) as caught:
                call()
            self.assertEqual(str(caught.exception), 'Permit not found')
        self.assertEqual(store.get_permit(TENANT_A, PMT_B), a2_before)

        # JSON-safe views carry no secret marker or contact details.
        blob = json.dumps({
            'permits_a': store.list_permits(TENANT_A),
            'permits_b': store.list_permits(TENANT_B),
            'history_a': history_a,
            'history_b': history_b,
            'due_a': store.expiry_due_permits(TENANT_A),
            'due_b': store.expiry_due_permits(TENANT_B),
        }, sort_keys=True, allow_nan=False)
        self.assertNotIn(SECRET_MARKER, blob)
        self.assertNotIn('@example.', blob)

    def test_persistence_reopen_schema_raw_bytes_closed_and_triggers(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-permit-policy' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = permits.PilotPermitRegistry(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            created = store.create_permit(
                TENANT_A, **permit_payload(), actor='ops')
            clock.value = BASE + 10 * SECOND
            suspended = store.suspend_permit(
                TENANT_A, created['permit_id'],
                actor='token=' + SECRET_MARKER,
                reason='Synthetic storage suspension')
            self.assertEqual(suspended['status_changed_by'], permits.REDACTED)
            clock.value = BASE + 20 * SECOND
            activated = store.activate_permit(
                TENANT_A, created['permit_id'],
                actor='password=' + SECRET_MARKER)
            self.assertEqual(activated['status'], 'active')
            self.assertEqual(activated['revision'], 3)
            history_before = store.list_history(TENANT_A)
            self.assertEqual(len(history_before), 3)
            self.assertEqual([item['actor'] for item in history_before],
                             ['ops', permits.REDACTED, permits.REDACTED])
            self.assertNotIn(SECRET_MARKER,
                             json.dumps(history_before, sort_keys=True))

            # Rejected secret/fee/authority inputs leave no marker in DB bytes.
            with self.assertRaises(permits.PermitSecretError) as caught:
                store.create_permit(
                    TENANT_A, **permit_payload(
                        permit_type_label='token=' + SECRET_MARKER))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(
                    permits.PermitValidationError) as caught:
                store.create_permit(
                    TENANT_A, **permit_payload(authority_number=SECRET_MARKER))
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(store.list_history(TENANT_A), history_before)

            columns = set()
            for table in (permits.PERMITS_TABLE, permits.EVENTS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            for forbidden in (
                    'authority', 'jurisdiction', 'licence', 'license',
                    'permit_number', 'fee', 'price', 'cost', 'currency',
                    'customer', 'invoice', 'payment', 'email', 'phone',
                    'address', 'contact', 'secret', 'credential', 'password',
                    'token', 'cookie', 'authorization', 'api_key', 'notes'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            self.assertEqual(columns, {
                'tenant_id', 'permit_id', 'permit_type_label', 'subject_kind',
                'subject_label', 'issued_date', 'expiry_date', 'raw_status',
                'revision', 'created_by', 'created_at', 'updated_by',
                'updated_at', 'status_changed_by', 'status_changed_at',
                'event_id', 'action', 'actor', 'at', 'detail',
            })
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())

            store.close()
            store.close()
            reopened = permits.PilotPermitRegistry(
                path, now=lambda: BASE + 20 * SECOND)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_permit(
                TENANT_A, created['permit_id']), activated)
            self.assertEqual(reopened.list_history(TENANT_A),
                             history_before)
            # Reopen and clock advance computes expiry on read; mutations are
            # blocked as expired without changing persisted state/history.
            reopened._now = FakeClock(
                datetime(2026, 12, 26, tzinfo=timezone.utc))
            expired = reopened.get_permit(TENANT_A, created['permit_id'])
            self.assertEqual(expired['status'], 'expired')
            self.assertEqual(expired['days_until_expiry'], -1)
            with self.assertRaises(permits.PermitTransitionError) as caught:
                reopened.suspend_permit(
                    TENANT_A, created['permit_id'], actor='late')
            self.assertEqual(str(caught.exception),
                             'Expired permit cannot change status')
            self.assertEqual(reopened.list_history(TENANT_A),
                             history_before)
            # SQLite triggers persist: retention, immutable fields, revision,
            # legal transition guard, append-only events.
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_permits'
                    ' WHERE tenant_id=? AND permit_id=?',
                    (TENANT_A, created['permit_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_permits SET permit_type_label=?'
                    ' WHERE tenant_id=? AND permit_id=?',
                    ('Tampered', TENANT_A, created['permit_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_permits SET expiry_date=?, revision=4'
                    ' WHERE tenant_id=? AND permit_id=?',
                    ('2027-01-01', TENANT_A, created['permit_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_permits SET revision=3'
                    ' WHERE tenant_id=? AND permit_id=?',
                    (TENANT_A, created['permit_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    "UPDATE pilot_permits SET raw_status='active', revision=4"
                    ' WHERE tenant_id=? AND permit_id=?',
                    (TENANT_A, created['permit_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_permit_events SET actor=? WHERE event_id=1',
                    ('mallory',))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_permit_events WHERE event_id=1')
            reopened._db.rollback()
            self.assertEqual(reopened.list_history(TENANT_A), history_before)
            self.assertEqual(reopened.get_permit(
                TENANT_A, created['permit_id']), expired)
            reopened.close()
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())

    def test_concurrent_limit_and_idempotent_status_serialization(self):
        store = permits.PilotPermitRegistry(
            ':memory:', now=FakeClock(BASE), max_permits_per_tenant=3)
        self.addCleanup(store.close)
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(
                store.create_permit, TENANT_A, **permit_payload(
                    permit_type_label=f'Type {index}'))
                for index in range(8)]
            successes = 0
            limit_errors = 0
            for future in futures:
                try:
                    future.result()
                    successes += 1
                except permits.PermitLimitError:
                    limit_errors += 1
        self.assertEqual((successes, limit_errors), (3, 5))
        self.assertEqual(len(store.list_permits(TENANT_A)), 3)
        self.assertEqual(len(store.list_history(TENANT_A)), 3)

        # Tenant B: one permit, concurrent same-target suspend/revoke calls
        # serialize idempotently with exactly one event per real transition.
        permit_b = store.create_permit(
            TENANT_B, **permit_payload())
        with ThreadPoolExecutor(max_workers=8) as pool:
            suspend_results = list(pool.map(
                lambda index: store.suspend_permit(
                    TENANT_B, permit_b['permit_id'],
                    actor=f'worker-{index}'),
                range(12)))
        self.assertEqual(len(suspend_results), 12)
        self.assertTrue(all(item['status'] == 'suspended'
                            for item in suspend_results))
        final = store.get_permit(TENANT_B, permit_b['permit_id'])
        self.assertEqual(final['status'], 'suspended')
        self.assertEqual(final['revision'], 2)
        history_b = store.list_history(TENANT_B)
        self.assertEqual(len(history_b), 2)
        self.assertEqual([item['action'] for item in history_b],
                         ['created', 'status_changed'])
        with ThreadPoolExecutor(max_workers=8) as pool:
            revoke_results = list(pool.map(
                lambda index: store.revoke_permit(
                    TENANT_B, permit_b['permit_id'],
                    actor=f'worker-{index}'),
                range(12)))
        self.assertTrue(all(item['status'] == 'revoked'
                            for item in revoke_results))
        final_revoked = store.get_permit(TENANT_B, permit_b['permit_id'])
        self.assertEqual(final_revoked['status'], 'revoked')
        self.assertEqual(final_revoked['revision'], 3)
        history_b = store.list_history(TENANT_B)
        self.assertEqual(len(history_b), 3)
        self.assertEqual([item['action'] for item in history_b],
                         ['created', 'status_changed', 'status_changed'])
        self.assertEqual(len(store.list_permits(TENANT_A)), 3)

    def test_clock_formats_explicit_at_import_schema_and_label_only_hygiene(self):
        plus8 = timezone(timedelta(hours=8))
        aware = permits.PilotPermitRegistry(
            ':memory:', now=lambda: BASE.astimezone(plus8))
        self.addCleanup(aware.close)
        aware_permit = aware.create_permit(TENANT_A, **permit_payload())
        self.assertEqual(aware_permit['created_at'], iso(BASE))
        self.assertEqual(aware_permit['evaluated_at'], iso(BASE))
        epoch = permits.PilotPermitRegistry(
            ':memory:', now=lambda: BASE.timestamp())
        self.addCleanup(epoch.close)
        self.assertEqual(epoch.create_permit(
            TENANT_A, **permit_payload())['updated_at'], iso(BASE))
        iso_clock = permits.PilotPermitRegistry(
            ':memory:', now=lambda: '2026-12-21T08:00:00+08:00')
        self.addCleanup(iso_clock.close)
        self.assertEqual(iso_clock.create_permit(
            TENANT_A, **permit_payload())['updated_at'], iso(BASE))
        bad_clock_values = (
            math.nan, math.inf, -math.inf, True, False, '1000', None, [],
            datetime(2026, 12, 21),
        )
        for bad_clock_value in bad_clock_values:
            bad_store = permits.PilotPermitRegistry(
                ':memory:', now=FakeClock(bad_clock_value))
            self.addCleanup(bad_store.close)
            with self.assertRaises(
                    permits.PermitValidationError) as caught:
                bad_store.create_permit(TENANT_A, **permit_payload())
            self.assertEqual(str(caught.exception),
                             'Permit registry clock is invalid')
            self.assertEqual(bad_store.list_permits(TENANT_A, at=BASE), [])
            self.assertEqual(bad_store.list_history(TENANT_A), [])

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising = permits.PilotPermitRegistry(
            ':memory:', now=raising_clock)
        self.addCleanup(raising.close)
        with self.assertRaises(
                permits.PermitValidationError) as caught:
            raising.create_permit(TENANT_A, **permit_payload())
        self.assertEqual(str(caught.exception),
                         'Permit registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Explicit aware at overrides a bad clock; malformed/naive explicit
        # timestamps fail cleanly without mutation/history.
        override = permits.PilotPermitRegistry(
            ':memory:', now=FakeClock(BASE))
        self.addCleanup(override.close)
        first = override.create_permit(
            TENANT_A, **permit_payload(
                permit_type_label='First Clock Permit'))
        override._now = FakeClock('bad clock value')
        second = override.create_permit(
            TENANT_A, **permit_payload(
                permit_type_label='Second Clock Permit'),
            at=(BASE + 5 * SECOND).astimezone(plus8))
        self.assertEqual(second['created_at'], iso(BASE + 5 * SECOND))
        suspended = override.suspend_permit(
            TENANT_A, first['permit_id'],
            at=(BASE + 10 * SECOND).astimezone(plus8))
        self.assertEqual(suspended['status_changed_at'],
                         iso(BASE + 10 * SECOND))
        future_at = datetime(2026, 12, 26, 8, 0, 0, tzinfo=plus8)
        expired = override.get_permit(
            TENANT_A, second['permit_id'], at=future_at)
        self.assertEqual(expired['status'], 'expired')
        self.assertEqual(expired['evaluated_at'],
                         '2026-12-26T00:00:00.000000+00:00')
        still_suspended = override.get_permit(
            TENANT_A, first['permit_id'], at=future_at)
        self.assertEqual(still_suspended['status'], 'suspended')
        history_before = override.list_history(TENANT_A)
        for bad_at in ('bad', datetime(2026, 12, 21), True, [],
                       SECRET_MARKER, '2026-12-21T00:00:00'):
            with self.assertRaises(
                    permits.PermitValidationError) as caught:
                override.revoke_permit(
                    TENANT_A, first['permit_id'], at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(override.list_history(TENANT_A), history_before)

        source = Path(permits.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        allowed_imports = {
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'tenant_auth',
        }
        self.assertLessEqual(imported, allowed_imports,
                             imported - allowed_imports)
        for forbidden in (
                'urllib', 'http', 'socket', 'ssl', 'smtplib', 'subprocess',
                'requests', 'ftplib', 'telnetlib', 'dns', 'asyncio'):
            self.assertFalse(any(
                name == forbidden or name.startswith(forbidden + '.')
                for name in imported), (forbidden, imported))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = (func.id if isinstance(func, ast.Name)
                        else func.attr if isinstance(func, ast.Attribute)
                        else '')
                self.assertNotIn(name.lower(), {
                    'urlopen', 'request', 'getaddrinfo', 'create_connection',
                    'socket', 'sendmail', 'popen', 'system', 'run',
                    'check_output', 'exec', 'eval',
                }, name)

        # Public results/history are strict JSON safe, labels-only/no-price,
        # and explicitly disclaim holding or verifying a real permit/licence.
        store = permits.PilotPermitRegistry(
            ':memory:', now=lambda: BASE,
            id_generator=lambda prefix: prefix + 'fee' + 'a' * 21)
        self.addCleanup(store.close)
        record = store.create_permit(
            TENANT_A, permit_type_label='Synthetic Label Permit',
            subject_kind='driver', subject_label='Synthetic Driver Label',
            issued_date='2026-12-01', expiry_date='2026-12-25')
        store.suspend_permit(TENANT_A, record['permit_id'])
        result = {
            'permits': store.list_permits(TENANT_A),
            'history': store.list_history(TENANT_A),
            'due': store.expiry_due_permits(TENANT_A),
        }
        blob = json.dumps(result, sort_keys=True, allow_nan=False).lower()
        self.assertEqual(record['permit_id'], 'pmt_' + 'fee' + 'a' * 21)
        # Opaque generated hex permit IDs may randomly contain banned-pricing
        # substrings such as 'fee' (CI failure on 24c89ae: pmt_feecda...).
        # Normalize only opaque IDs before the substring hygiene scan so all
        # keys, labels, notices and values are still checked.
        hygiene_blob = re.sub(r'pmt_[0-9a-f]{24}', 'pmt_<opaque-id>',
                              blob)
        for marker in ('price', 'pricing', 'currency', 'invoice', 'payment',
                       'revenue', '$', 'usd', 'customer', 'buyer', 'fee',
                       'cost'):
            self.assertNotIn(marker, hygiene_blob)
        self.assertNotIn(SECRET_MARKER, hygiene_blob)
        self.assertEqual(set(permits.PERMIT_STATUSES), {
            'active', 'suspended', 'expired', 'revoked'})
        current = store.get_permit(TENANT_A, record['permit_id'])
        self.assertIsNone(store.get_permit(TENANT_A, PMT_A))
        self.assertEqual(current['labels_only'], True)
        self.assertEqual(current['real_permit_verified'], False)
        self.assertIn('not evidence', current['label_only_notice'].lower())
        self.assertIn('real licence or permit',
                      current['label_only_notice'].lower())
        self.assertEqual(current['external_calls'], 0)
        self.assertEqual(current['subject_kind'], 'driver')
        self.assertEqual(current['status'], 'suspended')


if __name__ == '__main__':
    unittest.main()
