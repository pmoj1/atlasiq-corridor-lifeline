"""Tenant-scoped pilot integration health registry backend (A333, stdlib only).

Audit of related existing modules before this module (2026-12-21):
- ``pilot_webhook_delivery.py`` (A310) has an in-memory endpoint registry for
  signed webhook delivery (tenant-scoped HTTPS URLs plus in-memory HMAC
  secrets) and append-only delivery attempt rows; it has no persistent
  external-integration registry by name/type, no health-check result history,
  no staleness/degraded/down derivation and no consecutive-failure escalation
  flag. Its endpoint registry is delivery-only and not reused here.
- ``pilot_readiness_checks.py`` (A308) runs composable point-in-time local
  dependency probes with timeout isolation (``ok``/``degraded``/``failed``/
  ``timeout``); it stores nothing and evaluates no external integration
  endpoint history or staleness windows.
- ``pilot_diagnostics.py`` (A315) builds a redacted support snapshot, not a
  persistent integration registry; ``pilot_availability.py`` (A325) and
  ``pilot_error_budget.py`` (A328, A307) track tenant service availability/
  error budgets, not named external integration endpoints or check histories.
- ``pilot_incidents.py`` (A321) tracks incident state machines/timers;
  ``pilot_api_keys.py`` (A311) and ``pilot_invitations.py`` (A316) store hashed
  credentials/tokens, not endpoint health; ``pilot_config_changes.py`` (A329)
  is config-change approvals. No tenant integration-health registry capability
  existed, so this module adds ONE new standalone backend module + tests
  without editing ``mining_server.py``, ``scripts/atlasiq`` or any other lane's
  files.

Public contract:
- ``INTEGRATION_TYPES = ('http_api','webhook','smtp','sftp','database',
  'message_queue','object_storage','other')`` is the strict allowlist.
  ``HEALTH_STATUSES = ('unknown','ok','degraded','stale','down')`` and
  ``DEFAULT_STALE_AFTER_SECONDS=900``/``DEFAULT_DOWN_AFTER_FAILURES=3``/
  ``DEFAULT_ESCALATION_AFTER_FAILURES=3``.
- ``IntegrationHealthStore(path, *, now=None)`` stores endpoint registry rows
  and synthetic check results in private SQLite via ``prepare_private_sqlite``
  (0600 file / 0700 directory; ``:memory:`` supported; context manager;
  idempotent close; alias ``PilotIntegrationHealth``). Callers may use an
  isolated test path or the existing private ``pilot.sqlite3`` path for future
  wiring so existing backup sets include the two tables without a new database
  file. No credentials are stored or accepted: endpoint rows contain only
  name/type/optional HTTPS URL/thresholds/timestamps; any secret-like input is
  rejected with a static secret-free error, and check rows contain only
  success bool, optional finite non-negative latency and timestamps.
- ``register_endpoint(tenant_id, name, integration_type, *, endpoint_url=None,
  stale_after_seconds=..., down_after_failures=...,
  escalation_after_failures=..., registered_at=None)`` validates clean bounded
  tenant/name, strict integration-type allowlist, positive integer thresholds,
  optional HTTPS-only endpoint URL (no userinfo/password, query, fragment,
  control/whitespace or secret-like token/path patterns) and rejects any extra
  keyword fields (including attempts to pass credentials/secrets). Endpoint
  names are unique per tenant; the same name may exist independently under
  another tenant. ``get_endpoint`` returns own-tenant registry metadata or
  ``None`` for missing/foreign names; ``list_endpoints`` returns evaluated
  own-tenant endpoints with optional integration_type/status filters.
- ``record_check(tenant_id, name, success, *, check_id=None, checked_at=None,
  latency_ms=None)`` records one synthetic health-check result for an
  existing own-tenant endpoint with strict bool success, bounded optional
  finite non-negative latency, clean unique-per-tenant check id (auto ``chk_``
  ids) and timezone-aware timestamp from explicit ``checked_at`` or the
  injected store clock. Missing/foreign endpoints raise generic
  ``IntegrationHealthNotFound`` (``Endpoint not found``); duplicate check ids
  raise ``IntegrationHealthConflict`` with no partial write; extra keyword
  fields are rejected. ``get_check`` returns own-tenant check metadata or
  ``None`` for missing/foreign ids; paginated ``list_checks`` returns own-tenant
  results chronologically (foreign/missing endpoint name yields empty).
- ``evaluate_health(check_results, *, at, stale_after_seconds=...,
  down_after_failures=..., escalation_after_failures=...)`` is pure and
  deterministic: it sorts results chronologically (stable input order for equal
  timestamps), ignores results after ``at``, and returns status, freshness,
  age, last result/id/latency, total considered checks, consecutive failures,
  escalation flag/reason. Status derivation: no results at/before ``at`` ->
  ``unknown`` with ``stale=True``/``fresh=False``; consecutive failures >=
  ``down_after_failures`` with failing latest result -> ``down`` (even if old);
  otherwise age strictly greater than ``stale_after_seconds`` -> ``stale``;
  otherwise fresh failing latest result -> ``degraded``; otherwise ``ok``.
  ``escalation_flag`` is true when consecutive failures >=
  ``escalation_after_failures``; a successful result resets the consecutive
  failure count. ``healthy`` is true only for fresh ``ok``. Exact stale/down/
  escalation boundaries are deterministic using integer microseconds.
- ``evaluate_endpoint(tenant_id, name, *, at=None)`` reads own-tenant registry
  + checks and merges pure derived status with endpoint metadata;
  ``evaluate_all(tenant_id, *, at=None)`` returns sorted evaluated endpoints,
  per-status counts and escalation names; unknown tenant returns empty summary.
  All operations are tenant-scoped; foreign/missing reads are indistinguishable
  and no cross-tenant data or raw secret values appear in results or errors.
- No network, provider, deployment, email, background-thread or external call
  is performed by this module; callers inject synthetic check results. No
  pricing/commercial claims are made. Synthetic tests only. **NOT YET READY FOR
  PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from urllib.parse import urlsplit

from .tenant_auth import prepare_private_sqlite

INTEGRATION_TYPES = (
    'http_api', 'webhook', 'smtp', 'sftp', 'database', 'message_queue',
    'object_storage', 'other',
)
HEALTH_STATUSES = ('unknown', 'ok', 'degraded', 'stale', 'down')
DEFAULT_STALE_AFTER_SECONDS = 900
DEFAULT_DOWN_AFTER_FAILURES = 3
DEFAULT_ESCALATION_AFTER_FAILURES = 3
MAX_TENANT_ID_LENGTH = 200
MAX_NAME_LENGTH = 64
MAX_CHECK_ID_LENGTH = 128
MAX_URL_LENGTH = 2048
MAX_LIST_LIMIT = 500
DEFAULT_LIST_LIMIT = 100
MAX_LIST_OFFSET = 100000
MAX_THRESHOLD = 1_000_000_000
MAX_LATENCY_MS = 10 ** 12
REDACTED = '[REDACTED]'
_NAME_RE = re.compile(r'^[a-z][a-z0-9_.-]{0,63}$')
_CHECK_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_HOST_RE = re.compile(
    r'^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
    r'(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$')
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

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_integration_endpoints (
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    integration_type TEXT NOT NULL CHECK(integration_type IN (
        'http_api','webhook','smtp','sftp','database','message_queue',
        'object_storage','other')),
    endpoint_url TEXT,
    stale_after_seconds INTEGER NOT NULL CHECK(stale_after_seconds >= 1),
    down_after_failures INTEGER NOT NULL CHECK(down_after_failures >= 1),
    escalation_after_failures INTEGER NOT NULL CHECK(escalation_after_failures >= 1),
    registered_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, name)
);
CREATE INDEX IF NOT EXISTS idx_pilot_integration_endpoints_tenant
    ON pilot_integration_endpoints(tenant_id, name);
CREATE TABLE IF NOT EXISTS pilot_integration_health_checks (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    endpoint_name TEXT NOT NULL,
    check_id TEXT NOT NULL,
    success INTEGER NOT NULL CHECK(success IN (0, 1)),
    latency_ms REAL,
    checked_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    UNIQUE(tenant_id, check_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_integration_checks_tenant_endpoint
    ON pilot_integration_health_checks(
        tenant_id, endpoint_name, checked_at, seq);
"""


