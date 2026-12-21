"""Tenant/site-scoped pilot fuel threshold alert policy backend (A345).

Audit of existing runway/fuel/alert code before this module (2026-12-21):
- ``fuel_ingestion.py`` validates fuel readings and computes deterministic
  ``runway()`` hours-to-reserve/hours-to-empty arithmetic; it has no tenant or
  site threshold policy, stateful alert evaluation, hysteresis, cooldown,
  escalation tiers or alert history.
- ``pilot_options.py`` builds deterministic runway-first options from one
  reading (delivery/top-up/burn options); it is decision-support arithmetic,
  not a threshold alert policy or stateful alert engine.
- ``pilot_usage_alerts.py`` (A320) is a pure, in-memory tenant usage-threshold
  planner over A307 usage counters/quota limits (api_calls/documents/exports)
  with warning/critical percentages, duplicate-active suppression and
  per-level cooldown. It has no persistence, no hours-of-fuel warning/critical
  bands, no warning deadband/hysteresis state, no escalation tiers and no
  audit history; usage alerts are a distinct domain and are not duplicated.
- ``pilot_data_quality.py`` (A319) evaluates synthetic reading completeness/
  freshness/range/anomaly; ``pilot_incidents.py`` (A321) stores incident state
  machines and acknowledgement/escalation timers; ``pilot_availability.py``
  (A325) and ``pilot_error_budget.py`` (A328) track service availability/error
  budgets; ``pilot_notification_prefs.py`` (A338) stores per-user channel/
  severity/quiet-hours preferences and dry-run eligibility; ``pilot_report_digest.py``
  (A322) plans digest sections; ``alerts.py`` drafts corridor email copy. None
  is a tenant/site fuel threshold alert rule registry or stateful evaluation
  engine.
- ``mining_server.py`` ``pilot_runway`` derives one site's latest runway with
  stale/future flags and options, and ``PilotStore`` stores/reads readings; no
  threshold rule policy, hysteresis/cooldown/tier alert state or alert history
  exists. No existing fuel-threshold alert policy capability was found, so
  this module adds ONE new standalone backend module + tests without editing
  ``mining_server.py``, ``scripts/atlasiq`` or any other lane's files.

Public contract (stdlib only; synthetic/local use):
- Constants: ``LEVELS=('ok','warning','critical')``,
  ``ALERT_LEVELS=('warning','critical')``,
  ``DEFAULT_HYSTERESIS_HOURS=1.0``, ``DEFAULT_COOLDOWN_SECONDS=900``,
  ``DEFAULT_ESCALATION_TIERS=3``, ``MAX_ESCALATION_TIERS=5``,
  ``DEFAULT_MAX_RULES_PER_TENANT=500``, ``HARD_MAX_RULES_PER_TENANT=1000``,
  ``HISTORY_ACTIONS=('rule_created','rule_updated','rule_deleted',
  'evaluation_ok','recovered','alert_emitted','alert_suppressed')``.
- ``PilotFuelThresholdStore(path, *, now=None, max_rules_per_tenant=500)``
  (alias ``FuelThresholdStore``) persists rules, per-rule runtime evaluation
  state and append-only history in private SQLite via ``prepare_private_sqlite``
  (0600 file / 0700 directory; ``:memory:`` supported; context manager;
  idempotent close; invalid/empty/directory/symlink paths rejected before
  touching parents; closed stores refuse operations). Callers may pass an
  isolated test path or the existing private ``pilot.sqlite3`` path for future
  wiring so existing backup sets include these tables without a new database
  file. Every operation is tenant-filtered; the same site id and rule
  configuration can exist independently under different tenants, and foreign/
  missing rules are indistinguishable (``None`` on get, generic not-found on
  mutations/evaluation).
- ``pilot_fuel_threshold_rules`` stores one rule per ``(tenant_id, site_id)``:
  ``warning_hours`` (finite positive), ``critical_hours`` (finite non-negative
  and strictly below warning), ``hysteresis_hours`` (finite non-negative
  warning/critical deadband), ``cooldown_seconds`` (integer 0..30 days),
  ``escalation_tiers`` (integer 1..5), bounded safe ``label``, monotonic
  ``revision`` and UTC ISO timestamps. No credential/secret/password/token
  columns exist; extra keyword fields are rejected with a fixed secret-free
  error.
- ``set_rule(tenant_id, site_id, warning_hours, critical_hours, *,
  hysteresis_hours=1.0, cooldown_seconds=900, escalation_tiers=3, label='',
  actor=None)`` creates or replaces the site rule transactionally. Creating a
  new rule checks ``max_rules_per_tenant`` (configurable 1..1000) and starts
  revision 1. Updating increments revision; an exact no-op returns the
  unchanged rule without clock call/history; changing any rule field appends a
  ``rule_updated`` snapshot with before/after rules, and changing any
  evaluation parameter (thresholds/hysteresis/cooldown/tiers) resets that
  rule's runtime state while a label-only update preserves runtime state.
  ``get_rule`` returns own metadata or None; ``list_rules`` returns own rules
  sorted by site id.
- ``delete_rule(tenant_id, site_id, *, actor=None)`` deletes only an own rule
  and its runtime state atomically, appends a ``rule_deleted`` snapshot, and
  returns the removed rule; missing/foreign ids raise generic
  ``FuelThresholdNotFoundError('Threshold rule not found')`` and never mutate.
- Runtime thresholds and hysteresis (pure Decimal comparisons over canonical
  JSON floats; exact boundaries deterministic):
    * ``raw_level`` is ``critical`` when ``hours <= critical_hours``,
      ``warning`` when ``critical_hours < hours <= warning_hours``, else ``ok``.
    * From ``ok`` active state the active level enters ``raw_level``
      immediately. From active ``warning``: hours ``<= critical_hours``
      escalates immediately to ``critical``; hours ``>= warning_hours +
      hysteresis_hours`` clears to ``ok``; values in between stay ``warning``
      (warning exit deadband). From active ``critical``: hours ``<=
      critical_hours`` stay ``critical``; hours ``>= critical_hours +
      hysteresis_hours`` fall to ``raw_level``; values in between stay
      ``critical`` (critical exit deadband). Severity increases are never
      delayed; exit deadbands prevent threshold flapping.
- ``evaluate(tenant_id, site_id, reading, *, at=None, actor=None)`` evaluates
  one synthetic runway reading deterministically against the own-tenant site
  rule and updates per-rule state + append-only history atomically. ``reading``
  may be a finite non-negative ``hours_to_reserve`` number or a mapping with
  required ``hours_to_reserve`` and optional safe fields ``reading_id``
  (bounded token), ``measured_at`` (timezone-aware, not after evaluation
  time), and ``tenant_id``/``site_id`` (must match the requested scope if
  supplied); unknown fields are rejected. ``at=None`` uses the injected store
  clock; explicit aware ``at`` overrides it. Evaluation time must be
  monotonically non-decreasing for a rule's runtime state. Rules are limited
  to allowlisted synthetic fields; invalid/secret-like values never echo raw
  input and never write state/history.
- Alert emission/cooldown/escalation tiers:
    * Active alerts (``warning``/``critical``) emit an alert record on entry
      from ``ok`` (``threshold_entered``), severity change
      (``severity_escalated`` warning->critical or ``severity_reduced``
      critical->warning), or a repeat once cooldown has elapsed
      (``repeat_alert``). State-change alerts emit immediately.
    * While the same alert level remains active, a repeat alert is suppressed
      with ``suppressed_reason='cooldown'`` when elapsed time since the last
      emitted alert is strictly less than ``cooldown_seconds``; at exact
      ``>= cooldown_seconds`` it emits. ``cooldown_seconds=0`` means repeats are
      eligible on each unchanged-level evaluation.
    * Escalation tiers count emitted alerts in one active episode: a new
      alert episode starts at tier 1; each subsequent emitted alert while an
      alert remains active increments by one up to ``escalation_tiers``
      (``tier_capped=True`` at the cap). Suppressed duplicates do not increment
      the tier; returning to ``ok`` resets tier to 0 (``recovered=True`` when
      leaving an alert). Emitted alerts include level/trigger/tier/thresholds/
      hours/reading safe metadata; suppressed records include the cooldown
      reason, last emission and deterministic next-repeat time. Evaluation
      results are dry-run alert plans: ``dry_run=True``,
      ``sending_performed=False`` and ``external_calls=0``; nothing is emailed,
      queued, webhooked or externally called.
- Runtime state ``get_state(tenant_id, site_id)`` returns own-tenant metadata
  (active level, tier, last alert/evaluation times/hours/reading id) or None;
  foreign/missing state ids are indistinguishable.
- Append-only ``pilot_fuel_threshold_history`` (SQLite UPDATE/DELETE triggers
  abort; rule identity/created_at/revision-decrease UPDATE trigger aborts)
  records rule snapshots and every evaluation outcome (quiet ok, recovered,
  emitted or cooldown-suppressed) with tenant/site/action/actor/at and bounded
  JSON safe detail. Secret-like labels/reading ids are rejected; secret-like
  actor text is stored as ``[REDACTED]``. ``list_history``/``list_audit``
  return only own-tenant rows chronologically with optional site/action
  filters and bounded pagination; malformed filters raise fixed errors.
- No network, email, webhook, provider, deployment, background-thread or
  external action is performed. Thresholds are configurable synthetic example
  policy inputs, not a customer commitment; no pricing/commercial claims exist.
  Synthetic tests only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

REPORT_FORMAT = 'atlasiq-pilot-fuel-threshold-evaluation'
REPORT_VERSION = 1
ALERT_KIND = 'fuel_threshold_alert'
RULES_TABLE = 'pilot_fuel_threshold_rules'
STATES_TABLE = 'pilot_fuel_threshold_states'
HISTORY_TABLE = 'pilot_fuel_threshold_history'
LEVELS = ('ok', 'warning', 'critical')
ALERT_LEVELS = ('warning', 'critical')
HISTORY_ACTIONS = (
    'rule_created', 'rule_updated', 'rule_deleted', 'evaluation_ok',
    'recovered', 'alert_emitted', 'alert_suppressed',
)
DEFAULT_HYSTERESIS_HOURS = 1.0
DEFAULT_COOLDOWN_SECONDS = 900
DEFAULT_ESCALATION_TIERS = 3
MAX_ESCALATION_TIERS = 5
DEFAULT_MAX_RULES_PER_TENANT = 500
HARD_MAX_RULES_PER_TENANT = 1000
MAX_TENANT_ID_LENGTH = 200
MAX_SITE_ID_LENGTH = 128
MAX_LABEL_LENGTH = 120
MAX_ACTOR_LENGTH = 254
MAX_READING_ID_LENGTH = 128
MAX_HOURS = 1_000_000_000.0
MAX_COOLDOWN_SECONDS = 30 * 24 * 3600
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
REDACTED = '[REDACTED]'
_MISSING = object()
_READING_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')')

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {RULES_TABLE} (
    tenant_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    warning_hours REAL NOT NULL CHECK(warning_hours > 0),
    critical_hours REAL NOT NULL CHECK(critical_hours >= 0),
    hysteresis_hours REAL NOT NULL CHECK(hysteresis_hours >= 0),
    cooldown_seconds INTEGER NOT NULL CHECK(cooldown_seconds >= 0),
    escalation_tiers INTEGER NOT NULL CHECK(escalation_tiers >= 1),
    label TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, site_id),
    CHECK(critical_hours < warning_hours)
);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_threshold_rules_tenant
    ON {RULES_TABLE}(tenant_id, site_id);
CREATE TABLE IF NOT EXISTS {STATES_TABLE} (
    tenant_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    active_level TEXT NOT NULL CHECK(active_level IN ('ok','warning','critical')),
    escalation_tier INTEGER NOT NULL CHECK(escalation_tier >= 0),
    last_alert_at TEXT,
    last_alert_level TEXT CHECK(
        last_alert_level IS NULL OR last_alert_level IN ('warning','critical')),
    last_evaluated_at TEXT NOT NULL,
    last_hours_to_reserve REAL NOT NULL CHECK(last_hours_to_reserve >= 0),
    last_reading_id TEXT,
    PRIMARY KEY(tenant_id, site_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_threshold_states_tenant
    ON {STATES_TABLE}(tenant_id, site_id);
CREATE TABLE IF NOT EXISTS {HISTORY_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'rule_created','rule_updated','rule_deleted','evaluation_ok',
        'recovered','alert_emitted','alert_suppressed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_threshold_history_tenant
    ON {HISTORY_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_threshold_rules_immutable
    BEFORE UPDATE ON {RULES_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.site_id IS NOT OLD.site_id
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision < OLD.revision
    BEGIN SELECT RAISE(ABORT, 'pilot_fuel_threshold_rules identity is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_threshold_history_no_update
    BEFORE UPDATE ON {HISTORY_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot_fuel_threshold_history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fuel_threshold_history_no_delete
    BEFORE DELETE ON {HISTORY_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot_fuel_threshold_history is append-only'); END;
"""


