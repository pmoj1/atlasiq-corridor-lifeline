"""Tenant-scoped pilot corridor signal watcher backend (A499, stdlib only).

Audit of existing weather/road/context modules first (read-only, 2026-12-23):
- ``weather.py`` fetches Open-Meteo/ECMWF point forecasts and has no tenant
  scope, signal schema, source/licence labels, dedupe/fingerprint, corridor
  matching, lifecycle or audit store. It is left untouched.
- ``road_watch.py`` screens one pinned road forecast payload; ``road_monitor.py``
  periodically calls weather/satellite and drafts an unverified internal notice
  in a global JSON history. Neither is tenant-scoped, neither parses Main Roads
  WA/BOM notices, and neither stores signals, fingerprints or audit events.
- ``official_context.py`` parses live global MRWA ArcGIS/BOM RSS feeds over the
  network with no tenant records, no dedupe/fingerprint, no state lifecycle, no
  LLM extraction interface and no private SQLite store. This module makes no
  network call and accepts only synthetic caller-supplied fixtures.
- ``hazard_intelligence.py`` caches global public hazard polygons/points over
  the network; it is not a tenant signal watcher and has no corridor label
  matching or signal lifecycle.
- ``pilot_corridor_disruptions.py`` (A374) stores tenant disruption records
  with caller-supplied labels and reported/confirmed/cleared/cancelled
  lifecycle, but has no raw signal ingestion, source/licence metadata, BOM/MRWA
  parsers, unstructured-notice extraction, fingerprint dedupe, LLM extraction
  interface or corridor label matching. This module composes the same private
  SQLite/validation/error/event patterns without importing or editing A374.
- No existing tenant-scoped signal watcher capability was found, so A499 adds
  ONE standalone stdlib module + new synthetic tests. It does not edit
  ``weather.py``/``road_watch.py``/``road_monitor.py``/
  ``hazard_intelligence.py``/``official_context.py``/
  ``pilot_corridor_disruptions.py``, ``mining_server.py``, ``scripts/atlasiq``,
  OpenAPI, frontend/UI/styles/templates/website/dashboard_assets or other
  lanes' files.

Honesty boundary:
- All source labels, licence labels, titles, notice text, corridor/route labels
  and severity/state inputs are caller-supplied synthetic fixture text. Nothing
  is fetched from Main Roads WA, BOM, a provider, a URL or the network. No real
  closure, warning, road status or licence permission is asserted or verified.
  Public records carry ``caller_supplied_labels_only=True``,
  ``licence_verified=False``, ``live_feed_verified=False`` and
  ``external_calls=0``, plus a fixed honesty notice.
- The deterministic parser is rule-based on supplied fixture text. The LLM
  extraction interface accepts an INJECTED transport callable only; tests use a
  fake in-process transport. The module itself contains no HTTP/socket/urllib
  import and performs no network call. LLM output is schema-validated and its
  extractor label/basis are recorded honestly; it is not a verified fact.
- Local private SQLite triggers/events are local retention and append-only
  history, not external WORM/notarised audit. **NOT YET READY FOR PILOTS**
  retained; synthetic/local only.

Public contract (selected):
- ``parse_deterministic(source_type, payload, *, corridor_labels=None)`` parses
  caller-supplied synthetic fixtures for ``main_roads_wa_closure``,
  ``bom_warning`` and ``unstructured_notice`` (escorted-only, shoulder scouring,
  closures etc) into a bounded extraction dict with ``extraction_basis=
  'deterministic_parser'`` and ``transport_calls=0``.
- ``extract_with_llm(source_type, payload, *, transport, corridor_labels=None,
  model_label='injected_transport')`` builds a bounded extraction request, calls
  the supplied transport exactly once, validates its JSON/dict response against
  the same bounded schema, and returns ``extraction_basis=
  'llm_injected_transport'`` / ``transport_calls=1``. There is no default
  transport and no hidden network fallback.
- ``PilotSignalWatcherRegistry(path, *, now=None, id_generator=None,
  max_signals_per_tenant=5000)`` (aliases ``PilotSignalWatcherStore``,
  ``SignalWatcherRegistry``, ``SignalWatcherStore``) persists tenant-scoped
  signals and append-only events in private SQLite tables
  ``pilot_signal_watcher_signals`` / ``pilot_signal_watcher_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 parent, ``:memory:``, context
  manager, idempotent close). ``ingest_signal`` dedupes exact canonical
  fingerprints per tenant; ``ingest_deterministic`` and ``ingest_with_llm``
  compose parser/extractor + ingest. Queries cover get/list/filter/pagination,
  fingerprint lookup, corridor/route label matching, state/severity lifecycle
  transitions and chronological append-only history aliases.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET

from .tenant_auth import prepare_private_sqlite

SIGNALS_TABLE = 'pilot_signal_watcher_signals'
EVENTS_TABLE = 'pilot_signal_watcher_events'
SIGNAL_ID_PREFIX = 'sig_'
SIGNAL_ID_PATTERN = r'^sig_[0-9a-f]{24}$'
_SIGNAL_ID_RE = re.compile(SIGNAL_ID_PATTERN)

SOURCE_TYPES = (
    'main_roads_wa_closure', 'bom_warning', 'unstructured_notice',
)
SEVERITIES = ('unknown', 'advisory', 'watch', 'warning', 'severe')
LIFECYCLE_STATES = ('detected', 'active', 'resolved', 'cancelled')
EVENT_ACTIONS = ('ingested', 'state_changed', 'severity_changed')
RESTRICTION_LABELS = (
    'road_closure', 'escorted_only', 'shoulder_scouring', 'single_lane',
    'speed_reduction', 'detour', 'flood_warning', 'fire_weather_warning',
    'heatwave_warning', 'severe_storm_warning', 'wind_warning',
    'weather_warning', 'road_incident', 'general_notice',
)
EXTRACTION_BASES = ('deterministic_parser', 'llm_injected_transport')

MAX_TENANT_ID_LENGTH = 200
MAX_SIGNAL_ID_LENGTH = 64
MAX_LABEL_CHARS = 160
MAX_SOURCE_ID_CHARS = 120
MAX_TITLE_CHARS = 240
MAX_DETAIL_CHARS = 4000
MAX_ACTOR_CHARS = 254
MAX_PROMPT_CHARS = 8000
MAX_CORRIDOR_LABELS = 32
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
DEFAULT_MAX_SIGNALS_PER_TENANT = 5000
HARD_MAX_SIGNALS_PER_TENANT = 20000
_ID_ALLOCATION_ATTEMPTS = 5

HONESTY_NOTICE = (
    'Caller-supplied synthetic fixture signal only; parsed or extracted labels '
    'are not a verified Main Roads WA closure or BOM warning, no live feed was '
    'fetched, no licence permission is verified, no network/external call was '
    'made, and no real road status is asserted.'
)

_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|session|otp|bearer|'
    r'signature)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\bwhsec_[A-Za-z0-9_]+'
)
_PII_TEXT = re.compile(
    r'(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b|'
    r'(?<!\d)(?:\+?61[\s-]?|0)[2-478](?:[\s-]?\d){8}(?!\d)'
)
_TAG_RE = re.compile(r'<[^>]*>')

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {SIGNALS_TABLE} (
    tenant_id TEXT NOT NULL,
    signal_id TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type IN (
        'main_roads_wa_closure', 'bom_warning', 'unstructured_notice')),
    source_id TEXT,
    source_label TEXT NOT NULL,
    licence_label TEXT NOT NULL,
    title TEXT NOT NULL,
    detail TEXT,
    corridor_label TEXT,
    corridor_key TEXT,
    route_label TEXT,
    route_key TEXT,
    restriction_label TEXT NOT NULL CHECK(restriction_label IN (
        'road_closure', 'escorted_only', 'shoulder_scouring', 'single_lane',
        'speed_reduction', 'detour', 'flood_warning', 'fire_weather_warning',
        'heatwave_warning', 'severe_storm_warning', 'wind_warning',
        'weather_warning', 'road_incident', 'general_notice')),
    severity TEXT NOT NULL CHECK(severity IN (
        'unknown', 'advisory', 'watch', 'warning', 'severe')),
    state TEXT NOT NULL CHECK(state IN (
        'detected', 'active', 'resolved', 'cancelled')),
    observed_at TEXT,
    fingerprint TEXT NOT NULL CHECK(length(fingerprint) = 64),
    extraction_basis TEXT NOT NULL CHECK(extraction_basis IN (
        'deterministic_parser', 'llm_injected_transport')),
    extractor_label TEXT NOT NULL,
    transport_calls INTEGER NOT NULL CHECK(transport_calls IN (0, 1)),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    state_changed_at TEXT NOT NULL,
    state_changed_by TEXT NOT NULL,
    severity_changed_at TEXT NOT NULL,
    severity_changed_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, signal_id),
    UNIQUE(tenant_id, fingerprint)
);
CREATE INDEX IF NOT EXISTS idx_pilot_signal_watcher_tenant_created
    ON {SIGNALS_TABLE}(tenant_id, created_at DESC, signal_id DESC);
CREATE INDEX IF NOT EXISTS idx_pilot_signal_watcher_tenant_corridor
    ON {SIGNALS_TABLE}(tenant_id, corridor_key, route_key, state, severity);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    signal_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'ingested', 'state_changed', 'severity_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL,
    FOREIGN KEY(tenant_id, signal_id)
        REFERENCES {SIGNALS_TABLE}(tenant_id, signal_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_signal_watcher_events_signal
    ON {EVENTS_TABLE}(tenant_id, signal_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_signal_watcher_no_delete
    BEFORE DELETE ON {SIGNALS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot signal watcher records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_signal_watcher_update_guard
    BEFORE UPDATE ON {SIGNALS_TABLE}
    WHEN NOT (
        NEW.tenant_id IS OLD.tenant_id
        AND NEW.signal_id IS OLD.signal_id
        AND NEW.source_type IS OLD.source_type
        AND NEW.source_id IS OLD.source_id
        AND NEW.source_label IS OLD.source_label
        AND NEW.licence_label IS OLD.licence_label
        AND NEW.title IS OLD.title
        AND NEW.detail IS OLD.detail
        AND NEW.corridor_label IS OLD.corridor_label
        AND NEW.corridor_key IS OLD.corridor_key
        AND NEW.route_label IS OLD.route_label
        AND NEW.route_key IS OLD.route_key
        AND NEW.restriction_label IS OLD.restriction_label
        AND NEW.observed_at IS OLD.observed_at
        AND NEW.fingerprint IS OLD.fingerprint
        AND NEW.extraction_basis IS OLD.extraction_basis
        AND NEW.extractor_label IS OLD.extractor_label
        AND NEW.transport_calls IS OLD.transport_calls
        AND NEW.created_at IS OLD.created_at
        AND NEW.created_by IS OLD.created_by
        AND NEW.revision = OLD.revision + 1
        AND (NEW.state IS OLD.state OR NEW.severity IS OLD.severity)
        AND (NEW.state IS NOT OLD.state OR (
            NEW.state_changed_at IS OLD.state_changed_at
            AND NEW.state_changed_by IS OLD.state_changed_by))
        AND (NEW.severity IS NOT OLD.severity OR (
            NEW.severity_changed_at IS OLD.severity_changed_at
            AND NEW.severity_changed_by IS OLD.severity_changed_by))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot signal watcher records are retained and only valid state/severity updates are allowed'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_signal_watcher_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot signal watcher events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_signal_watcher_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot signal watcher events are append-only'); END;
"""