class IntegrationHealthError(ValueError):
    """Safe secret-free base error for integration health operations."""


class IntegrationHealthValidationError(IntegrationHealthError):
    """Invalid tenant/name/type/url/threshold/sample input."""


class IntegrationHealthSecretError(IntegrationHealthValidationError):
    """A secret-like value was supplied where only safe metadata is accepted."""


class IntegrationHealthConflict(IntegrationHealthError):
    """Duplicate endpoint name or check id within the caller tenant."""


class IntegrationHealthNotFound(IntegrationHealthError):
    """Own-tenant endpoint was not found (missing/foreign indistinguishable)."""


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise IntegrationHealthValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise IntegrationHealthValidationError('tenant_id is invalid')
    return tenant_id


def _clean_name(name):
    if not isinstance(name, str) or not name:
        raise IntegrationHealthValidationError('name is invalid')
    if len(name) > MAX_NAME_LENGTH or _NAME_RE.fullmatch(name) is None:
        raise IntegrationHealthValidationError('name is invalid')
    if _SECRET_TEXT.search(name):
        raise IntegrationHealthSecretError(
            'Secret-like value is not accepted')
    return name


def _clean_check_id(check_id):
    if (not isinstance(check_id, str) or not check_id
            or len(check_id) > MAX_CHECK_ID_LENGTH
            or _CHECK_ID_RE.fullmatch(check_id) is None):
        raise IntegrationHealthValidationError('check_id is invalid')
    if _SECRET_TEXT.search(check_id):
        raise IntegrationHealthSecretError(
            'Secret-like value is not accepted')
    return check_id