class FuelThresholdError(ValueError):
    """Safe secret-free base error for fuel threshold policy operations."""


class FuelThresholdValidationError(FuelThresholdError):
    """Invalid tenant/site/rule/threshold/reading/query input (no echo)."""


class FuelThresholdSecretError(FuelThresholdValidationError):
    """Label/reading id looks secret-bearing and is refused without echo."""


class FuelThresholdScopeError(FuelThresholdError):
    """Reading tenant/site scope does not match the requested tenant/site."""


class FuelThresholdNotFoundError(FuelThresholdError):
    """Generic own-tenant rule not-found error (foreign/missing alike)."""


class FuelThresholdLimitError(FuelThresholdError):
    """Tenant threshold-rule count limit reached."""


class FuelThresholdStorageError(FuelThresholdError):
    """Private SQLite storage unavailable/closed or corrupt safe state."""


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise FuelThresholdValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise FuelThresholdValidationError('tenant_id is invalid')
    return tenant_id


def _clean_site_id(site_id):
    if (not isinstance(site_id, str) or not site_id
            or len(site_id) > MAX_SITE_ID_LENGTH
            or site_id != site_id.strip()
            or any(ord(char) < 32 or ord(char) == 127
                   for char in site_id)):
        raise FuelThresholdValidationError('site_id is invalid')
    return site_id


