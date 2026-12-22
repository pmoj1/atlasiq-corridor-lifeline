"""Tenant-scoped pilot first aid kit registry backend (A419, stdlib only).

Audit of related existing pilot modules before adding this module (2026-12-22):
- ``pilot_fire_equipment.py`` (A399), ``pilot_gas_detectors.py`` (A414),
  ``pilot_pressure_vessels.py`` (A412), ``pilot_rigging.py`` (A411),
  ``pilot_lifting_equipment.py`` (A405), ``pilot_confined_spaces.py`` (A408)
  and ``pilot_scaffolding.py`` (A406) store distinct asset/equipment,
  inspection-due, due-window and status-lifecycle registries; none stores
  first aid kits, kit/site/kit-type labels, kit inspection-due dates or
  first-aid-kit rollups/history.
- ``pilot_inspections.py`` (A367) stores generic asset inspections;
  ``pilot_incidents.py`` (A321) stores incident/acility state;
  ``pilot_dangerous_goods.py`` (A389) and ``pilot_waste_manifests.py`` (A395)
  cover declarations/manifests; ``pilot_maintenance_jobs.py`` (A318) /
  ``pilot_maintenance_windows.py`` (A340), ``pilot_equipment_hire.py`` (A394),
  ``pilot_toolbox_talks.py`` (A398), ``pilot_site_registry.py`` (A346),
  ``pilot_vehicle_registry.py`` (A358), ``pilot_tank_registry.py`` (A365),
  ``pilot_permits.py`` (A373) and ``pilot_excavations.py`` (A407) cover other
  domains. ``pilot_emergency_drill.py`` / A417 emergency drill is a separate
  sibling lane (not edited). Repo-wide search found no first aid kit registry
  capability and paths ``corridor_lifeline/pilot_first_aid_kits.py`` and
  ``tests/test_pilot_first_aid_kits.py`` were absent.

Honesty boundary (labels and caller-supplied values only; no real first aid,
inspection, certification, safety/compliance or regulatory claim): records
are synthetic caller-supplied operational labels and a caller-supplied
YYYY-MM-DD inspection-due date label only. This module does not provide or
record real first aid, verify medical supplies, inspect or certify kits,
provide medical/safety/regulatory advice, claim compliance or connect to any
live feed and makes no external call. Every public record carries
``record_source='caller_supplied_synthetic'``, ``labels_only=True``,
``inspection_performed=False``, ``first_aid_performed=False``,
``medical_supply_verified=False``,
``real_inspection_certification_claimed=False``,
``safety_compliance_claimed=False``, ``regulatory_advice=False``,
``live_monitoring_feed=False`` and ``external_calls=0``. No customer,
contact, email, phone, address, licence, price, cost, currency, medical
record, certificate, serial, free-text note or secret fields exist. Synthetic
local tests only. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``KIT_ID_PREFIX='fak_'``,
  ``KIT_ID_PATTERN=r'^fak_[0-9a-f]{24}$'``,
  ``STATUSES=('in_service','quarantined','retired')``,
  ``ACTIVE_STATUSES=('in_service','quarantined')``,
  ``LEGAL_TRANSITIONS={'in_service':('quarantined','retired'),
  'quarantined':('in_service','retired'),'retired':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``MAX_WARNING_WINDOW_DAYS=3650``, per-tenant caps 5000 default/20000 hard,
  label/list bounds and ``REDACTED='[REDACTED]'``.
- ``PilotFirstAidKitRegistry(path, *, now=None, id_generator=None,
  max_kits_per_tenant=5000)`` (aliases ``PilotFirstAidKitStore``,
  ``FirstAidKitRegistry``, ``FirstAidKitStore``) stores own-tenant records and
  append-only audit events in private SQLite tables ``pilot_first_aid_kits``
  and ``pilot_first_aid_kit_events`` via ``prepare_private_sqlite`` (0600
  file/0700 directory; ``:memory:``; context manager; idempotent close; invalid
  paths rejected before touching parents; closed stores refuse work). Existing
  private ``pilot.sqlite3`` may be passed for future coordinated wiring so
  backup snapshots include both tables without another DB file.
- ``create_kit(tenant_id, *, kit_label, site_label, kit_type_label,
  inspection_due_date, warning_window_days, actor=None, at=None,
  kit_id=None)`` validates bounded UTF-8/control-free secret/PII-pattern-free
  labels (trimmed display max 160; NFKC/whitespace/casefold keys), strict
  YYYY-MM-DD calendar date (``date`` or strict string, no default), integer
  ``warning_window_days`` 0..3650, bounded actor (default ``system``; secret/
  PII-like text stored ``[REDACTED]``), injected clock/explicit aware ``at``
  and optional validated explicit id. Extra keyword fields (price/cost/
  currency/customer/contact/email/phone/licence/regulator/medical-record/
  certificate/safety/compliance/regulatory/tracking/notes/etc.) are rejected
  with fixed secret-free errors. Creates an immutable ``in_service`` record
  (generated ``fak_<24hex>`` id or explicit id; transactional per-tenant cap;
  duplicate explicit id conflict no mutation) revision 1 + one ``created``
  event atomically; failures write neither record nor event.
- Public keys: ``kit_id``, ``tenant_id``, ``kit_label``, ``site_label``,
  ``kit_type_label``, ``inspection_due_date``, ``warning_window_days``,
  ``status``, ``is_in_service``, ``is_quarantined``, ``is_retired``,
  ``evaluated_at``, ``evaluated_date``, ``days_until_due``,
  ``is_in_warning_window``, ``is_due``, ``is_overdue``, ``created_at``,
  ``created_by``, ``updated_at``, ``updated_by``, ``status_changed_at``,
  ``quarantined_at``, ``retired_at``, ``revision``, ``record_source``,
  ``labels_only``, ``inspection_performed``, ``first_aid_performed``,
  ``medical_supply_verified``, ``real_inspection_certification_claimed``,
  ``safety_compliance_claimed``, ``regulatory_advice`` and ``external_calls``.
- Deterministic due evaluation at one resolved instant (UTC
  ``evaluated_date``): ``days_until_due =
  (inspection_due_date - evaluated_date).days``; active statuses are
  ``in_service``/``quarantined``. ``is_overdue = active and days_until_due < 0``
  (due date itself not overdue); ``is_in_warning_window = active and 0 <=
  days_until_due <= warning_window_days`` (inclusive); ``is_due = active and
  days_until_due <= warning_window_days``. Retired records always report false
  flags while retaining integer days_until_due.
- Lifecycle: initial ``in_service``; legal transitions only ``in_service ->
  quarantined|retired`` and ``quarantined -> in_service|retired``; retired is
  terminal. ``update_status(...)`` plus wrappers ``quarantine_kit``,
  ``return_to_service`` and ``retire_kit`` bump revision, update timestamps/
  metadata and append one ``status_changed`` event atomically; same/illegal
  transitions raise ``FirstAidKitStateError('Invalid first aid kit status
  transition')`` 409 no mutation; missing/foreign ids raise generic
  ``FirstAidKitNotFoundError('First aid kit not found')`` 404. SQLite triggers
  reject DELETE and every UPDATE except legal transitions preserving identity/
  labels/due-date/window/created fields and revision increment; events reject
  UPDATE/DELETE.
- Queries/history: ``get_kit(tenant_id, kit_id, *, at=None)`` returns public
  record or None; ``list_kits(tenant_id, *, status=None, kit_type_label=None,
  site_label=None, due=None, overdue=None, limit=200, offset=0, at=None)``
  returns ``{'items','count','evaluated_at','evaluated_date'}`` ordered
  ``created_at DESC, kit_id ASC``; ``due_kits(tenant_id, *,
  include_overdue=True, limit=200, offset=0, at=None)`` returns active warning
  window plus optionally overdue ordered ``inspection_due_date ASC, kit_id
  ASC``; ``rollups(tenant_id, *, at=None)`` (alias
  ``site_type_status_rollups``) returns deterministic total/due/overdue/
  in_warning_window/by_status and sorted by_site/by_type bucket counts;
  ``list_events``/``list_history``/``list_audit`` return chronological
  own-tenant append-only events (event_id/tenant_id/kit_id/action/actor/at/
  detail). Strict tenant isolation, fixed secret-free errors, stdlib-only
  imports, no network/email/provider/telemetry/GPS/external call.
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import unicodedata

from .tenant_auth import prepare_private_sqlite

KITS_TABLE = 'pilot_first_aid_kits'
EVENTS_TABLE = 'pilot_first_aid_kit_events'
KIT_ID_PREFIX = 'fak_'
KIT_ID_PATTERN = r'^fak_[0-9a-f]{24}$'
STATUSES = ('in_service', 'quarantined', 'retired')
ACTIVE_STATUSES = ('in_service', 'quarantined')
LEGAL_TRANSITIONS = {
    'in_service': ('quarantined', 'retired'),
    'quarantined': ('in_service', 'retired'),
    'retired': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
RECORD_SOURCE = 'caller_supplied_synthetic'
MAX_WARNING_WINDOW_DAYS = 3650
DEFAULT_MAX_KITS_PER_TENANT = 5000
HARD_MAX_KITS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_KIT_ID_RE = re.compile(KIT_ID_PATTERN)
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)
_EMAIL_RE = re.compile(r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b')
_PHONE_RE = re.compile(r'(?:\+\d[\d\s().\-]{7,}\d|\b\d{9,}\b)')
_URL_RE = re.compile(r'(?i)\b(?:https?|ftp)://\S+')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_first_aid_kits (
    tenant_id TEXT NOT NULL,
    kit_id TEXT NOT NULL,
    kit_label TEXT NOT NULL,
    kit_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    kit_type_label TEXT NOT NULL,
    kit_type_key TEXT NOT NULL,
    inspection_due_date TEXT NOT NULL,
    warning_window_days INTEGER NOT NULL
        CHECK(warning_window_days >= 0 AND warning_window_days <= 3650),
    status TEXT NOT NULL
        CHECK(status IN ('in_service','quarantined','retired')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    quarantined_at TEXT,
    retired_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, kit_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_first_aid_kits_tenant_created
    ON pilot_first_aid_kits(tenant_id, created_at DESC, kit_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_first_aid_kits_tenant_due
    ON pilot_first_aid_kits(tenant_id, status, inspection_due_date, kit_id);
CREATE INDEX IF NOT EXISTS idx_pilot_first_aid_kits_tenant_site
    ON pilot_first_aid_kits(tenant_id, site_key);
CREATE INDEX IF NOT EXISTS idx_pilot_first_aid_kits_tenant_type
    ON pilot_first_aid_kits(tenant_id, kit_type_key);
CREATE TABLE IF NOT EXISTS pilot_first_aid_kit_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    kit_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_first_aid_kit_events_tenant
    ON pilot_first_aid_kit_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_first_aid_kits_no_delete
    BEFORE DELETE ON pilot_first_aid_kits
    BEGIN SELECT RAISE(ABORT, 'pilot first aid kit records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_first_aid_kits_immutable
    BEFORE UPDATE ON pilot_first_aid_kits
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.kit_id IS NOT OLD.kit_id
      OR NEW.kit_label IS NOT OLD.kit_label
      OR NEW.kit_key IS NOT OLD.kit_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.kit_type_label IS NOT OLD.kit_type_label
      OR NEW.kit_type_key IS NOT OLD.kit_type_key
      OR NEW.inspection_due_date IS NOT OLD.inspection_due_date
      OR NEW.warning_window_days IS NOT OLD.warning_window_days
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.status IS OLD.status
      OR NEW.revision != OLD.revision + 1
    BEGIN SELECT RAISE(ABORT, 'pilot first aid kit immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_first_aid_kits_status_transition
    BEFORE UPDATE OF status ON pilot_first_aid_kits
    WHEN NOT (
        (OLD.status = 'in_service' AND NEW.status IN ('quarantined','retired'))
        OR (OLD.status = 'quarantined' AND NEW.status IN ('in_service','retired'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot first aid kit invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_first_aid_kit_events_no_update
    BEFORE UPDATE ON pilot_first_aid_kit_events
    BEGIN SELECT RAISE(ABORT, 'pilot first aid kit events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_first_aid_kit_events_no_delete
    BEFORE DELETE ON pilot_first_aid_kit_events
    BEGIN SELECT RAISE(ABORT, 'pilot first aid kit events are append-only'); END;
"""