def _validate_integration_type(integration_type):
    if (not isinstance(integration_type, str)
            or integration_type not in INTEGRATION_TYPES):
        raise IntegrationHealthValidationError(
            'integration_type must be one of: ' + ', '.join(INTEGRATION_TYPES))
    return integration_type


def _validate_status(status):
    if not isinstance(status, str) or status not in HEALTH_STATUSES:
        raise IntegrationHealthValidationError(
            'status must be one of: ' + ', '.join(HEALTH_STATUSES))
    return status


def _validate_endpoint_url(endpoint_url):
    if endpoint_url is None:
        return None
    if not isinstance(endpoint_url, str):
        raise IntegrationHealthValidationError('endpoint_url is invalid')
    cleaned = endpoint_url.strip()
    if (not cleaned or len(cleaned) > MAX_URL_LENGTH
            or any(ord(char) <= 32 or ord(char) >= 127 for char in cleaned)):
        raise IntegrationHealthValidationError('endpoint_url is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise IntegrationHealthSecretError(
            'Secret-like value is not accepted')
    try:
        parsed = urlsplit(cleaned)
        port = parsed.port
    except ValueError:
        raise IntegrationHealthValidationError('endpoint_url is invalid') from None
    hostname = parsed.hostname or ''
    if (parsed.scheme != 'https'
            or not hostname
            or parsed.username is not None or parsed.password is not None
            or '@' in parsed.netloc
            or parsed.query or parsed.fragment or '#' in cleaned or '?' in cleaned
            or any(char in parsed.netloc for char in '\\%')
            or _HOST_RE.fullmatch(hostname) is None
            or port is not None and not 1 <= port <= 65535):
        raise IntegrationHealthValidationError('endpoint_url is invalid')
    return cleaned


def _validate_positive_int(value, label):
    if type(value) is not int or not 1 <= value <= MAX_THRESHOLD:
        raise IntegrationHealthValidationError(
            f'{label} must be a positive integer')
    return value


