"""Pilot API versioning / deprecation policy backend (A323, stdlib only).

Audit of existing code before this module (2026-12-21):
- ``api_v1.py`` mounts a fixed FastAPI application at ``/api/v1`` with
  ``version='1.0.0'`` and no per-request API-version header parsing,
  deprecation/sunset lifecycle dates, compatibility result or planned
  ``Deprecation``/``Sunset`` response headers.
- ``pilot_error_envelope.py`` provides the safe four-field error envelope
  (``error_code``, ``message``, ``request_id``, ``status``), fixed catalog
  messages and request-id validation; it has no API-version registry or
  lifecycle/header planning. Existing docs describe the fixed ``/api/v1`` and
  ``/api/pilot/*`` namespaces, not a version policy.
- This is a new standalone backend module; no existing live module, route,
  middleware or CLI is edited and no external calls are made. It supplies a
  pure/in-memory registry + parser + compatibility/header planner that future
  HTTP/API wiring can call from ``mining_server.py``/``api_v1.py`` and pair
  with the existing safe error envelope.

Contract summary:
- Versions are numeric API identifiers with optional leading ``v``/``V`` and
  1-3 dot-separated components (major 1-999, minor/patch 0-999), e.g. ``v1``,
  ``1``, ``1.0.0``, ``v1.2`` or ``1.2.0``. Parsing/validation trims outer
  whitespace, rejects non-text/blank/control/oversized/malformed values with
  fixed secret-free messages (input values are never echoed), and normalizes
  trailing zero components: ``1.0.0`` -> ``v1``, ``1.2.0`` -> ``v1.2`` while
  ``1.0.2`` remains ``v1.0.2``.
- ``PilotAPIVersionRegistry(now=...)`` accepts an injectable clock returning a
  date/datetime/ISO string/finite Unix timestamp; methods accept an explicit
  ``at`` override. All lifecycle comparisons use timezone-aware UTC datetimes
  (date objects/``YYYY-MM-DD`` strings are UTC midnight; naive datetimes are
  rejected). Registering a version stores optional ``deprecated_at`` and
  ``sunset_at`` dates, optional ``successor`` version and safe bounded notes;
  a sunset date requires a deprecated date and must be strictly after it.
  Lifecycle status at ``at`` is ``sunset`` when ``at >= sunset_at``,
  ``deprecated`` when ``at >= deprecated_at`` (and before sunset), otherwise
  ``current``. Duplicate canonical versions (including aliases such as ``1``
  and ``v1.0.0``) are refused.
- ``get_version``/``list_versions`` return deterministic version metadata
  (latest/largest version first) with the computed status; unknown lookups
  return None. ``check_compatibility``/``evaluate_client_version`` parse the
  client value and return a deterministic compatibility result with
  canonical version, status, ``compatible`` (True only for registered current
  or deprecated versions; False for sunset/unknown), safe static error code/
  message for incompatible cases, successor/deprecation/sunset metadata,
  evaluated UTC time, and planned response headers. Despite having a
  successor, deprecated versions remain compatible until sunset.
- ``plan_lifecycle_headers`` plans deterministic response headers:
  current -> ``{}``; deprecated -> ``Deprecation: @<integer Unix seconds>``
  (RFC 9745-style timestamp of ``deprecated_at``) plus
  ``Sunset: <IMF-fixdate GMT>`` when ``sunset_at`` is configured; sunset ->
  ``Sunset: <IMF-fixdate GMT>``. All errors are fixed static messages with no
  secret/input echo; results are strict JSON serializable and contain no
  secret values. The module never calls network/providers, deploys, spends,
  reads credentials or uses the wall clock when a clock/``at`` is injected.

Synthetic deterministic tests only. ``NOT YET READY FOR PILOTS`` retained.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from email.utils import format_datetime
import math
import re
import threading

CLIENT_VERSION_HEADER = 'X-AtlasIQ-API-Version'
DEPRECATION_HEADER = 'Deprecation'
SUNSET_HEADER = 'Sunset'
VERSION_STATUSES = ('current', 'deprecated', 'sunset')
MAX_VERSION_TEXT = 32
MAX_COMPONENT = 999
MAX_NOTES_CHARS = 200

_VERSION_RE = re.compile(
    r'^[vV]?([0-9]{1,3})(?:\.([0-9]{1,3}))?(?:\.([0-9]{1,3}))?$')
_DATE_ONLY_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')


class VersioningError(ValueError):
    """Fixed, secret-free API versioning error."""

    status = 400
    code = 'invalid_api_version'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class VersionValidationError(VersioningError):
    """Invalid version, date/clock, registry entry or lifecycle configuration."""


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _normalise_version(value):
    if value is None:
        raise VersionValidationError('API version is required')
    if not isinstance(value, str):
        raise VersionValidationError('API version must be text')
    if any(_has_control(char) for char in value):
        raise VersionValidationError('API version is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise VersionValidationError('API version is required')
    if len(cleaned) > MAX_VERSION_TEXT:
        raise VersionValidationError('API version is invalid')
    match = _VERSION_RE.fullmatch(cleaned)
    if match is None:
        raise VersionValidationError(
            'API version is invalid; use v1 or v1.2 with up to three numeric parts')
    components = [int(part) if part is not None else 0 for part in match.groups()]
    if not 1 <= components[0] <= MAX_COMPONENT:
        raise VersionValidationError(
            f'API version major must be between 1 and {MAX_COMPONENT}')
    if any(part > MAX_COMPONENT for part in components[1:]):
        raise VersionValidationError(
            f'API version parts must be between 0 and {MAX_COMPONENT}')
    key = tuple(components)
    label_parts = list(key)
    while len(label_parts) > 1 and label_parts[-1] == 0:
        label_parts.pop()
    return 'v' + '.'.join(str(part) for part in label_parts), key


def _coerce_datetime(value, message):
    """Coerce an injected date/datetime/ISO string/finite timestamp to UTC."""
    if isinstance(value, bool) or value is None:
        raise VersionValidationError(message)
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise VersionValidationError(message)
        try:
            return value.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            raise VersionValidationError(message) from None
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise VersionValidationError(message)
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise VersionValidationError(message) from None
    if isinstance(value, str):
        if _has_control(value):
            raise VersionValidationError(message)
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64:
            raise VersionValidationError(message)
        try:
            if _DATE_ONLY_RE.fullmatch(cleaned):
                parsed_date = date.fromisoformat(cleaned)
                return datetime(
                    parsed_date.year, parsed_date.month, parsed_date.day,
                    tzinfo=timezone.utc)
            if 'T' not in cleaned:
                raise ValueError
            parsed = datetime.fromisoformat(cleaned.replace('Z', '+00:00'))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError
            return parsed.astimezone(timezone.utc)
        except (ValueError, TypeError, OverflowError):
            raise VersionValidationError(message) from None
    raise VersionValidationError(message)


def _iso(dt):
    return None if dt is None else dt.astimezone(timezone.utc).isoformat()


def _http_date(dt):
    return format_datetime(dt.astimezone(timezone.utc), usegmt=True)


def parse_client_version(value):
    """Parse/validate one client API version value; return canonical label."""
    label, _key = _normalise_version(value)
    return label


def plan_lifecycle_headers(status, *, deprecated_at=None, sunset_at=None):
    """Plan deterministic Deprecation/Sunset response header values."""
    if not isinstance(status, str) or status not in VERSION_STATUSES:
        raise VersionValidationError('API version status is invalid')
    deprecated = None
    sunset = None
    if deprecated_at is not None:
        deprecated = _coerce_datetime(
            deprecated_at, 'deprecated_at must be a valid ISO date or datetime')
    if sunset_at is not None:
        sunset = _coerce_datetime(
            sunset_at, 'sunset_at must be a valid ISO date or datetime')
    if deprecated is not None and sunset is not None and sunset <= deprecated:
        raise VersionValidationError('sunset_at must be after deprecated_at')
    if status == 'current':
        return {}
    if status == 'deprecated':
        if deprecated is None:
            raise VersionValidationError(
                'deprecated_at is required for a deprecated version')
        headers = {DEPRECATION_HEADER: f'@{int(deprecated.timestamp())}'}
        if sunset is not None:
            headers[SUNSET_HEADER] = _http_date(sunset)
        return headers
    if sunset is None:
        raise VersionValidationError('sunset_at is required for a sunset version')
    return {SUNSET_HEADER: _http_date(sunset)}


class PilotAPIVersionRegistry:
    """In-memory deterministic API version registry and lifecycle policy."""

    def __init__(self, *, now=None):
        self._clock = ((lambda: datetime.now(timezone.utc))
                       if now is None else now)
        if not callable(self._clock):
            raise VersionValidationError('now must be callable')
        self._versions = {}
        self._lock = threading.RLock()

    def _at(self, at=None):
        if at is None:
            try:
                value = self._clock()
            except Exception:
                raise VersionValidationError(
                    'API version clock is invalid') from None
        else:
            value = at
        return _coerce_datetime(value, 'API version date/clock is invalid')

    @staticmethod
    def _status_at(entry, at):
        if entry['sunset'] is not None and at >= entry['sunset']:
            return 'sunset'
        if entry['deprecated'] is not None and at >= entry['deprecated']:
            return 'deprecated'
        return 'current'

    @staticmethod
    def _entry_public(entry, status):
        return {
            'version': entry['version'],
            'status': status,
            'supported': status in ('current', 'deprecated'),
            'deprecated_at': _iso(entry['deprecated']),
            'sunset_at': _iso(entry['sunset']),
            'successor': entry['successor'],
            'notes': entry['notes'],
        }

    def register_version(self, version, *, deprecated_at=None, sunset_at=None,
                         successor=None, notes=None):
        """Register one version lifecycle entry; returns metadata at clock time."""
        label, key = _normalise_version(version)
        deprecated = None
        sunset = None
        if deprecated_at is not None:
            deprecated = _coerce_datetime(
                deprecated_at, 'deprecated_at must be a valid ISO date or datetime')
        if sunset_at is not None:
            sunset = _coerce_datetime(
                sunset_at, 'sunset_at must be a valid ISO date or datetime')
        if sunset is not None and deprecated is None:
            raise VersionValidationError(
                'deprecated_at is required when sunset_at is set')
        if sunset is not None and deprecated is not None and sunset <= deprecated:
            raise VersionValidationError('sunset_at must be after deprecated_at')
        successor_label = None
        if successor is not None:
            successor_label, _successor_key = _normalise_version(successor)
            if successor_label == label:
                raise VersionValidationError('successor must differ from version')
        if notes is not None:
            if not isinstance(notes, str):
                raise VersionValidationError('notes must be text')
            if len(notes) > MAX_NOTES_CHARS or _has_control(notes):
                raise VersionValidationError('notes are invalid')
            notes = notes.strip() or None
        at = self._at()
        with self._lock:
            if key in self._versions:
                raise VersionValidationError('API version already registered')
            entry = {
                'version': label,
                'deprecated': deprecated,
                'sunset': sunset,
                'successor': successor_label,
                'notes': notes,
            }
            self._versions[key] = entry
        return self._entry_public(entry, self._status_at(entry, at))

    def get_version(self, version, *, at=None):
        """Return metadata + injected-date status, or None for unknown versions."""
        _label, key = _normalise_version(version)
        at_dt = self._at(at)
        with self._lock:
            entry = self._versions.get(key)
        if entry is None:
            return None
        return self._entry_public(entry, self._status_at(entry, at_dt))

    def list_versions(self, *, at=None):
        """Return all registered versions, largest/latest version first."""
        at_dt = self._at(at)
        with self._lock:
            entries = [self._versions[key] for key in
                       sorted(self._versions, reverse=True)]
        return [self._entry_public(entry, self._status_at(entry, at_dt))
                for entry in entries]

    def check_compatibility(self, version, *, at=None):
        """Parse a client value and return deterministic compatibility result."""
        label, key = _normalise_version(version)
        at_dt = self._at(at)
        with self._lock:
            entry = self._versions.get(key)
        evaluated_at = _iso(at_dt)
        if entry is None:
            return {
                'version': label,
                'status': 'unknown',
                'compatible': False,
                'reason': 'unknown_version',
                'warning': None,
                'error_code': 'api_version_unknown',
                'message': 'Requested API version is not registered.',
                'successor': None,
                'deprecated_at': None,
                'sunset_at': None,
                'evaluated_at': evaluated_at,
                'headers': {},
            }
        status = self._status_at(entry, at_dt)
        headers = plan_lifecycle_headers(
            status, deprecated_at=entry['deprecated'],
            sunset_at=entry['sunset'])
        if status == 'current':
            compatible = True
            reason = None
            warning = None
            error_code = None
            message = None
        elif status == 'deprecated':
            compatible = True
            reason = None
            warning = 'version_deprecated'
            error_code = None
            message = None
        else:
            compatible = False
            reason = 'version_sunset'
            warning = None
            error_code = 'api_version_sunset'
            message = 'Requested API version has been sunset.'
        return {
            'version': entry['version'],
            'status': status,
            'compatible': compatible,
            'reason': reason,
            'warning': warning,
            'error_code': error_code,
            'message': message,
            'successor': entry['successor'],
            'deprecated_at': _iso(entry['deprecated']),
            'sunset_at': _iso(entry['sunset']),
            'evaluated_at': evaluated_at,
            'headers': headers,
        }

    def evaluate_client_version(self, value, *, at=None):
        """Alias for check_compatibility on a raw client header value."""
        return self.check_compatibility(value, at=at)
