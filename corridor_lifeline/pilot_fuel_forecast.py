"""Tenant/site pilot fuel-consumption forecast backend (A353, stdlib only).

Audit of existing runway/data-quality code before this module (2026-12-21):
- ``fuel_ingestion.py`` owns the existing runway calculation: ``runway``
  computes deterministic hours to reserve/empty from one reading snapshot
  (fuel level, burn_lph, reserve, capacity, timestamp and optional confirmed
  delivery), with explicit unknown results for invalid/missing data and the
  existing capacity/reserve/confirmed-delivery rules. It has no daily usage
  series, trailing average, weekday factors, variance band or multi-day
  consumption forecast.
- ``pilot_data_quality.py`` (A319) is a read-only tenant data-quality report
  for supplied reading records (completeness/freshness/range/duplicate checks);
  it does not store daily usage or forecast consumption.
- ``pilot_options.py`` (A68) builds single-reading deterministic runway-first
  options (do nothing, bring delivery forward, top-up, burn curtailment,
  combined) and has no statistical/daily-series consumption forecast.
- ``pilot_data.py`` stores tenant reading snapshots (manual/CSV) and audit
  rows only; no daily usage series/forecast table exists. ``pilot_delivery_
  confirmations.py`` (A347) stores expected vs confirmed delivery records, not
  daily consumption history. Conceptual forecast mentions in
  ``docs/AtlasIQ_Master_Autonomous_Workflow_Engine.md`` are not implemented
  code; that document also says not to invent statistical confidence intervals,
  so this module returns an explicit descriptive variance band, not a
  calibrated probability/confidence claim.
No general tenant/site daily usage forecast capability was found, so A353 adds
ONE new standalone stdlib module + tests without editing ``fuel_ingestion.py``,
``pilot_data_quality.py``, ``pilot_options.py``, ``pilot_data.py``,
``mining_server.py``, ``scripts/atlasiq`` or any other lane's files.

Composition with existing runway logic (no duplicated runway arithmetic):
- ``runway_days_projection`` is derived by calling existing
  ``fuel_ingestion.runway`` on a copy of the supplied current reading with
  ``burn_lph`` set to ``forecast_daily_litres_per_day / 24`` and dividing the
  returned ``hours_to_reserve`` by 24. Existing reserve/capacity/confirmed-
  delivery/unknown rules remain owned by ``fuel_ingestion.runway``; this module
  never reimplements ``(fuel_level - reserve) / burn`` and never invents a
  numeric projection when the reading or forecast is unavailable.
- The current reading is supplied explicitly by the caller/read-only service
  wrapper (it is never read from or written to ``PilotStore`` here). If it
  contains ``tenant_id``/``site_id`` fields they must match the requested
  tenant/site; mismatches raise a fixed scope error without echoing values.
- Registered daily usage is synthetic/operator-supplied historical input. No
  missing date is filled with zero, interpolated, interpolated from readings or
  otherwise invented: a complete trailing calendar window of explicit usage
  records is required, otherwise ``status='insufficient_data'`` with all
  numeric forecast/band/runway fields ``None`` and ``missing_dates`` listed.

Public contract:
- ``PilotFuelForecastStore(path, *, now=None)`` stores explicit daily usage in
  private SQLite via ``prepare_private_sqlite`` (0600 file / 0700 dir;
  ``:memory:`` supported) so callers can pass the existing ``pilot.sqlite3``
  path. Table ``pilot_fuel_usage_daily`` is keyed
  ``(tenant_id, site_id, usage_date)`` with ``litres``, ``recorded_at`` and
  ``recorded_by``. Every operation requires clean ``tenant_id``/``site_id``
  and filters by them; missing/foreign records are indistinguishable.
- ``record_daily_usage(tenant_id, site_id, usage_date, litres, *, actor=None,
  at=None)`` validates a bounded secret-free site/actor, canonical UTC date
  ``YYYY-MM-DD`` (a ``datetime.date`` or string; not a future date relative to
  the injected clock/explicit aware ``at``), finite zero-or-more litres (max
  ``MAX_LITRES``), records one explicit daily usage row and returns
  ``{'tenant_id','site_id','usage_date','litres','recorded_at','recorded_by'}``.
  Duplicate own-tenant/site/date raises ``ForecastConflict('Usage record
  already exists for this date')`` with no overwrite; the same date/site in
  another tenant is independent.
- ``get_daily_usage(tenant_id, site_id, usage_date)`` returns own-tenant record
  or ``None``; ``list_daily_usage(tenant_id, site_id, *, start_date=None,
  end_date=None, limit=500, offset=0)`` returns own-tenant explicit records in
  chronological ``usage_date ASC`` order with optional inclusive date bounds
  and clamped bounded pagination.
- ``forecast_site(tenant_id, site_id, *, current_reading=None,
  trailing_days=14, minimum_days=7, horizon_days=7, at=None)`` is read-only and
  deterministic from the injected clock (or explicit aware ``at``) and stored
  explicit rows. ``trailing_days`` is an integer 7..90 (default 14),
  ``minimum_days`` an integer 1..``trailing_days`` (default 7) and
  ``horizon_days`` an integer 1..30 (default 7). The trailing window is the
  complete UTC calendar window ending at the UTC date of the evaluation
  instant, inclusive, of length ``trailing_days``. Only explicit rows in that
  window are used; no missing date is imputed or zero-filled. Status/reason:
  no rows in window -> ``status='insufficient_data', reason=
  'no_usage_records_in_window'``; fewer than ``minimum_days`` explicit rows ->
  ``'insufficient_days'``; missing window calendar dates ->
  ``'missing_calendar_days'``; otherwise status ``'ok'`` (complete trailing
  window, ``window_complete=True``). Insufficient results list explicit
  observed records and ``missing_dates`` only, with all numeric forecast/band/
  runway fields ``None`` and empty factor/horizon lists.
- For status ``'ok'``: ``trailing_average_litres_per_day`` is the arithmetic
  mean of explicit trailing daily litres; sample variance uses ``n-1`` and
  ``std_dev_litres_per_day`` is its square root. ``weekday_factors`` is a
  Monday=0..Sunday=6 ordered list with per-weekday sample count, average,
  factor (weekday average / trailing average, or ``1.0`` when trailing average
  is zero) and fixed names. ``horizon_forecast`` is the next ``horizon_days``
  UTC dates starting the day after ``as_of_date``, each with weekday, factor
  and rounded ``forecast_litres_per_day = weekday_factor * trailing_average``;
  ``forecast_daily_litres_per_day`` is the rounded mean across the horizon.
  ``confidence_band`` is a descriptive one-sample-standard-deviation band
  around the forecast daily mean clamped at zero (``method=
  'one_sample_standard_deviation_band_descriptive'``), explicitly labelled
  not a calibrated confidence interval/guarantee. Values are rounded to two
  decimal places for display; weekday factors six.
- ``runway_days_projection`` composes ``fuel_ingestion.runway`` with the
  returned rounded forecast daily mean converted to hourly burn; when
  ``current_reading`` is omitted/unavailable, forecast demand is zero, or
  ``runway`` returns unknown, projection fields are ``None`` with a fixed
  ``runway_unknown_reason``. ``runway_days_lower`` projects the upper band
  (higher consumption -> fewer days); ``runway_days_upper`` projects the lower
  band when strictly positive, otherwise is ``None`` with
  ``runway_band_unknown_reason='zero_lower_band_consumption'``; existing
  confirmed-delivery/reserve/capacity rules in ``runway`` apply unchanged.
- Clear fixed secret-free errors never echo secret-like values; timestamps
  are UTC microsecond ISO strings; all reads/forecasts are side-effect free
  (no writes/audit/notifications/email/network/provider calls/package installs).
  Synthetic tests/temp SQLite/in-memory only. **NOT YET READY FOR PILOTS**
  retained.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time

from .fuel_ingestion import runway
from .tenant_auth import prepare_private_sqlite

FORECAST_FORMAT = 'atlasiq-pilot-fuel-consumption-forecast'
FORECAST_VERSION = 1
WEEKDAY_NAMES = (
    'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday',
    'Sunday',
)
FORECAST_STATUSES = ('ok', 'insufficient_data')
INSUFFICIENT_REASONS = (
    'no_usage_records_in_window', 'insufficient_days',
    'missing_calendar_days',
)
DEFAULT_TRAILING_DAYS = 14
MIN_TRAILING_DAYS = 7
MAX_TRAILING_DAYS = 90
DEFAULT_MINIMUM_DAYS = 7
DEFAULT_HORIZON_DAYS = 7
MIN_HORIZON_DAYS = 1
MAX_HORIZON_DAYS = 30
MAX_LITRES = 1_000_000_000_000.0
MAX_TENANT_ID_LENGTH = 200
MAX_SITE_ID_LENGTH = 128
MAX_ACTOR_LENGTH = 254
DEFAULT_LIST_LIMIT = 500
MAX_LIST_LIMIT = 2000
MAX_LIST_OFFSET = 100000
CONFIDENCE_METHOD = 'one_sample_standard_deviation_band_descriptive'
CONFIDENCE_INTERPRETATION = (
    'descriptive synthetic variance band, not a calibrated confidence interval '
    'or guarantee'
)
RUNWAY_BASIS = (
    'fuel_ingestion.runway on supplied current reading with burn_lph = '
    'forecast_daily_litres_per_day / 24; existing reserve/capacity/'
    'confirmed-delivery rules unchanged'
)
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|signature)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----'
)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_fuel_usage_daily (
    tenant_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    usage_date TEXT NOT NULL,
    litres REAL NOT NULL,
    recorded_at TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, site_id, usage_date)
);
CREATE INDEX IF NOT EXISTS idx_pilot_fuel_usage_daily_tenant_site_date
    ON pilot_fuel_usage_daily(tenant_id, site_id, usage_date);
"""