def _validate_latency(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise IntegrationHealthValidationError(
            'latency_ms must be a finite non-negative number or null')
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise IntegrationHealthValidationError(
            'latency_ms must be a finite non-negative number or null') from None
    if not math.isfinite(number) or number < 0 or number > MAX_LATENCY_MS:
        raise IntegrationHealthValidationError(
            'latency_ms must be a finite non-negative number or null')
    return value


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise IntegrationHealthValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise IntegrationHealthValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise IntegrationHealthValidationError(label) from None
    else:
        raise IntegrationHealthValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise IntegrationHealthValidationError(label) from None


def _resolve_clock(value, label='clock is invalid'):
    if callable(value):
        try:
            value = value()
        except Exception:
            raise IntegrationHealthError(label) from None
    try:
        return _coerce_instant(value, label)
    except IntegrationHealthValidationError:
        raise IntegrationHealthError(label) from None


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


def _age_microseconds(earlier, later):
    delta = later - earlier
    return ((delta.days * 86400 + delta.seconds) * 1_000_000
            + delta.microseconds)


def _json_number(value):
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _normalise_check_results(check_results):
    if isinstance(check_results, (str, bytes, Mapping)) or check_results is None:
        raise IntegrationHealthValidationError(
            'check_results must be an iterable of check mappings')
    try:
        items = list(check_results)
    except TypeError:
        raise IntegrationHealthValidationError(
            'check_results must be an iterable of check mappings') from None
    normalised = []
    for index, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise IntegrationHealthValidationError(
                'each check result must be an object')
        unknown = set(item) - {
            'success', 'checked_at', 'check_id', 'latency_ms', 'tenant_id'}
        if unknown:
            raise IntegrationHealthValidationError(
                'check result contains unknown fields')
        if 'tenant_id' in item and item['tenant_id'] is not None:
            raise IntegrationHealthValidationError(
                'check result contains unsupported tenant field')
        success = item.get('success')
        if type(success) is not bool:
            raise IntegrationHealthValidationError(
                'success must be a boolean')
        if 'checked_at' not in item:
            raise IntegrationHealthValidationError(
                'checked_at must be a timezone-aware timestamp')
        checked = _coerce_instant(
            item['checked_at'],
            'checked_at must be a timezone-aware timestamp')
        check_id = item.get('check_id')
        if check_id is not None:
            check_id = _clean_check_id(check_id)
        latency = _validate_latency(item.get('latency_ms'))
        normalised.append((checked, index, success, check_id, latency))
    normalised.sort(key=lambda row: (row[0], row[1]))
    return normalised


def evaluate_health(check_results, *, at, stale_after_seconds=(
        DEFAULT_STALE_AFTER_SECONDS), down_after_failures=(
        DEFAULT_DOWN_AFTER_FAILURES), escalation_after_failures=(
        DEFAULT_ESCALATION_AFTER_FAILURES)):
    """Pure deterministic staleness/degraded/down/escalation derivation."""
    if at is None:
        raise IntegrationHealthValidationError(
            'at must be a timezone-aware timestamp')
    instant = _coerce_instant(
        at, 'at must be a timezone-aware timestamp')
    stale_seconds = _validate_positive_int(
        stale_after_seconds, 'stale_after_seconds')
    down_failures = _validate_positive_int(
        down_after_failures, 'down_after_failures')
    escalation_failures = _validate_positive_int(
        escalation_after_failures, 'escalation_after_failures')
    normalised = _normalise_check_results(check_results)
    considered = [row for row in normalised if row[0] <= instant]
    if not considered:
        return {
            'status': 'unknown',
            'healthy': False,
            'fresh': False,
            'stale': True,
            'age_seconds': None,
            'last_checked_at': None,
            'last_result': None,
            'last_check_id': None,
            'last_latency_ms': None,
            'consecutive_failures': 0,
            'escalation_flag': False,
            'escalation_reason': None,
            'check_count': 0,
        }
    latest = considered[-1]
    latest_checked, _index, latest_success, latest_check_id, latest_latency = latest
    consecutive_failures = 0
    for row in reversed(considered):
        if row[2]:
            break
        consecutive_failures += 1
    age_us = _age_microseconds(latest_checked, instant)
    stale = age_us > stale_seconds * 1_000_000
    fresh = not stale
    if not latest_success and consecutive_failures >= down_failures:
        status = 'down'
    elif stale:
        status = 'stale'
    elif not latest_success:
        status = 'degraded'
    else:
        status = 'ok'
    escalation_flag = consecutive_failures >= escalation_failures
    age_seconds = float(Decimal(age_us) / Decimal(1_000_000))
    return {
        'status': status,
        'healthy': status == 'ok',
        'fresh': fresh,
        'stale': stale,
        'age_seconds': age_seconds,
        'last_checked_at': _iso(latest_checked),
        'last_result': 'success' if latest_success else 'failure',
        'last_check_id': latest_check_id,
        'last_latency_ms': latest_latency,
        'consecutive_failures': consecutive_failures,
        'escalation_flag': escalation_flag,
        'escalation_reason': (
            'consecutive_failures' if escalation_flag else None),
        'check_count': len(considered),
    }


class IntegrationHealthStore:
    """SQLite-backed tenant-scoped integration endpoint/check registry."""

    def __init__(self, path, *, now=None):
        if now is not None and not callable(now):
            raise IntegrationHealthValidationError('now must be callable')
        self._now = time.time if now is None else now
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if not self._memory:
            prepare_private_sqlite(self.path)
        self._lock = threading.RLock()
        self._closed = False
        self._db = sqlite3.connect(
            ':memory:' if self._memory else str(self.path),
            timeout=5, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute('PRAGMA busy_timeout=5000')
        with self._lock:
            self._db.executescript(_SCHEMA)
            self._db.commit()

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
            self._db.close()

    def _require_open(self):
        if self._closed:
            raise IntegrationHealthError('Integration health store is closed')

    def _clock_now(self):
        return _resolve_clock(self._now, 'Integration health clock is invalid')

    def _resolve_at(self, at):
        if at is None:
            return self._clock_now()
        return _coerce_instant(
            at, 'at must be a timezone-aware timestamp')

    @staticmethod
    def _endpoint_dict(row):
        return {
            'tenant_id': row['tenant_id'],
            'name': row['name'],
            'integration_type': row['integration_type'],
            'endpoint_url': row['endpoint_url'],
            'stale_after_seconds': int(row['stale_after_seconds']),
            'down_after_failures': int(row['down_after_failures']),
            'escalation_after_failures': int(row['escalation_after_failures']),
            'registered_at': row['registered_at'],
        }

    @staticmethod
    def _check_dict(row):
        return {
            'tenant_id': row['tenant_id'],
            'name': row['endpoint_name'],
            'check_id': row['check_id'],
            'success': bool(row['success']),
            'latency_ms': row['latency_ms'],
            'checked_at': row['checked_at'],
            'recorded_at': row['recorded_at'],
        }

    @staticmethod
    def _endpoint_row_for_eval(row):
        return {
            'tenant_id': row['tenant_id'],
            'name': row['name'],
            'integration_type': row['integration_type'],
            'endpoint_url': row['endpoint_url'],
            'stale_after_seconds': int(row['stale_after_seconds']),
            'down_after_failures': int(row['down_after_failures']),
            'escalation_after_failures': int(
                row['escalation_after_failures']),
        }

    def register_endpoint(self, tenant_id, name, integration_type, *,
                          endpoint_url=None,
                          stale_after_seconds=DEFAULT_STALE_AFTER_SECONDS,
                          down_after_failures=DEFAULT_DOWN_AFTER_FAILURES,
                          escalation_after_failures=(
                              DEFAULT_ESCALATION_AFTER_FAILURES),
                          registered_at=None, **extra):
        """Register one tenant-scoped external integration (safe metadata only)."""
        if extra:
            raise IntegrationHealthValidationError(
                'Endpoint contains unsupported fields; credentials are not '
                'accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        name = _clean_name(name)
        integration_type = _validate_integration_type(integration_type)
        endpoint_url = _validate_endpoint_url(endpoint_url)
        stale_after_seconds = _validate_positive_int(
            stale_after_seconds, 'stale_after_seconds')
        down_after_failures = _validate_positive_int(
            down_after_failures, 'down_after_failures')
        escalation_after_failures = _validate_positive_int(
            escalation_after_failures, 'escalation_after_failures')
        registered_instant = (self._clock_now() if registered_at is None
                              else _coerce_instant(
                                  registered_at,
                                  'registered_at must be a timezone-aware timestamp'))
        registered_iso = _iso(registered_instant)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    'SELECT 1 FROM pilot_integration_endpoints'
                    ' WHERE tenant_id=? AND name=?',
                    (tenant_id, name)).fetchone()
                if existing is not None:
                    self._db.rollback()
                    raise IntegrationHealthConflict('Endpoint already exists')
                self._db.execute(
                    'INSERT INTO pilot_integration_endpoints'
                    '(tenant_id, name, integration_type, endpoint_url,'
                    ' stale_after_seconds, down_after_failures,'
                    ' escalation_after_failures, registered_at)'
                    ' VALUES(?,?,?,?,?,?,?,?)',
                    (tenant_id, name, integration_type, endpoint_url,
                     stale_after_seconds, down_after_failures,
                     escalation_after_failures, registered_iso))
                self._db.commit()
            except IntegrationHealthConflict:
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return self.get_endpoint(tenant_id, name)

    def get_endpoint(self, tenant_id, name):
        """Return own-tenant endpoint metadata, or None for missing/foreign."""
        tenant_id = _clean_tenant_id(tenant_id)
        name = _clean_name(name)
        with self._lock:
            self._require_open()
            row = self._db.execute(
                'SELECT * FROM pilot_integration_endpoints'
                ' WHERE tenant_id=? AND name=?', (tenant_id, name)).fetchone()
        return self._endpoint_dict(row) if row is not None else None

    def record_check(self, tenant_id, name, success, *, check_id=None,
                     checked_at=None, latency_ms=None, **extra):
        """Record one synthetic health-check result for an own-tenant endpoint."""
        if extra:
            raise IntegrationHealthValidationError(
                'Health check contains unsupported fields')
        tenant_id = _clean_tenant_id(tenant_id)
        name = _clean_name(name)
        if type(success) is not bool:
            raise IntegrationHealthValidationError('success must be a boolean')
        if check_id is None:
            check_id = 'chk_' + secrets.token_hex(12)
        else:
            check_id = _clean_check_id(check_id)
        latency_ms = _validate_latency(latency_ms)
        now_value = self._clock_now()
        checked_instant = (now_value if checked_at is None else _coerce_instant(
            checked_at, 'checked_at must be a timezone-aware timestamp'))
        checked_iso = _iso(checked_instant)
        recorded_iso = _iso(now_value)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                endpoint = self._db.execute(
                    'SELECT 1 FROM pilot_integration_endpoints'
                    ' WHERE tenant_id=? AND name=?',
                    (tenant_id, name)).fetchone()
                if endpoint is None:
                    self._db.rollback()
                    raise IntegrationHealthNotFound('Endpoint not found')
                existing = self._db.execute(
                    'SELECT 1 FROM pilot_integration_health_checks'
                    ' WHERE tenant_id=? AND check_id=?',
                    (tenant_id, check_id)).fetchone()
                if existing is not None:
                    self._db.rollback()
                    raise IntegrationHealthConflict('Check already exists')
                self._db.execute(
                    'INSERT INTO pilot_integration_health_checks'
                    '(tenant_id, endpoint_name, check_id, success, latency_ms,'
                    ' checked_at, recorded_at) VALUES(?,?,?,?,?,?,?)',
                    (tenant_id, name, check_id, 1 if success else 0,
                     latency_ms, checked_iso, recorded_iso))
                self._db.commit()
            except (IntegrationHealthNotFound, IntegrationHealthConflict):
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return {
            'tenant_id': tenant_id,
            'name': name,
            'check_id': check_id,
            'success': success,
            'latency_ms': latency_ms,
            'checked_at': checked_iso,
            'recorded_at': recorded_iso,
        }

    record_health_check = record_check

    def get_check(self, tenant_id, check_id):
        """Return one own-tenant check result, or None for missing/foreign."""
        tenant_id = _clean_tenant_id(tenant_id)
        check_id = _clean_check_id(check_id)
        with self._lock:
            self._require_open()
            row = self._db.execute(
                'SELECT tenant_id, endpoint_name, check_id, success, latency_ms,'
                ' checked_at, recorded_at FROM pilot_integration_health_checks'
                ' WHERE tenant_id=? AND check_id=?',
                (tenant_id, check_id)).fetchone()
        return self._check_dict(row) if row is not None else None

    def list_checks(self, tenant_id, name, *, limit=DEFAULT_LIST_LIMIT,
                    offset=0):
        """Return own-tenant checks for one endpoint chronologically."""
        tenant_id = _clean_tenant_id(tenant_id)
        name = _clean_name(name)
        if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
            raise IntegrationHealthValidationError(
                f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
        if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
            raise IntegrationHealthValidationError(
                f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT tenant_id, endpoint_name, check_id, success, latency_ms,'
                ' checked_at, recorded_at FROM pilot_integration_health_checks'
                ' WHERE tenant_id=? AND endpoint_name=?'
                ' ORDER BY checked_at ASC, seq ASC LIMIT ? OFFSET ?',
                (tenant_id, name, limit, offset)).fetchall()
        return [self._check_dict(row) for row in rows]

    def _checks_for_evaluation_locked(self, tenant_id, name):
        rows = self._db.execute(
            'SELECT success, checked_at, check_id, latency_ms'
            ' FROM pilot_integration_health_checks'
            ' WHERE tenant_id=? AND endpoint_name=?'
            ' ORDER BY checked_at ASC, seq ASC',
            (tenant_id, name)).fetchall()
        return [{
            'success': bool(row['success']),
            'checked_at': row['checked_at'],
            'check_id': row['check_id'],
            'latency_ms': row['latency_ms'],
        } for row in rows]

    def evaluate_endpoint(self, tenant_id, name, *, at=None):
        """Evaluate one own-tenant endpoint at the supplied/injected instant."""
        tenant_id = _clean_tenant_id(tenant_id)
        name = _clean_name(name)
        instant = self._resolve_at(at)
        with self._lock:
            self._require_open()
            row = self._db.execute(
                'SELECT * FROM pilot_integration_endpoints'
                ' WHERE tenant_id=? AND name=?', (tenant_id, name)).fetchone()
            if row is None:
                raise IntegrationHealthNotFound('Endpoint not found')
            checks = self._checks_for_evaluation_locked(tenant_id, name)
        derived = evaluate_health(
            checks, at=instant,
            stale_after_seconds=int(row['stale_after_seconds']),
            down_after_failures=int(row['down_after_failures']),
            escalation_after_failures=int(
                row['escalation_after_failures']))
        result = self._endpoint_row_for_eval(row)
        result['evaluated_at'] = _iso(instant)
        result.update(derived)
        return result

    def list_endpoints(self, tenant_id, *, integration_type=None, status=None,
                       at=None):
        """Return own-tenant evaluated endpoints sorted by name, optionally filtered."""
        tenant_id = _clean_tenant_id(tenant_id)
        if integration_type is not None:
            integration_type = _validate_integration_type(integration_type)
        if status is not None:
            status = _validate_status(status)
        instant = self._resolve_at(at)
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT * FROM pilot_integration_endpoints WHERE tenant_id=?'
                ' ORDER BY name ASC', (tenant_id,)).fetchall()
            results = []
            for row in rows:
                if (integration_type is not None
                        and row['integration_type'] != integration_type):
                    continue
                checks = self._checks_for_evaluation_locked(
                    tenant_id, row['name'])
                derived = evaluate_health(
                    checks, at=instant,
                    stale_after_seconds=int(row['stale_after_seconds']),
                    down_after_failures=int(row['down_after_failures']),
                    escalation_after_failures=int(
                        row['escalation_after_failures']))
                if status is not None and derived['status'] != status:
                    continue
                result = self._endpoint_row_for_eval(row)
                result['evaluated_at'] = _iso(instant)
                result.update(derived)
                results.append(result)
        return results

    def evaluate_all(self, tenant_id, *, at=None):
        """Return evaluated own-tenant endpoint summary with counts/escalations."""
        tenant_id = _clean_tenant_id(tenant_id)
        instant = self._resolve_at(at)
        endpoints = self.list_endpoints(tenant_id, at=instant)
        status_counts = {status: 0 for status in HEALTH_STATUSES}
        escalations = []
        for item in endpoints:
            status_counts[item['status']] += 1
            if item['escalation_flag']:
                escalations.append(item['name'])
        return {
            'tenant_id': tenant_id,
            'evaluated_at': _iso(instant),
            'endpoints': endpoints,
            'count': len(endpoints),
            'status_counts': status_counts,
            'escalations': escalations,
        }


PilotIntegrationHealth = IntegrationHealthStore