class FirstAidKitError(ValueError):
    """Fixed, secret-free first aid kit registry error base."""

    status = 400
    code = 'first_aid_kit_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class FirstAidKitValidationError(FirstAidKitError):
    status = 422
    code = 'first_aid_kit_validation_error'


class FirstAidKitSensitiveError(FirstAidKitValidationError):
    code = 'first_aid_kit_sensitive_error'


class FirstAidKitNotFoundError(FirstAidKitError):
    status = 404
    code = 'first_aid_kit_not_found'


class FirstAidKitConflictError(FirstAidKitError):
    status = 409
    code = 'first_aid_kit_conflict'


class FirstAidKitStateError(FirstAidKitError):
    status = 409
    code = 'first_aid_kit_state_error'


class FirstAidKitLimitError(FirstAidKitError):
    status = 409
    code = 'first_aid_kit_limit_reached'


class FirstAidKitStorageError(FirstAidKitError):
    status = 503
    code = 'first_aid_kit_storage_unavailable'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _contains_sensitive(value):
    return bool(
        _SECRET_TEXT.search(value)
        or _EMAIL_RE.search(value)
        or _PHONE_RE.search(value)
        or _URL_RE.search(value))


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
               for char in tenant_id)
    ):
        raise FirstAidKitValidationError('A valid tenant_id is required')
    if _contains_sensitive(tenant_id):
        raise FirstAidKitSensitiveError(
            'tenant_id must not contain secret or personal data')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise FirstAidKitValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise FirstAidKitValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise FirstAidKitValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise FirstAidKitValidationError(
            f'{label} must be at most {max_chars} characters')
    if _contains_sensitive(cleaned):
        raise FirstAidKitSensitiveError(
            label + ' must not contain secret or personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise FirstAidKitValidationError(label + ' is invalid')
    return cleaned, key


def _clean_kit_id(value):
    if (not isinstance(value, str)
            or _KIT_ID_RE.fullmatch(value) is None):
        raise FirstAidKitValidationError('kit_id is invalid')
    return value


def _clean_date(value, label):
    if isinstance(value, datetime):
        raise FirstAidKitValidationError(
            label + ' must be a YYYY-MM-DD calendar date')
    if isinstance(value, date):
        parsed = value
    elif isinstance(value, str):
        if _DATE_RE.fullmatch(value) is None:
            raise FirstAidKitValidationError(
                label + ' must be a YYYY-MM-DD calendar date')
        try:
            parsed = date.fromisoformat(value)
        except (ValueError, TypeError, OverflowError):
            raise FirstAidKitValidationError(
                label + ' must be a YYYY-MM-DD calendar date') from None
    else:
        raise FirstAidKitValidationError(
            label + ' must be a YYYY-MM-DD calendar date')
    return parsed.isoformat()


def _clean_warning_window(value):
    if (type(value) is not int
            or not 0 <= value <= MAX_WARNING_WINDOW_DAYS):
        raise FirstAidKitValidationError(
            'warning_window_days must be an integer from 0 to '
            f'{MAX_WARNING_WINDOW_DAYS}')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise FirstAidKitValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise FirstAidKitValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise FirstAidKitValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise FirstAidKitValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise FirstAidKitValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise FirstAidKitValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise FirstAidKitValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise FirstAidKitValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise FirstAidKitValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise FirstAidKitValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise FirstAidKitValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise FirstAidKitValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise FirstAidKitValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise FirstAidKitValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise FirstAidKitValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_bool_filter(value, label):
    if type(value) is not bool:
        raise FirstAidKitValidationError(label + ' must be a boolean')
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotFirstAidKitRegistry:
    """Private SQLite-backed tenant first aid kit registry + history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_kits_per_tenant=(
                     DEFAULT_MAX_KITS_PER_TENANT)):
        if now is not None and not callable(now):
            raise FirstAidKitValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise FirstAidKitValidationError(
                'id_generator must be callable')
        if (type(max_kits_per_tenant) is not int
                or not 1 <= max_kits_per_tenant
                <= HARD_MAX_KITS_PER_TENANT):
            raise FirstAidKitValidationError(
                'max_kits_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_KITS_PER_TENANT}')
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_kits_per_tenant = max_kits_per_tenant
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                if (not str(path) or self.path.is_symlink()
                        or self.path.is_dir()):
                    raise OSError('invalid private storage path')
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
            if not self._memory:
                os.chmod(self.path, 0o600)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            with self._lock:
                self._db.executescript(_SCHEMA)
                self._db.commit()
        except (OSError, TypeError, ValueError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            self._db = None
            self._closed = True
            raise FirstAidKitStorageError(
                'First aid kit registry storage unavailable') from None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._db is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or self._db is None:
            raise FirstAidKitStorageError(
                'First aid kit registry storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _clock_instant(self):
        try:
            value = self._now()
        except Exception:
            raise FirstAidKitValidationError(
                'First aid kit registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'First aid kit registry clock is invalid')
        except FirstAidKitValidationError:
            raise FirstAidKitValidationError(
                'First aid kit registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = KIT_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(KIT_ID_PREFIX)
                except Exception:
                    raise FirstAidKitValidationError(
                        'First aid kit id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _KIT_ID_RE.fullmatch(candidate) is None):
                    raise FirstAidKitValidationError(
                        'First aid kit id generator is invalid')
            existing = self._db.execute(
                'SELECT 1 FROM pilot_first_aid_kits'
                ' WHERE tenant_id=? AND kit_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise FirstAidKitStorageError(
            'Could not allocate first aid kit id')

    def _fetch_locked(self, tenant_id, kit_id):
        try:
            return self._db.execute(
                'SELECT * FROM pilot_first_aid_kits'
                ' WHERE tenant_id=? AND kit_id=?',
                (tenant_id, kit_id)).fetchone()
        except sqlite3.Error:
            raise FirstAidKitStorageError(
                'First aid kit registry storage unavailable') from None

    @staticmethod
    def _public(row, instant):
        status = row['status']
        active = status in ACTIVE_STATUSES
        due_date = date.fromisoformat(row['inspection_due_date'])
        today = instant.date()
        days_until_due = (due_date - today).days
        warning_window = int(row['warning_window_days'])
        in_warning = active and 0 <= days_until_due <= warning_window
        overdue = active and days_until_due < 0
        due = active and days_until_due <= warning_window
        return {
            'kit_id': row['kit_id'],
            'tenant_id': row['tenant_id'],
            'kit_label': row['kit_label'],
            'site_label': row['site_label'],
            'kit_type_label': row['kit_type_label'],
            'inspection_due_date': row['inspection_due_date'],
            'warning_window_days': warning_window,
            'status': status,
            'is_in_service': status == 'in_service',
            'is_quarantined': status == 'quarantined',
            'is_retired': status == 'retired',
            'evaluated_at': _iso(instant),
            'evaluated_date': today.isoformat(),
            'days_until_due': days_until_due,
            'is_in_warning_window': in_warning,
            'is_due': due,
            'is_overdue': overdue,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'quarantined_at': row['quarantined_at'],
            'retired_at': row['retired_at'],
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'inspection_performed': False,
            'first_aid_performed': False,
            'medical_supply_verified': False,
            'real_inspection_certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_advice': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise FirstAidKitStorageError(
                'First aid kit registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise FirstAidKitStorageError(
                'First aid kit registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'kit_id': row['kit_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, kit_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                'INSERT INTO pilot_first_aid_kit_events('
                'tenant_id, kit_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, kit_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise FirstAidKitStorageError(
                'First aid kit registry storage unavailable') from None

    def create_kit(
            self, tenant_id, *, kit_label, site_label,
            kit_type_label, inspection_due_date, warning_window_days,
            actor=None, at=None, kit_id=None, **extra):
        """Create one caller-supplied synthetic first aid kit record."""
        if extra:
            raise FirstAidKitValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        kit_display, kit_key = _clean_label(
            kit_label, 'kit_label')
        site_display, site_key = _clean_label(site_label, 'site_label')
        type_display, type_key = _clean_label(
            kit_type_label, 'kit_type_label')
        due_date = _clean_date(inspection_due_date, 'inspection_due_date')
        warning_window = _clean_warning_window(warning_window_days)
        actor = _clean_actor(actor)
        if kit_id is not None:
            kit_id = _clean_kit_id(kit_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    'SELECT COUNT(*) FROM pilot_first_aid_kits'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) + 1 > self.max_kits_per_tenant:
                    raise FirstAidKitLimitError(
                        'First aid kit record limit reached for this tenant')
                if kit_id is None:
                    did = self._new_id_locked(tenant_id)
                else:
                    if self._fetch_locked(tenant_id, kit_id) is not None:
                        raise FirstAidKitConflictError(
                            'First aid kit id already exists')
                    did = kit_id
                self._db.execute(
                    'INSERT INTO pilot_first_aid_kits('
                    'tenant_id, kit_id, kit_label, kit_key,'
                    ' site_label, site_key, kit_type_label,'
                    ' kit_type_key, inspection_due_date,'
                    ' warning_window_days, status, created_at, created_by,'
                    ' updated_at, updated_by, status_changed_at,'
                    ' quarantined_at, retired_at, revision)'
                    " VALUES(?,?,?,?,?,?,?,?,?,?,'in_service',?,?,?,?,?,"
                    'NULL,NULL,1)',
                    (tenant_id, did, kit_display, kit_key,
                     site_display, site_key, type_display, type_key, due_date,
                     warning_window, stamp, actor, stamp, actor, stamp))
                self._append_event_locked(
                    tenant_id, did, 'created', actor, stamp, {
                        'kit_label': kit_display,
                        'site_label': site_display,
                        'kit_type_label': type_display,
                        'inspection_due_date': due_date,
                        'warning_window_days': warning_window,
                        'status': 'in_service',
                        'revision': 1,
                        'record_source': RECORD_SOURCE,
                        'labels_only': True,
                        'inspection_performed': False,
                        'first_aid_performed': False,
                        'medical_supply_verified': False,
                        'real_inspection_certification_claimed': False,
                        'safety_compliance_claimed': False,
                        'regulatory_advice': False,
                        'external_calls': 0,
                    })
                row = self._fetch_locked(tenant_id, did)
                self._db.commit()
            except FirstAidKitError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise FirstAidKitStorageError(
                    'First aid kit registry storage unavailable') from None
            if row is None:
                raise FirstAidKitStorageError(
                    'First aid kit registry storage unavailable')
            return self._public(row, moment)

    def get_kit(self, tenant_id, kit_id, *, at=None):
        """Return one own-tenant public record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        kit_id = _clean_kit_id(kit_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            row = self._fetch_locked(tenant_id, kit_id)
            return None if row is None else self._public(row, moment)

    def update_status(self, tenant_id, kit_id, status, *, actor=None,
                      at=None):
        """Apply one legal status transition and append an audit event."""
        tenant_id = _clean_tenant_id(tenant_id)
        kit_id = _clean_kit_id(kit_id)
        new_status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, kit_id)
                if row is None:
                    raise FirstAidKitNotFoundError(
                        'First aid kit not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS[old_status]:
                    raise FirstAidKitStateError(
                        'Invalid first aid kit status transition')
                revision = int(row['revision']) + 1
                quarantined_at = (
                    stamp if new_status == 'quarantined'
                    else row['quarantined_at'])
                retired_at = (
                    stamp if new_status == 'retired'
                    else row['retired_at'])
                self._db.execute(
                    'UPDATE pilot_first_aid_kits SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' quarantined_at=?, retired_at=?'
                    ' WHERE tenant_id=? AND kit_id=? AND status=?',
                    (new_status, revision, stamp, actor, stamp,
                     quarantined_at, retired_at, tenant_id, kit_id,
                     old_status))
                self._append_event_locked(
                    tenant_id, kit_id, 'status_changed', actor, stamp, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                row = self._fetch_locked(tenant_id, kit_id)
                self._db.commit()
            except FirstAidKitError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise FirstAidKitStorageError(
                    'First aid kit registry storage unavailable') from None
            if row is None:
                raise FirstAidKitStorageError(
                    'First aid kit registry storage unavailable')
            return self._public(row, moment)

    def quarantine_kit(self, tenant_id, kit_id, *, actor=None,
                            at=None):
        return self.update_status(
            tenant_id, kit_id, 'quarantined', actor=actor, at=at)

    def return_to_service(self, tenant_id, kit_id, *, actor=None,
                          at=None):
        return self.update_status(
            tenant_id, kit_id, 'in_service', actor=actor, at=at)

    def retire_kit(self, tenant_id, kit_id, *, actor=None,
                        at=None):
        return self.update_status(
            tenant_id, kit_id, 'retired', actor=actor, at=at)

    def list_kits(
            self, tenant_id, *, status=None, kit_type_label=None,
            site_label=None, due=None, overdue=None,
            limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant first aid kits deterministically with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        type_key = None
        if kit_type_label is not None:
            _display, type_key = _clean_label(
                kit_type_label, 'kit_type_label')
        site_key = None
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
        if due is not None:
            due = _clean_bool_filter(due, 'due')
        if overdue is not None:
            overdue = _clean_bool_filter(overdue, 'overdue')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if type_key is not None:
            clauses.append('kit_type_key=?')
            params.append(type_key)
        if site_key is not None:
            clauses.append('site_key=?')
            params.append(site_key)
        query = (
            'SELECT * FROM pilot_first_aid_kits WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, kit_id ASC')
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FirstAidKitStorageError(
                    'First aid kit registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            if due is not None:
                items = [item for item in items if item['is_due'] is due]
            if overdue is not None:
                items = [item for item in items
                         if item['is_overdue'] is overdue]
            page = items[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': _iso(moment),
                'evaluated_date': moment.date().isoformat(),
            }

    def due_kits(self, tenant_id, *, include_overdue=True,
                      limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """Return active own-tenant kits due within warning or overdue."""
        tenant_id = _clean_tenant_id(tenant_id)
        include_overdue = _clean_bool_filter(include_overdue,
                                             'include_overdue')
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_first_aid_kits'
                    ' WHERE tenant_id=? AND status IN (?,?)',
                    (tenant_id, 'in_service', 'quarantined')).fetchall()
            except sqlite3.Error:
                raise FirstAidKitStorageError(
                    'First aid kit registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            items = [
                item for item in items
                if item['is_in_warning_window']
                or (include_overdue and item['is_overdue'])]
            items.sort(key=lambda item: (
                date.fromisoformat(item['inspection_due_date']),
                item['kit_id']))
            page = items[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': _iso(moment),
                'evaluated_date': moment.date().isoformat(),
            }

    def rollups(self, tenant_id, *, at=None):
        """Return deterministic own-tenant site/type/status due rollups."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_first_aid_kits WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise FirstAidKitStorageError(
                    'First aid kit registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]

        by_status = {name: 0 for name in STATUSES}
        site_buckets = {}
        type_buckets = {}
        total_due = 0
        total_overdue = 0
        total_warning = 0
        for item in items:
            status = item['status']
            by_status[status] += 1
            if item['is_due']:
                total_due += 1
            if item['is_overdue']:
                total_overdue += 1
            if item['is_in_warning_window']:
                total_warning += 1
            for buckets, label_name, label in (
                    (site_buckets, 'site_label', item['site_label']),
                    (type_buckets, 'kit_type_label',
                     item['kit_type_label'])):
                bucket = buckets.get(label)
                if bucket is None:
                    bucket = {
                        label_name: label,
                        'total': 0,
                        'in_service': 0,
                        'quarantined': 0,
                        'retired': 0,
                        'due': 0,
                        'overdue': 0,
                    }
                    buckets[label] = bucket
                bucket['total'] += 1
                bucket[status] += 1
                if item['is_due']:
                    bucket['due'] += 1
                if item['is_overdue']:
                    bucket['overdue'] += 1

        def ordered(buckets, label_name):
            return [
                dict(bucket) for bucket in sorted(
                    buckets.values(),
                    key=lambda item: (item[label_name].casefold(),
                                      item[label_name]))
            ]

        return {
            'tenant_id': tenant_id,
            'evaluated_at': _iso(moment),
            'evaluated_date': moment.date().isoformat(),
            'total': len(items),
            'due': total_due,
            'overdue': total_overdue,
            'in_warning_window': total_warning,
            'by_status': by_status,
            'by_site': ordered(site_buckets, 'site_label'),
            'by_type': ordered(type_buckets, 'kit_type_label'),
        }

    site_type_status_rollups = rollups

    def list_events(self, tenant_id, *, kit_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only kit history."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if kit_id is not None:
            clauses.append('kit_id=?')
            params.append(_clean_kit_id(kit_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_first_aid_kit_events WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise FirstAidKitStorageError(
                    'First aid kit registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events


PilotFirstAidKitStore = PilotFirstAidKitRegistry
FirstAidKitRegistry = PilotFirstAidKitRegistry
FirstAidKitStore = PilotFirstAidKitRegistry

__all__ = [
    'KITS_TABLE',
    'EVENTS_TABLE',
    'KIT_ID_PREFIX',
    'KIT_ID_PATTERN',
    'STATUSES',
    'ACTIVE_STATUSES',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'RECORD_SOURCE',
    'MAX_WARNING_WINDOW_DAYS',
    'DEFAULT_MAX_KITS_PER_TENANT',
    'HARD_MAX_KITS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'FirstAidKitError',
    'FirstAidKitValidationError',
    'FirstAidKitSensitiveError',
    'FirstAidKitNotFoundError',
    'FirstAidKitConflictError',
    'FirstAidKitStateError',
    'FirstAidKitLimitError',
    'FirstAidKitStorageError',
    'PilotFirstAidKitRegistry',
    'PilotFirstAidKitStore',
    'FirstAidKitRegistry',
    'FirstAidKitStore',
]