class ForecastError(ValueError):
    """Base safe error for tenant/site fuel consumption forecast operations."""

    status = 400
    code = 'fuel_forecast_error'


class ForecastValidationError(ForecastError):
    """Invalid input/query/clock value (never echoes secret values)."""

    status = 422
    code = 'fuel_forecast_validation_error'


class ForecastConflict(ForecastError):
    """Own-tenant/site daily usage record already exists."""

    status = 409
    code = 'fuel_forecast_conflict'


class ForecastScopeError(ForecastError):
    """Supplied current reading is not scoped to the requested tenant/site."""

    status = 403
    code = 'fuel_forecast_scope_error'


class ForecastStorageError(ForecastError):
    """Private SQLite usage/forecast storage is unavailable."""

    status = 503
    code = 'fuel_forecast_storage_unavailable'


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise ForecastValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise ForecastValidationError('tenant_id is invalid')
    if _SECRET_TEXT.search(tenant_id):
        raise ForecastValidationError('tenant_id must not contain secret values')
    return tenant_id


def _clean_site_id(site_id):
    if not isinstance(site_id, str):
        raise ForecastValidationError('site_id is invalid')
    cleaned = site_id.strip()
    if (not cleaned or len(cleaned) > MAX_SITE_ID_LENGTH
            or cleaned[0] in "=+-@'"
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise ForecastValidationError('site_id is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise ForecastValidationError('site_id must not contain secret values')
    return cleaned


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise ForecastValidationError('actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise ForecastValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        raise ForecastValidationError('actor must not contain secret values')
    return cleaned


def _clean_litres(litres):
    if isinstance(litres, bool) or not isinstance(litres, (int, float)):
        raise ForecastValidationError('litres must be a finite number')
    try:
        if isinstance(litres, int) and litres.bit_length() > 1024:
            raise OverflowError
        number = float(litres)
    except (OverflowError, ValueError, TypeError):
        raise ForecastValidationError('litres must be a finite number') from None
    if not math.isfinite(number):
        raise ForecastValidationError('litres must be a finite number')
    if number < 0 or number > MAX_LITRES:
        raise ForecastValidationError('litres is out of range')
    return number


def _clean_date(value, label):
    if isinstance(value, datetime):
        raise ForecastValidationError(
            f'{label} must be a valid UTC date in YYYY-MM-DD format')
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not _DATE_RE.match(value):
        raise ForecastValidationError(
            f'{label} must be a valid UTC date in YYYY-MM-DD format')
    try:
        parsed = date.fromisoformat(value)
    except (ValueError, TypeError, OverflowError):
        raise ForecastValidationError(
            f'{label} must be a valid UTC date in YYYY-MM-DD format') from None
    return parsed


def _clean_int_range(value, label, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ForecastValidationError(
            f'{label} must be an integer from {minimum} to {maximum}')
    return value


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ForecastValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ForecastValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ForecastValidationError(
                f'{label} must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise ForecastValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ForecastValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise ForecastValidationError(
            f'{label} must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ForecastValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ForecastValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clamp_limit(value, default, maximum):
    try:
        return max(1, min(int(value), maximum))
    except (TypeError, ValueError, OverflowError):
        return default


def _clamp_offset(value, maximum):
    try:
        return max(0, min(int(value), maximum))
    except (TypeError, ValueError, OverflowError):
        return 0


def _runway_projection(reading, daily_litres):
    """Compose existing fuel_ingestion.runway; return days, hours, reason, assumptions."""
    if reading is None:
        return None, None, 'current_reading_required', None
    if daily_litres <= 0:
        return None, None, 'zero_forecast_consumption', None
    derived = dict(reading)
    derived['burn_lph'] = daily_litres / 24.0
    result = runway(derived)
    assumptions = result.get('assumptions') if isinstance(result, dict) else None
    if not isinstance(result, dict) or result.get('unknown'):
        reason = result.get('reason') if isinstance(result, dict) else None
        if not isinstance(reason, str) or not reason:
            reason = 'runway_projection_unknown'
        return None, None, reason, assumptions
    hours = result.get('hours_to_reserve')
    if (isinstance(hours, bool) or not isinstance(hours, (int, float))
            or not math.isfinite(float(hours))):
        return None, None, 'runway_projection_unknown', assumptions
    return round(float(hours) / 24.0, 2), hours, None, assumptions


class PilotFuelForecastStore:
    """Private SQLite-backed tenant/site daily usage store + deterministic forecast."""

    def __init__(self, path, *, now=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if not self._memory:
            prepare_private_sqlite(self.path)
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError('now must be callable')
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
            if not self._memory:
                os.chmod(self.path, 0o600)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA)
            self._db.commit()
        except (OSError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise ForecastStorageError(
                'Fuel forecast storage unavailable') from None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        with self._lock:
            self._closed = True
            if getattr(self, '_db', None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, '_db', None) is None:
            raise ForecastStorageError('Fuel forecast storage unavailable')

    def _clock_instant(self):
        try:
            return _coerce_instant(self._now(), 'Fuel forecast clock')
        except Exception:
            raise ForecastValidationError('Fuel forecast clock is invalid') from None

    def _resolve_at(self, value, label='at'):
        if value is None:
            return self._clock_instant()
        return _coerce_instant(value, label)

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    @staticmethod
    def _usage_dict(row):
        return {
            'tenant_id': row['tenant_id'],
            'site_id': row['site_id'],
            'usage_date': row['usage_date'],
            'litres': row['litres'],
            'recorded_at': row['recorded_at'],
            'recorded_by': row['recorded_by'],
        }

    def record_daily_usage(self, tenant_id, site_id, usage_date, litres, *,
                           actor=None, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        parsed_date = _clean_date(usage_date, 'usage_date')
        date_text = parsed_date.isoformat()
        litres = _clean_litres(litres)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            recorded = self._resolve_at(at, 'at')
            if parsed_date > recorded.date():
                raise ForecastValidationError(
                    'usage_date cannot be after the current UTC date')
            stamp = _iso(recorded)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    'SELECT 1 FROM pilot_fuel_usage_daily'
                    ' WHERE tenant_id=? AND site_id=? AND usage_date=?',
                    (tenant_id, site_id, date_text)).fetchone()
                if existing is not None:
                    self._rollback_quietly()
                    raise ForecastConflict(
                        'Usage record already exists for this date')
                self._db.execute(
                    'INSERT INTO pilot_fuel_usage_daily('
                    'tenant_id, site_id, usage_date, litres, recorded_at,'
                    ' recorded_by) VALUES(?,?,?,?,?,?)',
                    (tenant_id, site_id, date_text, litres, stamp, actor))
                row = self._db.execute(
                    'SELECT tenant_id, site_id, usage_date, litres, recorded_at,'
                    ' recorded_by FROM pilot_fuel_usage_daily'
                    ' WHERE tenant_id=? AND site_id=? AND usage_date=?',
                    (tenant_id, site_id, date_text)).fetchone()
                self._db.commit()
            except ForecastConflict:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise ForecastConflict(
                    'Usage record already exists for this date') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise ForecastStorageError(
                    'Fuel forecast storage unavailable') from None
            return self._usage_dict(row)

    def get_daily_usage(self, tenant_id, site_id, usage_date):
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        date_text = _clean_date(usage_date, 'usage_date').isoformat()
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    'SELECT tenant_id, site_id, usage_date, litres, recorded_at,'
                    ' recorded_by FROM pilot_fuel_usage_daily'
                    ' WHERE tenant_id=? AND site_id=? AND usage_date=?',
                    (tenant_id, site_id, date_text)).fetchone()
            except sqlite3.Error:
                raise ForecastStorageError(
                    'Fuel forecast storage unavailable') from None
            return self._usage_dict(row) if row is not None else None

    def list_daily_usage(self, tenant_id, site_id, *, start_date=None,
                         end_date=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        start_text = None
        end_text = None
        if start_date is not None:
            start_text = _clean_date(start_date, 'start_date').isoformat()
        if end_date is not None:
            end_text = _clean_date(end_date, 'end_date').isoformat()
        if (start_text is not None and end_text is not None
                and start_text > end_text):
            raise ForecastValidationError(
                'start_date must be at or before end_date')
        limit = _clamp_limit(limit, DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT)
        offset = _clamp_offset(offset, MAX_LIST_OFFSET)
        clauses = ['tenant_id=?', 'site_id=?']
        params = [tenant_id, site_id]
        if start_text is not None:
            clauses.append('usage_date>=?')
            params.append(start_text)
        if end_text is not None:
            clauses.append('usage_date<=?')
            params.append(end_text)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT tenant_id, site_id, usage_date, litres, recorded_at,'
                    ' recorded_by FROM pilot_fuel_usage_daily WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY usage_date ASC LIMIT ? OFFSET ?',
                    params).fetchall()
            except sqlite3.Error:
                raise ForecastStorageError(
                    'Fuel forecast storage unavailable') from None
            return [self._usage_dict(row) for row in rows]

    @staticmethod
    def _check_reading_scope(reading, tenant_id, site_id):
        if reading is None:
            return
        if not isinstance(reading, dict):
            raise ForecastValidationError(
                'current_reading must be an object or null')
        reading_tenant = reading.get('tenant_id')
        if reading_tenant is not None and reading_tenant != tenant_id:
            raise ForecastScopeError(
                'current_reading scope does not match tenant/site')
        reading_site = reading.get('site_id')
        if reading_site is not None and reading_site != site_id:
            raise ForecastScopeError(
                'current_reading scope does not match tenant/site')

    def forecast_site(self, tenant_id, site_id, *, current_reading=None,
                      trailing_days=DEFAULT_TRAILING_DAYS,
                      minimum_days=DEFAULT_MINIMUM_DAYS,
                      horizon_days=DEFAULT_HORIZON_DAYS, at=None):
        tenant_id = _clean_tenant_id(tenant_id)
        site_id = _clean_site_id(site_id)
        trailing_days = _clean_int_range(
            trailing_days, 'trailing_days', MIN_TRAILING_DAYS,
            MAX_TRAILING_DAYS)
        minimum_days = _clean_int_range(
            minimum_days, 'minimum_days', 1, trailing_days)
        horizon_days = _clean_int_range(
            horizon_days, 'horizon_days', MIN_HORIZON_DAYS, MAX_HORIZON_DAYS)
        self._check_reading_scope(current_reading, tenant_id, site_id)
        with self._lock:
            self._require_open()
            instant = self._resolve_at(at, 'at')
            stamp = _iso(instant)
            as_of_date = instant.date()
            window_start_date = as_of_date - timedelta(days=trailing_days - 1)
            window_dates = [
                window_start_date + timedelta(days=offset)
                for offset in range(trailing_days)
            ]
            try:
                rows = self._db.execute(
                    'SELECT usage_date, litres FROM pilot_fuel_usage_daily'
                    ' WHERE tenant_id=? AND site_id=? AND usage_date>=?'
                    ' AND usage_date<=? ORDER BY usage_date ASC',
                    (tenant_id, site_id, window_start_date.isoformat(),
                     as_of_date.isoformat())).fetchall()
            except sqlite3.Error:
                raise ForecastStorageError(
                    'Fuel forecast storage unavailable') from None

        explicit_values = {}
        for row in rows:
            explicit_values[row['usage_date']] = float(row['litres'])
        missing_dates = [
            day.isoformat() for day in window_dates
            if day.isoformat() not in explicit_values
        ]
        window_complete = not missing_dates
        sample_count = len(explicit_values)
        explicit_records = []
        for day in window_dates:
            day_text = day.isoformat()
            if day_text in explicit_values:
                explicit_records.append({
                    'usage_date': day_text,
                    'weekday': day.weekday(),
                    'weekday_name': WEEKDAY_NAMES[day.weekday()],
                    'litres': explicit_values[day_text],
                })
        if sample_count == 0:
            status, reason = 'insufficient_data', 'no_usage_records_in_window'
        elif sample_count < minimum_days:
            status, reason = 'insufficient_data', 'insufficient_days'
        elif missing_dates:
            status, reason = 'insufficient_data', 'missing_calendar_days'
        else:
            status, reason = 'ok', None

        result = {
            'format': FORECAST_FORMAT,
            'version': FORECAST_VERSION,
            'tenant_id': tenant_id,
            'site_id': site_id,
            'generated_at': stamp,
            'as_of_date': as_of_date.isoformat(),
            'window_start_date': window_start_date.isoformat(),
            'window_end_date': as_of_date.isoformat(),
            'window_complete': window_complete,
            'trailing_days': trailing_days,
            'minimum_days': minimum_days,
            'horizon_days': horizon_days,
            'sample_count': sample_count,
            'status': status,
            'reason': reason,
            'missing_dates': missing_dates,
            'explicit_usage_records': explicit_records,
            'trailing_average_litres_per_day': None,
            'variance_litres_per_day': None,
            'std_dev_litres_per_day': None,
            'weekday_factors': [],
            'horizon_start_date': None,
            'horizon_end_date': None,
            'horizon_forecast': [],
            'forecast_daily_litres_per_day': None,
            'confidence_band': None,
            'current_reading_supplied': current_reading is not None,
            'runway_basis': RUNWAY_BASIS,
            'runway_days_projection': None,
            'runway_hours_projection': None,
            'runway_days_lower': None,
            'runway_days_upper': None,
            'runway_unknown_reason': None,
            'runway_band_unknown_reason': None,
            'runway_assumptions': None,
        }

        if status != 'ok':
            if current_reading is None:
                result['runway_unknown_reason'] = 'current_reading_required'
                result['runway_band_unknown_reason'] = (
                    'current_reading_required')
            else:
                result['runway_unknown_reason'] = 'insufficient_usage_data'
                result['runway_band_unknown_reason'] = (
                    'insufficient_usage_data')
            return result

        values = [explicit_values[day.isoformat()] for day in window_dates]
        n = len(values)
        mean_raw = sum(values) / n
        variance_raw = (
            sum((value - mean_raw) ** 2 for value in values) / (n - 1)
            if n > 1 else 0.0)
        std_raw = math.sqrt(variance_raw) if variance_raw > 0 else 0.0
        weekday_factors = []
        weekday_factor_by_index = {}
        for weekday_index, weekday_name in enumerate(WEEKDAY_NAMES):
            weekday_values = [
                explicit_values[day.isoformat()] for day in window_dates
                if day.weekday() == weekday_index
                and day.isoformat() in explicit_values
            ]
            weekday_average_raw = (
                sum(weekday_values) / len(weekday_values)
                if weekday_values else 0.0)
            factor_raw = (
                weekday_average_raw / mean_raw if mean_raw > 0 else 1.0)
            weekday_factor_by_index[weekday_index] = factor_raw
            weekday_factors.append({
                'weekday': weekday_index,
                'weekday_name': weekday_name,
                'sample_count': len(weekday_values),
                'average_litres_per_day': round(weekday_average_raw, 2),
                'factor': round(factor_raw, 6),
            })

        horizon_start_date = as_of_date + timedelta(days=1)
        horizon_forecast = []
        horizon_raw_values = []
        for offset in range(horizon_days):
            day = horizon_start_date + timedelta(days=offset)
            weekday_index = day.weekday()
            factor_raw = weekday_factor_by_index[weekday_index]
            day_raw = mean_raw * factor_raw
            horizon_raw_values.append(day_raw)
            horizon_forecast.append({
                'date': day.isoformat(),
                'weekday': weekday_index,
                'weekday_name': WEEKDAY_NAMES[weekday_index],
                'factor': round(factor_raw, 6),
                'forecast_litres_per_day': round(day_raw, 2),
            })
        forecast_daily_raw = sum(horizon_raw_values) / len(horizon_raw_values)
        forecast_daily_display = round(forecast_daily_raw, 2)
        band_lower_raw = max(0.0, forecast_daily_raw - std_raw)
        band_upper_raw = forecast_daily_raw + std_raw
        band_lower_display = round(band_lower_raw, 2)
        band_upper_display = round(band_upper_raw, 2)

        result['trailing_average_litres_per_day'] = round(mean_raw, 2)
        result['variance_litres_per_day'] = round(variance_raw, 2)
        result['std_dev_litres_per_day'] = round(std_raw, 2)
        result['weekday_factors'] = weekday_factors
        result['horizon_start_date'] = horizon_start_date.isoformat()
        result['horizon_end_date'] = (
            horizon_start_date + timedelta(days=horizon_days - 1)).isoformat()
        result['horizon_forecast'] = horizon_forecast
        result['forecast_daily_litres_per_day'] = forecast_daily_display
        result['confidence_band'] = {
            'method': CONFIDENCE_METHOD,
            'interpretation': CONFIDENCE_INTERPRETATION,
            'center_litres_per_day': forecast_daily_display,
            'lower_litres_per_day': band_lower_display,
            'upper_litres_per_day': band_upper_display,
            'variance_litres_per_day': round(variance_raw, 2),
            'std_dev_litres_per_day': round(std_raw, 2),
        }

        central_days, central_hours, central_reason, assumptions = (
            _runway_projection(current_reading, forecast_daily_display))
        result['runway_days_projection'] = central_days
        result['runway_hours_projection'] = central_hours
        result['runway_unknown_reason'] = central_reason
        result['runway_assumptions'] = assumptions
        if central_reason is None:
            lower_days, _, lower_reason, _ = _runway_projection(
                current_reading, band_upper_display)
            result['runway_days_lower'] = lower_days
            if band_lower_display <= 0:
                result['runway_days_upper'] = None
                result['runway_band_unknown_reason'] = (
                    'zero_lower_band_consumption')
            else:
                upper_days, _, upper_reason, _ = _runway_projection(
                    current_reading, band_lower_display)
                result['runway_days_upper'] = upper_days
                result['runway_band_unknown_reason'] = upper_reason
            if (result['runway_band_unknown_reason'] is None
                    and lower_reason is not None):
                result['runway_band_unknown_reason'] = lower_reason
        else:
            result['runway_band_unknown_reason'] = central_reason
        return result


__all__ = [
    'FORECAST_FORMAT',
    'FORECAST_VERSION',
    'WEEKDAY_NAMES',
    'FORECAST_STATUSES',
    'INSUFFICIENT_REASONS',
    'DEFAULT_TRAILING_DAYS',
    'MIN_TRAILING_DAYS',
    'MAX_TRAILING_DAYS',
    'DEFAULT_MINIMUM_DAYS',
    'DEFAULT_HORIZON_DAYS',
    'MIN_HORIZON_DAYS',
    'MAX_HORIZON_DAYS',
    'MAX_LITRES',
    'MAX_TENANT_ID_LENGTH',
    'MAX_SITE_ID_LENGTH',
    'MAX_ACTOR_LENGTH',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'CONFIDENCE_METHOD',
    'CONFIDENCE_INTERPRETATION',
    'RUNWAY_BASIS',
    'ForecastError',
    'ForecastValidationError',
    'ForecastConflict',
    'ForecastScopeError',
    'ForecastStorageError',
    'PilotFuelForecastStore',
]