def _clean_label(label):
    if label is None:
        return ''
    if not isinstance(label, str):
        raise FuelThresholdValidationError('label is invalid')
    cleaned = label.strip()
    if (len(cleaned) > MAX_LABEL_LENGTH
            or any(ord(char) < 32 or ord(char) == 127
                   for char in cleaned)):
        raise FuelThresholdValidationError('label is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise FuelThresholdSecretError(
            'label must not contain secret-like values')
    return cleaned


def _clean_reading_id(reading_id):
    if (not isinstance(reading_id, str)
            or _READING_ID_RE.fullmatch(reading_id) is None):
        raise FuelThresholdValidationError('reading_id is invalid')
    if _SECRET_TEXT.search(reading_id):
        raise FuelThresholdSecretError(
            'reading_id must not contain secret-like values')
    return reading_id


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise FuelThresholdValidationError('actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_LENGTH
            or any(ord(char) < 32 or ord(char) == 127
                   for char in cleaned)):
        raise FuelThresholdValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _validate_hours(value, label):
    message = f'{label} must be a finite non-negative number'
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FuelThresholdValidationError(message)
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise FuelThresholdValidationError(message) from None
    if (not math.isfinite(number) or number < 0
            or number > MAX_HOURS):
        raise FuelThresholdValidationError(message)
    return number