class SignalWatcherError(ValueError):
    """Fixed, secret-free signal watcher error base."""

    status = 400
    code = 'signal_watcher_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class SignalValidationError(SignalWatcherError):
    """Invalid caller input, fixture text, parser or extraction value."""

    status = 422
    code = 'signal_validation_error'


class SignalNotFoundError(SignalWatcherError):
    """Own-tenant signal id not found (foreign/missing indistinguishable)."""

    status = 404
    code = 'signal_not_found'


class SignalConflictError(SignalWatcherError):
    """Own-tenant identifier conflict (fingerprint dedupe is not an error)."""

    status = 409
    code = 'signal_conflict'


class SignalStateError(SignalWatcherError):
    """Requested state/severity lifecycle transition is not allowed."""

    status = 409
    code = 'signal_state_error'


class SignalLimitError(SignalWatcherError):
    """Per-tenant signal cap reached."""

    status = 409
    code = 'signal_limit_error'


class SignalStorageError(SignalWatcherError):
    """Private signal watcher SQLite storage unavailable/closed."""

    status = 503
    code = 'signal_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _contains_secret(value):
    return bool(_SECRET_TEXT.search(value))


def _contains_pii(value):
    return bool(_PII_TEXT.search(value))


def _label_key(value):
    return ' '.join(unicodedata.normalize('NFKC', value).split()).casefold()


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise SignalValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise SignalValidationError('tenant_id is invalid')
    if _contains_secret(tenant_id):
        raise SignalValidationError('tenant_id must not contain secret values')
    return tenant_id


def _clean_signal_id(signal_id):
    if (not isinstance(signal_id, str) or not signal_id
            or len(signal_id) > MAX_SIGNAL_ID_LENGTH
            or signal_id != signal_id.strip()
            or _has_control(signal_id)
            or _SIGNAL_ID_RE.fullmatch(signal_id) is None):
        raise SignalValidationError('signal_id is invalid')
    return signal_id


def _clean_label(value, role, *, required=True, max_chars=MAX_LABEL_CHARS):
    if value is None:
        if required:
            raise SignalValidationError(f'{role} is required')
        return None, None
    if not isinstance(value, str):
        raise SignalValidationError(f'{role} is invalid')
    if not value:
        if required:
            raise SignalValidationError(f'{role} is required')
        return None, None
    if not _valid_utf8(value) or _has_control(value):
        raise SignalValidationError(f'{role} is invalid')
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise SignalValidationError(f'{role} is required')
        return None, None
    if len(cleaned) > max_chars:
        raise SignalValidationError(
            f'{role} must be at most {max_chars} characters')
    if _contains_secret(cleaned):
        raise SignalValidationError(f'{role} must not contain secret values')
    if _contains_pii(cleaned):
        raise SignalValidationError(
            f'{role} must not contain contact/personal data')
    key = _label_key(cleaned)
    if not key:
        raise SignalValidationError(f'{role} is invalid')
    return cleaned, key


