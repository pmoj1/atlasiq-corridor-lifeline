"""Tenant-scoped pilot fuel-reading data-quality and anomaly checks (A319).

Audit of existing capabilities before this module (2026-12-21):
- ``fuel_ingestion.py`` validates one reading/import row (finite numbers,
  positive tank/burn, fuel <= capacity, reserve < capacity, timezone-aware
  timestamps, delivery ordering) and computes runway values; it returns
  row-level validation errors but has no tenant/site data-quality report,
  freshness verdict, completeness window or anomaly/duplicate check.
- ``PilotStore`` (``pilot_data.py``) stores tenant-scoped ``pilot_readings``
  and exposes ``export_readings(tenant_id)``; ``mining_server.py`` computes a
  24-hour stale flag for one site's latest runway reading (``stale`` /
  ``future_clock_skew``) and ``pilot_options.py`` surfaces those flags.
- ``pilot_diagnostics.py`` (A315) builds a redacted support diagnostics bundle
  (counts/config/checks), not per-tenant fuel-reading quality verdicts.
- ``pilot_readiness_checks.py`` (A308) composes health/dependency readiness
  checks for the service, not corridor fuel reading completeness/freshness/
  range/anomaly verdicts. Existing runway freshness tests
  (``test_pilot_runway_freshness.py``/``test_pilot_runway_stale_data.py``) prove
  the 24h/future site runway behavior, not a reusable data-quality report.
No tenant data-quality/anomaly report capability was found, so A319 adds ONE
new standalone backend module + tests without editing existing files, stores,
``mining_server.py`` or ``scripts/atlasiq``.

Public API:
- ``DataQualityPolicy(stale_after_hours=24.0, future_skew_seconds=300.0,
  completeness_window_hours=24.0, min_readings_per_site=1,
  max_gap_hours=None)``: explicit deterministic thresholds; defaults align with
  the existing 24h stale convention and 300s observation clock-skew tolerance,
  and every threshold is validated finite/positive (or non-negative for skew;
  ``max_gap_hours=None`` disables gap checks). A policy is embedded in every
  report; no randomness/time-of-day behavior exists.
- ``evaluate_fuel_data_quality(readings, *, policy=None, now=None,
  tenant_id=None)``: pure, deterministic, read-only evaluation of supplied
  corridor fuel-reading records. Checks:
  * completeness: required fields (site_id, measured_at, tank_capacity_l,
    fuel_level_l, burn_lph, reserve_l), per-site recent-reading count in the
    completeness window >= min_readings_per_site, optional max consecutive
    reading gap, and tenant no-readings error;
  * freshness: timezone-aware measured_at validity, latest-per-site timestamp
    beyond the future skew threshold -> warning/future, or older than
    stale_after_hours -> warning/stale (exact boundary is not stale, matching
    the existing 24h convention);
  * range: finite numeric values, tank_capacity_l > 0, fuel_level_l >= 0 and <=
    capacity, burn_lph > 0, reserve_l >= 0 and < capacity;
  * anomaly: duplicate readings with the same site_id + normalized measured_at
    timestamp -> warning.
  Every issue has a fixed code/category/severity/message and sorted fields;
  report sites/issues/counts are sorted deterministically and no raw extra
  record payload, actor/email or content values are echoed. Overall/site/check
  verdicts are deterministic: ``fail`` if any error, else ``warn`` if any
  warning, else ``pass``.
- ``build_tenant_data_quality_report(principal, *, auth, pilot_store, policy=None,
  now=None)``: authenticated tenant-scoped wrapper. ``TenantAuthStore.
  require_tenant`` validates the principal before any store access; tenant id
  is never a caller argument; only ``pilot_store.export_readings(tenant_id)``
  rows are read and every row is checked for that exact tenant id (defense in
  depth; a foreign/unscoped row raises ``DataQualityScopeError`` and is never
  included). Returns the deterministic report with the own ``tenant_id``.
  It is read-only and performs no writes, audit mutation, redaction or email.

Wiring points (this lane changes no existing files; exact current locations are
listed in the A319 DONE entry): a future service method beside
``pilot_list_sites``/``pilot_audit`` in ``mining_server.py`` can call
``build_tenant_data_quality_report(principal, auth=self.auth,
pilot_store=self.pilot_store, policy=<validated explicit policy>, now=None)``
under the existing read rate limit, and a read-only GET route (e.g.
``/api/pilot/data-quality``) can dispatch it beside ``/api/pilot/sites``/
``/api/pilot/export.csv``; fixed route template should be added to
``route_for_log`` so no query/metadata enters logs. CLI wiring belongs in
``scripts/atlasiq`` as a read-only own-tenant report command with no tenant_id
argument and no write/audit side effect. No HTTP/CLI/service wiring is done by
this module. Synthetic temp SQLite/in-memory fixtures only.
**NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import math
import sqlite3

REPORT_FORMAT = 'atlasiq-pilot-data-quality-report'
REPORT_VERSION = 1
REQUIRED_FIELDS = (
    'site_id', 'measured_at', 'tank_capacity_l', 'fuel_level_l',
    'burn_lph', 'reserve_l',
)
NUMERIC_FIELDS = ('tank_capacity_l', 'fuel_level_l', 'burn_lph', 'reserve_l')
CATEGORIES = ('completeness', 'freshness', 'range', 'anomaly')
SEVERITIES = ('error', 'warning')
VERDICTS = ('pass', 'warn', 'fail')
MAX_IDENTIFIER_LENGTH = 200
MAX_SITE_ID_LENGTH = 128

# Fixed issue catalog: code -> (category, severity, message). Messages are
# static English strings and never include caller/record values.
ISSUE_CATALOG = {
    'invalid_record': (
        'completeness', 'error', 'Reading record is not an object'),
    'missing_site_id': (
        'completeness', 'error', 'Reading is missing a valid site_id'),
    'missing_field': (
        'completeness', 'error', 'Required reading field is missing'),
    'no_readings': (
        'completeness', 'error', 'No fuel readings are available for this tenant'),
    'insufficient_recent_readings': (
        'completeness', 'warning',
        'Site has fewer recent readings than required in the completeness window'),
    'reading_gap_exceeded': (
        'completeness', 'warning',
        'Consecutive recent readings are separated by more than the maximum gap'),
    'invalid_timestamp': (
        'freshness', 'error',
        'Reading measured_at is missing or not a valid timezone-aware timestamp'),
    'future_timestamp': (
        'freshness', 'warning',
        'Latest reading timestamp is beyond the allowed future clock skew'),
    'stale_reading': (
        'freshness', 'warning',
        'Latest reading is older than the freshness threshold'),
    'invalid_number': (
        'range', 'error', 'Reading numeric field is not a finite number'),
    'capacity_not_positive': (
        'range', 'error', 'tank_capacity_l must be greater than zero'),
    'fuel_level_negative': (
        'range', 'error', 'fuel_level_l must be zero or more'),
    'fuel_level_above_capacity': (
        'range', 'error', 'fuel_level_l cannot exceed tank_capacity_l'),
    'burn_not_positive': (
        'range', 'error', 'burn_lph must be greater than zero'),
    'reserve_negative': (
        'range', 'error', 'reserve_l must be zero or more'),
    'reserve_not_below_capacity': (
        'range', 'error', 'reserve_l must be less than tank_capacity_l'),
    'duplicate_reading': (
        'anomaly', 'warning',
        'Site has multiple readings with the same measured_at timestamp'),
}


class DataQualityError(ValueError):
    """Base safe error for fuel data-quality evaluation."""


class DataQualityPolicyError(DataQualityError):
    """Invalid data-quality policy, clock or record input."""


class DataQualityScopeError(DataQualityError):
    """A request/row is not scoped to the authenticated tenant."""


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _normalize_now(now):
    if now is None:
        parsed = datetime.now(timezone.utc)
    elif isinstance(now, datetime):
        parsed = now
    elif isinstance(now, str):
        if not now or len(now) > 80:
            raise DataQualityPolicyError(
                'now must be a timezone-aware datetime')
        try:
            parsed = datetime.fromisoformat(now.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise DataQualityPolicyError(
                'now must be a timezone-aware datetime') from None
    else:
        raise DataQualityPolicyError('now must be a timezone-aware datetime')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise DataQualityPolicyError('now must be a timezone-aware datetime')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise DataQualityPolicyError(
            'now must be a timezone-aware datetime') from None


def _parse_instant(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _format_instant(value):
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_site_id(value):
    if (not isinstance(value, str) or not value
            or len(value) > MAX_SITE_ID_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        return None
    return value


def _clean_tenant_id(value):
    if (not isinstance(value, str) or not value
            or len(value) > MAX_IDENTIFIER_LENGTH
            or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        return None
    return value


@dataclass(frozen=True)
class DataQualityPolicy:
    """Explicit deterministic thresholds embedded in every report."""

    stale_after_hours: float = 24.0
    future_skew_seconds: float = 300.0
    completeness_window_hours: float = 24.0
    min_readings_per_site: int = 1
    max_gap_hours: float | None = None

    def __post_init__(self):
        checks = (
            ('stale_after_hours', self.stale_after_hours, True),
            ('future_skew_seconds', self.future_skew_seconds, False),
            ('completeness_window_hours', self.completeness_window_hours, True),
        )
        for label, value, positive in checks:
            number = _finite_number(value)
            if number is None or (positive and number <= 0) or (
                    not positive and number < 0):
                requirement = 'positive' if positive else 'non-negative'
                raise DataQualityPolicyError(
                    f'{label} must be a finite {requirement} number')
        if (type(self.min_readings_per_site) is not int
                or self.min_readings_per_site < 1):
            raise DataQualityPolicyError(
                'min_readings_per_site must be a positive whole number')
        if self.max_gap_hours is not None:
            gap = _finite_number(self.max_gap_hours)
            if gap is None or gap <= 0:
                raise DataQualityPolicyError(
                    'max_gap_hours must be a finite positive number or null')

    def to_dict(self):
        return {
            'stale_after_hours': float(self.stale_after_hours),
            'future_skew_seconds': float(self.future_skew_seconds),
            'completeness_window_hours': float(self.completeness_window_hours),
            'min_readings_per_site': int(self.min_readings_per_site),
            'max_gap_hours': (None if self.max_gap_hours is None
                              else float(self.max_gap_hours)),
        }


def _require_policy(policy):
    if policy is None:
        return DataQualityPolicy()
    if not isinstance(policy, DataQualityPolicy):
        raise DataQualityPolicyError('policy must be a DataQualityPolicy')
    return policy


def _issue(code, *, site_id=None, reading_id=None, field=None,
           measured_at=None):
    category, severity, message = ISSUE_CATALOG[code]
    return {
        'code': code,
        'category': category,
        'severity': severity,
        'site_id': site_id,
        'reading_id': reading_id,
        'field': field,
        'measured_at': measured_at,
        'message': message,
    }


def _verdict_from_issues(issues):
    if any(issue['severity'] == 'error' for issue in issues):
        return 'fail'
    if any(issue['severity'] == 'warning' for issue in issues):
        return 'warn'
    return 'pass'


def _check_status(issues, category):
    selected = [issue for issue in issues if issue['category'] == category]
    if any(issue['severity'] == 'error' for issue in selected):
        return 'fail'
    if any(issue['severity'] == 'warning' for issue in selected):
        return 'warn'
    return 'pass'


def evaluate_fuel_data_quality(readings, *, policy=None, now=None,
                               tenant_id=None):
    """Deterministically evaluate supplied corridor fuel readings (read-only).

    Returns a JSON-safe report with policy/clock, summary verdicts and sorted
    sites/issues/counts. Input record payload extras are never echoed; only
    fixed issue metadata, integer counts, site ids, reading ids and normalized
    timestamps appear. Same input + policy + now always yields the same report.
    """
    policy = _require_policy(policy)
    current = _normalize_now(now)
    if tenant_id is not None and _clean_tenant_id(tenant_id) is None:
        raise DataQualityScopeError('tenant_id must be a bounded identifier')
    if isinstance(readings, (str, bytes, dict)) or readings is None:
        raise DataQualityPolicyError(
            'readings must be an iterable of reading objects')
    try:
        supplied = list(readings)
    except TypeError:
        raise DataQualityPolicyError(
            'readings must be an iterable of reading objects') from None

    issues = []
    error_reading_indices = set()
    site_rows = {}
    site_timestamps = {}
    now_epoch = current.timestamp()
    stale_seconds = float(policy.stale_after_hours) * 3600.0
    future_skew = float(policy.future_skew_seconds)
    window_seconds = float(policy.completeness_window_hours) * 3600.0
    window_start = now_epoch - window_seconds
    max_gap_seconds = (None if policy.max_gap_hours is None
                       else float(policy.max_gap_hours) * 3600.0)

    def add_issue(code, index=None, **kwargs):
        issues.append(_issue(code, **kwargs))
        if index is not None and ISSUE_CATALOG[code][1] == 'error':
            error_reading_indices.add(index)

    for index, record in enumerate(supplied):
        if not isinstance(record, dict):
            add_issue('invalid_record', index, field=None,
                      site_id=None, reading_id=None, measured_at=None)
            continue
        raw_id = record.get('id')
        reading_id = (raw_id if isinstance(raw_id, str) and raw_id
                      and len(raw_id) <= MAX_IDENTIFIER_LENGTH
                      and not any(ord(c) < 32 or ord(c) == 127 for c in raw_id)
                      else None)
        site_id = _clean_site_id(record.get('site_id'))
        if site_id is None:
            add_issue('missing_site_id', index, site_id=None,
                      reading_id=reading_id, field='site_id',
                      measured_at=None)
        else:
            site_rows[site_id] = site_rows.get(site_id, 0) + 1
            site_timestamps.setdefault(site_id, [])

        # Required-field completeness; numeric and timestamp validation.
        timestamp = None
        raw_measured_at = record.get('measured_at')
        if raw_measured_at is None or (isinstance(raw_measured_at, str)
                                       and not raw_measured_at.strip()):
            add_issue('missing_field', index, site_id=site_id,
                      reading_id=reading_id, field='measured_at',
                      measured_at=None)
        else:
            timestamp = _parse_instant(raw_measured_at)
            if timestamp is None:
                add_issue('invalid_timestamp', index, site_id=site_id,
                          reading_id=reading_id, field='measured_at',
                          measured_at=None)
            elif site_id is not None:
                site_timestamps[site_id].append(timestamp)
        measured_iso = _format_instant(timestamp) if timestamp is not None else None

        numbers = {}
        for field in NUMERIC_FIELDS:
            value = record.get(field)
            if field not in record or value is None or (
                    isinstance(value, str) and not value.strip()):
                add_issue('missing_field', index, site_id=site_id,
                          reading_id=reading_id, field=field,
                          measured_at=measured_iso)
                continue
            number = _finite_number(value)
            if number is None:
                add_issue('invalid_number', index, site_id=site_id,
                          reading_id=reading_id, field=field,
                          measured_at=measured_iso)
                continue
            numbers[field] = number

        capacity = numbers.get('tank_capacity_l')
        if capacity is not None and capacity <= 0:
            add_issue('capacity_not_positive', index, site_id=site_id,
                      reading_id=reading_id, field='tank_capacity_l',
                      measured_at=measured_iso)
        level = numbers.get('fuel_level_l')
        if level is not None:
            if level < 0:
                add_issue('fuel_level_negative', index, site_id=site_id,
                          reading_id=reading_id, field='fuel_level_l',
                          measured_at=measured_iso)
            if capacity is not None and capacity > 0 and level > capacity:
                add_issue('fuel_level_above_capacity', index, site_id=site_id,
                          reading_id=reading_id, field='fuel_level_l',
                          measured_at=measured_iso)
        burn = numbers.get('burn_lph')
        if burn is not None and burn <= 0:
            add_issue('burn_not_positive', index, site_id=site_id,
                      reading_id=reading_id, field='burn_lph',
                      measured_at=measured_iso)
        reserve = numbers.get('reserve_l')
        if reserve is not None:
            if reserve < 0:
                add_issue('reserve_negative', index, site_id=site_id,
                          reading_id=reading_id, field='reserve_l',
                          measured_at=measured_iso)
            if capacity is not None and capacity > 0 and reserve >= capacity:
                add_issue('reserve_not_below_capacity', index, site_id=site_id,
                          reading_id=reading_id, field='reserve_l',
                          measured_at=measured_iso)

    # Site-level freshness, completeness, gap and duplicate checks.
    for site_id in sorted(site_rows):
        timestamps = sorted(site_timestamps.get(site_id, []))
        latest = timestamps[-1] if timestamps else None
        latest_iso = _format_instant(latest) if latest is not None else None
        latest_age_hours = None
        if latest is None:
            freshness = 'no_valid_timestamp'
        else:
            age_seconds = now_epoch - latest.timestamp()
            latest_age_hours = round(age_seconds / 3600.0, 6)
            if latest.timestamp() - now_epoch > future_skew:
                freshness = 'future'
                add_issue('future_timestamp', site_id=site_id, reading_id=None,
                          field='measured_at', measured_at=latest_iso)
            elif age_seconds > stale_seconds:
                freshness = 'stale'
                add_issue('stale_reading', site_id=site_id, reading_id=None,
                          field='measured_at', measured_at=latest_iso)
            else:
                freshness = 'fresh'

        recent = [instant for instant in timestamps
                  if window_start <= instant.timestamp()
                  and instant.timestamp() - now_epoch <= future_skew]
        if len(recent) < policy.min_readings_per_site:
            add_issue('insufficient_recent_readings', site_id=site_id,
                      reading_id=None, field=None, measured_at=latest_iso)
        if max_gap_seconds is not None and len(recent) >= 2:
            for previous, following in zip(recent, recent[1:]):
                gap = following.timestamp() - previous.timestamp()
                if gap > max_gap_seconds:
                    add_issue('reading_gap_exceeded', site_id=site_id,
                              reading_id=None, field=None,
                              measured_at=_format_instant(following))
        counts_by_instant = {}
        for instant in timestamps:
            counts_by_instant[instant] = counts_by_instant.get(instant, 0) + 1
        for instant in sorted(counts_by_instant):
            if counts_by_instant[instant] > 1:
                add_issue('duplicate_reading', site_id=site_id, reading_id=None,
                          field=None, measured_at=_format_instant(instant))

    if not supplied:
        add_issue('no_readings', field=None, site_id=None, reading_id=None,
                  measured_at=None)

    # Deterministic issue ordering.
    issues.sort(key=lambda issue: (
        issue['category'], issue['severity'], issue['site_id'] or '',
        issue['measured_at'] or '', issue['reading_id'] or '',
        issue['code'], issue['field'] or ''))

    site_entries = []
    for site_id in sorted(site_rows):
        site_issues = [issue for issue in issues if issue['site_id'] == site_id]
        timestamps = sorted(site_timestamps.get(site_id, []))
        latest = timestamps[-1] if timestamps else None
        latest_iso = _format_instant(latest) if latest is not None else None
        latest_age_hours = (None if latest is None
                            else round((now_epoch - latest.timestamp()) / 3600.0, 6))
        if latest is None:
            freshness = 'no_valid_timestamp'
        elif latest.timestamp() - now_epoch > future_skew:
            freshness = 'future'
        elif now_epoch - latest.timestamp() > stale_seconds:
            freshness = 'stale'
        else:
            freshness = 'fresh'
        recent_count = sum(
            1 for instant in timestamps
            if window_start <= instant.timestamp()
            and instant.timestamp() - now_epoch <= future_skew)
        error_count = sum(1 for issue in site_issues
                          if issue['severity'] == 'error')
        warning_count = sum(1 for issue in site_issues
                            if issue['severity'] == 'warning')
        site_entries.append({
            'site_id': site_id,
            'reading_count': site_rows[site_id],
            'error_count': error_count,
            'warning_count': warning_count,
            'verdict': _verdict_from_issues(site_issues),
            'latest_measured_at': latest_iso,
            'latest_age_hours': latest_age_hours,
            'freshness': freshness,
            'recent_reading_count': recent_count,
            'min_readings_required': int(policy.min_readings_per_site),
            'completeness_status': _check_status(site_issues, 'completeness'),
            'freshness_status': _check_status(site_issues, 'freshness'),
            'range_status': _check_status(site_issues, 'range'),
            'anomaly_status': _check_status(site_issues, 'anomaly'),
        })

    checks = {}
    for category in CATEGORIES:
        category_issues = [issue for issue in issues
                           if issue['category'] == category]
        checks[category] = {
            'status': _check_status(issues, category),
            'errors': sum(1 for issue in category_issues
                          if issue['severity'] == 'error'),
            'warnings': sum(1 for issue in category_issues
                            if issue['severity'] == 'warning'),
        }
    overall = _verdict_from_issues(issues)
    summary = {
        'verdict': overall,
        'readings_total': len(supplied),
        'readings_with_errors': len(error_reading_indices),
        'issues_total': len(issues),
        'errors': sum(1 for issue in issues if issue['severity'] == 'error'),
        'warnings': sum(1 for issue in issues
                        if issue['severity'] == 'warning'),
        'sites_total': len(site_entries),
        'sites_pass': sum(1 for site in site_entries if site['verdict'] == 'pass'),
        'sites_warn': sum(1 for site in site_entries if site['verdict'] == 'warn'),
        'sites_fail': sum(1 for site in site_entries if site['verdict'] == 'fail'),
        'sites_fresh': sum(1 for site in site_entries
                           if site['freshness'] == 'fresh'),
        'sites_stale': sum(1 for site in site_entries
                           if site['freshness'] == 'stale'),
        'sites_future': sum(1 for site in site_entries
                            if site['freshness'] == 'future'),
        'sites_no_valid_timestamp': sum(
            1 for site in site_entries
            if site['freshness'] == 'no_valid_timestamp'),
        'checks': checks,
    }
    return {
        'format': REPORT_FORMAT,
        'version': REPORT_VERSION,
        'tenant_id': tenant_id,
        'generated_at': _format_instant(current),
        'policy': policy.to_dict(),
        'verdict': overall,
        'summary': summary,
        'sites': site_entries,
        'issues': issues,
    }


def _require_auth_tenant(principal, auth):
    if auth is None or not hasattr(auth, 'require_tenant'):
        raise ValueError('auth TenantAuthStore is required for tenant data quality')
    requested = principal.get('tenant_id') if isinstance(principal, dict) else None
    validated = auth.require_tenant(principal, requested)
    tenant_id = validated.get('tenant_id') if isinstance(validated, dict) else None
    if _clean_tenant_id(tenant_id) is None:
        raise DataQualityScopeError(
            'Authenticated tenant principal is required for data quality')
    return tenant_id


def _assert_own_tenant_rows(rows, tenant_id, source):
    for row in rows:
        if not isinstance(row, dict):
            raise DataQualityScopeError(
                f'Data quality scope violation: {source} returned a non-object '
                'row; refused')
        if row.get('tenant_id') != tenant_id:
            raise DataQualityScopeError(
                f'Data quality scope violation: {source} returned a row outside '
                'the authenticated tenant; refused')


def build_tenant_data_quality_report(principal, *, auth, pilot_store,
                                     policy=None, now=None):
    """Read-only authenticated own-tenant fuel data-quality report."""
    policy = _require_policy(policy)
    current = _normalize_now(now)
    tenant_id = _require_auth_tenant(principal, auth)
    if pilot_store is None or not callable(getattr(
            pilot_store, 'export_readings', None)):
        raise DataQualityError(
            'pilot_store with export_readings is required for data quality')
    try:
        rows = list(pilot_store.export_readings(tenant_id))
    except sqlite3.Error:
        raise DataQualityError('Reading storage is unavailable') from None
    _assert_own_tenant_rows(rows, tenant_id, 'pilot_readings')
    return evaluate_fuel_data_quality(
        rows, policy=policy, now=current, tenant_id=tenant_id)


__all__ = [
    'REPORT_FORMAT',
    'REPORT_VERSION',
    'REQUIRED_FIELDS',
    'NUMERIC_FIELDS',
    'CATEGORIES',
    'SEVERITIES',
    'VERDICTS',
    'MAX_IDENTIFIER_LENGTH',
    'MAX_SITE_ID_LENGTH',
    'ISSUE_CATALOG',
    'DataQualityError',
    'DataQualityPolicyError',
    'DataQualityScopeError',
    'DataQualityPolicy',
    'evaluate_fuel_data_quality',
    'build_tenant_data_quality_report',
]