def _validate_cooldown(value):
    if (type(value) is not int or not 0 <= value <= MAX_COOLDOWN_SECONDS):
        raise FuelThresholdValidationError(
            'cooldown_seconds must be an integer from 0 to '
            f'{MAX_COOLDOWN_SECONDS}')
    return value


def _validate_tiers(value):
    if (type(value) is not int
            or not 1 <= value <= MAX_ESCALATION_TIERS):
        raise FuelThresholdValidationError(
            'escalation_tiers must be an integer from 1 to '
            f'{MAX_ESCALATION_TIERS}')
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise FuelThresholdValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise FuelThresholdValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise FuelThresholdValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise FuelThresholdValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise FuelThresholdValidationError(label) from None
    else:
        raise FuelThresholdValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise FuelThresholdValidationError(label) from None


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


def _stored_instant(value):
    try:
        return _coerce_instant(
            value, 'Fuel threshold storage unavailable')
    except FuelThresholdValidationError:
        raise FuelThresholdStorageError(
            'Fuel threshold storage unavailable') from None


def _json_number(value):
    number = float(value)
    if number == 0:
        return 0
    if number.is_integer():
        return int(number)
    return number


def _decimal(value):
    return Decimal(str(float(value)))


def _elapsed_microseconds(earlier, later):
    delta = later - earlier
    return ((delta.days * 86400 + delta.seconds) * 1_000_000
            + delta.microseconds)


def _parse_reading(reading):
    if isinstance(reading, Mapping):
        allowed = {
            'hours_to_reserve', 'reading_id', 'measured_at',
            'tenant_id', 'site_id',
        }
        if set(reading) - allowed:
            raise FuelThresholdValidationError(
                'Reading contains unknown fields')
        if 'hours_to_reserve' not in reading:
            raise FuelThresholdValidationError(
                'hours_to_reserve is required')
        hours = _validate_hours(
            reading['hours_to_reserve'], 'hours_to_reserve')
        raw_id = reading.get('reading_id')
        reading_id = (None if raw_id is None
                      else _clean_reading_id(raw_id))
        raw_measured = reading.get('measured_at')
        measured = (None if raw_measured is None else _coerce_instant(
            raw_measured, 'measured_at must be a timezone-aware timestamp'))
        # Optional scope fields are carried for comparison before evaluation.
        scoped_tenant = reading.get('tenant_id', _MISSING)
        scoped_site = reading.get('site_id', _MISSING)
        return hours, reading_id, measured, scoped_tenant, scoped_site
    if isinstance(reading, bool) or not isinstance(reading, (int, float)):
        raise FuelThresholdValidationError(
            'reading must be a finite non-negative hours_to_reserve number '
            'or object')
    return (_validate_hours(reading, 'hours_to_reserve'),
            None, None, _MISSING, _MISSING)