def _clean_text(value, role, *, max_chars, required=False):
    if value is None:
        if required:
            raise SignalValidationError(f'{role} is required')
        return None
    if not isinstance(value, str):
        raise SignalValidationError(f'{role} is invalid')
    if not _valid_utf8(value) or _has_control(value):
        raise SignalValidationError(f'{role} is invalid')
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise SignalValidationError(f'{role} is required')
        return None
    if len(cleaned) > max_chars:
        raise SignalValidationError(
            f'{role} must be at most {max_chars} characters')
    if _contains_secret(cleaned):
        raise SignalValidationError(f'{role} must not contain secret values')
    if _contains_pii(cleaned):
        raise SignalValidationError(
            f'{role} must not contain contact/personal data')
    return cleaned


def _clean_source_id(value):
    if value is None:
        return None
    if isinstance(value, bool):
        raise SignalValidationError('source_id is invalid')
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        raise SignalValidationError('source_id is invalid')
    if (not value or value != value.strip() or len(value) > MAX_SOURCE_ID_CHARS
            or _has_control(value) or not _valid_utf8(value)):
        raise SignalValidationError('source_id is invalid')
    if _contains_secret(value):
        raise SignalValidationError('source_id must not contain secret values')
    if _contains_pii(value):
        raise SignalValidationError(
            'source_id must not contain contact/personal data')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise SignalValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise SignalValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise SignalValidationError('actor is invalid')
    if _contains_secret(cleaned):
        raise SignalValidationError('actor must not contain secret values')
    if _contains_pii(cleaned):
        raise SignalValidationError(
            'actor must not contain contact/personal data')
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise SignalValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise SignalValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise SignalValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise SignalValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise SignalValidationError(
                f'{label} must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise SignalValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise SignalValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise SignalValidationError(
            f'{label} must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SignalValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise SignalValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _extract_payload_text(payload, key):
    if not isinstance(payload, dict):
        return None
    value = payload.get(key)
    return value if isinstance(value, str) else None


def _payload_timestamp(value, style=None):
    """Parse synthetic fixture timestamps without inventing current time."""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return _iso(_coerce_instant(value, 'observed_at'))
    if not isinstance(value, str):
        raise SignalValidationError('observed_at must be a timezone-aware timestamp')
    cleaned = value.strip()
    if not cleaned:
        return None
    if style == 'mrwa':
        try:
            parsed = datetime.strptime(
                cleaned, '%d/%m/%Y %H:%M:%S').replace(
                    tzinfo=timezone(timedelta(hours=8)))
            return _iso(parsed)
        except (ValueError, OverflowError):
            pass
    if style == 'bom':
        try:
            parsed = parsedate_to_datetime(cleaned)
            if parsed is not None and parsed.tzinfo is not None:
                return _iso(parsed)
        except (TypeError, ValueError, OverflowError):
            pass
    try:
        return _iso(_coerce_instant(cleaned, 'observed_at'))
    except SignalWatcherError:
        raise SignalValidationError(
            'observed_at must be a timezone-aware timestamp') from None


def _normalise_corridor_lexicon(corridor_labels):
    if corridor_labels is None:
        return []
    if isinstance(corridor_labels, (str, bytes)):
        raise SignalValidationError(
            'corridor_labels must be a sequence of labels')
    try:
        values = list(corridor_labels)
    except TypeError:
        raise SignalValidationError(
            'corridor_labels must be a sequence of labels') from None
    if len(values) > MAX_CORRIDOR_LABELS:
        raise SignalValidationError(
            f'corridor_labels must contain at most {MAX_CORRIDOR_LABELS} labels')
    result = []
    seen = set()
    for value in values:
        cleaned, key = _clean_label(value, 'Corridor/route label')
        if key in seen:
            continue
        seen.add(key)
        result.append((cleaned, key))
    return result


def _derive_restriction(text):
    lower = _label_key(text)
    if re.search(r'\b(?:road|highway|route|both directions?|full)\s+closed\b'
                 r'|\bclosure\b|\bclosed\s+(?:in both directions|to traffic)\b'
                 r'|\broad\s+closed\b', lower):
        return 'road_closure'
    if re.search(r'\bescorted[-\s]?only\b|\bescort\s+(?:only|required|operations?)\b'
                 r'|\bunder\s+escort\b', lower):
        return 'escorted_only'
    if re.search(r'\bshoulder\s+scour(?:ing|ed)?\b'
                 r'|\bscour(?:ing|ed)?\b.*\bshoulder\b'
                 r'|\bshoulder\b.*\bscour', lower):
        return 'shoulder_scouring'
    if re.search(r'\bsingle[-\s]?lane\b|\bone[-\s]?lane\b'
                 r'|\blane\s+closure\b', lower):
        return 'single_lane'
    if re.search(r'\bspeed\s+(?:reduction|limit|restriction)\b', lower):
        return 'speed_reduction'
    if re.search(r'\bdetour\b|\bdiversion\b', lower):
        return 'detour'
    return 'general_notice'


def _severity_for_restriction(restriction_label):
    if restriction_label == 'road_closure':
        return 'severe'
    if restriction_label in ('escorted_only', 'single_lane'):
        return 'warning'
    if restriction_label in ('shoulder_scouring', 'speed_reduction', 'detour'):
        return 'advisory'
    if restriction_label == 'road_incident':
        return 'watch'
    return 'unknown'


def _derive_bom_restriction(text):
    lower = _label_key(text)
    if re.search(r'\bflood|heavy\s+rain|rainfall|river\s+level', lower):
        return 'flood_warning'
    if re.search(r'\bfire\s+(?:weather|danger)|bushfire|grassfire', lower):
        return 'fire_weather_warning'
    if re.search(r'\bheatwave|heat\s+wave|extreme\s+heat', lower):
        return 'heatwave_warning'
    if re.search(r'\b(?:severe\s+)?thunderstorm|storm\s+warning', lower):
        return 'severe_storm_warning'
    if re.search(r'\bdamaging\s+wind|strong\s+wind|wind\s+warning', lower):
        return 'wind_warning'
    return 'weather_warning'


def _derive_bom_severity(text):
    lower = _label_key(text)
    if re.search(r'\b(?:severe|emergency|destructive|catastrophic|extreme)\b',
                 lower):
        return 'severe'
    if re.search(r'\bwarning\b', lower):
        return 'warning'
    if re.search(r'\b(?:watch|advice|advisory)\b', lower):
        return 'watch'
    return 'unknown'


def _clean_extraction(extraction):
    if not isinstance(extraction, dict):
        raise SignalValidationError('Extraction must be an object')
    allowed = {
        'source_type', 'source_id', 'title', 'detail', 'corridor_label',
        'route_label', 'restriction_label', 'severity', 'observed_at',
        'extraction_basis', 'extractor_label', 'transport_calls',
    }
    if set(extraction) - allowed:
        raise SignalValidationError('Unsupported extraction fields are not accepted')
    source_type = extraction.get('source_type')
    if source_type not in SOURCE_TYPES:
        raise SignalValidationError(
            'source_type must be one of: ' + ', '.join(SOURCE_TYPES))
    source_id = _clean_source_id(extraction.get('source_id'))
    title = _clean_text(
        extraction.get('title'), 'title', max_chars=MAX_TITLE_CHARS,
        required=True)
    detail = _clean_text(
        extraction.get('detail'), 'detail', max_chars=MAX_DETAIL_CHARS,
        required=False)
    corridor_label, corridor_key = _clean_label(
        extraction.get('corridor_label'), 'Corridor/route label',
        required=False)
    route_label, route_key = _clean_label(
        extraction.get('route_label'), 'Route label', required=False)
    restriction_label = extraction.get('restriction_label')
    if restriction_label not in RESTRICTION_LABELS:
        raise SignalValidationError(
            'restriction_label must be one of: '
            + ', '.join(RESTRICTION_LABELS))
    severity = extraction.get('severity', 'unknown')
    if severity not in SEVERITIES:
        raise SignalValidationError(
            'severity must be one of: ' + ', '.join(SEVERITIES))
    observed_at = extraction.get('observed_at')
    observed_iso = None
    if observed_at is not None:
        observed_iso = _iso(_coerce_instant(observed_at, 'observed_at'))
    basis = extraction.get('extraction_basis')
    if basis not in EXTRACTION_BASES:
        raise SignalValidationError(
            'extraction_basis must be one of: ' + ', '.join(EXTRACTION_BASES))
    extractor_label, _ = _clean_label(
        extraction.get('extractor_label'), 'extractor_label')
    transport_calls = extraction.get('transport_calls')
    if type(transport_calls) is not int or transport_calls not in (0, 1):
        raise SignalValidationError('transport_calls must be 0 or 1')
    if (basis == 'deterministic_parser' and transport_calls != 0) or (
            basis == 'llm_injected_transport' and transport_calls != 1):
        raise SignalValidationError(
            'transport_calls does not match extraction_basis')
    return {
        'source_type': source_type,
        'source_id': source_id,
        'title': title,
        'detail': detail,
        'corridor_label': corridor_label,
        'route_label': route_label,
        'restriction_label': restriction_label,
        'severity': severity,
        'observed_at': observed_iso,
        'extraction_basis': basis,
        'extractor_label': extractor_label,
        'transport_calls': transport_calls,
    }


def compute_fingerprint(extraction):
    """Deterministic SHA-256 fingerprint of cleaned extraction content."""
    cleaned = _clean_extraction(extraction)
    payload = {
        key: cleaned[key] for key in (
            'source_type', 'source_id', 'title', 'detail', 'corridor_label',
            'route_label', 'restriction_label', 'severity', 'observed_at',
        )
    }
    canonical = json.dumps(
        payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
        allow_nan=False)
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def _parse_mrwa(payload):
    if not isinstance(payload, dict):
        raise SignalValidationError(
            'Main Roads WA closure fixture must be an object')
    source = payload.get('attributes') if isinstance(
        payload.get('attributes'), dict) else payload
    source_id_value = source.get('id', source.get('Id',
                                                   source.get('source_id')))
    road_value = source.get('road', source.get('Road',
                                              source.get('corridor_label')))
    road_clean, _ = _clean_label(road_value, 'Corridor/route label')
    location_value = source.get(
        'location', source.get('Location', source.get('route_label')))
    route_clean, _ = _clean_label(
        location_value, 'Route label', required=False)
    incident_type = _clean_text(
        source.get('incident_type', source.get('IncidentType')),
        'incident_type', max_chars=MAX_LABEL_CHARS)
    closure_type = _clean_text(
        source.get('closure_type', source.get('ClosureType')),
        'closure_type', max_chars=MAX_LABEL_CHARS)
    status = _clean_text(
        source.get('status', source.get('Status')),
        'status', max_chars=MAX_LABEL_CHARS)
    traffic_condition = _clean_text(
        source.get('traffic_condition', source.get('TrafficCondition')),
        'traffic_condition', max_chars=MAX_LABEL_CHARS)
    traffic_impact = _clean_text(
        source.get('traffic_impact', source.get('TrafficImpact')),
        'traffic_impact', max_chars=MAX_LABEL_CHARS)
    title_value = source.get('title', source.get('Title'))
    parts = [p for p in (closure_type, incident_type) if p]
    title = _clean_text(
        title_value, 'title', max_chars=MAX_TITLE_CHARS) or (
            ' - '.join([*(parts or ['Main Roads WA road notice']), road_clean]))
    title, _ = _clean_label(title, 'title', max_chars=MAX_TITLE_CHARS)
    detail_parts = [p for p in (
        location_value.strip() if isinstance(location_value, str) else None,
        incident_type, closure_type, status, traffic_condition, traffic_impact,
        _extract_payload_text(source, 'detail'),
        _extract_payload_text(source, 'description'),
    ) if isinstance(p, str) and p.strip()]
    detail = _clean_text(
        ' | '.join(detail_parts) if detail_parts else None, 'detail',
        max_chars=MAX_DETAIL_CHARS)
    combined = ' '.join(filter(None, [
        title, detail, closure_type, incident_type, status,
    ]))
    restriction_label = _derive_restriction(combined)
    explicit_severity = source.get('severity')
    severity = explicit_severity if explicit_severity in SEVERITIES else (
        _severity_for_restriction(restriction_label))
    observed_raw = source.get(
        'observed_at', source.get('updated_at',
                                  source.get('UpdateDateTime',
                                             source.get('EntryDate'))))
    observed_at = _payload_timestamp(observed_raw, style='mrwa')
    return _clean_extraction({
        'source_type': 'main_roads_wa_closure',
        'source_id': _clean_source_id(source_id_value),
        'title': title,
        'detail': detail,
        'corridor_label': road_clean,
        'route_label': route_clean,
        'restriction_label': restriction_label,
        'severity': severity,
        'observed_at': observed_at,
        'extraction_basis': 'deterministic_parser',
        'extractor_label': 'rules_v1',
        'transport_calls': 0,
    })


def _parse_bom(payload):
    if isinstance(payload, str):
        if not payload.strip() or len(payload) > MAX_DETAIL_CHARS * 2:
            raise SignalValidationError('BOM warning fixture is invalid')
        try:
            root = ET.fromstring(payload)
        except ET.ParseError:
            raise SignalValidationError(
                'BOM warning fixture is not valid XML') from None
        channel = root.find('channel')
        item = channel.find('item') if channel is not None else root.find('item')
        if item is None:
            raise SignalValidationError(
                'BOM warning fixture has no warning item')
        payload = {
            'source_id': item.findtext('guid') or item.findtext('identifier'),
            'title': item.findtext('title'),
            'detail': item.findtext('description'),
            'observed_at': item.findtext('pubDate') or item.findtext('updated'),
            'area': item.findtext('area') or item.findtext('location'),
        }
    if not isinstance(payload, dict):
        raise SignalValidationError('BOM warning fixture must be an object')
    source_id = _clean_source_id(
        payload.get('id', payload.get('source_id', payload.get('guid'))))
    title_value = payload.get('title', payload.get('headline'))
    detail_value = payload.get(
        'detail', payload.get('description', payload.get('summary')))
    if isinstance(detail_value, str):
        detail_value = _TAG_RE.sub('', detail_value)
    title = _clean_text(
        title_value, 'title', max_chars=MAX_TITLE_CHARS, required=True)
    detail = _clean_text(
        detail_value, 'detail', max_chars=MAX_DETAIL_CHARS)
    area_value = payload.get(
        'area', payload.get('location', payload.get('corridor_label')))
    corridor_label, _ = _clean_label(
        area_value, 'Corridor/route label', required=False)
    route_label, _ = _clean_label(
        payload.get('route_label'), 'Route label', required=False)
    combined = ' '.join(filter(None, [title, detail]))
    restriction_label = payload.get('restriction_label')
    if restriction_label not in RESTRICTION_LABELS:
        restriction_label = _derive_bom_restriction(combined)
    explicit_severity = payload.get('severity')
    severity = explicit_severity if explicit_severity in SEVERITIES else (
        _derive_bom_severity(combined))
    observed_raw = payload.get(
        'observed_at', payload.get('pubDate',
                                   payload.get('issued_at',
                                              payload.get('updated_at'))))
    observed_at = _payload_timestamp(observed_raw, style='bom')
    return _clean_extraction({
        'source_type': 'bom_warning',
        'source_id': source_id,
        'title': title,
        'detail': detail,
        'corridor_label': corridor_label,
        'route_label': route_label,
        'restriction_label': restriction_label,
        'severity': severity,
        'observed_at': observed_at,
        'extraction_basis': 'deterministic_parser',
        'extractor_label': 'rules_v1',
        'transport_calls': 0,
    })


def _parse_notice(payload, corridor_labels=None):
    if isinstance(payload, str):
        payload = {'text': payload}
    if not isinstance(payload, dict):
        raise SignalValidationError(
            'Unstructured notice fixture must be text or an object')
    text = payload.get(
        'text', payload.get('notice', payload.get('detail',
                                                   payload.get('title'))))
    text = _clean_text(
        text, 'notice text', max_chars=MAX_DETAIL_CHARS, required=True)
    title_value = payload.get('title')
    title = _clean_text(
        title_value, 'title', max_chars=MAX_TITLE_CHARS) or text[:80].strip()
    title, _ = _clean_label(title, 'title', max_chars=MAX_TITLE_CHARS)
    corridor_value = payload.get('corridor_label')
    corridor_label, corridor_key = _clean_label(
        corridor_value, 'Corridor/route label', required=False)
    lexicon = _normalise_corridor_lexicon(corridor_labels)
    if corridor_key is None and lexicon:
        lower = _label_key(text)
        matches = [
            (cleaned, key) for cleaned, key in lexicon
            if re.search(r'(?<!\w)' + re.escape(key) + r'(?!\w)', lower)
        ]
        if matches:
            matches.sort(key=lambda pair: (-len(pair[1]), pair[1]))
            corridor_label, corridor_key = matches[0]
    route_label, _ = _clean_label(
        payload.get('route_label'), 'Route label', required=False)
    combined = ' '.join(filter(None, [title, text]))
    restriction_label = payload.get('restriction_label')
    if restriction_label not in RESTRICTION_LABELS:
        restriction_label = _derive_restriction(combined)
    explicit_severity = payload.get('severity')
    severity = explicit_severity if explicit_severity in SEVERITIES else (
        _severity_for_restriction(restriction_label))
    observed_raw = payload.get('observed_at', payload.get('issued_at'))
    observed_at = _payload_timestamp(observed_raw)
    return _clean_extraction({
        'source_type': 'unstructured_notice',
        'source_id': _clean_source_id(payload.get('source_id')),
        'title': title,
        'detail': text,
        'corridor_label': corridor_label,
        'route_label': route_label,
        'restriction_label': restriction_label,
        'severity': severity,
        'observed_at': observed_at,
        'extraction_basis': 'deterministic_parser',
        'extractor_label': 'rules_v1',
        'transport_calls': 0,
    })


def parse_deterministic(source_type, payload, *, corridor_labels=None):
    """Rule-based parser for caller-supplied synthetic signal fixtures."""
    if source_type not in SOURCE_TYPES:
        raise SignalValidationError(
            'source_type must be one of: ' + ', '.join(SOURCE_TYPES))
    if source_type == 'main_roads_wa_closure':
        return _parse_mrwa(payload)
    if source_type == 'bom_warning':
        return _parse_bom(payload)
    return _parse_notice(payload, corridor_labels=corridor_labels)


def build_llm_extraction_request(source_type, payload, *, corridor_labels=None,
                                 model_label='injected_transport'):
    """Build one bounded extraction request; never sends it anywhere."""
    if source_type not in SOURCE_TYPES:
        raise SignalValidationError(
            'source_type must be one of: ' + ', '.join(SOURCE_TYPES))
    model_label, _ = _clean_label(model_label, 'model_label')
    lexicon = _normalise_corridor_lexicon(corridor_labels)
    if isinstance(payload, dict):
        text = payload.get(
            'text', payload.get('notice', payload.get(
                'detail', payload.get('description', payload.get('title')))))
        if isinstance(text, str):
            text = _TAG_RE.sub('', text)
    else:
        text = payload
    text = _clean_text(
        text, 'notice text', max_chars=MAX_DETAIL_CHARS, required=True)
    location_hint = None
    if isinstance(payload, dict):
        location_hint, _ = _clean_label(
            payload.get('corridor_label', payload.get('road')),
            'Corridor/route label', required=False)
    request = {
        'task': 'extract_transport_signal_fields',
        'source_type': source_type,
        'model_label': model_label,
        'instructions': (
            'Return one JSON object with only keys source_id, title, detail, '
            'corridor_label, route_label, restriction_label, severity, '
            'observed_at. Use only supplied fixture text and allowed corridor '
            'labels; do not invent roads, closures, warnings, licences or times.'
        ),
        'allowed_corridor_labels': [cleaned for cleaned, _ in lexicon],
        'location_hint': location_hint,
        'fixture_text': text,
    }
    encoded = json.dumps(request, sort_keys=True, ensure_ascii=False)
    if len(encoded) > MAX_PROMPT_CHARS:
        raise SignalValidationError('Extraction request is too large')
    return request


def extract_with_llm(source_type, payload, *, transport, corridor_labels=None,
                     model_label='injected_transport'):
    """Call an injected transport once and validate its JSON extraction."""
    if not callable(transport):
        raise SignalValidationError('Extraction transport must be callable')
    request = build_llm_extraction_request(
        source_type, payload, corridor_labels=corridor_labels,
        model_label=model_label)
    try:
        response = transport(request)
    except Exception:
        raise SignalValidationError(
            'Signal extraction transport failed') from None
    if isinstance(response, str):
        if not response.strip() or len(response) > MAX_DETAIL_CHARS * 2:
            raise SignalValidationError(
                'Signal extraction response is invalid')
        try:
            response = json.loads(response)
        except (ValueError, TypeError):
            raise SignalValidationError(
                'Signal extraction response is invalid') from None
    if not isinstance(response, dict):
        raise SignalValidationError('Signal extraction response is invalid')
    allowed = {
        'source_id', 'title', 'detail', 'corridor_label', 'route_label',
        'restriction_label', 'severity', 'observed_at',
    }
    if set(response) - allowed:
        raise SignalValidationError(
            'Unsupported extraction response fields are not accepted')
    title = _clean_text(
        response.get('title'), 'title', max_chars=MAX_TITLE_CHARS,
        required=True)
    detail = _clean_text(
        response.get('detail'), 'detail', max_chars=MAX_DETAIL_CHARS)
    corridor_label, corridor_key = _clean_label(
        response.get('corridor_label'), 'Corridor/route label',
        required=False)
    lexicon = _normalise_corridor_lexicon(corridor_labels)
    if corridor_key is not None and lexicon:
        allowed_keys = {key for _, key in lexicon}
        if corridor_key not in allowed_keys:
            raise SignalValidationError(
                'Extracted corridor_label is not an allowed corridor label')
    route_label, _ = _clean_label(
        response.get('route_label'), 'Route label', required=False)
    restriction_label = response.get('restriction_label')
    if restriction_label not in RESTRICTION_LABELS:
        raise SignalValidationError(
            'restriction_label must be one of: '
            + ', '.join(RESTRICTION_LABELS))
    severity = response.get('severity', 'unknown')
    if severity not in SEVERITIES:
        raise SignalValidationError(
            'severity must be one of: ' + ', '.join(SEVERITIES))
    observed_at = response.get('observed_at')
    observed_iso = None
    if observed_at is not None:
        observed_iso = _iso(_coerce_instant(observed_at, 'observed_at'))
    model_label, _ = _clean_label(model_label, 'model_label')
    return _clean_extraction({
        'source_type': source_type,
        'source_id': _clean_source_id(response.get('source_id')),
        'title': title,
        'detail': detail,
        'corridor_label': corridor_label,
        'route_label': route_label,
        'restriction_label': restriction_label,
        'severity': severity,
        'observed_at': observed_iso,
        'extraction_basis': 'llm_injected_transport',
        'extractor_label': model_label,
        'transport_calls': 1,
    })


def match_corridors(signal, corridor_labels):
    """Exact normalized label match against a signal corridor/route labels."""
    if not isinstance(signal, dict):
        raise SignalValidationError('signal must be an object')
    candidates = _normalise_corridor_lexicon(corridor_labels)
    if not candidates:
        return False
    keys = set()
    for field in ('corridor_label', 'route_label'):
        value = signal.get(field)
        if isinstance(value, str) and value.strip():
            keys.add(_label_key(value.strip()))
    return any(key in keys for _, key in candidates)


class PilotSignalWatcherRegistry:
    """Tenant-scoped signal ingestion, dedupe, matching and lifecycle store."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_signals_per_tenant=DEFAULT_MAX_SIGNALS_PER_TENANT):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError('now must be callable')
        self._id_generator = id_generator
        if id_generator is not None and not callable(id_generator):
            raise ValueError('id_generator must be callable')
        if (type(max_signals_per_tenant) is not int
                or not 1 <= max_signals_per_tenant <= HARD_MAX_SIGNALS_PER_TENANT):
            raise ValueError(
                'max_signals_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_SIGNALS_PER_TENANT}')
        self._max_per_tenant = max_signals_per_tenant
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
            if not self._memory:
                self.path.chmod(0o600)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA_SQL)
            self._db.commit()
        except (OSError, ValueError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise SignalStorageError(
                'Signal watcher storage unavailable') from None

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
            raise SignalStorageError('Signal watcher storage unavailable')

    def _clock_instant(self):
        try:
            return _coerce_instant(self._now(), 'Signal watcher clock')
        except Exception:
            raise SignalValidationError(
                'Signal watcher clock is invalid') from None

    def _resolve_instant(self, value, label):
        if value is None:
            return self._clock_instant()
        return _coerce_instant(value, label)

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _new_id_locked(self, tenant_id):
        for _attempt in range(_ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = SIGNAL_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(SIGNAL_ID_PREFIX)
                except Exception:
                    raise SignalValidationError(
                        'Signal id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _SIGNAL_ID_RE.fullmatch(candidate) is None):
                    raise SignalValidationError(
                        'Signal id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {SIGNALS_TABLE}'
                ' WHERE tenant_id=? AND signal_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise SignalStorageError('Could not allocate signal id')

    def _fetch_locked(self, tenant_id, signal_id):
        return self._db.execute(
            f'SELECT * FROM {SIGNALS_TABLE}'
            ' WHERE tenant_id=? AND signal_id=?',
            (tenant_id, signal_id)).fetchone()

    @staticmethod
    def _public_signal(row):
        return {
            'tenant_id': row['tenant_id'],
            'signal_id': row['signal_id'],
            'source_type': row['source_type'],
            'source_id': row['source_id'],
            'source_label': row['source_label'],
            'licence_label': row['licence_label'],
            'title': row['title'],
            'detail': row['detail'],
            'corridor_label': row['corridor_label'],
            'route_label': row['route_label'],
            'restriction_label': row['restriction_label'],
            'severity': row['severity'],
            'state': row['state'],
            'is_detected': row['state'] == 'detected',
            'is_active': row['state'] == 'active',
            'is_resolved': row['state'] == 'resolved',
            'is_cancelled': row['state'] == 'cancelled',
            'is_terminal': row['state'] in ('resolved', 'cancelled'),
            'observed_at': row['observed_at'],
            'fingerprint': row['fingerprint'],
            'extraction_basis': row['extraction_basis'],
            'extractor_label': row['extractor_label'],
            'transport_calls': int(row['transport_calls']),
            'revision': int(row['revision']),
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'state_changed_at': row['state_changed_at'],
            'state_changed_by': row['state_changed_by'],
            'severity_changed_at': row['severity_changed_at'],
            'severity_changed_by': row['severity_changed_by'],
            'caller_supplied_labels_only': True,
            'licence_verified': False,
            'live_feed_verified': False,
            'external_calls': 0,
            'honesty_notice': HONESTY_NOTICE,
        }

    @staticmethod
    def _event_public(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise SignalStorageError(
                'Signal watcher storage unavailable') from None
        if not isinstance(detail, dict):
            raise SignalStorageError('Signal watcher storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'signal_id': row['signal_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, signal_id, action, actor, at,
                             detail):
        try:
            payload = json.dumps(
                detail, sort_keys=True, separators=(',', ':'),
                allow_nan=False, ensure_ascii=False)
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id, signal_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, signal_id, action, actor, at, payload))
        except (TypeError, ValueError, sqlite3.Error):
            raise SignalStorageError(
                'Signal watcher storage unavailable') from None

    def ingest_signal(self, tenant_id, extraction, *, source_label,
                      licence_label, actor=None, at=None, signal_id=None,
                      **extra):
        """Ingest one validated extraction; exact duplicate fingerprint skips."""
        if extra:
            raise SignalValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        source_clean, _ = _clean_label(source_label, 'source_label')
        licence_clean, _ = _clean_label(licence_label, 'licence_label')
        cleaned = _clean_extraction(extraction)
        actor = _clean_actor(actor)
        if signal_id is not None:
            signal_id = _clean_signal_id(signal_id)
        fingerprint = compute_fingerprint(cleaned)
        corridor_key = (
            _label_key(cleaned['corridor_label'])
            if cleaned['corridor_label'] is not None else None)
        route_key = (
            _label_key(cleaned['route_label'])
            if cleaned['route_label'] is not None else None)
        with self._lock:
            self._require_open()
            now = self._resolve_instant(at, 'at')
            stamp = _iso(now)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    f'SELECT * FROM {SIGNALS_TABLE}'
                    ' WHERE tenant_id=? AND fingerprint=?',
                    (tenant_id, fingerprint)).fetchone()
                if existing is not None:
                    self._db.commit()
                    return self._public_signal(existing)
                count = self._db.execute(
                    f'SELECT COUNT(*) FROM {SIGNALS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
                if count >= self._max_per_tenant:
                    self._rollback_quietly()
                    raise SignalLimitError(
                        'Per-tenant signal limit reached')
                if signal_id is not None:
                    if self._fetch_locked(tenant_id, signal_id) is not None:
                        self._rollback_quietly()
                        raise SignalConflictError(
                            'Signal id already exists')
                    allocated_id = signal_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {SIGNALS_TABLE}('
                    'tenant_id, signal_id, source_type, source_id,'
                    ' source_label, licence_label, title, detail,'
                    ' corridor_label, corridor_key, route_label, route_key,'
                    ' restriction_label, severity, state, observed_at,'
                    ' fingerprint, extraction_basis, extractor_label,'
                    ' transport_calls, revision, created_at, created_by,'
                    ' updated_at, updated_by, state_changed_at,'
                    ' state_changed_by, severity_changed_at,'
                    ' severity_changed_by)'
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'detected',?,?,?,?,?,1,"
                    '?,?,?,?,?,?,?,?)',
                    (tenant_id, allocated_id, cleaned['source_type'],
                     cleaned['source_id'], source_clean, licence_clean,
                     cleaned['title'], cleaned['detail'],
                     cleaned['corridor_label'], corridor_key,
                     cleaned['route_label'], route_key,
                     cleaned['restriction_label'], cleaned['severity'],
                     cleaned['observed_at'], fingerprint,
                     cleaned['extraction_basis'], cleaned['extractor_label'],
                     cleaned['transport_calls'], stamp, actor, stamp, actor,
                     stamp, actor, stamp, actor))
                self._append_event_locked(
                    tenant_id, allocated_id, 'ingested', actor, stamp, {
                        'fingerprint': fingerprint,
                        'source_type': cleaned['source_type'],
                        'source_id': cleaned['source_id'],
                        'source_label': source_clean,
                        'licence_label': licence_clean,
                        'corridor_label': cleaned['corridor_label'],
                        'route_label': cleaned['route_label'],
                        'restriction_label': cleaned['restriction_label'],
                        'severity': cleaned['severity'],
                        'state': 'detected',
                        'extraction_basis': cleaned['extraction_basis'],
                        'transport_calls': cleaned['transport_calls'],
                        'revision': 1,
                    })
                row = self._fetch_locked(tenant_id, allocated_id)
                self._db.commit()
            except SignalWatcherError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SignalStorageError(
                    'Signal watcher storage unavailable') from None
            return self._public_signal(row)

    def ingest_deterministic(self, tenant_id, source_type, payload, *,
                             source_label, licence_label, corridor_labels=None,
                             actor=None, at=None, **extra):
        """Parse one synthetic fixture deterministically and ingest it."""
        if extra:
            raise SignalValidationError(
                'Unsupported fields are not accepted')
        extraction = parse_deterministic(
            source_type, payload, corridor_labels=corridor_labels)
        return self.ingest_signal(
            tenant_id, extraction, source_label=source_label,
            licence_label=licence_label, actor=actor, at=at)

    def ingest_with_llm(self, tenant_id, source_type, payload, *, transport,
                        source_label, licence_label, corridor_labels=None,
                        model_label='injected_transport', actor=None,
                        at=None, **extra):
        """Extract through an injected transport and ingest the result."""
        if extra:
            raise SignalValidationError(
                'Unsupported fields are not accepted')
        extraction = extract_with_llm(
            source_type, payload, transport=transport,
            corridor_labels=corridor_labels, model_label=model_label)
        return self.ingest_signal(
            tenant_id, extraction, source_label=source_label,
            licence_label=licence_label, actor=actor, at=at)

    def get_signal(self, tenant_id, signal_id):
        """Return own-tenant public signal or None for missing/foreign."""
        tenant_id = _clean_tenant_id(tenant_id)
        signal_id = _clean_signal_id(signal_id)
        with self._lock:
            self._require_open()
            try:
                row = self._fetch_locked(tenant_id, signal_id)
            except sqlite3.Error:
                raise SignalStorageError(
                    'Signal watcher storage unavailable') from None
            return None if row is None else self._public_signal(row)

    def get_by_fingerprint(self, tenant_id, fingerprint):
        """Return own-tenant signal with exact fingerprint or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        if (not isinstance(fingerprint, str) or len(fingerprint) != 64
                or re.fullmatch(r'[0-9a-f]{64}', fingerprint) is None):
            raise SignalValidationError('fingerprint is invalid')
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {SIGNALS_TABLE}'
                    ' WHERE tenant_id=? AND fingerprint=?',
                    (tenant_id, fingerprint)).fetchone()
            except sqlite3.Error:
                raise SignalStorageError(
                    'Signal watcher storage unavailable') from None
            return None if row is None else self._public_signal(row)

    def list_signals(self, tenant_id, *, state=None, severity=None,
                     source_type=None, corridor_label=None,
                     matched_corridor_labels=None, limit=DEFAULT_LIST_LIMIT,
                     offset=0):
        """List own-tenant signals newest-first with validated filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if state is not None and state not in LIFECYCLE_STATES:
            raise SignalValidationError(
                'state must be one of: ' + ', '.join(LIFECYCLE_STATES))
        if severity is not None and severity not in SEVERITIES:
            raise SignalValidationError(
                'severity must be one of: ' + ', '.join(SEVERITIES))
        if source_type is not None and source_type not in SOURCE_TYPES:
            raise SignalValidationError(
                'source_type must be one of: ' + ', '.join(SOURCE_TYPES))
        corridor_key = None
        if corridor_label is not None:
            corridor_key = _clean_label(
                corridor_label, 'Corridor/route label')[1]
        if matched_corridor_labels is not None:
            matched = _normalise_corridor_lexicon(matched_corridor_labels)
            if not matched:
                raise SignalValidationError(
                    'matched_corridor_labels must contain at least one label')
        else:
            matched = None
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if state is not None:
            clauses.append('state=?')
            params.append(state)
        if severity is not None:
            clauses.append('severity=?')
            params.append(severity)
        if source_type is not None:
            clauses.append('source_type=?')
            params.append(source_type)
        if corridor_key is not None:
            clauses.append('(corridor_key=? OR route_key=?)')
            params.extend([corridor_key, corridor_key])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {SIGNALS_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at DESC, signal_id DESC',
                    tuple(params)).fetchall()
            except sqlite3.Error:
                raise SignalStorageError(
                    'Signal watcher storage unavailable') from None
            records = [self._public_signal(row) for row in rows]
        if matched is not None:
            records = [
                record for record in records
                if match_corridors(record, [label for label, _ in matched])
            ]
        return records[offset:offset + limit]

    def match_signals(self, tenant_id, corridor_labels, *, state=None,
                      severity=None, source_type=None,
                      limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return own-tenant signals matching any normalized corridor label."""
        return self.list_signals(
            tenant_id, state=state, severity=severity, source_type=source_type,
            matched_corridor_labels=corridor_labels, limit=limit, offset=offset)

    def active_signals(self, tenant_id, *, severity=None, source_type=None,
                       matched_corridor_labels=None,
                       limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return own-tenant signals whose caller-set state is active."""
        return self.list_signals(
            tenant_id, state='active', severity=severity,
            source_type=source_type,
            matched_corridor_labels=matched_corridor_labels,
            limit=limit, offset=offset)

    def set_state(self, tenant_id, signal_id, state, *, actor=None, at=None,
                  **extra):
        """Apply one legal state lifecycle transition and append one event."""
        if extra:
            raise SignalValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        signal_id = _clean_signal_id(signal_id)
        if state not in LIFECYCLE_STATES:
            raise SignalValidationError(
                'state must be one of: ' + ', '.join(LIFECYCLE_STATES))
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            now = self._resolve_instant(at, 'at')
            stamp = _iso(now)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, signal_id)
                if row is None:
                    self._rollback_quietly()
                    raise SignalNotFoundError('Signal not found')
                current = row['state']
                if state == current:
                    self._rollback_quietly()
                    raise SignalStateError('Signal is already in that state')
                legal = {
                    'detected': ('active', 'cancelled'),
                    'active': ('resolved', 'cancelled'),
                    'resolved': (),
                    'cancelled': (),
                }
                if state not in legal[current]:
                    self._rollback_quietly()
                    raise SignalStateError(
                        'Invalid signal state lifecycle transition')
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {SIGNALS_TABLE} SET state=?, state_changed_at=?,'
                    ' state_changed_by=?, updated_at=?, updated_by=?,'
                    ' revision=? WHERE tenant_id=? AND signal_id=?',
                    (state, stamp, actor, stamp, actor, revision, tenant_id,
                     signal_id))
                self._append_event_locked(
                    tenant_id, signal_id, 'state_changed', actor, stamp, {
                        'from_state': current,
                        'to_state': state,
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, signal_id)
                self._db.commit()
            except SignalWatcherError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SignalStorageError(
                    'Signal watcher storage unavailable') from None
            return self._public_signal(updated)

    def activate_signal(self, tenant_id, signal_id, *, actor=None, at=None):
        return self.set_state(
            tenant_id, signal_id, 'active', actor=actor, at=at)

    def resolve_signal(self, tenant_id, signal_id, *, actor=None, at=None):
        return self.set_state(
            tenant_id, signal_id, 'resolved', actor=actor, at=at)

    def cancel_signal(self, tenant_id, signal_id, *, actor=None, at=None):
        return self.set_state(
            tenant_id, signal_id, 'cancelled', actor=actor, at=at)

    def set_severity(self, tenant_id, signal_id, severity, *, actor=None,
                     at=None, **extra):
        """Update severity for a non-terminal signal and append one event."""
        if extra:
            raise SignalValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        signal_id = _clean_signal_id(signal_id)
        if severity not in SEVERITIES:
            raise SignalValidationError(
                'severity must be one of: ' + ', '.join(SEVERITIES))
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            now = self._resolve_instant(at, 'at')
            stamp = _iso(now)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, signal_id)
                if row is None:
                    self._rollback_quietly()
                    raise SignalNotFoundError('Signal not found')
                current_state = row['state']
                if current_state in ('resolved', 'cancelled'):
                    self._rollback_quietly()
                    raise SignalStateError(
                        'Terminal signal severity cannot be changed')
                current_severity = row['severity']
                if severity == current_severity:
                    self._rollback_quietly()
                    raise SignalStateError('Signal severity is unchanged')
                revision = int(row['revision']) + 1
                self._db.execute(
                    f'UPDATE {SIGNALS_TABLE} SET severity=?,'
                    ' severity_changed_at=?, severity_changed_by=?,'
                    ' updated_at=?, updated_by=?, revision=?'
                    ' WHERE tenant_id=? AND signal_id=?',
                    (severity, stamp, actor, stamp, actor, revision, tenant_id,
                     signal_id))
                self._append_event_locked(
                    tenant_id, signal_id, 'severity_changed', actor, stamp, {
                        'from_severity': current_severity,
                        'to_severity': severity,
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, signal_id)
                self._db.commit()
            except SignalWatcherError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise SignalStorageError(
                    'Signal watcher storage unavailable') from None
            return self._public_signal(updated)

    def list_history(self, tenant_id, signal_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """Chronological own-tenant append-only signal events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if signal_id is not None:
            signal_id = _clean_signal_id(signal_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise SignalValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if signal_id is not None:
            clauses.append('signal_id=?')
            params.append(signal_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {EVENTS_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                    tuple(params)).fetchall()
            except sqlite3.Error:
                raise SignalStorageError(
                    'Signal watcher storage unavailable') from None
            return [self._event_public(row) for row in rows]

    def list_events(self, tenant_id, signal_id=None, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        return self.list_history(
            tenant_id, signal_id=signal_id, action=action, limit=limit,
            offset=offset)

    def list_audit(self, tenant_id, signal_id=None, *, action=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        return self.list_history(
            tenant_id, signal_id=signal_id, action=action, limit=limit,
            offset=offset)

    def get_history(self, tenant_id, signal_id, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        return self.list_history(
            tenant_id, signal_id=signal_id, action=action, limit=limit,
            offset=offset)


PilotSignalWatcherStore = PilotSignalWatcherRegistry
SignalWatcherRegistry = PilotSignalWatcherRegistry
SignalWatcherStore = PilotSignalWatcherRegistry

__all__ = [
    'SIGNALS_TABLE', 'EVENTS_TABLE', 'SIGNAL_ID_PREFIX',
    'SIGNAL_ID_PATTERN', 'SOURCE_TYPES', 'SEVERITIES', 'LIFECYCLE_STATES',
    'EVENT_ACTIONS', 'RESTRICTION_LABELS', 'EXTRACTION_BASES',
    'DEFAULT_MAX_SIGNALS_PER_TENANT', 'HARD_MAX_SIGNALS_PER_TENANT',
    'HONESTY_NOTICE', 'SignalWatcherError', 'SignalValidationError',
    'SignalNotFoundError', 'SignalConflictError', 'SignalStateError',
    'SignalLimitError', 'SignalStorageError', 'compute_fingerprint',
    'parse_deterministic', 'build_llm_extraction_request',
    'extract_with_llm', 'match_corridors', 'PilotSignalWatcherRegistry',
    'PilotSignalWatcherStore', 'SignalWatcherRegistry', 'SignalWatcherStore',
]