class PilotFuelThresholdStore:
    """Private SQLite-backed fuel threshold rules, runtime state and history."""

    def __init__(self, path, *, now=None,
                 max_rules_per_tenant=DEFAULT_MAX_RULES_PER_TENANT):
        if (type(max_rules_per_tenant) is not int
                or not 1 <= max_rules_per_tenant
                <= HARD_MAX_RULES_PER_TENANT):
            raise FuelThresholdValidationError(
                'max_rules_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_RULES_PER_TENANT}')
        if now is not None and not callable(now):
            raise FuelThresholdValidationError('now must be callable')
        self._now = time.time if now is None else now
        self.max_rules_per_tenant = max_rules_per_tenant
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self.path = Path(path)
            self._memory = str(path) == ':memory:'
            if not self._memory:
                if (not str(path) or self.path.is_symlink()
                        or self.path.is_dir()):
                    raise OSError('invalid private storage path')
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            with self._lock:
                self._db.executescript(_SCHEMA)
                self._db.commit()
        except (OSError, TypeError, ValueError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except sqlite3.Error:
                pass
            self._db = None
            self._closed = True
            raise FuelThresholdStorageError(
                'Fuel threshold storage unavailable') from None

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
            raise FuelThresholdStorageError(
                'Fuel threshold storage is closed')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _clock_now(self):
        try:
            raw = self._now()
        except Exception:
            raise FuelThresholdError(
                'Fuel threshold clock is invalid') from None
        try:
            return _coerce_instant(
                raw, 'Fuel threshold clock is invalid')
        except FuelThresholdValidationError:
            raise FuelThresholdError(
                'Fuel threshold clock is invalid') from None

    def _now_iso(self):
        return _iso(self._clock_now())

    @staticmethod
    def _public_rule(row):
        return {
            'tenant_id': row['tenant_id'],
            'site_id': row['site_id'],
            'warning_hours': _json_number(row['warning_hours']),
            'critical_hours': _json_number(row['critical_hours']),
            'hysteresis_hours': _json_number(row['hysteresis_hours']),
            'cooldown_seconds': int(row['cooldown_seconds']),
            'escalation_tiers': int(row['escalation_tiers']),
            'label': row['label'],
            'revision': int(row['revision']),
            'created_at': row['created_at'],
            'updated_at': row['updated_at'],
        }

    @staticmethod
    def _public_state(row):
        return {
            'tenant_id': row['tenant_id'],
            'site_id': row['site_id'],
            'active_level': row['active_level'],
            'escalation_tier': int(row['escalation_tier']),
            'last_alert_at': row['last_alert_at'],
            'last_alert_level': row['last_alert_level'],
            'last_evaluated_at': row['last_evaluated_at'],
            'last_hours_to_reserve': _json_number(
                row['last_hours_to_reserve']),
            'last_reading_id': row['last_reading_id'],
        }

    @staticmethod
    def _history_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise FuelThresholdStorageError(
                'Fuel threshold storage unavailable') from None
        if not isinstance(detail, dict):
            raise FuelThresholdStorageError(
                'Fuel threshold storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'site_id': row['site_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _fetch_rule_locked(self, tenant_id, site_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {RULES_TABLE}'
                ' WHERE tenant_id=? AND site_id=?',
                (tenant_id, site_id)).fetchone()
        except sqlite3.Error:
            raise FuelThresholdStorageError(
                'Fuel threshold storage unavailable') from None

    def _fetch_state_locked(self, tenant_id, site_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {STATES_TABLE}'
                ' WHERE tenant_id=? AND site_id=?',
                (tenant_id, site_id)).fetchone()
        except sqlite3.Error:
            raise FuelThresholdStorageError(
                'Fuel threshold storage unavailable') from None

    def _append_history_locked(self, tenant_id, site_id, action, actor, at,
                               detail):
        try:
            encoded = json.dumps(
                detail, sort_keys=True, separators=(',', ':'),
                allow_nan=False)
        except (TypeError, ValueError):
            raise FuelThresholdStorageError(
                'Fuel threshold storage unavailable') from None
        self._db.execute(
            f'INSERT INTO {HISTORY_TABLE}'
            '(tenant_id, site_id, action, actor, at, detail)'
            ' VALUES(?,?,?,?,?,?)',
            (tenant_id, site_id, action, actor, at, encoded))

    def set_rule(self, tenant_id, site_id, warning_hours, critical_hours,
                 *, hysteresis_hours=DEFAULT_HYSTERESIS_HOURS,
                 cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
                 escalation_tiers=DEFAULT_ESCALATION_TIERS, label='',
                 actor=None, **extra):
        """Create or update one tenant/site warning/critical threshold rule."""
        if extra:
            raise FuelThresholdValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        warning = _validate_hours(warning_hours, 'warning_hours')
        critical = _validate_hours(critical_hours, 'critical_hours')
        if warning <= critical:
            raise FuelThresholdValidationError(
                'warning_hours must be greater than critical_hours')
        hysteresis = _validate_hours(
            hysteresis_hours, 'hysteresis_hours')
        cooldown = _validate_cooldown(cooldown_seconds)
        tiers = _validate_tiers(escalation_tiers)
        label = _clean_label(label)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._fetch_rule_locked(tenant_id, site_id)
                if existing is None:
                    count_row = self._db.execute(
                        f'SELECT COUNT(*) FROM {RULES_TABLE}'
                        ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                    if int(count_row[0]) >= self.max_rules_per_tenant:
                        self._rollback_quietly()
                        raise FuelThresholdLimitError(
                            'Threshold rule limit reached')
                    at = self._now_iso()
                    self._db.execute(
                        f'INSERT INTO {RULES_TABLE}'
                        '(tenant_id, site_id, warning_hours, critical_hours,'
                        ' hysteresis_hours, cooldown_seconds, escalation_tiers,'
                        ' label, revision, created_at, updated_at)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                        (tenant_id, site_id, warning, critical, hysteresis,
                         cooldown, tiers, label, 1, at, at))
                    new_rule = {
                        'tenant_id': tenant_id,
                        'site_id': site_id,
                        'warning_hours': _json_number(warning),
                        'critical_hours': _json_number(critical),
                        'hysteresis_hours': _json_number(hysteresis),
                        'cooldown_seconds': cooldown,
                        'escalation_tiers': tiers,
                        'label': label,
                        'revision': 1,
                        'created_at': at,
                        'updated_at': at,
                    }
                    self._append_history_locked(
                        tenant_id, site_id, 'rule_created', actor, at,
                        {'rule': new_rule, 'previous_rule': None,
                         'evaluation_state_reset': False})
                    self._db.commit()
                else:
                    old_rule = self._public_rule(existing)
                    unchanged = (
                        float(existing['warning_hours']) == warning
                        and float(existing['critical_hours']) == critical
                        and float(existing['hysteresis_hours']) == hysteresis
                        and int(existing['cooldown_seconds']) == cooldown
                        and int(existing['escalation_tiers']) == tiers
                        and existing['label'] == label)
                    if unchanged:
                        self._rollback_quietly()
                        return old_rule
                    at = self._now_iso()
                    evaluation_reset = (
                        float(existing['warning_hours']) != warning
                        or float(existing['critical_hours']) != critical
                        or float(existing['hysteresis_hours']) != hysteresis
                        or int(existing['cooldown_seconds']) != cooldown
                        or int(existing['escalation_tiers']) != tiers)
                    revision = int(existing['revision']) + 1
                    self._db.execute(
                        f'UPDATE {RULES_TABLE}'
                        ' SET warning_hours=?, critical_hours=?,'
                        ' hysteresis_hours=?, cooldown_seconds=?,'
                        ' escalation_tiers=?, label=?, revision=?,'
                        ' updated_at=?'
                        ' WHERE tenant_id=? AND site_id=?',
                        (warning, critical, hysteresis, cooldown, tiers,
                         label, revision, at, tenant_id, site_id))
                    if evaluation_reset:
                        self._db.execute(
                            f'DELETE FROM {STATES_TABLE}'
                            ' WHERE tenant_id=? AND site_id=?',
                            (tenant_id, site_id))
                    new_rule = {
                        **old_rule,
                        'warning_hours': _json_number(warning),
                        'critical_hours': _json_number(critical),
                        'hysteresis_hours': _json_number(hysteresis),
                        'cooldown_seconds': cooldown,
                        'escalation_tiers': tiers,
                        'label': label,
                        'revision': revision,
                        'updated_at': at,
                    }
                    self._append_history_locked(
                        tenant_id, site_id, 'rule_updated', actor, at,
                        {'rule': new_rule, 'previous_rule': old_rule,
                         'evaluation_state_reset': evaluation_reset})
                    self._db.commit()
            except FuelThresholdError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise FuelThresholdStorageError(
                    'Fuel threshold storage unavailable') from None
        return new_rule

    def get_rule(self, tenant_id, site_id):
        """Return own-tenant rule metadata or None for missing/foreign ids."""
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        with self._lock:
            self._require_open()
            row = self._fetch_rule_locked(tenant_id, site_id)
            return None if row is None else self._public_rule(row)

    def list_rules(self, tenant_id):
        """List own-tenant threshold rules sorted by site id."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {RULES_TABLE} WHERE tenant_id=?'
                    ' ORDER BY site_id ASC',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise FuelThresholdStorageError(
                    'Fuel threshold storage unavailable') from None
        return [self._public_rule(row) for row in rows]

    def delete_rule(self, tenant_id, site_id, *, actor=None, **extra):
        """Delete one own-tenant rule/state and append a deleted snapshot."""
        if extra:
            raise FuelThresholdValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_rule_locked(tenant_id, site_id)
                if row is None:
                    self._rollback_quietly()
                    raise FuelThresholdNotFoundError(
                        'Threshold rule not found')
                old_rule = self._public_rule(row)
                at = self._now_iso()
                self._db.execute(
                    f'DELETE FROM {STATES_TABLE}'
                    ' WHERE tenant_id=? AND site_id=?',
                    (tenant_id, site_id))
                self._db.execute(
                    f'DELETE FROM {RULES_TABLE}'
                    ' WHERE tenant_id=? AND site_id=?',
                    (tenant_id, site_id))
                self._append_history_locked(
                    tenant_id, site_id, 'rule_deleted', actor, at,
                    {'rule': old_rule, 'previous_rule': None,
                     'evaluation_state_reset': True})
                self._db.commit()
            except FuelThresholdError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise FuelThresholdStorageError(
                    'Fuel threshold storage unavailable') from None
            return old_rule

    def get_state(self, tenant_id, site_id):
        """Return own-tenant runtime alert state or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        with self._lock:
            self._require_open()
            row = self._fetch_state_locked(tenant_id, site_id)
            return None if row is None else self._public_state(row)

    def evaluate(self, tenant_id, site_id, reading, *, at=None, actor=None,
                 **extra):
        """Deterministically evaluate one synthetic runway reading (dry-run)."""
        if extra:
            raise FuelThresholdValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        actor = _clean_actor(actor)
        (hours, reading_id, measured, scoped_tenant,
         scoped_site) = _parse_reading(reading)
        if scoped_tenant is not _MISSING and (
                not isinstance(scoped_tenant, str)
                or scoped_tenant != tenant_id):
            raise FuelThresholdScopeError(
                'Reading does not match requested tenant/site')
        if scoped_site is not _MISSING and (
                not isinstance(scoped_site, str)
                or scoped_site != site_id):
            raise FuelThresholdScopeError(
                'Reading does not match requested tenant/site')
        explicit_instant = None if at is None else _coerce_instant(
            at, 'at must be a timezone-aware timestamp')
        with self._lock:
            self._require_open()
            try:
                instant = (self._clock_now() if explicit_instant is None
                           else explicit_instant)
                if measured is not None and measured > instant:
                    raise FuelThresholdValidationError(
                        'measured_at must not be after evaluation time')
                at_iso = _iso(instant)
                measured_iso = (None if measured is None
                                else _iso(measured))
                self._db.execute('BEGIN IMMEDIATE')
                rule_row = self._fetch_rule_locked(tenant_id, site_id)
                if rule_row is None:
                    self._rollback_quietly()
                    raise FuelThresholdNotFoundError(
                        'Threshold rule not found')
                state_row = self._fetch_state_locked(tenant_id, site_id)
                if state_row is not None:
                    previous_evaluated = _stored_instant(
                        state_row['last_evaluated_at'])
                    if instant < previous_evaluated:
                        self._rollback_quietly()
                        raise FuelThresholdValidationError(
                            'evaluated_at must not precede the last '
                            'evaluation')
                warning = float(rule_row['warning_hours'])
                critical = float(rule_row['critical_hours'])
                hysteresis = float(rule_row['hysteresis_hours'])
                cooldown_seconds = int(rule_row['cooldown_seconds'])
                max_tiers = int(rule_row['escalation_tiers'])
                revision = int(rule_row['revision'])
                hours_dec = _decimal(hours)
                warning_dec = _decimal(warning)
                critical_dec = _decimal(critical)
                hysteresis_dec = _decimal(hysteresis)
                if hours_dec <= critical_dec:
                    raw_level = 'critical'
                elif hours_dec <= warning_dec:
                    raw_level = 'warning'
                else:
                    raw_level = 'ok'
                previous_level = (state_row['active_level']
                                  if state_row is not None else 'ok')
                previous_tier = (int(state_row['escalation_tier'])
                                 if state_row is not None else 0)
                last_alert_at = (state_row['last_alert_at']
                                 if state_row is not None else None)
                last_alert_level = (state_row['last_alert_level']
                                    if state_row is not None else None)
                last_alert_instant = (
                    None if last_alert_at is None
                    else _stored_instant(last_alert_at))
                if previous_level == 'ok':
                    active_level = raw_level
                elif previous_level == 'warning':
                    if hours_dec <= critical_dec:
                        active_level = 'critical'
                    elif hours_dec >= warning_dec + hysteresis_dec:
                        active_level = 'ok'
                    else:
                        active_level = 'warning'
                else:  # previous_level == 'critical'
                    if hours_dec <= critical_dec:
                        active_level = 'critical'
                    elif hours_dec >= critical_dec + hysteresis_dec:
                        active_level = raw_level
                    else:
                        active_level = 'critical'
                thresholds = {
                    'warning_hours': _json_number(warning),
                    'critical_hours': _json_number(critical),
                    'hysteresis_hours': _json_number(hysteresis),
                    'cooldown_seconds': cooldown_seconds,
                    'escalation_tiers': max_tiers,
                }
                alerts = []
                suppressed = []
                trigger = None
                suppressed_reason = None
                next_repeat_at = None
                new_tier = 0
                new_last_alert_at = last_alert_at
                new_last_alert_level = last_alert_level
                if active_level == 'ok':
                    event_action = (
                        'recovered'
                        if previous_level in ALERT_LEVELS
                        else 'evaluation_ok')
                else:
                    same_active_alert = (
                        previous_level == active_level
                        and previous_level in ALERT_LEVELS)
                    emit = True
                    if not same_active_alert:
                        if previous_level == 'ok':
                            new_tier = 1
                            trigger = 'threshold_entered'
                        else:
                            new_tier = (
                                min(previous_tier + 1, max_tiers)
                                if previous_tier > 0 else 1)
                            trigger = (
                                'severity_escalated'
                                if active_level == 'critical'
                                else 'severity_reduced')
                    else:
                        trigger = 'repeat_alert'
                        if (cooldown_seconds > 0
                                and last_alert_instant is not None):
                            elapsed_us = _elapsed_microseconds(
                                last_alert_instant, instant)
                            if elapsed_us < cooldown_seconds * 1_000_000:
                                emit = False
                            else:
                                emit = True
                        else:
                            emit = True
                        if emit:
                            new_tier = min(
                                previous_tier + 1, max_tiers)
                        else:
                            new_tier = previous_tier
                    if emit:
                        try:
                            next_repeat_at = _iso(
                                instant + timedelta(
                                    seconds=cooldown_seconds))
                        except OverflowError:
                            raise FuelThresholdValidationError(
                                'evaluated_at is out of range') from None
                        alert_record = {
                            'kind': ALERT_KIND,
                            'tenant_id': tenant_id,
                            'site_id': site_id,
                            'level': active_level,
                            'trigger': trigger,
                            'hours_to_reserve': _json_number(hours),
                            'raw_level': raw_level,
                            'hysteresis_applied': raw_level != active_level,
                            'escalation_tier': new_tier,
                            'max_escalation_tiers': max_tiers,
                            'rule_revision': revision,
                            'reading_id': reading_id,
                            'measured_at': measured_iso,
                            'emitted_at': at_iso,
                            'next_repeat_at': next_repeat_at,
                            'dry_run': True,
                            'sending_performed': False,
                            'external_calls': 0,
                        }
                        alerts.append(alert_record)
                        new_last_alert_at = at_iso
                        new_last_alert_level = active_level
                        event_action = 'alert_emitted'
                    else:
                        try:
                            next_repeat_at = _iso(
                                last_alert_instant + timedelta(
                                    seconds=cooldown_seconds))
                        except (OverflowError, TypeError):
                            raise FuelThresholdStorageError(
                                'Fuel threshold storage unavailable') from None
                        suppressed_reason = 'cooldown'
                        suppressed_record = {
                            'kind': ALERT_KIND,
                            'tenant_id': tenant_id,
                            'site_id': site_id,
                            'level': active_level,
                            'trigger': trigger,
                            'hours_to_reserve': _json_number(hours),
                            'raw_level': raw_level,
                            'hysteresis_applied': raw_level != active_level,
                            'escalation_tier': new_tier,
                            'max_escalation_tiers': max_tiers,
                            'rule_revision': revision,
                            'reading_id': reading_id,
                            'measured_at': measured_iso,
                            'suppressed_at': at_iso,
                            'suppressed_reason': suppressed_reason,
                            'last_emitted_at': last_alert_at,
                            'next_repeat_at': next_repeat_at,
                            'dry_run': True,
                            'sending_performed': False,
                            'external_calls': 0,
                        }
                        suppressed.append(suppressed_record)
                        event_action = 'alert_suppressed'
                self._db.execute(
                    f'INSERT INTO {STATES_TABLE}'
                    '(tenant_id, site_id, active_level, escalation_tier,'
                    ' last_alert_at, last_alert_level, last_evaluated_at,'
                    ' last_hours_to_reserve, last_reading_id)'
                    ' VALUES(?,?,?,?,?,?,?,?,?)'
                    ' ON CONFLICT(tenant_id, site_id) DO UPDATE SET'
                    ' active_level=excluded.active_level,'
                    ' escalation_tier=excluded.escalation_tier,'
                    ' last_alert_at=excluded.last_alert_at,'
                    ' last_alert_level=excluded.last_alert_level,'
                    ' last_evaluated_at=excluded.last_evaluated_at,'
                    ' last_hours_to_reserve=excluded.last_hours_to_reserve,'
                    ' last_reading_id=excluded.last_reading_id',
                    (tenant_id, site_id, active_level, new_tier,
                     new_last_alert_at, new_last_alert_level, at_iso,
                     hours, reading_id))
                detail = {
                    'reading_id': reading_id,
                    'measured_at': measured_iso,
                    'hours_to_reserve': _json_number(hours),
                    'raw_level': raw_level,
                    'previous_active_level': previous_level,
                    'active_level': active_level,
                    'hysteresis_applied': raw_level != active_level,
                    'escalation_tier': new_tier,
                    'max_escalation_tiers': max_tiers,
                    'rule_revision': revision,
                    'thresholds': thresholds,
                    'trigger': trigger,
                    'suppressed_reason': suppressed_reason,
                    'next_repeat_at': next_repeat_at,
                }
                self._append_history_locked(
                    tenant_id, site_id, event_action, actor, at_iso, detail)
                self._db.commit()
            except FuelThresholdError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise FuelThresholdStorageError(
                    'Fuel threshold storage unavailable') from None
            cooldown_until = (
                next_repeat_at if active_level in ALERT_LEVELS else None)
            return {
                'format': REPORT_FORMAT,
                'version': REPORT_VERSION,
                'kind': ALERT_KIND,
                'tenant_id': tenant_id,
                'site_id': site_id,
                'rule_revision': revision,
                'evaluated_at': at_iso,
                'hours_to_reserve': _json_number(hours),
                'reading_id': reading_id,
                'measured_at': measured_iso,
                'thresholds': thresholds,
                'raw_level': raw_level,
                'previous_level': previous_level,
                'active_level': active_level,
                'hysteresis_applied': raw_level != active_level,
                'state_changed': previous_level != active_level,
                'recovered': (
                    previous_level in ALERT_LEVELS
                    and active_level == 'ok'),
                'escalation_tier': new_tier,
                'max_escalation_tiers': max_tiers,
                'tier_capped': (
                    active_level in ALERT_LEVELS
                    and new_tier >= max_tiers),
                'trigger': trigger,
                'last_alert_at': new_last_alert_at,
                'last_alert_level': new_last_alert_level,
                'cooldown_until': cooldown_until,
                'alert_emitted': bool(alerts),
                'suppressed_reason': suppressed_reason,
                'alerts': alerts,
                'suppressed': suppressed,
                'dry_run': True,
                'sending_performed': False,
                'external_calls': 0,
            }

    def list_history(self, tenant_id, site_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant append-only threshold history chronologically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if site_id is not None:
            site_id = _clean_site_id(site_id)
        if action is not None and action not in HISTORY_ACTIONS:
            raise FuelThresholdValidationError(
                'action must be one of: ' + ', '.join(HISTORY_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        query = f'SELECT * FROM {HISTORY_TABLE} WHERE tenant_id=?'
        params = [tenant_id]
        if site_id is not None:
            query += ' AND site_id=?'
            params.append(site_id)
        if action is not None:
            query += ' AND action=?'
            params.append(action)
        query += ' ORDER BY event_id ASC LIMIT ? OFFSET ?'
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    query, tuple(params)).fetchall()
            except sqlite3.Error:
                raise FuelThresholdStorageError(
                    'Fuel threshold storage unavailable') from None
            return [self._history_record(row) for row in rows]

    def list_audit(self, tenant_id, site_id=None, *, action=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """Alias for ``list_history`` (chronological own-tenant history)."""
        return self.list_history(
            tenant_id, site_id, action=action, limit=limit, offset=offset)


FuelThresholdStore = PilotFuelThresholdStore
PilotFuelThresholdPolicy = PilotFuelThresholdStore
