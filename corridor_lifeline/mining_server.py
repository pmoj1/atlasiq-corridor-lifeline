"""Isolated mining demo service. Does not start the desktop's live monitors."""
import argparse
import copy
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import csv
import io
import json
import math
import mimetypes
import os
from pathlib import Path
import posixpath
import re
import secrets
import signal
import sqlite3
import sys
import threading
import time
from urllib.parse import urlsplit, parse_qs, unquote
from datetime import datetime, timezone
from . import (feedback_loop, fuel_ingestion, mining, pilot_access_reviews,
               pilot_agent_facade, pilot_audit_integrity,
               pilot_billing_ledger,
               pilot_consent_registry, pilot_contracts,
               pilot_corridor_disruptions, pilot_cost_centres,
               pilot_credential_rotation,
               pilot_data_residency, pilot_deletion_requests,
               pilot_delivery_confirmations, pilot_delivery_windows,
               pilot_error_envelope, pilot_export_requests,
               pilot_fuel_cards, pilot_fuel_forecast, pilot_fuel_prices,
               pilot_fuel_thresholds, pilot_inspections,
               pilot_integration_health, pilot_invites,
               pilot_notification_prefs, pilot_onboarding_progress,
               pilot_operator_summary, pilot_options,
               pilot_password_resets, pilot_permits,
               pilot_quota_policy, pilot_rate_limit, pilot_readiness_checks,
               pilot_shift_roster, pilot_site_registry, pilot_sla_policy,
               pilot_supplier_registry, pilot_usage_metering, pilot_workflow,
               tenant_audit)
from .mining_ai import configuration, investigate_with_ai
from .pilot_data import (MAX_LIST_LIMIT, MAX_LIST_OFFSET, PilotQuotaExceeded, PilotStore,
                         observation_cutoff, utc_instant)
from .runtime_config import parse_dev_origins, validate_public_origin
from .tenant_auth import AuthError, TenantAuthStore, prepare_private_directory

ASSETS = Path(__file__).parent / 'dashboard_assets'
MAX_BODY = 32768
MAX_CSV_BODY = 1_000_000
REQUEST_TIMEOUT = 15
PILOT_COOKIE = 'atlasiq_pilot_session'
# Root scope lets the gateway deny legacy routes even in tokenless demo mode.
PILOT_COOKIE_PATH = '/'
PILOT_SESSION_SECONDS = 12 * 3600
PILOT_ONLY_BLOCKED_EXACT = frozenset({'/api/login', '/api/historical-replays', '/evidence-replays',
                                      '/sissingue-replay', '/reroute-demo'})
PERMISSIONS_POLICY = ("accelerometer=(), autoplay=(), camera=(), geolocation=(), gyroscope=(), "
                      "magnetometer=(), microphone=(), payment=(), usb=()")
HSTS_VALUE = 'max-age=31536000; includeSubDomains'
ERROR_CLASS_BY_STATUS = {
    400: 'BadRequest', 401: 'AuthenticationRequired', 403: 'Forbidden', 404: 'NotFound',
    405: 'MethodNotAllowed', 408: 'RequestTimeout', 409: 'Conflict', 422: 'ValidationError',
    429: 'RateLimited', 500: 'InternalServerError', 503: 'StorageUnavailable',
}
# Per-tenant buckets sized above the documented load harness maximum
# (8 workers x 20 rounds = 160 operations) so local max-load checks still run.
PILOT_WRITE_LIMIT = 240
PILOT_ROWS_LIMIT = 4000
PILOT_EXPORT_LIMIT = 240
PILOT_READING_LOOKUP_LIMIT = 240
# Per-tenant shared read bucket: documented max-load harness can issue up to
# 480 pilot GETs per tenant (session + runway + export across 8x20 worker rounds);
# 600 leaves bounded headroom while capping rapid read bursts. Public CSRF
# bootstrap is Host-validated and unauthenticated, so it uses a socket-peer bucket.
PILOT_READ_LIMIT = 600
PILOT_READ_PEER_LIMIT = 240
PILOT_BACKUP_DRILL_LIMIT = 2
# A305/A307/A312 live pilot API integration defaults. The A305 token buckets
# are sized above the legacy per-minute fixed windows so existing routes keep
# their historical 429 bodies/headers; the A307 counters enforce configurable
# operational quota limits with the module's documented defaults (no pricing).
PILOT_RATE_TENANT_CAPACITY = 2400
PILOT_RATE_TENANT_REFILL_PER_SECOND = 40.0
PILOT_READINESS_TIMEOUT_SECONDS = 2.0
PILOT_ERROR_ENVELOPE_HEADER = 'X-AtlasIQ-Error-Envelope'
PILOT_ERROR_ENVELOPE_MODE = 'structured'
_PILOT_ERROR_CATEGORY_BY_STATUS = {
    400: 'validation', 401: 'authentication', 403: 'forbidden', 404: 'not_found',
    405: 'forbidden', 408: 'validation', 409: 'conflict', 413: 'validation',
    415: 'validation', 422: 'validation', 429: 'rate_limit', 500: 'internal',
    501: 'forbidden', 503: 'storage_unavailable',
}
_COOKIE_NAME_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+\-.^_`|~]+$")
_PILOT_SITE_UNSET = object()
_PILOT_SUPPLIER_UNSET = object()
_PILOT_DELIVERY_WINDOW_UNSET = object()
_PILOT_FUEL_PRICE_UNSET = object()
_PILOT_FUEL_CARD_UNSET = object()


class PilotCredentialRotationRequired(Exception):
    """Valid login credential is blocked until forced rotation completes.

    No session token is issued or stored on this error; safe identity fields
    are carried only so a future rotation route can derive tenant scope from a
    trusted proof without accepting caller-supplied tenant ids.
    """

    def __init__(self, outcome=None):
        super().__init__('Credential rotation required before sign-in')
        outcome = outcome if isinstance(outcome, dict) else {}
        self.tenant_id = outcome.get('tenant_id')
        self.user_id = outcome.get('user_id')
        self.email = outcome.get('email')
        self.role = outcome.get('role')
        self.rotation_required = True


def pilot_structured_error_requested(headers, path):
    """True only for opt-in structured pilot error envelope requests.

    Existing pilot clients/tests pin the legacy two-field error body, so the
    A302 four-field envelope is enabled per request for pilot paths via
    ``X-AtlasIQ-Error-Envelope: structured`` while request-id handling is
    always active. Non-pilot paths and absent/other header values stay legacy.
    """
    if not isinstance(path, str) or not path.startswith('/api/pilot/'):
        return False
    try:
        value = headers.get(PILOT_ERROR_ENVELOPE_HEADER, '') if headers is not None else ''
    except Exception:
        return False
    return isinstance(value, str) and value.strip().lower() == PILOT_ERROR_ENVELOPE_MODE


def pilot_envelope_category_for_status(status):
    try:
        status = int(status)
    except (TypeError, ValueError, OverflowError):
        return 'internal'
    return _PILOT_ERROR_CATEGORY_BY_STATUS.get(
        status, 'validation' if 400 <= status < 500 else 'internal')


def parse_unique_cookies(header):
    """Parse a Cookie header strictly; reject malformed or duplicate names.

    Returns a dict on success, or None for malformed/ambiguous input. Duplicate
    same-name cookies (and quoted/control-character values) fail closed instead
    of resolving last-wins like http.cookies.SimpleCookie.
    """
    if header is None:
        return {}
    if not isinstance(header, str):
        return None
    if not header.strip():
        return {}
    parsed = {}
    for part in header.split(';'):
        part = part.strip()
        if not part:
            continue
        if '=' not in part:
            return None
        name, value = part.split('=', 1)
        name, value = name.strip(), value.strip()
        if not name or not _COOKIE_NAME_RE.fullmatch(name) or len(name) > 128:
            return None
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            return None
        if any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in value) or len(value) > 4096:
            return None
        if name in parsed:
            return None
        parsed[name] = value
    return parsed


def canonical_gate_path(path):
    """Canonical path for pilot-only gate matching (encoding/trailing/dots)."""
    value = path if isinstance(path, str) and path else '/'
    for _ in range(3):
        decoded = unquote(value)
        if decoded == value:
            break
        value = decoded
    value = value.replace('\\', '/')
    value = re.sub(r'/+', '/', value)
    if not value.startswith('/'):
        value = '/' + value
    normalized = posixpath.normpath(value)
    if normalized == '.':
        normalized = '/'
    if not normalized.startswith('/'):
        normalized = '/' + normalized
    if normalized != '/' and normalized.endswith('/'):
        normalized = normalized[:-1]
    return normalized


def route_for_log(path):
    """Route template for structured error logs; never query strings or IDs.

    Recognised routes keep fixed templates. Unrecognised paths collapse to a
    fixed placeholder instead of echoing caller-supplied path segments, which
    could contain customer site/reading IDs or other sensitive identifiers.
    """
    try:
        path = urlsplit(str(path or '')).path or '/'
    except (TypeError, ValueError):
        return '/{unmatched}'
    if path in {'/api/pilot/csrf', '/api/pilot/login', '/api/pilot/logout', '/api/pilot/session',
                '/api/pilot/sites', '/api/pilot/readings', '/api/pilot/audit',
                '/api/pilot/export.csv', '/api/pilot/readings/import',
                '/api/pilot/corridors', '/api/pilot/weather', '/api/pilot/hazards',
                '/api/pilot/feedback', '/api/pilot/feedback/summary',
                '/api/pilot/feedback/status', '/api/pilot/invites',
                '/api/pilot/agents', '/api/pilot/operator-summary',
                '/api/pilot/password-resets',
                '/api/pilot/password-resets/consume',
                '/api/pilot/approvals'}:
        return path
    if path.startswith('/api/pilot/approvals/'):
        parts = path[len('/api/pilot/approvals/'):].split('/')
        if len(parts) == 2 and parts[0] and parts[1] == 'decide':
            return '/api/pilot/approvals/{approval_id}/decide'
        return '/api/pilot/approvals/{unmatched}'
    if path.startswith('/api/pilot/invites/'):
        rest = path[len('/api/pilot/invites/'):]
        parts = rest.split('/')
        if len(parts) == 2 and parts[0] and parts[1] in ('resend', 'revoke'):
            return '/api/pilot/invites/{invite_id}/' + parts[1]
        return '/api/pilot/invites/{unmatched}'
    if path.startswith('/api/pilot/readings/'):
        rest = path[len('/api/pilot/readings/'):]
        if rest and '/' not in rest:
            return '/api/pilot/readings/{reading_id}'
        return '/api/pilot/readings/{unmatched}'
    if path.startswith('/api/pilot/sites/'):
        parts = path[len('/api/pilot/sites/'):].split('/')
        if len(parts) == 2 and parts[0] and parts[1] in ('runway', 'export.csv', 'readings'):
            return '/api/pilot/sites/{site_id}/' + parts[1]
        if len(parts) >= 2 and parts[0]:
            return '/api/pilot/sites/{site_id}/{unmatched}'
        return '/api/pilot/sites/{unmatched}'
    if path == '/api/pilot' or path.startswith('/api/pilot/'):
        return '/api/pilot/{unmatched}'
    prefix = '/api/v1/workflows/executions/'
    if path.startswith(prefix):
        parts = path[len(prefix):].split('/')
        if len(parts) == 2 and parts[0] and parts[1] in ('stream', 'approve', 'cancel'):
            return prefix + '{execution_id}/' + parts[1]
        if len(parts) >= 2 and parts[0]:
            return prefix + '{execution_id}/{unmatched}'
        return prefix + '{unmatched}'
    if path in {
        '/', '/mining', '/pilot', '/pilot/', '/office', '/office/',
        '/api/health', '/api/ready', '/api/login', '/api/historical-replays',
        '/api/v1', '/api/v1/', '/api/v1/sites', '/api/v1/health/ready',
        '/api/v1/operations/network', '/api/v1/sources/health',
        '/api/v1/intelligence/briefing', '/api/v1/ai/connection',
        '/api/v1/office/state', '/api/v1/continuity/scenarios',
        '/api/v1/workflows/registry', '/api/v1/workflows/executions',
        '/api/mining', '/api/mining/demo', '/api/mining/jobs',
        '/api/mining/monitor', '/api/mining/history', '/api/mining/network',
        '/api/mining/live-agents', '/api/mining/ai/connection',
        '/api/mining/calculate', '/api/mining/approval', '/api/mining/sources',
        '/api/mining/investigate', '/evidence-replays', '/sissingue-replay',
        '/reroute-demo',
    }:
        return path
    if path.startswith('/office/'):
        return '/office/{asset}'
    if path.startswith('/assets/'):
        return '/assets/{asset}'
    if path.startswith('/api/mining/jobs/') and path.count('/') == 4:
        return '/api/mining/jobs/{job_id}'
    if path.startswith('/api/mining/assessments/') and path.count('/') == 4:
        return '/api/mining/assessments/{assessment_id}'
    if path.startswith('/api/mining/incidents/'):
        parts = path[len('/api/mining/incidents/'):].split('/')
        if len(parts) == 2 and parts[0] and parts[1] == 'transition':
            return '/api/mining/incidents/{incident_id}/transition'
    if path.startswith('/api/mining/'):
        return '/api/mining/{unmatched}'
    if path.startswith('/api/v1/'):
        return '/api/v1/{unmatched}'
    if path.startswith('/api/'):
        return '/api/{unmatched}'
    return '/{unmatched}'


# Known pilot API route templates and the methods the handlers actually
# implement for them (GET/POST/DELETE only; no implicit HEAD/OPTIONS). Used
# only for 405 + Allow responses to otherwise-unsupported methods.
PILOT_ROUTE_ALLOWED_METHODS = {
    '/api/health': ('GET',),
    '/api/ready': ('GET',),
    '/api/pilot/audit': ('GET',),
    '/api/pilot/corridors': ('GET',),
    '/api/pilot/csrf': ('GET',),
    '/api/pilot/export.csv': ('GET',),
    '/api/pilot/feedback': ('GET', 'POST'),
    '/api/pilot/feedback/status': ('POST',),
    '/api/pilot/feedback/summary': ('GET',),
    '/api/pilot/hazards': ('GET',),
    '/api/pilot/login': ('POST',),
    '/api/pilot/logout': ('POST',),
    '/api/pilot/readings': ('GET', 'POST'),
    '/api/pilot/readings/import': ('POST',),
    '/api/pilot/readings/{reading_id}': ('GET',),
    '/api/pilot/session': ('GET',),
    '/api/pilot/sites': ('GET',),
    '/api/pilot/sites/{site_id}/export.csv': ('GET',),
    '/api/pilot/sites/{site_id}/readings': ('DELETE',),
    '/api/pilot/sites/{site_id}/runway': ('GET',),
    '/api/pilot/weather': ('GET',),
    '/api/pilot/invites': ('GET', 'POST'),
    '/api/pilot/invites/{invite_id}/resend': ('POST',),
    '/api/pilot/invites/{invite_id}/revoke': ('POST',),
    '/api/pilot/password-resets': ('POST',),
    '/api/pilot/password-resets/consume': ('POST',),
    '/api/pilot/agents': ('GET',),
    '/api/pilot/operator-summary': ('GET',),
    '/api/pilot/approvals': ('GET', 'POST'),
    '/api/pilot/approvals/{approval_id}/decide': ('POST',),
}


def pilot_route_allowed_methods(path):
    """Return supported methods for a known pilot route, else None."""
    try:
        template = route_for_log(path)
    except Exception:
        return None
    return PILOT_ROUTE_ALLOWED_METHODS.get(template)


class BodyReadTimeout(Exception):
    """The bounded request-body read deadline expired."""


def pilot_query_int(query, name, default, minimum, maximum):
    """Strict bounded integer query-param parser for pilot list endpoints.

    Accepts only one ASCII-decimal value with no sign/whitespace; duplicate,
    blank, non-numeric or out-of-range values raise ValueError (callers return
    one static generic 422 message without echoing the raw input).
    """
    values = query.get(name)
    if values is None:
        return default
    if not isinstance(values, list) or len(values) != 1:
        raise ValueError(name)
    raw = values[0]
    if (not isinstance(raw, str) or not raw or len(raw) > 12
            or not raw.isascii() or not raw.isdigit()):
        raise ValueError(name)
    value = int(raw)
    if not minimum <= value <= maximum:
        raise ValueError(name)
    return value


def pilot_query_choice(query, name, choices):
    """Strict optional enum query-param parser for pilot list endpoints.

    Absent returns None; duplicate, blank or unknown values raise ValueError so
    callers return one static generic 422 message without echoing raw input.
    """
    values = query.get(name)
    if values is None:
        return None
    if (not isinstance(values, list) or len(values) != 1
            or not isinstance(values[0], str) or values[0] not in choices):
        raise ValueError(name)
    return values[0]


def parse_pilot_only(value):
    """Strict flag: only literal 'true' or 'false' is accepted.

    Misconfiguration must fail closed (raise) rather than silently exposing
    legacy demo/agent surfaces in a pilot deployment.
    """
    if value not in ('true', 'false'):
        raise ValueError('ATLASIQ_PILOT_ONLY must be true or false')
    return value == 'true'


def validate_local_config(host, token, origin):
    """Validate local/nonloopback startup config and return canonical origin.

    Loopback development may run tokenless with no public origin or with an
    exact public HTTPS origin. Any non-loopback bind requires a 32-1024 char
    printable shared token and a valid public HTTPS origin, matching the cloud
    origin rules. Raises ValueError before any service or listener is created.
    """
    if not isinstance(host, str) or not host or any(ord(c) < 33 for c in host):
        raise ValueError('Configure a valid bind host')
    if not isinstance(token, str):
        token = ''
    if not isinstance(origin, str):
        origin = ''
    if host in ('127.0.0.1', 'localhost'):
        return validate_public_origin(origin) if origin else ''
    if not 32 <= len(token) <= 1024 or any(ord(c) < 33 or ord(c) > 126 for c in token):
        raise ValueError('Nonloopback requires a 32-1024 character printable ATLASIQ_ACCESS_TOKEN')
    if not origin:
        raise ValueError('Nonloopback requires an exact HTTPS ATLASIQ_PUBLIC_ORIGIN')
    return validate_public_origin(origin)


class GracefulHTTPServer(ThreadingHTTPServer):
    """Thread-per-request server that waits for in-flight requests on close."""

    daemon_threads = False


def _required_tables(path, required):
    try:
        uri = Path(path).resolve().as_uri() + '?mode=ro'
        db = sqlite3.connect(uri, uri=True, timeout=2)
        try:
            db.execute('PRAGMA query_only=ON')
            names = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            db.close()
        return set(required) <= names
    except (OSError, ValueError, TypeError, sqlite3.Error):
        return False


def stamp():
    return datetime.now(timezone.utc).isoformat()


_SUMMARY_READ_ONLY_NOTICE = (
    'Read-only pilot reference summary. Synthetic/fictional or cached public '
    'prototype data only; not a live verified closure, weather observation, '
    'hazard warning or operational instruction. Unknown or unlicensed data is '
    'marked unavailable; no BOM data or commercial BOM use is claimed.')
_SUMMARY_WEATHER_HOUR_FIELDS = (
    'time', 'rain_mm', 'wind_kmh', 'temp_c', 'exposure', 'rh_pct',
    'dewpoint_c', 'pressure_hpa', 'wind_direction_deg', 'cloud_pct')


def _summary_dt(value):
    if not isinstance(value, str) or not value or len(value) > 80:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _summary_iso(value):
    parsed = _summary_dt(value)
    return None if parsed is None else parsed.isoformat(timespec='microseconds')


def _summary_text(value, limit=1000):
    if not isinstance(value, str):
        return None
    limit = max(0, int(limit))
    return ''.join(ch for ch in value if ord(ch) >= 32 or ch in '\t\n\r')[:limit]


def _summary_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number):
        return None
    return value if isinstance(value, int) else number


def _summary_bool(value):
    return value if type(value) is bool else False


def _summary_int(value):
    return value if type(value) is int and value >= 0 else 0


def _summary_gaps(value, limit=10):
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        if isinstance(item, str):
            text = _summary_text(item, 1000)
            if text:
                result.append(text)
        if len(result) >= limit:
            break
    return result


def build_pilot_rate_limiter(clock=None):
    """Build the A305 per-tenant/per-route limiter used by pilot routes.

    Tenant buckets are a superset of the legacy per-minute fixed windows;
    route buckets mirror the existing rough read/write/export classes. The
    clock is a callable wrapper so existing monotonic-clock test patches keep
    working when the limiter is checked at request time.
    """
    if clock is None:
        clock = lambda: time.monotonic()
    token_bucket = pilot_rate_limit.TokenBucketPolicy
    route_policies = {}

    def add_routes(routes, capacity):
        policy = token_bucket(
            capacity=int(capacity), refill_per_second=capacity / 60.0)
        for route in routes:
            # A305 route names start alphanumeric (no leading slash).
            route_policies[route.lstrip('/')] = policy

    add_routes((
        '/api/pilot/session', '/api/pilot/sites', '/api/pilot/readings',
        '/api/pilot/readings/{reading_id}',
        '/api/pilot/sites/{site_id}/runway', '/api/pilot/audit',
        '/api/pilot/corridors', '/api/pilot/weather', '/api/pilot/hazards',
        '/api/pilot/feedback', '/api/pilot/feedback/summary',
        '/api/pilot/invites', '/api/pilot/agents',
        '/api/pilot/operator-summary', '/api/pilot/approvals',
    ), PILOT_READ_LIMIT)
    add_routes((
        '/api/pilot/readings/import', '/api/pilot/feedback/status',
        '/api/pilot/sites/{site_id}/readings',
        '/api/pilot/invites/{invite_id}/resend',
        '/api/pilot/invites/{invite_id}/revoke',
        '/api/pilot/password-resets',
        '/api/pilot/password-resets/consume',
        '/api/pilot/approvals/{approval_id}/decide',
    ), PILOT_WRITE_LIMIT)
    # `/api/pilot/invites` GET+POST share the read-class route bucket tuned
    # above (same single-route-name pattern as `/api/pilot/feedback`).
    add_routes((
        '/api/pilot/export.csv', '/api/pilot/sites/{site_id}/export.csv',
    ), PILOT_EXPORT_LIMIT)
    return pilot_rate_limit.PilotRateLimiter(
        tenant_policy=token_bucket(
            capacity=PILOT_RATE_TENANT_CAPACITY,
            refill_per_second=PILOT_RATE_TENANT_REFILL_PER_SECOND),
        route_policies=route_policies,
        clock=clock,
    )


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('CREATE TABLE IF NOT EXISTS assessments (id TEXT PRIMARY KEY, payload TEXT NOT NULL); '
                             'CREATE TABLE IF NOT EXISTS approvals (id TEXT PRIMARY KEY, assessment_id TEXT NOT NULL, payload TEXT NOT NULL); '
                             'CREATE TABLE IF NOT EXISTS investigations (id TEXT PRIMARY KEY, assessment_id TEXT NOT NULL, payload TEXT NOT NULL);')

    def connect(self):
        return sqlite3.connect(self.path, timeout=5)

    def save(self, scenario):
        assessment = mining.investigate(scenario)
        assessment['scenario'] = copy.deepcopy(scenario)
        raw = json.dumps(assessment, sort_keys=True, allow_nan=False)
        key = hashlib.sha256(raw.encode()).hexdigest()
        assessment['assessment_id'] = key
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO assessments VALUES (?, ?)', (key, json.dumps(assessment)))
        return assessment

    def load(self, key):
        with self.connect() as db:
            row = db.execute('SELECT payload FROM assessments WHERE id=?', (key,)).fetchone()
        if not row:
            raise ValueError('Assessment not found. Calculate or load the demo first.')
        return json.loads(row[0])

    def approve(self, body):
        assessment = self.load(body.get('assessment_id', ''))
        option_id = body.get('option_id')
        if option_id not in {o['id'] for o in assessment['comparison']['options']}:
            raise ValueError('Choose an option from this exact assessment')
        if body.get('decision') not in ('approved', 'rejected'):
            raise ValueError('Decision must be approved or rejected')
        for field in ('reviewer', 'reason'):
            if not isinstance(body.get(field), str) or not 1 <= len(body[field].strip()) <= 1000:
                raise ValueError('Reviewer and reason are required (up to 1000 characters)')
        result = {k: body[k] for k in ('assessment_id', 'option_id', 'decision', 'reviewer', 'reason')}
        result.update(id=secrets.token_hex(16), recorded_at=stamp(), execution_status='not_executed',
                      notice='Demo review record only. Reviewer name is self-reported; no dispatch, purchase or operational instruction sent.')
        with self.connect() as db:
            db.execute('INSERT INTO approvals VALUES (?,?,?)', (result['id'], result['assessment_id'], json.dumps(result)))
        return result

    def save_investigation(self, result):
        result = copy.deepcopy(result)
        result['recorded_at'] = stamp()
        raw = json.dumps(result, sort_keys=True, allow_nan=False)
        result['investigation_id'] = hashlib.sha256(raw.encode()).hexdigest()
        with self.connect() as db:
            db.execute('INSERT INTO investigations VALUES (?,?,?)',
                       (result['investigation_id'], result['assessment_id'], json.dumps(result)))
        return result

    def history(self):
        with self.connect() as db:
            assessments = [json.loads(row[0]) for row in db.execute('SELECT payload FROM assessments ORDER BY rowid DESC LIMIT 50')]
            approvals = [json.loads(row[0]) for row in db.execute('SELECT payload FROM approvals ORDER BY rowid DESC LIMIT 50')]
            investigations = [json.loads(row[0]) for row in db.execute('SELECT payload FROM investigations ORDER BY rowid DESC LIMIT 50')]
        return {'assessments': [{k: row.get(k) for k in ('assessment_id', 'title', 'as_of', 'mode')} for row in assessments],
                'approvals': approvals,
                'investigations': [{'investigation_id': row['investigation_id'], 'assessment_id': row['assessment_id'],
                                    'recorded_at': row['recorded_at'], 'ai_status': row.get('ai', {}).get('status')} for row in investigations]}


class MiningService:
    def __init__(self, data_dir, access_token='', public_origin='', pilot_only=False,
                 auth_iterations=None, cors_dev_origins=()):
        if not isinstance(pilot_only, bool):
            raise ValueError('pilot_only must be true or false')
        dev_origins = parse_dev_origins(cors_dev_origins)
        if public_origin and dev_origins:
            raise ValueError('Development CORS origins are not allowed with a public origin')
        self.cors_dev_origins = dev_origins
        self.data_dir = Path(data_dir)
        prepare_private_directory(self.data_dir)
        self.store = Store(self.data_dir / 'mining.sqlite3')
        self.pilot_only = pilot_only
        auth_kwargs = {} if auth_iterations is None else {'iterations': int(auth_iterations)}
        self.auth = TenantAuthStore(str(self.data_dir / 'auth.sqlite3'), **auth_kwargs)
        self.pilot_store = PilotStore(self.data_dir / 'pilot.sqlite3')
        self.feedback_store = feedback_loop.FeedbackStore(
            self.data_dir / 'pilot.sqlite3')
        # A448 wiring: A439 tenant invites and A444 password-reset tokens
        # share the existing private pilot.sqlite3 backup/restore set. Raw
        # tokens are returned once by responses only; never logged or cached.
        self.pilot_invites = pilot_invites.PilotInviteRegistry(
            str(self.data_dir / 'pilot.sqlite3'))
        self.pilot_password_resets = (
            pilot_password_resets.PilotPasswordResetRegistry(
                str(self.data_dir / 'pilot.sqlite3')))
        # Tenant-scoped generic security audit shares the existing private
        # pilot.sqlite3 backup/restore set (same pattern as FeedbackStore).
        self.tenant_audit = tenant_audit.TenantAuditLog(
            self.data_dir / 'pilot.sqlite3')
        # A307 tenant-scoped usage ledger/counters (api_calls/documents/
        # exports) share the existing private pilot.sqlite3 backup/restore set.
        # Quotas are operational unit limits only; no pricing/billing fields.
        self.usage_metering = pilot_usage_metering.UsageMeteringStore(
            str(self.data_dir / 'pilot.sqlite3'))
        # A336 wiring: A326 deletion-request workflow and A330 export-request
        # registry share the existing private pilot.sqlite3 backup/restore set
        # (no extra database file); both remain tenant-scoped via callers that
        # derive tenant_id only from the authenticated principal.
        self.deletion_requests = pilot_deletion_requests.PilotDeletionRequestStore(
            str(self.data_dir / 'pilot.sqlite3'))
        self.export_requests = pilot_export_requests.PilotExportRequestRegistry(
            str(self.data_dir / 'pilot.sqlite3'))
        # A344 wiring: A332/A333/A334/A335/A337/A338 tenant registries share
        # the existing private pilot.sqlite3 backup/restore set (no extra DB
        # file). All tenant/actor/user identity is derived by service methods
        # from the authenticated principal only. Data-residency allowlist
        # defaults to clearly-labelled synthetic example regions until a
        # founder/legal-approved allowlist is configured in a later lane.
        self.onboarding_progress = (
            pilot_onboarding_progress.PilotOnboardingProgressStore(
                str(self.data_dir / 'pilot.sqlite3')))
        self.integration_health = (
            pilot_integration_health.IntegrationHealthStore(
                str(self.data_dir / 'pilot.sqlite3')))
        self.data_residency = (
            pilot_data_residency.PilotDataResidencyRegistry(
                str(self.data_dir / 'pilot.sqlite3')))
        self.consent_registry = (
            pilot_consent_registry.PilotConsentRegistry(
                str(self.data_dir / 'pilot.sqlite3')))
        self.quota_policies = (
            pilot_quota_policy.PilotQuotaPolicyRegistry(
                str(self.data_dir / 'pilot.sqlite3')))
        self.notification_prefs = (
            pilot_notification_prefs.PilotNotificationPreferenceStore(
                str(self.data_dir / 'pilot.sqlite3')))
        # A356 wiring: A345 fuel thresholds, A346 site registry, A347 delivery
        # confirmations, A348 access reviews and A349 SLA policy registries
        # share the existing private pilot.sqlite3 backup/restore set (no extra
        # database file). Tenant/actor identity is derived by service methods
        # from the authenticated principal only; the site allowlist retains
        # its clearly-labelled synthetic example-only default.
        self.fuel_thresholds = pilot_fuel_thresholds.PilotFuelThresholdStore(
            str(self.data_dir / 'pilot.sqlite3'))
        self.site_registry = pilot_site_registry.PilotSiteRegistry(
            str(self.data_dir / 'pilot.sqlite3'))
        self.delivery_confirmations = (
            pilot_delivery_confirmations.PilotDeliveryConfirmationStore(
                str(self.data_dir / 'pilot.sqlite3')))
        self.access_reviews = (
            pilot_access_reviews.PilotAccessReviewRegistry(
                str(self.data_dir / 'pilot.sqlite3')))
        self.sla_policies = pilot_sla_policy.PilotSlaPolicyStore(
            str(self.data_dir / 'pilot.sqlite3'))
        # A362 wiring: A351 supplier registry, A352 delivery windows, A353
        # fuel forecast, A354 contracts and A355 billing ledger share the
        # existing private pilot.sqlite3 backup/restore set (no extra database
        # file). Tenant/actor identity is derived by service methods from the
        # authenticated principal only; supplier service-area labels retain
        # their clearly-labelled synthetic example-only default.
        self.supplier_registry = pilot_supplier_registry.PilotSupplierRegistry(
            str(self.data_dir / 'pilot.sqlite3'))
        self.delivery_windows = pilot_delivery_windows.PilotDeliveryWindowStore(
            str(self.data_dir / 'pilot.sqlite3'))
        self.fuel_forecast = pilot_fuel_forecast.PilotFuelForecastStore(
            str(self.data_dir / 'pilot.sqlite3'))
        self.contracts = pilot_contracts.PilotContractRegistry(
            str(self.data_dir / 'pilot.sqlite3'))
        self.billing_ledger = pilot_billing_ledger.PilotBillingLedger(
            str(self.data_dir / 'pilot.sqlite3'))
        # A375 wiring: A366 cost centres, A367 inspections, A370 fuel cards,
        # A371 shift roster, A372 fuel prices, A373 permits and A374 corridor
        # disruptions share the existing private pilot.sqlite3 backup/restore
        # set (no extra database file). Tenant/actor identity is derived by
        # service methods from the authenticated principal only; fuel-grade
        # example-only labels and label-only permit/card/caller-label honesty
        # metadata remain explicit.
        self.cost_centres = pilot_cost_centres.PilotCostCentreRegistry(
            str(self.data_dir / 'pilot.sqlite3'))
        self.corridor_disruptions = (
            pilot_corridor_disruptions.PilotCorridorDisruptionRegistry(
                str(self.data_dir / 'pilot.sqlite3')))
        self.inspections = pilot_inspections.PilotInspectionRegistry(
            str(self.data_dir / 'pilot.sqlite3'))
        self.fuel_cards = pilot_fuel_cards.PilotFuelCardRegistry(
            str(self.data_dir / 'pilot.sqlite3'))
        self.shift_roster = pilot_shift_roster.PilotShiftRosterRegistry(
            str(self.data_dir / 'pilot.sqlite3'))
        self.fuel_prices = pilot_fuel_prices.PilotFuelPriceRegistry(
            str(self.data_dir / 'pilot.sqlite3'))
        self.permits = pilot_permits.PilotPermitRegistry(
            str(self.data_dir / 'pilot.sqlite3'))
        # A517 wiring: read-only pilot agent facade shares the existing private
        # pilot.sqlite3 backup/restore set. It owns no tables of its own and
        # composes the five agent stores read-only; no demo or customer data is
        # seeded in production paths, so summaries reflect only stored tenant
        # records (empty summaries when none exist).
        self.agent_facade = pilot_agent_facade.PilotAgentFacade(
            str(self.data_dir / 'pilot.sqlite3'))
        # A528 wiring: read-only tenant operator summary composes the A504
        # agent facade, A520 agent health and A521 audit mirror verification
        # over the existing private pilot.sqlite3 (no extra database or seed
        # data; missing/corrupt sections degrade fixed secret-free per
        # section). Constructor opens no files and performs no writes.
        self.operator_summary = (
            pilot_operator_summary.PilotOperatorSummaryComposer(
                str(self.data_dir / 'pilot.sqlite3')))
        # Approval workflow (three human gates: spend/dispatch/lodgement)
        # shares the existing private pilot.sqlite3 backup/restore set.
        # Tenant/actor identity is derived from the authenticated principal
        # only; the engine never auto-approves and makes no external calls.
        self.workflow_store = pilot_workflow.PilotWorkflowStore(
            str(self.data_dir / 'pilot.sqlite3'))
        self.pilot_usage_limits = dict(
            pilot_usage_metering.DEFAULT_QUOTA_LIMITS)
        self.pilot_usage_warning_percent = (
            pilot_usage_metering.DEFAULT_WARNING_PERCENT)
        # A308 optional disk/config diagnostics (service-level; /api/ready
        # keeps its pinned legacy response contract).
        self.pilot_min_free_bytes = 0
        # A301 forced first-login credential rotation shares the existing
        # private auth.sqlite3 backup/restore set; states are flags only.
        self.credential_rotation = pilot_credential_rotation.CredentialRotationStore(
            self.data_dir, auth_iterations=auth_iterations)
        # Reuse the service's existing TenantAuthStore connection so login
        # lockout/session clock behavior and transaction visibility match the
        # pre-existing pilot routes (one auth.sqlite3 connection, existing
        # backup set, no new database file).
        self.credential_rotation._auth = self.auth
        self.access_token = access_token
        self.public_origin = public_origin.rstrip('/')
        self.csrf = secrets.token_urlsafe(32)
        self.sessions = {}
        self.lock = threading.Lock()
        self.limits = {}
        # A305 deterministic-clock limiter (legacy self.limits fixed-window
        # checks remain for backwards-compatible 429 bodies/headers).
        self.pilot_rate_limiter = build_pilot_rate_limiter()
        self.pilot_write_limit = PILOT_WRITE_LIMIT
        self.pilot_rows_limit = PILOT_ROWS_LIMIT
        self.pilot_export_limit = PILOT_EXPORT_LIMIT
        self.pilot_lookup_limit = PILOT_READING_LOOKUP_LIMIT
        self.pilot_read_limit = PILOT_READ_LIMIT
        self.pilot_read_peer_limit = PILOT_READ_PEER_LIMIT
        self.pilot_backup_drill_limit = PILOT_BACKUP_DRILL_LIMIT
        self._backup_drill_run_lock = threading.Lock()
        self._backup_drill_states = {}
        self.pilot_login_local_peer_limit = 20
        self.pilot_login_proxy_peer_limit = 240
        self.pilot_login_account_limit = 20
        self.closing = threading.Event()
        self.request_timeout = REQUEST_TIMEOUT
        self._closed = False
        self._close_lock = threading.Lock()
        self.source_state = {'status': 'not_fetched', 'evidence': [],
                             'error': None, 'notice': 'No real source check yet. The flood scenario remains synthetic.'}
        from .mining_jobs import JobManager
        self.jobs = JobManager(self)
        self._monitor = None
        self._live_agents = None
        self._typed_api = None
        self._workflows = None
        self._global_intelligence = None
        self._hazard_intelligence = None
        self._open_operations = None
        self._news_intelligence = None
        self._chief = None
        self._chief_monitor = None
        from .mining_domain import Domain
        self.domain = Domain(self.store)

    @property
    def monitor(self):
        with self.lock:
            if self._monitor is None:
                from .mining_monitor import Monitor
                self._monitor = Monitor(self.store.path.parent / 'weather-monitor.json')
            return self._monitor

    def close(self):
        self.closing.set()
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        if self._chief_monitor is not None:
            self._chief_monitor.close()
        if self._chief is not None:
            self._chief.close()
        if self._news_intelligence is not None:
            self._news_intelligence.close()
        if self._hazard_intelligence is not None:
            self._hazard_intelligence.close()
        if self._open_operations is not None:
            self._open_operations.close()
        if self._global_intelligence is not None:
            self._global_intelligence.close()
        if self._workflows is not None:
            self._workflows.close()
        if self._live_agents is not None:
            self._live_agents.stop()
        self.jobs.shutdown()
        if self._monitor is not None:
            self._monitor.stop()
        try:
            self.credential_rotation.close()
        except sqlite3.Error:
            pass
        try:
            self.feedback_store.close()
        except sqlite3.Error:
            pass
        try:
            self.tenant_audit.close()
        except sqlite3.Error:
            pass
        try:
            self.usage_metering.close()
        except (sqlite3.Error, pilot_usage_metering.UsageMeteringError):
            pass
        try:
            self.deletion_requests.close()
        except (sqlite3.Error, pilot_deletion_requests.DeletionRequestError):
            pass
        try:
            self.export_requests.close()
        except (sqlite3.Error, pilot_export_requests.ExportRequestError):
            pass
        for store in (self.onboarding_progress, self.integration_health,
                      self.data_residency, self.consent_registry,
                      self.quota_policies, self.notification_prefs,
                      self.fuel_thresholds, self.site_registry,
                      self.delivery_confirmations, self.access_reviews,
                      self.sla_policies, self.supplier_registry,
                      self.delivery_windows, self.fuel_forecast,
                      self.contracts, self.billing_ledger,
                      self.cost_centres, self.corridor_disruptions,
                      self.inspections, self.fuel_cards,
                      self.shift_roster, self.fuel_prices, self.permits,
                      self.agent_facade, self.operator_summary,
                      self.workflow_store,
                      self.pilot_invites, self.pilot_password_resets):
            try:
                store.close()
            except (sqlite3.Error, ValueError, OSError):
                pass
        try:
            self.pilot_store.close()
        except sqlite3.Error:
            pass
        try:
            self.auth.close()
        except sqlite3.Error:
            pass

    def _pilot_store_readiness_check(self, name, database):
        """A308 store_check with a tiny retry for transient SQLite lock reads.

        The probe remains read-only (mode=ro) and returns only safe structural
        detail; readiness_status maps its status into the pinned legacy keys.
        """
        base = pilot_readiness_checks.store_check(
            self.data_dir, required_databases=(database,), name=name,
            required=True)

        def probe():
            result = base.probe()
            for _ in range(2):
                if (isinstance(result, dict) and result.get('status')
                        == pilot_readiness_checks.STATUS_OK):
                    break
                time.sleep(0.02)
                result = base.probe()
            return result

        return pilot_readiness_checks.DependencyCheck(
            name=name, probe=probe, required=True)

    def _pilot_ledger_readiness_check(self):
        def probe():
            try:
                from .mining_schema import ledger_schema_status
                ready = bool(ledger_schema_status(
                    self.data_dir / 'mining.sqlite3')['ready'])
            except Exception:
                ready = False
            if ready:
                return {'status': pilot_readiness_checks.STATUS_OK,
                        'code': 'ledger_ok', 'detail': 'ledger schema ready'}
            return {'status': pilot_readiness_checks.STATUS_FAILED,
                    'code': 'ledger_not_ready',
                    'detail': 'ledger schema not ready'}

        return pilot_readiness_checks.DependencyCheck(
            name='ledger', probe=probe, required=True)

    def readiness_status(self):
        """Read-only readiness for the stores this process actually serves.

        A308/A312 wiring: store/ledger checks run through the composable
        readiness runner with per-check timeout/exception isolation. The
        returned body keeps the pinned legacy contract (service/status/mode/
        checks with auth_store/pilot_store/ledger) and exposes no paths,
        secrets or check detail text. Never creates or migrates a database,
        performs provider work or exposes filesystem paths. Pilot-only mode
        checks auth + pilot stores (the legacy ledger is not exposed there);
        demo mode also checks the ledger schema.
        """
        mode = 'pilot' if self.pilot_only else 'synthetic'
        checks = {'auth_store': 'failed', 'pilot_store': 'failed',
                  'ledger': 'not_checked' if self.pilot_only else 'failed'}
        if self.closing.is_set():
            return {'service': 'AtlasIQ', 'status': 'not_ready', 'mode': mode,
                    'checks': checks}, 503
        check_list = [
            self._pilot_store_readiness_check('auth_store', 'auth.sqlite3'),
            self._pilot_store_readiness_check('pilot_store', 'pilot.sqlite3'),
        ]
        if not self.pilot_only:
            check_list.append(self._pilot_ledger_readiness_check())
        report = pilot_readiness_checks.run_readiness_checks(
            check_list, timeout_seconds=PILOT_READINESS_TIMEOUT_SECONDS)
        for item in report['checks']:
            if item['name'] in checks:
                checks[item['name']] = (
                    'ok' if item['status'] == pilot_readiness_checks.STATUS_OK
                    else 'failed')
        ready = report['verdict'] == pilot_readiness_checks.VERDICT_READY
        return {'service': 'AtlasIQ', 'status': 'ready' if ready else 'not_ready',
                'mode': mode, 'checks': checks}, 200 if ready else 503

    def pilot_readiness_diagnostics(self):
        """A308 composable diagnostics including optional config/disk checks.

        Service-level report (no new HTTP route); legacy /api/ready body stays
        unchanged. Config checks list missing variable names only, never
        values; disk details contain byte counts only, never paths.
        """
        mode = 'pilot' if self.pilot_only else 'synthetic'
        check_list = [
            self._pilot_store_readiness_check('auth_store', 'auth.sqlite3'),
            self._pilot_store_readiness_check('pilot_store', 'pilot.sqlite3'),
        ]
        if not self.pilot_only:
            check_list.append(self._pilot_ledger_readiness_check())
        config_values = {
            'ATLASIQ_PUBLIC_ORIGIN': self.public_origin,
            'ATLASIQ_ACCESS_TOKEN': self.access_token,
        }
        check_list.append(pilot_readiness_checks.config_presence_check(
            config_values, required_keys=(),
            optional_keys=('ATLASIQ_PUBLIC_ORIGIN', 'ATLASIQ_ACCESS_TOKEN'),
            name='config', required=False))
        check_list.append(pilot_readiness_checks.disk_space_check(
            self.data_dir, int(self.pilot_min_free_bytes),
            name='disk_space', required=False))
        report = pilot_readiness_checks.run_readiness_checks(
            check_list, timeout_seconds=PILOT_READINESS_TIMEOUT_SECONDS)
        return {'service': 'AtlasIQ', 'mode': mode, **report}

    @property
    def global_intelligence(self):
        with self.lock:
            if self._global_intelligence is None:
                from .global_intelligence import GlobalIntelligence
                self._global_intelligence = GlobalIntelligence(self.store.path.parent / 'global-intelligence.json')
            return self._global_intelligence

    @property
    def hazard_intelligence(self):
        with self.lock:
            if self._hazard_intelligence is None:
                from .hazard_intelligence import HazardIntelligence
                self._hazard_intelligence = HazardIntelligence(self.store.path.parent / 'hazard-intelligence.json')
            return self._hazard_intelligence

    @property
    def open_operations(self):
        with self.lock:
            if self._open_operations is None:
                from .open_operations import OpenOperations
                self._open_operations = OpenOperations(self.store.path.parent / 'open-operations.json')
            return self._open_operations

    @property
    def news_intelligence(self):
        with self.lock:
            if self._news_intelligence is None:
                from .news_intelligence import NewsIntelligence
                self._news_intelligence = NewsIntelligence(self.store.path.parent / 'news-intelligence.json')
            return self._news_intelligence

    @property
    def chief_monitor(self):
        with self.lock:
            if self._chief_monitor is None:
                from .chief_monitor import ChiefMonitor
                self._chief_monitor = ChiefMonitor(self)
            return self._chief_monitor

    @property
    def chief(self):
        with self.lock:
            if self._chief is None:
                from .chief_of_staff import ChiefOfStaff
                from .chief_tools import ChiefExecutor
                self._chief = ChiefOfStaff(self, executor=ChiefExecutor(self))
            return self._chief

    @property
    def workflows(self):
        with self.lock:
            if self._workflows is None:
                from .workflow_engine import WorkflowEngine
                self._workflows = WorkflowEngine(self)
            return self._workflows

    def typed_request(self, method, path, headers, body=None):
        try:
            from .api_v1 import create_app, dispatch
        except ImportError:
            return {'error': 'Typed API dependencies unavailable. Use the documented project environment.'}, 503
        with self.lock:
            if self._typed_api is None:
                self._typed_api = create_app(self)
            app = self._typed_api
        raw = json.dumps(body, allow_nan=False).encode() if body is not None else b''
        return dispatch(app, method, path, headers, raw)

    def _source_public(self):
        # Cached sources are aged at read time; this performs no collection.
        return self.live_agents.snapshot()['source_context']

    @property
    def live_agents(self):
        with self.lock:
            if self._live_agents is None:
                from .mining_live_agents import LiveAgents
                self._live_agents = LiveAgents(self)
                self._live_agents.start()
            return self._live_agents

    def limited(self, key, limit=10, cost=1):
        with self.lock:
            now = time.monotonic()
            self.limits = {k: v for k, v in self.limits.items() if now - v[0] < 60}
            since, count = self.limits.get(key, (now, 0))
            count = int(count)
            cost = max(1, int(cost))
            self.limits[key] = (since, count + cost)
            return count + cost > limit

    # ---- A305/A307 live pilot route integration (rate limit, usage, quota) ----
    def _pilot_usage_event_id(self, request_id, prefix):
        if not isinstance(request_id, str) or not request_id:
            return None
        digest = hashlib.sha256(
            request_id.encode('utf-8', 'backslashreplace')).hexdigest()
        return f'{prefix}-{digest[:32]}'

    def _record_pilot_usage(self, tenant_id, metric, *, event_id=None,
                            quantity=1):
        """Best-effort own-tenant usage event; never breaks request handling."""
        store = getattr(self, 'usage_metering', None)
        if store is None or not tenant_id:
            return None
        try:
            if event_id:
                try:
                    return store.record_event(
                        tenant_id, metric, event_id=event_id, quantity=quantity)
                except pilot_usage_metering.UsageEventConflict:
                    pass
            return store.record_event(
                tenant_id, metric, quantity=quantity)
        except (pilot_usage_metering.UsageMeteringError, sqlite3.Error,
                OSError, ValueError, TypeError):
            return None

    def pilot_record_api_call(self, principal, *, request_id=None):
        """Record one successful authenticated pilot API call for this tenant."""
        if not isinstance(principal, dict):
            return None
        try:
            self.auth.require_tenant(principal, principal.get('tenant_id'))
        except (AuthError, ValueError, TypeError, OSError, sqlite3.Error):
            return None
        return self._record_pilot_usage(
            principal['tenant_id'], 'api_calls',
            event_id=self._pilot_usage_event_id(request_id, 'api'))

    def pilot_usage_status(self, principal, *, period=None, at=None):
        """Own-tenant A307 counters for the requested/clamped UTC period."""
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        return self.usage_metering.get_usage(
            principal['tenant_id'], period=period, at=at)

    def pilot_quota_status(self, principal, *, period=None, at=None,
                           limits=None):
        """Own-tenant A307 quota evaluation (no pricing/billing fields)."""
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        if limits is None:
            limits = self.pilot_usage_limits
        return self.usage_metering.evaluate_quota(
            principal['tenant_id'], limits, period=period, at=at,
            warning_percent=self.pilot_usage_warning_percent)

    def pilot_request_gate(self, principal, path, *, cost=1):
        """Check A305 limiter + A307 api_calls quota for an authenticated route.

        Returns ``(allowed, reason, headers)``. This check is side-effect free
        on the usage ledger (successful mutating routes record explicitly).
        """
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        tenant_id = principal['tenant_id']
        route = route_for_log(urlsplit(path or '').path).lstrip('/')
        limiter = getattr(self, 'pilot_rate_limiter', None)
        if limiter is not None:
            try:
                outcome = limiter.check(tenant_id, route, cost=cost)
            except (ValueError, TypeError):
                return False, 'rate_limit', {}
            if not outcome.allowed:
                return False, 'rate_limit', outcome.headers()
        quota = self.pilot_quota_status(principal)
        if 'api_calls' in quota.get('exceeded_metrics', ()):
            return False, 'usage_quota', {}
        return True, None, {}

    def pilot_login_peer_limit(self):
        # Behind a TLS-terminating proxy all clients share one socket peer (the
        # proxy). Raise the shared-peer bucket only for configured HTTPS public
        # deployments; local/plain HTTP keeps the strict 20/min bucket. Forwarded
        # headers such as X-Forwarded-For are never trusted to choose a bucket.
        if self.public_origin.startswith('https://'):
            return self.pilot_login_proxy_peer_limit
        return self.pilot_login_local_peer_limit

    def refresh_sources(self):
        # Reuse the existing, tested bounded USGS parser; never fetch caller URLs.
        from .context import fetch_context
        context = fetch_context()
        source = context['sources'][0]
        evidence = [{'id': 'usgs-feed', 'title': source['name'], 'url': source['url'],
                     'observed_at': source.get('generated_at'), 'retrieved_at': source['fetched_at'],
                     'max_age_hours': .5, 'summary': 'Earthquake catalogue context only. Does not establish a flood, road closure, or impact on the synthetic mine.'}]
        for event in sorted(context['events'], key=lambda event: event['observed_at'], reverse=True)[:20]:
            evidence.append({'id': event['id'], 'title': event['title'], 'url': event['url'],
                             'observed_at': event['observed_at'], 'retrieved_at': source['fetched_at'],
                             'max_age_hours': 168, 'summary': 'USGS earthquake report; no mine impact or supply disruption verified.',
                             'lat': event['lat'], 'lon': event['lon'], 'magnitude': event['magnitude']})
        state = {'status': source['status'], 'fetched_at': source['fetched_at'],
                 'error': source.get('error'), 'evidence': evidence,
                 'selection': 'Up to 20 most recent global earthquake reports; no mine-proximity or impact determination.',
                 'limitations': context['limitations']}
        with self.lock:
            self.source_state = state
        return state

    # ---- Pilot per-user sessions and tenant-scoped fuel ingestion (P0-8/9) ----
    def pilot_only_blocked(self, path):
        """Server-side pilot-only gate: legacy demo surfaces fail closed (404).

        Matching uses canonical_gate_path so percent-encoding, duplicate slashes,
        dot segments and trailing slashes cannot create status oracles. `/mining`
        remains an allowed pilot shell alias; `/pilot/*` extras are blocked.
        """
        if not self.pilot_only:
            return False
        canonical = canonical_gate_path(path)
        if canonical == '/office' or canonical.startswith('/office/'):
            return True
        if canonical == '/api/mining' or canonical.startswith('/api/mining/'):
            return True
        if canonical == '/api/v1' or canonical.startswith('/api/v1/'):
            return True
        if canonical == '/pilot' or canonical.startswith('/pilot/'):
            return canonical != '/pilot'
        if canonical.startswith(('/assets/evidence-replays', '/assets/sissingue-', '/assets/reroute-demo')):
            return True
        if canonical in PILOT_ONLY_BLOCKED_EXACT:
            return True
        if canonical.startswith('/api/login/'):
            return True
        if any(canonical.startswith(path + '/') for path in PILOT_ONLY_BLOCKED_EXACT):
            return True
        return False

    def pilot_cookie(self, token, clear=False):
        secure = '; Secure' if self.public_origin.startswith('https://') else ''
        value = '' if clear else token
        age = 0 if clear else PILOT_SESSION_SECONDS
        return f'{PILOT_COOKIE}={value}; HttpOnly; SameSite=Strict; Path={PILOT_COOKIE_PATH}; Max-Age={age}{secure}'

    def pilot_token(self, cookie_header):
        cookies = parse_unique_cookies(cookie_header)
        if cookies is None:
            return None
        return cookies.get(PILOT_COOKIE) or None

    def pilot_principal(self, cookie_header):
        token = self.pilot_token(cookie_header)
        if not token:
            return None
        try:
            return self.auth.resolve_session(token)
        except (AuthError, sqlite3.Error):
            return None

    def pilot_logout(self, cookie_header):
        token = self.pilot_token(cookie_header)
        if token:
            self.auth.revoke_session(token)

    def pilot_login(self, email, password):
        outcome = self.credential_rotation.authenticate(email, password)
        if not isinstance(outcome, dict):
            raise AuthError('Invalid email or password')
        if outcome.get('status') == 'rotation_required':
            raise PilotCredentialRotationRequired(outcome)
        token = outcome.get('token')
        principal = outcome.get('principal')
        if (outcome.get('status') != 'authenticated'
                or not isinstance(token, str) or not token
                or not isinstance(principal, dict)):
            raise AuthError('Invalid email or password')
        self._audit_tenant_login_success(principal)
        return token, principal

    def pilot_rotate_credential(self, tenant_id, email, current_credential,
                                new_credential):
        """Service-level rotation wiring; no HTTP route added by this lane."""
        return self.credential_rotation.rotate_credential(
            tenant_id, email, current_credential, new_credential)

    def _audit_tenant_event(self, principal, action, *, entity_id=None, detail=None):
        """Best-effort tenant-scoped security audit row; never stores raw payloads/secrets."""
        if not isinstance(principal, dict):
            return False
        try:
            self.auth.require_tenant(principal, principal.get('tenant_id'))
            actor = principal.get('email')
            if not isinstance(actor, str) or not actor:
                return False
            self.tenant_audit.append(
                principal['tenant_id'], actor, action,
                entity_id=entity_id, detail=detail)
            return True
        except (AuthError, tenant_audit.TenantAuditQuotaExceeded, ValueError,
                TypeError, OSError, sqlite3.Error):
            return False

    def _audit_tenant_login_success(self, principal):
        if not isinstance(principal, dict):
            return False
        try:
            self.auth.require_tenant(principal, principal.get('tenant_id'))
            actor = principal.get('email')
            if not isinstance(actor, str) or not actor:
                return False
            detail = {'role': principal.get('role')} if principal.get('role') else None
            self.tenant_audit.record_login_success(
                principal['tenant_id'], actor,
                entity_id=principal.get('user_id'), detail=detail)
            return True
        except (AuthError, tenant_audit.TenantAuditQuotaExceeded, ValueError,
                TypeError, OSError, sqlite3.Error):
            return False

    def _audit_tenant_data_import(self, principal, *, source, row_count,
                                  entity_id=None, detail=None):
        if not isinstance(principal, dict):
            return False
        try:
            self.auth.require_tenant(principal, principal.get('tenant_id'))
            actor = principal.get('email')
            if not isinstance(actor, str) or not actor:
                return False
            self.tenant_audit.record_data_import(
                principal['tenant_id'], actor, entity_id=entity_id,
                source=source, row_count=int(row_count), detail=detail)
            return True
        except (AuthError, tenant_audit.TenantAuditQuotaExceeded, ValueError,
                TypeError, OSError, sqlite3.Error):
            return False

    def _audit_tenant_feedback_status(self, principal, record, previous_status):
        if not isinstance(principal, dict):
            return False
        try:
            self.auth.require_tenant(principal, principal.get('tenant_id'))
            actor = principal.get('email')
            if not isinstance(actor, str) or not actor:
                return False
            detail = {'category': record.get('category')} if record.get('category') else None
            self.tenant_audit.record_feedback_status_change(
                principal['tenant_id'], actor, entity_id=record.get('id'),
                previous_status=previous_status, status=record.get('status'),
                detail=detail)
            return True
        except (AuthError, tenant_audit.TenantAuditQuotaExceeded, ValueError,
                TypeError, OSError, sqlite3.Error):
            return False

    @staticmethod
    def _normalise_manual_reading(body):
        allowed = set(fuel_ingestion.TEMPLATE_HEADER)
        row = {}
        for key in allowed:
            value = body.get(key)
            if value is None:
                row[key] = ''
            elif key == 'delivery_confirmed' and isinstance(value, bool):
                row[key] = 'yes' if value else 'no'
            elif isinstance(value, str):
                row[key] = value
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                row[key] = str(value)
            else:
                row[key] = str(value)
        return row

    def _reject_pilot_action(self, principal, action, reason, count=None):
        """Record a bounded rejected-attempt audit row (no raw payload/site ID)."""
        try:
            self.auth.require_tenant(principal, principal.get('tenant_id'))
            detail = {'reason': str(reason)[:40]}
            if count is not None:
                detail['count'] = max(0, int(count))
        except (AuthError, ValueError, TypeError, OSError, sqlite3.Error):
            return
        try:
            self.pilot_store.add_audit(principal['tenant_id'], principal['email'],
                                       action, entity_id=None, detail=detail)
        except (AuthError, PilotQuotaExceeded, ValueError, TypeError, OSError, sqlite3.Error):
            pass
        self._audit_tenant_event(principal, action, entity_id=None, detail=detail)

    def pilot_record_rejection(self, principal, action, reason):
        self._reject_pilot_action(principal, action, reason)

    def pilot_add_reading(self, principal, body, *, request_id=None):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        if request_id is not None:
            request_id = pilot_error_envelope.resolve_request_id(request_id)
        tenant_id = principal['tenant_id']
        if self.limited(('pilot-write', tenant_id), self.pilot_write_limit):
            return {'error': 'Too many pilot write requests; wait one minute'}, 429
        if self.limited(('pilot-rows', tenant_id), self.pilot_rows_limit):
            return {'error': 'Pilot row limit reached; wait one minute'}, 429
        for key in fuel_ingestion.TEMPLATE_HEADER:
            value = body.get(key) if isinstance(body, dict) else None
            if value is not None and (not isinstance(value, (str, int, float, bool))
                                      or isinstance(value, bool) and key != 'delivery_confirmed'):
                self._reject_pilot_action(principal, 'reading_rejected', 'scalar_value', 1)
                return {'error': 'Reading validation failed',
                        'errors': [f'{key} must be a scalar reading value']}, 422
        reading, errors = fuel_ingestion.validate_reading(self._normalise_manual_reading(body if isinstance(body, dict) else {}))
        if errors:
            self._reject_pilot_action(principal, 'reading_rejected', 'validation_failed', len(errors))
            return {'error': 'Reading validation failed', 'errors': errors}, 422
        if utc_instant(reading['measured_at']) > observation_cutoff():
            self._reject_pilot_action(principal, 'reading_rejected', 'future_timestamp', 1)
            return {'error': 'Reading validation failed',
                    'errors': ['measured_at cannot be more than 5 minutes in the future']}, 422
        try:
            stored = self.pilot_store.insert_readings(principal['tenant_id'], [reading],
                                                      actor=principal['email'], source='manual',
                                                      request_id=request_id)
        except PilotQuotaExceeded:
            return {'error': 'Pilot storage quota reached; no rows written'}, 429
        self._audit_tenant_data_import(
            principal, source='manual', row_count=1,
            entity_id=stored[0]['reading'].get('id'))
        return {'reading': stored[0]['reading'], 'audit': stored[0]['audit']}, 201

    def pilot_import_csv(self, principal, text, *, request_id=None):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        if request_id is not None:
            request_id = pilot_error_envelope.resolve_request_id(request_id)
        tenant_id = principal['tenant_id']
        if self.limited(('pilot-write', tenant_id), self.pilot_write_limit):
            return {'error': 'Too many pilot write requests; wait one minute'}, 429
        readings, row_errors = fuel_ingestion.parse_csv(text)
        if row_errors:
            self._reject_pilot_action(principal, 'csv_import_rejected', 'row_errors', len(row_errors))
            return {'error': 'CSV contains row errors; no rows imported',
                    'row_errors': row_errors, 'imported': 0}, 422
        # Preserve physical row starts, including blank/multiline CSV records.
        reader = csv.reader(io.StringIO(text.lstrip('\ufeff'), newline=''), strict=True)
        next(reader)
        row_starts = []
        while True:
            start = reader.line_num + 1
            raw = next(reader, None)
            if raw is None:
                break
            if any(value.strip() for value in raw):
                row_starts.append(start)
        cutoff = observation_cutoff()
        future_errors = [
            {'row': row_starts[index],
             'errors': ['measured_at cannot be more than 5 minutes in the future']}
            for index, reading in enumerate(readings)
            if utc_instant(reading['measured_at']) > cutoff]
        if future_errors:
            self._reject_pilot_action(principal, 'csv_import_rejected', 'future_timestamp', len(future_errors))
            return {'error': 'CSV contains row errors; no rows imported',
                    'row_errors': future_errors, 'imported': 0}, 422
        if self.limited(('pilot-rows', tenant_id), self.pilot_rows_limit, cost=max(1, len(readings))):
            return {'error': 'Pilot row limit reached; wait one minute'}, 429
        try:
            outcome = self.pilot_store.insert_csv_readings(
                principal['tenant_id'], readings, actor=principal['email'],
                row_numbers=row_starts, request_id=request_id)
        except PilotQuotaExceeded:
            return {'error': 'Pilot storage quota reached; no rows imported'}, 429
        stored = outcome['stored']
        self._audit_tenant_data_import(
            principal, source='csv', row_count=len(stored),
            detail={'duplicates': len(outcome['duplicates'])})
        return {'imported': len(stored),
                'sites': sorted({item['reading']['site_id'] for item in stored}),
                'readings': [item['reading'] for item in stored], 'row_errors': [],
                'duplicates': outcome['duplicates']}, 201

    def pilot_list_readings(self, principal, site_id=None, limit=100, offset=0):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        items = self.pilot_store.list_readings(
            principal['tenant_id'], site_id, limit, offset)
        return {'items': items, 'count': len(items)}, 200

    def pilot_list_sites(self, principal):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        items = self.pilot_store.list_sites(principal['tenant_id'])
        return {'items': items, 'count': len(items)}, 200

    def pilot_get_reading(self, principal, record_id):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        tenant_id = principal['tenant_id']
        if self.limited(('pilot-reading-get', tenant_id), self.pilot_lookup_limit):
            return {'error': 'Too many reading lookups; wait one minute'}, 429
        record = self.pilot_store.get_reading(record_id)
        if record is None:
            # Benign missing lookup: generic 404 without a tenant-denial audit row.
            return {'error': 'Reading not found'}, 404
        try:
            # Foreign IDs keep the existing tenant_access_denied audit evidence.
            self.auth.require_tenant(principal, record.get('tenant_id'))
        except AuthError:
            return {'error': 'Reading not found'}, 404
        return record, 200

    def pilot_runway(self, principal, site_id, options_params=None):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        record = self.pilot_store.latest_reading(principal['tenant_id'], site_id)
        if not record:
            return {'error': 'No ingested readings for this site'}, 404
        try:
            self.auth.require_tenant(principal, record.get('tenant_id'))
        except AuthError:
            return {'error': 'No ingested readings for this site'}, 404
        measured = record.get('measured_at')
        stale = True
        future = False
        try:
            measured_dt = datetime.fromisoformat(str(measured).replace('Z', '+00:00'))
            if measured_dt.tzinfo is not None:
                age = (datetime.now(timezone.utc) - measured_dt).total_seconds()
                future = age < 0
                stale = future or age > 24 * 3600
        except (TypeError, ValueError):
            stale = True
        analysis = pilot_options.build_runway_options(
            record, stale=stale, future_clock_skew=future, parameters=options_params)
        return {'site_id': site_id, 'tenant_id': record['tenant_id'],
                'reading_id': record.get('id'), 'measured_at': measured,
                'imported_at': record.get('imported_at'), 'measured_by': record.get('actor'),
                'source': record.get('source'), 'stale': stale,
                'future_clock_skew': future, 'as_of': stamp(),
                'runway': fuel_ingestion.runway(record),
                'headline': analysis['headline'],
                'options': analysis['options']}, 200

    def pilot_corridor_summary(self, principal):
        """Read-only pilot summary of synthetic corridors + cached WA notices."""
        principal = self._pilot_require_tenant_principal(principal)
        tenant_id = principal['tenant_id']
        now = datetime.now(timezone.utc)
        generated_at = now.isoformat(timespec='microseconds')
        unavailable = []
        routes = []
        try:
            network = self.domain.network()
            raw_routes = network.get('routes') if isinstance(network, dict) else None
            raw_routes = raw_routes if isinstance(raw_routes, list) else []
            for route in sorted(
                    (item for item in raw_routes if isinstance(item, dict)),
                    key=lambda item: (str(item.get('id', '')), str(item.get('key', '')))):
                route_id = _summary_text(route.get('id'), 200)
                if not route_id:
                    continue
                routes.append({
                    'id': route_id,
                    'key': _summary_text(route.get('key'), 200),
                    'name': _summary_text(route.get('name'), 300),
                    'geometry_kind': _summary_text(route.get('geometry_kind'), 80) or 'unknown',
                    'operating_status': _summary_text(route.get('operating_status'), 80) or 'unverified',
                    'simulated': _summary_bool(route.get('simulated', True)),
                    'source': (_summary_text(route.get('source'), 200)
                               or 'AtlasIQ fictional demonstration seed'),
                    'updated_at': _summary_iso(route.get('updated_at')),
                })
        except Exception:
            unavailable.append({
                'component': 'corridors',
                'reason': 'Corridor reference summary unavailable; no route data invented.'})
        if not routes and not any(item['component'] == 'corridors' for item in unavailable):
            unavailable.append({
                'component': 'corridors',
                'reason': 'No synthetic corridor reference routes available; no route invented.'})
        road_items = []
        road_status = 'unavailable'
        road_stale = True
        road_fetched = None
        road_layer = {}
        road_reason = None
        road_available = False
        try:
            snapshot = self.open_operations.status()
            if not isinstance(snapshot, dict):
                raise ValueError('invalid road snapshot')
            layers = snapshot.get('layers') if isinstance(snapshot.get('layers'), list) else []
            road_layer = next(
                (layer for layer in layers
                 if isinstance(layer, dict) and layer.get('id') == 'roads'), {})
            features = snapshot.get('features') if isinstance(snapshot.get('features'), list) else []
            for feature in features:
                if not isinstance(feature, dict):
                    continue
                props = feature.get('properties') if isinstance(feature.get('properties'), dict) else {}
                if props.get('layer') != 'roads':
                    continue
                if len(road_items) >= 100:
                    break
                road_items.append({
                    'id': _summary_text(props.get('id'), 200),
                    'name': _summary_text(props.get('name'), 300),
                    'road': _summary_text(props.get('road'), 300),
                    'closure_type': _summary_text(props.get('closure_type'), 120),
                    'incident_type': _summary_text(props.get('incident_type'), 120),
                    'traffic_impact': _summary_text(props.get('traffic_impact'), 120),
                    'region': _summary_text(props.get('region'), 120),
                    'status': _summary_text(props.get('status'), 40) or 'unknown',
                    'retrieval_health': _summary_text(props.get('retrieval_health'), 40),
                    'source': _summary_text(props.get('source'), 200),
                    'attribution': _summary_text(props.get('attribution'), 200),
                    'license': _summary_text(props.get('license'), 80),
                    'retrieved_at': _summary_iso(props.get('retrieved_at')),
                    'observed_at': _summary_iso(props.get('observed_at')),
                    'notice': _summary_text(props.get('notice'), 1000),
                })
            road_status = _summary_text(road_layer.get('status'), 40) or 'not_checked'
            road_fetched = _summary_iso(
                road_layer.get('retrieved_at') or snapshot.get('fetched_at'))
            fetched_dt = _summary_dt(road_fetched)
            age = None if fetched_dt is None else (now - fetched_dt).total_seconds()
            road_stale = (road_status in (
                'stale', 'error', 'unavailable', 'not_checked', 'storage_error')
                or age is None or age < -300 or age > 3600
                or bool(road_layer.get('error')))
            road_available = (bool(road_items) and road_status not in (
                'error', 'unavailable', 'not_checked', 'storage_error'))
            if not road_items:
                road_reason = 'No cached WA road notices; unavailable, not an all-clear.'
                road_stale = True
        except Exception:
            road_items = []
            road_status = 'unavailable'
            road_stale = True
            road_fetched = None
            road_available = False
            road_reason = 'Road notice summary unavailable; no closure invented.'
        if not road_available:
            if not any(item['component'] == 'road_notices' for item in unavailable):
                unavailable.append({
                    'component': 'road_notices',
                    'reason': road_reason or 'Road notice summary unavailable; no closure invented.'})
            if not road_reason:
                road_reason = 'Road notice summary unavailable; no closure invented.'
        road_provenance = {
            'source': 'Main Roads Western Australia / ArcGIS',
            'source_url': _summary_text(road_layer.get('source_url'), 500),
            'attribution': 'Main Roads Western Australia, CC BY 4.0',
            'licence': 'CC BY 4.0',
            'coverage': (_summary_text(road_layer.get('coverage'), 500)
                         or 'Western Australia road notices capped at 100; provider notice type retained; not all notices are closures.'),
            'notice': (_summary_text(road_layer.get('notice'), 1000)
                       or 'Provider notice ClosureTyp retained; a notice does not necessarily mean the road is closed; empty is not an all-clear.'),
            'no_bom_commercial_use': True,
        }
        available = bool(routes) or road_available
        stale = (not available) or road_stale
        if not available:
            status = 'unavailable'
        elif road_stale or unavailable:
            status = 'partial' if routes and not road_available else 'stale'
        else:
            status = 'ok'
        provenance = {
            'read_only': True,
            'tenant_scoped': True,
            'synthetic_corridor_source': 'AtlasIQ fictional demonstration seed',
            'road_notice_source': road_provenance['source'],
            'road_notice_attribution': road_provenance['attribution'],
            'road_notice_licence': road_provenance['licence'],
            'road_notice_source_url': road_provenance['source_url'],
            'live_closure_feed_connected': False,
            'no_bom_commercial_use': True,
            'notice': ('Corridor routes are fictional schematic demonstration metadata; '
                       'WA road notices are provider context only, not a verified closure or all-clear; '
                       'no live closure feed or BOM commercial use is claimed.'),
        }
        return {
            'route': 'corridors',
            'tenant_id': tenant_id,
            'status': status,
            'available': available,
            'stale': stale,
            'fetched_at': road_fetched,
            'generated_at': generated_at,
            'provenance': provenance,
            'unavailable': unavailable,
            'notice': _SUMMARY_READ_ONLY_NOTICE,
            'corridors': {
                'count': len(routes),
                'items': routes,
                'simulated': True,
                'notice': 'Fictional schematic corridors; operating_status is unverified and not live closure status.',
            },
            'road_notices': {
                'status': road_status,
                'available': road_available,
                'stale': road_stale,
                'fetched_at': road_fetched,
                'count': len(road_items),
                'items': road_items,
                'provenance': road_provenance,
                'coverage': road_provenance['coverage'],
                'notice': road_provenance['notice'],
                'reason': road_reason,
            },
        }, 200

    def pilot_weather_summary(self, principal):
        """Read-only cached point-forecast summary; never fetches providers."""
        principal = self._pilot_require_tenant_principal(principal)
        tenant_id = principal['tenant_id']
        now = datetime.now(timezone.utc)
        generated_at = now.isoformat(timespec='microseconds')
        unavailable = []

        def build_dataset(label, weather, adapter_status):
            parsed_status = _summary_text(adapter_status, 40) or 'unavailable'
            sites = []
            fetched_at = None
            model = None
            model_run_at = None
            source_url = None
            coverage = None
            gaps = []
            if isinstance(weather, dict):
                fetched_at = _summary_iso(weather.get('fetched_at'))
                model = _summary_text(weather.get('model'), 120)
                model_run_at = _summary_iso(weather.get('model_run_at'))
                source_url = _summary_text(weather.get('source_url'), 500)
                coverage = _summary_text(weather.get('coverage'), 1000)
                gaps = _summary_gaps(weather.get('gaps'))
                raw_sites = weather.get('sites') if isinstance(weather.get('sites'), list) else []
                for site in raw_sites:
                    if not isinstance(site, dict):
                        continue
                    raw_hours = site.get('hours') if isinstance(site.get('hours'), list) else []
                    selected = None
                    for hour in raw_hours:
                        if not isinstance(hour, dict):
                            continue
                        hour_dt = _summary_dt(hour.get('time'))
                        if (hour_dt is not None and hour_dt <= now
                                and (now - hour_dt).total_seconds() < 3600):
                            selected = hour
                            break
                    current = None
                    reason = None
                    if not raw_hours:
                        reason = 'No cached hourly forecast frames; unavailable.'
                    elif selected is None:
                        reason = 'No current hourly forecast frame at evaluation time; unavailable, not invented.'
                    else:
                        current = {}
                        for field in _SUMMARY_WEATHER_HOUR_FIELDS:
                            value = selected.get(field)
                            if field in ('time', 'exposure'):
                                current[field] = _summary_text(value, 80) if isinstance(value, str) else None
                            else:
                                current[field] = _summary_number(value)
                    sites.append({
                        'name': _summary_text(site.get('name'), 200),
                        'state': _summary_text(site.get('state'), 40),
                        'lat': _summary_number(site.get('lat')),
                        'lon': _summary_number(site.get('lon')),
                        'hour_count': len(raw_hours),
                        'current_available': current is not None,
                        'current': current,
                        'reason': reason,
                    })
            fetched_dt = _summary_dt(fetched_at)
            age = None if fetched_dt is None else (now - fetched_dt).total_seconds()
            available = (bool(sites)
                         and any(site['current_available'] for site in sites)
                         and parsed_status not in ('unavailable', 'error', 'not_checked'))
            stale = (not available
                     or parsed_status not in ('ok', 'partial')
                     or fetched_dt is None or age is None or age < -300 or age > 3600)
            reason = None
            if not available:
                stale = True
                reason = 'Weather forecast unavailable or no current hourly forecast frame; values not invented.'
                unavailable.append({'component': label, 'reason': reason})
            return {
                'status': parsed_status,
                'available': available,
                'stale': stale,
                'fetched_at': fetched_at,
                'model': model,
                'model_run_at': model_run_at,
                'source_url': source_url,
                'coverage': coverage,
                'site_count': len(sites),
                'sites': sites,
                'gaps': gaps,
                'reason': reason,
            }

        try:
            monitor_result = self.monitor.status()
            if not isinstance(monitor_result, dict):
                raise ValueError('invalid monitor status')
            reference_weather = monitor_result.get('weather')
            reference_status = _summary_text(monitor_result.get('status'), 40) or 'unavailable'
        except Exception:
            reference_weather = None
            reference_status = 'unavailable'
        try:
            global_result = self.global_intelligence.status()
            if not isinstance(global_result, dict):
                raise ValueError('invalid global status')
            australia_weather = global_result.get('australia')
            if isinstance(australia_weather, dict):
                australia_status = _summary_text(australia_weather.get('status'), 40) or 'unavailable'
            else:
                australia_status = _summary_text(global_result.get('status'), 40) or 'unavailable'
        except Exception:
            australia_weather = None
            australia_status = 'unavailable'
        datasets = {
            'reference_points': build_dataset('reference_points', reference_weather, reference_status),
            'australia': build_dataset('australia', australia_weather, australia_status),
        }
        available = any(dataset['available'] for dataset in datasets.values())
        stale = (not available) or any(dataset['stale'] for dataset in datasets.values())
        fetched_values = [dataset['fetched_at'] for dataset in datasets.values()
                          if dataset['fetched_at']]
        fetched_at = max(fetched_values) if fetched_values else None
        if not available:
            status = 'unavailable'
        elif all(dataset['available'] and not dataset['stale'] for dataset in datasets.values()):
            status = 'ok'
        elif any(not dataset['available'] for dataset in datasets.values()):
            status = 'partial'
        else:
            status = 'stale'
        provenance = {
            'read_only': True,
            'tenant_scoped': True,
            'source': 'ECMWF AIFS via Open-Meteo',
            'source_url': 'https://open-meteo.com/en/docs/ecmwf-api',
            'model': 'ECMWF AIFS Single',
            'attribution': 'ECMWF AIFS point forecasts via Open-Meteo',
            'licence_status': 'evaluation_prototype_commercial_api_licence_not_configured',
            'commercial_use_allowed': False,
            'bom_commercial_use': False,
            'bom_data_used': False,
            'notice': ('Read-only cached point forecasts, not observations or mine telemetry; '
                       'Open-Meteo/ECMWF commercial API licence is not configured, so no commercial use is claimed; '
                       'no Bureau of Meteorology (BOM) data or commercial BOM use is involved.'),
        }
        return {
            'route': 'weather',
            'tenant_id': tenant_id,
            'status': status,
            'available': available,
            'stale': stale,
            'fetched_at': fetched_at,
            'generated_at': generated_at,
            'provenance': provenance,
            'unavailable': unavailable,
            'notice': _SUMMARY_READ_ONLY_NOTICE,
            'datasets': datasets,
        }, 200

    def pilot_hazard_summary(self, principal):
        """Read-only cached hazard geometry summary; never fetches providers."""
        principal = self._pilot_require_tenant_principal(principal)
        tenant_id = principal['tenant_id']
        now = datetime.now(timezone.utc)
        generated_at = now.isoformat(timespec='microseconds')
        unavailable = []
        snapshot = {}
        try:
            result = self.hazard_intelligence.status()
            if not isinstance(result, dict):
                raise ValueError('invalid hazard status')
            snapshot = result
        except Exception:
            unavailable.append({
                'component': 'hazards',
                'reason': 'Hazard summary unavailable; no hazard geometry invented.'})
        raw_layers = snapshot.get('layers') if isinstance(snapshot.get('layers'), list) else []
        raw_sources = snapshot.get('sources') if isinstance(snapshot.get('sources'), list) else []
        raw_features = snapshot.get('features') if isinstance(snapshot.get('features'), list) else []
        vic_excluded = False
        if self.public_origin:
            filtered = []
            for feature in raw_features:
                props = feature.get('properties') if isinstance(feature, dict) else None
                if isinstance(props, dict) and props.get('source_id') == 'vic':
                    vic_excluded = True
                    continue
                filtered.append(feature)
            raw_features = filtered
            if any(isinstance(source, dict) and source.get('id') == 'vic' for source in raw_sources):
                vic_excluded = True
        layers = []
        for layer in raw_layers:
            if not isinstance(layer, dict):
                continue
            layer_id = _summary_text(layer.get('id'), 40)
            if not layer_id:
                continue
            selected = []
            for feature in raw_features:
                props = feature.get('properties') if isinstance(feature, dict) else None
                if isinstance(props, dict) and props.get('layer') == layer_id:
                    selected.append(feature)
            geometry_counts = {'Point': 0, 'Polygon': 0, 'MultiPolygon': 0}
            role_counts = {}
            for feature in selected:
                geometry = feature.get('geometry') if isinstance(feature.get('geometry'), dict) else {}
                geometry_type = _summary_text(geometry.get('type'), 40)
                if geometry_type in geometry_counts:
                    geometry_counts[geometry_type] += 1
                props = feature.get('properties') if isinstance(feature.get('properties'), dict) else {}
                role = _summary_text(props.get('geometry_role'), 120) or 'unknown'
                role_counts[role] = role_counts.get(role, 0) + 1
            entry = {
                'id': layer_id,
                'name': _summary_text(layer.get('name'), 200),
                'configured': _summary_bool(layer.get('configured', True)),
                'available': bool(selected),
                'status': _summary_text(layer.get('status'), 40) or 'unavailable',
                'count': len(selected),
                'total_count': len(selected),
                'geometry_counts': geometry_counts,
                'geometry_role_counts': {key: role_counts[key] for key in sorted(role_counts)},
                'source': _summary_text(layer.get('source'), 300),
                'coverage': _summary_text(layer.get('coverage'), 1000),
                'notice': _summary_text(layer.get('notice'), 1000),
                'gaps': _summary_gaps(layer.get('gaps')),
            }
            if vic_excluded and layer_id in ('floods', 'fires'):
                entry['permission_notice'] = (
                    'Victoria warning geometry excluded when a public origin is configured '
                    'until public-use permission is resolved.')
            layers.append(entry)
        sources = []
        for source in raw_sources:
            if not isinstance(source, dict):
                continue
            source_id = _summary_text(source.get('id'), 40)
            if not source_id:
                continue
            error_present = bool(source.get('error'))
            entry = {
                'id': source_id,
                'source_url': _summary_text(source.get('source_url'), 500),
                'configured': _summary_bool(source.get('configured', True)),
                'status': _summary_text(source.get('status'), 40) or 'unavailable',
                'retrieved_at': _summary_iso(source.get('retrieved_at')),
                'generated_at': _summary_iso(source.get('generated_at')),
                'last_attempt_at': _summary_iso(source.get('last_attempt_at')),
                'count': _summary_int(source.get('count')),
                'coverage': _summary_text(source.get('coverage'), 1000),
                'error_present': error_present,
                'error': ('Source unavailable or stale; details withheld.'
                          if error_present else None),
                'gaps': _summary_gaps(source.get('gaps')),
            }
            if vic_excluded and source_id == 'vic':
                entry.update(
                    status='unavailable', count=0, error_present=True,
                    error=('Victoria warning geometry excluded pending documented public-use '
                           'permission; no unlicensed data served.'))
            sources.append(entry)
        adapter_status = _summary_text(snapshot.get('status'), 40) or 'unavailable'
        fetched_at = _summary_iso(snapshot.get('fetched_at'))
        feature_count = len(raw_features)
        available = feature_count > 0
        fetched_dt = _summary_dt(fetched_at)
        age = None if fetched_dt is None else (now - fetched_dt).total_seconds()
        stale = (not available
                 or adapter_status in ('stale', 'error', 'not_checked', 'storage_error', 'unavailable')
                 or fetched_dt is None or age is None or age < -300 or age > 3600
                 or any(layer.get('status') in ('stale', 'error', 'not_checked')
                        for layer in layers))
        if not available:
            if not any(item['component'] == 'hazards' for item in unavailable):
                unavailable.append({
                    'component': 'hazards',
                    'reason': 'No current hazard geometry available; empty is not an all-clear.'})
            stale = True
            status = 'unavailable'
        else:
            status = adapter_status
            if status in ('not_checked', 'storage_error', 'error', 'unavailable'):
                status = 'stale' if stale else 'partial'
            elif status == 'ok' and stale:
                status = 'stale'
        provenance = {
            'read_only': True,
            'tenant_scoped': True,
            'source': 'GDACS / State of Victoria / NASA EONET configured public feeds (cached only)',
            'source_urls': sorted({source['source_url'] for source in sources
                                   if source.get('source_url')}),
            'licence_notice': ('Provider terms/licences apply (GDACS terms, VicEmergency terms, '
                               'NASA EONET); Victoria warning geometry is excluded when a public origin '
                               'is configured until public-use permission is resolved; commercial use is '
                               'not claimed; no BOM data or commercial BOM use is involved.'),
            'commercial_use_allowed': False,
            'public_origin_vic_excluded': bool(vic_excluded),
            'bom_commercial_use': False,
            'bom_data_used': False,
            'notice': ('Cached provider geometry context only; not verified active hazard, inundation, '
                       'closure or mine impact; empty is not an all-clear; no BOM data or commercial BOM use.'),
        }
        return {
            'route': 'hazards',
            'tenant_id': tenant_id,
            'status': status,
            'available': available,
            'stale': bool(stale),
            'fetched_at': fetched_at,
            'generated_at': generated_at,
            'feature_count': feature_count,
            'provenance': provenance,
            'unavailable': unavailable,
            'notice': _SUMMARY_READ_ONLY_NOTICE,
            'layers': layers,
            'sources': sources,
        }, 200

    def pilot_export(self, principal, site_id=None, *, request_id=None,
                     export_request_id=None):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        tenant_id = principal['tenant_id']
        if self.limited(('pilot-export', tenant_id), self.pilot_export_limit):
            return {'error': 'Too many export requests; wait one minute'}, 429
        # A307 quota pre-check: configurable operational unit limit only.
        quota = self.pilot_quota_status(principal)
        if 'exports' in quota.get('exceeded_metrics', ()):
            return {'error': 'Pilot export quota reached; no export written'}, 429
        # A336/A330 optional opt-in gate: legacy requests without
        # export_request_id remain byte-for-byte compatible; callers that opt in
        # must present an own-tenant ready unexpired request covering readings.
        export_record = None
        if export_request_id is not None:
            export_record, error_payload, error_status = (
                self._pilot_export_request_gate(principal, export_request_id))
            if export_record is None:
                return error_payload, error_status
        readings = self.pilot_store.export_readings(tenant_id, site_id)
        if not readings:
            return {'error': 'No ingested readings found for export'}, 404
        for record in readings:
            try:
                self.auth.require_tenant(principal, record.get('tenant_id'))
            except AuthError:
                return {'error': 'No ingested readings found for export'}, 404
        csv_text = fuel_ingestion.export_csv(readings)
        action = 'data_export' if site_id is not None else 'data_export_all'
        audit_detail = {'format': 'csv', 'row_count': len(readings), 'site_id': site_id}
        if export_record is not None:
            audit_detail['export_request_id'] = export_record['request_id']
        try:
            self.pilot_store.add_audit(tenant_id, principal['email'], action,
                                       entity_id=site_id or 'all',
                                       detail=audit_detail)
        except PilotQuotaExceeded:
            return {'error': 'Audit storage quota reached; export not recorded'}, 429
        # A307 usage wiring: successful export counts as one export unit and
        # one API call; event ids hash request_id so same-request replay does
        # not double count (a conflicting distinct request falls back safely).
        self._record_pilot_usage(
            tenant_id, 'exports',
            event_id=self._pilot_usage_event_id(request_id, 'export'))
        self._record_pilot_usage(
            tenant_id, 'api_calls',
            event_id=self._pilot_usage_event_id(request_id, 'api'))
        safe = re.sub(r'[^A-Za-z0-9._-]+', '-', site_id).strip('-')[:60] if site_id else 'all-sites'
        return {'csv': csv_text, 'filename': f'atlasiq-{safe}-readings.csv'}, 200

    def pilot_delete_site_readings(self, principal, site_id):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        tenant_id = principal['tenant_id']
        if self.limited(('pilot-write', tenant_id), self.pilot_write_limit):
            return {'error': 'Too many pilot write requests; wait one minute'}, 429
        try:
            deleted = self.pilot_store.delete_site_readings(
                tenant_id, site_id, actor=principal['email'])
        except PilotQuotaExceeded:
            return {'error': 'Audit storage quota reached; nothing deleted'}, 429
        if not deleted:
            return {'error': 'No ingested readings for this site'}, 404
        self._audit_tenant_event(
            principal, 'data_deletion', entity_id=site_id,
            detail={'deleted_count': int(deleted)})
        return {'status': 'deleted', 'site_id': site_id,
                'deleted_count': deleted}, 200

    def pilot_audit(self, principal, limit=200, offset=0):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        tenant_id = principal['tenant_id']
        return {'items': self.pilot_store.list_audit(tenant_id, limit, offset),
                'auth_entries': self.auth.audit_for_tenant(tenant_id, 100)}, 200

    def pilot_agent_summary(self, principal):
        """Read-only own-tenant agent-facade summary; tenant from session only."""
        principal = self._pilot_require_tenant_principal(principal)
        tenant_id = principal['tenant_id']
        result, error = self._pilot_call_store(
            lambda: self.agent_facade.tenant_summary(tenant_id),
            pilot_agent_facade.AgentFacadeError,
            self._pilot_agent_facade_error_response)
        if error is not None:
            return error
        return result, 200

    @staticmethod
    def _pilot_agent_facade_error_response(error):
        if isinstance(error, pilot_agent_facade.AgentFacadeStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(error, pilot_agent_facade.AgentFacadeValidationError):
            return {'error': 'Invalid request'}, 400
        if isinstance(error, pilot_agent_facade.AgentFacadeNotFoundError):
            return {'error': 'Agent summary not found'}, 404
        return {'error': 'Storage unavailable'}, 503

    def pilot_operator_summary(self, principal):
        """Read-only own-tenant operator summary; tenant from session only."""
        principal = self._pilot_require_tenant_principal(principal)
        tenant_id = principal['tenant_id']
        result, error = self._pilot_call_store(
            lambda: self.operator_summary.tenant_summary(
                tenant_id, principal_tenant=tenant_id),
            pilot_operator_summary.OperatorSummaryError,
            self._pilot_operator_summary_error_response)
        if error is not None:
            return error
        return result, 200

    @staticmethod
    def _pilot_operator_summary_error_response(error):
        if isinstance(
                error, pilot_operator_summary.OperatorSummaryStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(
                error, pilot_operator_summary.OperatorSummaryValidationError):
            return {'error': 'Invalid request'}, 400
        if isinstance(error, pilot_operator_summary.OperatorSummarySecretError):
            return {'error': 'Invalid request'}, 400
        if isinstance(
                error, pilot_operator_summary.OperatorSummaryNotFoundError):
            return {'error': 'Operator summary not found'}, 404
        return {'error': 'Storage unavailable'}, 503

    # ---- Approval workflow: three human gates, never auto-approved ----
    @staticmethod
    def _pilot_workflow_error_response(error):
        status = int(getattr(error, 'status', 400) or 400)
        message = 'Storage unavailable' if status == 503 else str(error)
        return {'error': message,
                'code': getattr(error, 'code', 'workflow_error')}, status

    def pilot_list_approvals(self, principal, *, status='pending', gate=None,
                             limit=50, offset=0):
        """Own-tenant approval cards; tenant from session only."""
        principal = self._pilot_require_tenant_principal(principal)
        tenant_id = principal['tenant_id']

        def operation():
            page = self.workflow_store.list_approvals(
                tenant_id, status=status, gate=gate,
                limit=limit, offset=offset)
            items = [self.workflow_store.approval_card(
                tenant_id, item['approval_id']) for item in page['items']]
            return {'tenant_id': tenant_id, 'items': items,
                    'count': len(items), 'status': status, 'gate': gate,
                    'gates': list(pilot_workflow.GATES),
                    'human_decision_required': True,
                    'auto_approval_enabled': False, 'external_calls': 0}

        result, error = self._pilot_call_store(
            operation, pilot_workflow.WorkflowError,
            self._pilot_workflow_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_seed_approval_case(self, principal):
        """Admin-only synthetic demo case producer.

        Opens (or reuses, via signal-fingerprint dedupe) one clearly
        labelled synthetic case, records a modelled brief + conditional
        legality, grants the calling admin all three gate capabilities
        (timeline-recorded by the engine), and requests one pending
        approval per gate (spend/dispatch/lodgement) from the agent
        requester label so separation of duties still applies to spend.
        Idempotent while approvals are pending: returns the existing
        pending set instead of duplicating it. Nothing is dispatched,
        lodged, paid or sent; a human must still decide each gate.
        """
        principal = self._pilot_require_admin_principal(principal)
        tenant_id = principal['tenant_id']
        actor = self._pilot_actor_from_principal(principal)
        now = datetime.now(timezone.utc)
        requester = 'decision-agent'

        def operation():
            opened = self.workflow_store.open_case(
                tenant_id, site_id='demo-site',
                site_label='Demo site (synthetic)',
                corridor_label='Demo corridor (synthetic)',
                actor=actor, signal_ref='synthetic-demo-signal',
                signal_fingerprint='synthetic-demo-case-v1',
                severity='high', signal_observed_at=now, reading_at=now,
                at=now)
            case = opened['case']
            case_id = case['case_id']
            pending = self.workflow_store.list_approvals(
                tenant_id, case_id=case_id, status='pending')
            if pending['items']:
                self.workflow_store.refresh_data(
                    tenant_id, case_id, actor=actor,
                    signal_observed_at=now, reading_at=now,
                    legality_evaluated_at=now, at=now)
                cards = [self.workflow_store.approval_card(
                    tenant_id, item['approval_id'], at=now)
                    for item in pending['items']]
                return {'case': self.workflow_store.get_case(
                            tenant_id, case_id),
                        'items': cards, 'count': len(cards),
                        'created': False, 'synthetic': True,
                        'human_decision_required': True,
                        'auto_approval_enabled': False,
                        'external_calls': 0}, 200
            self.workflow_store.record_brief(
                tenant_id, case_id, actor=requester, at=now, brief={
                    'synthetic': True, 'modelled': True,
                    'calibrated_probability': False,
                    'accuracy_claimed': False,
                    'savings_basis': 'modelled_synthetic_demo',
                    'moves': [
                        {'move_id': 'hold-and-reroute',
                         'label': 'Hold tanker, reroute via sealed road',
                         'cost_cents': 1850000,
                         'cost_basis': 'modelled_synthetic_demo'},
                        {'move_id': 'wait-for-reopen',
                         'label': 'Wait for corridor to reopen',
                         'cost_cents': 420000,
                         'cost_basis': 'modelled_synthetic_demo'},
                    ]})
            self.workflow_store.select_move(
                tenant_id, case_id, move_id='hold-and-reroute',
                actor=requester, at=now)
            self.workflow_store.record_access(
                tenant_id, case_id, legality='conditional', actor=requester,
                conditions=['Escort required (synthetic demo condition)'],
                pack_version='synthetic-demo-pack-v1',
                evaluated_at=now, at=now)
            self.workflow_store.refresh_data(
                tenant_id, case_id, actor=actor, signal_observed_at=now,
                reading_at=now, legality_evaluated_at=now, at=now)
            for gate in pilot_workflow.GATES:
                self.workflow_store.grant_approver(
                    tenant_id, user_id=actor, gate=gate, actor=actor,
                    at=now)
            payload = {'synthetic': True, 'modelled': True,
                       'move_id': 'hold-and-reroute',
                       'permit_required': True}
            cards = []
            for gate, amount in (('spend', 1850000), ('dispatch', None),
                                 ('lodgement', None)):
                requested = self.workflow_store.request_approval(
                    tenant_id, case_id, gate=gate, requested_by=requester,
                    amount_cents=amount, currency='AUD',
                    payload=dict(payload), approver_user_id=actor, at=now)
                cards.append(self.workflow_store.approval_card(
                    tenant_id, requested['approval']['approval_id'], at=now))
            self._audit_tenant_event(
                principal, 'approval_case_seeded', entity_id=case_id,
                detail={'synthetic': True, 'gates': list(pilot_workflow.GATES)})
            return {'case': self.workflow_store.get_case(tenant_id, case_id),
                    'items': cards, 'count': len(cards), 'created': True,
                    'synthetic': True, 'human_decision_required': True,
                    'auto_approval_enabled': False, 'external_calls': 0}, 201

        result, error = self._pilot_call_store(
            operation, pilot_workflow.WorkflowError,
            self._pilot_workflow_error_response)
        if error is not None:
            return error
        return result

    def pilot_decide_approval(self, principal, approval_id, body):
        """Human decision on one gate; actor from session, never body."""
        principal = self._pilot_require_tenant_principal(principal)
        tenant_id = principal['tenant_id']
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.workflow_store.decide_approval(
                tenant_id, approval_id, decision=body.get('decision'),
                actor=actor, reason=body.get('reason'),
                stale_override_reason=body.get('stale_override_reason')),
            pilot_workflow.WorkflowError,
            self._pilot_workflow_error_response)
        if error is not None:
            return error
        approval = result['approval']
        self._audit_tenant_event(
            principal, f"approval_{approval['status']}",
            entity_id=approval['approval_id'],
            detail={'gate': approval['gate'], 'case_id': approval['case_id']})
        return {**result, 'human_decision_required': True,
                'auto_approved': False, 'external_calls': 0}, 200

    # ---- A448 wiring: A439 tenant invites, A444 password-reset tokens ----
    @staticmethod
    def _pilot_module_tenant_key(tenant_id):
        """Return a deterministic A439/A444-safe key for an auth tenant id.

        Those modules reject tenant labels that match their secret/PII filter;
        random auth ids (``ten_<16hex>``) can occasionally contain a 9+ digit
        run that trips the phone-like pattern. Normal tenant ids are passed
        through verbatim; only affected ids get a stable letters-only key.
        Response ``tenant_id`` values still report the authenticated tenant.
        """
        if not isinstance(tenant_id, str) or not tenant_id:
            return tenant_id
        if re.search(r'\d{9,}', tenant_id) is None:
            return tenant_id
        digest = hashlib.sha256(
            ('pilot-module-tenant:' + tenant_id).encode('utf-8')).hexdigest()
        alphabet = 'bcdfghjklmnpqrst'
        return 'tenalias' + ''.join(alphabet[int(ch, 16)] for ch in digest)

    @staticmethod
    def _pilot_invite_error_response(error):
        status = int(getattr(error, 'status', 400) or 400)
        return {'error': 'Storage unavailable' if status == 503 else str(error)}, status

    @staticmethod
    def _pilot_password_reset_error_response(error):
        status = int(getattr(error, 'status', 400) or 400)
        return {'error': 'Storage unavailable' if status == 503 else str(error)}, status

    @staticmethod
    def _pilot_invite_delivery_fields():
        return {'email_sent': False, 'notification_sent': False,
                'delivery_status': 'not_sent', 'external_calls': 0}

    @staticmethod
    def _pilot_password_reset_delivery_fields():
        return {'email_sent': False, 'notification_sent': False,
                'delivery_status': 'not_sent',
                'account_lookup_performed': False, 'external_calls': 0}

    def pilot_create_invite(self, principal, role):
        principal = self._pilot_require_admin_principal(principal)
        tenant_id = principal['tenant_id']
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.pilot_invites.create_invite(
                self._pilot_module_tenant_key(tenant_id), role=role,
                actor=actor, actor_role='admin'),
            pilot_invites.TenantInviteError,
            self._pilot_invite_error_response)
        if error is not None:
            return error
        invite = {**result['invite'], 'tenant_id': tenant_id}
        return {'invite_token': result['invite_token'], 'invite': invite,
                **self._pilot_invite_delivery_fields()}, 201

    def pilot_list_invites(self, principal, *, status=None, role=None,
                           limit=200, offset=0):
        principal = self._pilot_require_admin_principal(principal)
        tenant_id = principal['tenant_id']
        result, error = self._pilot_call_store(
            lambda: self.pilot_invites.list_invites(
                self._pilot_module_tenant_key(tenant_id), status=status,
                role=role, limit=limit, offset=offset),
            pilot_invites.TenantInviteError,
            self._pilot_invite_error_response)
        if error is not None:
            return error
        items = [{**item, 'tenant_id': tenant_id} for item in result['items']]
        return {**result, 'items': items,
                **self._pilot_invite_delivery_fields()}, 200

    def pilot_resend_invite(self, principal, invite_id):
        principal = self._pilot_require_admin_principal(principal)
        tenant_id = principal['tenant_id']
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.pilot_invites.resend_invite(
                self._pilot_module_tenant_key(tenant_id), invite_id,
                actor=actor, actor_role='admin'),
            pilot_invites.TenantInviteError,
            self._pilot_invite_error_response)
        if error is not None:
            return error
        invite = {**result['invite'], 'tenant_id': tenant_id}
        return {'invite_token': result['invite_token'], 'invite': invite,
                **self._pilot_invite_delivery_fields()}, 200

    def pilot_revoke_invite(self, principal, invite_id):
        principal = self._pilot_require_admin_principal(principal)
        tenant_id = principal['tenant_id']
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.pilot_invites.revoke_invite(
                self._pilot_module_tenant_key(tenant_id), invite_id,
                actor=actor, actor_role='admin'),
            pilot_invites.TenantInviteError,
            self._pilot_invite_error_response)
        if error is not None:
            return error
        return {'invite': {**result, 'tenant_id': tenant_id},
                **self._pilot_invite_delivery_fields()}, 200

    def pilot_request_password_reset(self, principal, account_label):
        principal = self._pilot_require_admin_principal(principal)
        tenant_id = principal['tenant_id']
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.pilot_password_resets.request_reset(
                self._pilot_module_tenant_key(tenant_id),
                account_label=account_label, actor=actor),
            pilot_password_resets.PasswordResetError,
            self._pilot_password_reset_error_response)
        if error is not None:
            return error
        reset = {**result['reset'], 'tenant_id': tenant_id}
        return {'reset_token': result['reset_token'], 'reset': reset,
                **self._pilot_password_reset_delivery_fields()}, 201

    def pilot_consume_password_reset(self, principal, reset_token):
        principal = self._pilot_require_admin_principal(principal)
        tenant_id = principal['tenant_id']
        expected_key = self._pilot_module_tenant_key(tenant_id)
        actor = self._pilot_actor_from_principal(principal)
        try:
            verified = self.pilot_password_resets.verify_reset(reset_token)
        except pilot_password_resets.PasswordResetError as error:
            return self._pilot_password_reset_error_response(error)
        except sqlite3.Error:
            return {'error': 'Storage unavailable'}, 503
        if (not isinstance(verified, dict)
                or verified.get('tenant_id') != expected_key):
            return self._pilot_password_reset_error_response(
                pilot_password_resets.PasswordResetTokenError(
                    'Invalid or expired reset token'))
        result, error = self._pilot_call_store(
            lambda: self.pilot_password_resets.consume_reset(
                reset_token, actor=actor),
            pilot_password_resets.PasswordResetError,
            self._pilot_password_reset_error_response)
        if error is not None:
            return error
        return {'reset': {**result, 'tenant_id': tenant_id},
                **self._pilot_password_reset_delivery_fields()}, 200

    # ---- A336 wiring: A326 deletion requests, A330 export requests, A331 audit integrity ----
    def _pilot_require_tenant_principal(self, principal):
        if not isinstance(principal, dict):
            raise AuthError('Not authorised')
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        return principal

    def _pilot_require_admin_principal(self, principal):
        principal = self._pilot_require_tenant_principal(principal)
        if principal.get('role') != 'admin':
            raise AuthError('Not authorised')
        return principal

    @staticmethod
    def _pilot_actor_from_principal(principal):
        actor = principal.get('email') if isinstance(principal, dict) else None
        if not isinstance(actor, str) or not actor:
            raise AuthError('Not authorised')
        return actor

    @staticmethod
    def _pilot_deletion_error_response(error):
        status = int(getattr(error, 'status', 400) or 400)
        return {'error': str(error)}, status

    @staticmethod
    def _pilot_export_error_response(error):
        if isinstance(error, pilot_export_requests.ExportRequestNotFoundError):
            return {'error': str(error)}, 404
        if isinstance(error, pilot_export_requests.ExportRequestStateError):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_export_requests.ExportRequestValidationError):
            return {'error': 'Invalid export request'}, 422
        if isinstance(error, pilot_export_requests.ExportRequestStorageError):
            return {'error': 'Storage unavailable'}, 503
        return {'error': 'Invalid export request'}, 400

    def _pilot_mirror_request_event(self, principal, action, record):
        if not isinstance(record, dict):
            return
        detail = {'status': record.get('status')}
        for key in ('categories', 'datasets'):
            value = record.get(key)
            if isinstance(value, (list, tuple)):
                detail[key] = list(value)
        self._audit_tenant_event(
            principal, action, entity_id=record.get('request_id'), detail=detail)

    def pilot_submit_deletion_request(self, principal, *, categories=None,
                                      reason=None, request_id=None):
        """A326 authenticated own-tenant service wiring (no HTTP route added)."""
        principal = self._pilot_require_tenant_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        try:
            record = self.deletion_requests.submit_request(
                principal['tenant_id'], categories=categories, reason=reason,
                actor=actor, request_id=request_id)
        except pilot_deletion_requests.DeletionRequestError as error:
            return self._pilot_deletion_error_response(error)
        self._pilot_mirror_request_event(
            principal, 'deletion_request_submitted', record)
        return record, 201

    def pilot_approve_deletion_request(self, principal, request_id):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        try:
            record = self.deletion_requests.approve_request(
                principal['tenant_id'], request_id, actor=actor)
        except pilot_deletion_requests.DeletionRequestError as error:
            return self._pilot_deletion_error_response(error)
        self._pilot_mirror_request_event(
            principal, 'deletion_request_approved', record)
        return record, 200

    def pilot_deny_deletion_request(self, principal, request_id, *, reason):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        try:
            record = self.deletion_requests.deny_request(
                principal['tenant_id'], request_id, actor=actor, reason=reason)
        except pilot_deletion_requests.DeletionRequestError as error:
            return self._pilot_deletion_error_response(error)
        self._pilot_mirror_request_event(
            principal, 'deletion_request_denied', record)
        return record, 200

    def pilot_schedule_deletion_window(self, principal, request_id, *,
                                       window_start, window_end):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        try:
            record = self.deletion_requests.schedule_execution_window(
                principal['tenant_id'], request_id, actor=actor,
                window_start=window_start, window_end=window_end)
        except pilot_deletion_requests.DeletionRequestError as error:
            return self._pilot_deletion_error_response(error)
        self._pilot_mirror_request_event(
            principal, 'deletion_request_window_scheduled', record)
        return record, 200

    def pilot_place_deletion_legal_hold(self, principal, request_id, *, reason):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        try:
            record = self.deletion_requests.place_legal_hold(
                principal['tenant_id'], request_id, actor=actor, reason=reason)
        except pilot_deletion_requests.DeletionRequestError as error:
            return self._pilot_deletion_error_response(error)
        self._pilot_mirror_request_event(
            principal, 'deletion_request_legal_hold_placed', record)
        return record, 200

    def pilot_release_deletion_legal_hold(self, principal, request_id, *,
                                          reason):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        try:
            record = self.deletion_requests.release_legal_hold(
                principal['tenant_id'], request_id, actor=actor, reason=reason)
        except pilot_deletion_requests.DeletionRequestError as error:
            return self._pilot_deletion_error_response(error)
        self._pilot_mirror_request_event(
            principal, 'deletion_request_legal_hold_released', record)
        return record, 200

    def pilot_deletion_request_status(self, principal, request_id):
        principal = self._pilot_require_tenant_principal(principal)
        try:
            status = self.deletion_requests.execution_status(
                principal['tenant_id'], request_id)
        except pilot_deletion_requests.DeletionRequestError as error:
            return self._pilot_deletion_error_response(error)
        return status, 200

    def pilot_get_deletion_request(self, principal, request_id):
        principal = self._pilot_require_tenant_principal(principal)
        try:
            record = self.deletion_requests.get_request(
                principal['tenant_id'], request_id)
        except pilot_deletion_requests.DeletionRequestError as error:
            return self._pilot_deletion_error_response(error)
        if record is None:
            return {'error': 'Deletion request not found'}, 404
        return record, 200

    def pilot_list_deletion_requests(self, principal, *, status=None,
                                     limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        try:
            rows = self.deletion_requests.list_requests(
                principal['tenant_id'], status=status, limit=limit,
                offset=offset)
        except pilot_deletion_requests.DeletionRequestError as error:
            return self._pilot_deletion_error_response(error)
        return {'items': rows, 'count': len(rows)}, 200

    def pilot_list_deletion_events(self, principal, *, request_id=None,
                                   limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        try:
            rows = self.deletion_requests.list_audit_events(
                principal['tenant_id'], request_id=request_id, limit=limit,
                offset=offset)
        except pilot_deletion_requests.DeletionRequestError as error:
            return self._pilot_deletion_error_response(error)
        return {'items': rows, 'count': len(rows)}, 200

    def pilot_request_export(self, principal, *, datasets, duration_seconds):
        """A330 authenticated own-tenant request registry service wiring."""
        principal = self._pilot_require_tenant_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        try:
            record = self.export_requests.request_export(
                principal['tenant_id'], requested_by=actor,
                datasets=datasets, duration_seconds=duration_seconds)
        except pilot_export_requests.ExportRequestError as error:
            return self._pilot_export_error_response(error)
        self._pilot_mirror_request_event(
            principal, 'export_request_requested', record)
        return record, 201

    def pilot_approve_export_request(self, principal, request_id):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        try:
            record = self.export_requests.approve_request(
                principal['tenant_id'], request_id, approver=actor)
        except pilot_export_requests.ExportRequestError as error:
            return self._pilot_export_error_response(error)
        self._pilot_mirror_request_event(
            principal, 'export_request_approved', record)
        return record, 200

    def pilot_mark_export_request_ready(self, principal, request_id):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        try:
            record = self.export_requests.mark_ready(
                principal['tenant_id'], request_id, actor=actor)
        except pilot_export_requests.ExportRequestError as error:
            return self._pilot_export_error_response(error)
        self._pilot_mirror_request_event(
            principal, 'export_request_ready', record)
        return record, 200

    def pilot_cancel_export_request(self, principal, request_id):
        principal = self._pilot_require_tenant_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        try:
            record = self.export_requests.cancel_request(
                principal['tenant_id'], request_id, actor=actor)
        except pilot_export_requests.ExportRequestError as error:
            return self._pilot_export_error_response(error)
        self._pilot_mirror_request_event(
            principal, 'export_request_cancelled', record)
        return record, 200

    def pilot_get_export_request(self, principal, request_id):
        principal = self._pilot_require_tenant_principal(principal)
        try:
            record = self.export_requests.get_request(
                principal['tenant_id'], request_id)
        except pilot_export_requests.ExportRequestError as error:
            return self._pilot_export_error_response(error)
        if record is None:
            return {'error': 'Export request not found'}, 404
        return record, 200

    def pilot_list_export_requests(self, principal, *, status=None,
                                   dataset=None, limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        try:
            result = self.export_requests.list_requests(
                principal['tenant_id'], status=status, dataset=dataset,
                limit=limit, offset=offset)
        except pilot_export_requests.ExportRequestError as error:
            return self._pilot_export_error_response(error)
        return result, 200

    def pilot_list_export_request_events(self, principal, *, limit=200,
                                         offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        try:
            result = self.export_requests.list_events(
                principal['tenant_id'], limit=limit, offset=offset)
        except pilot_export_requests.ExportRequestError as error:
            return self._pilot_export_error_response(error)
        return result, 200

    def _pilot_export_request_gate(self, principal, request_id):
        try:
            record = self.export_requests.get_request(
                principal['tenant_id'], request_id)
        except pilot_export_requests.ExportRequestValidationError:
            return None, {'error': 'Invalid export request id'}, 422
        except pilot_export_requests.ExportRequestError:
            return None, {'error': 'Storage unavailable'}, 503
        if record is None:
            return None, {'error': 'Export request not found'}, 404
        if record.get('status') == 'expired':
            return None, {'error': 'Export request has expired'}, 409
        if record.get('status') != 'ready':
            return None, {'error': 'Export request is not ready'}, 409
        if 'readings' not in record.get('datasets', ()):
            return None, {'error': 'Export request does not cover readings'}, 409
        return record, None, None

    def _pilot_tenant_audit_records(self, tenant_id):
        """Export own-tenant audit-style records for A331 verification."""
        max_records = pilot_audit_integrity.DEFAULT_MAX_RECORDS
        page_size = 500
        pilot_rows = []
        offset = 0
        while len(pilot_rows) < max_records:
            batch = self.pilot_store.list_audit(tenant_id, page_size, offset)
            if not batch:
                break
            pilot_rows.extend(batch)
            if len(batch) < page_size:
                break
            offset += len(batch)
            if offset > MAX_LIST_OFFSET:
                break
        pilot_rows = list(reversed(pilot_rows[:max_records]))
        tenant_rows = []
        offset = 0
        while len(tenant_rows) < max_records:
            batch = self.tenant_audit.query(
                tenant_id, limit=page_size, offset=offset)
            if not batch:
                break
            tenant_rows.extend(batch)
            if len(batch) < page_size:
                break
            offset += len(batch)
            if offset > MAX_LIST_OFFSET:
                break
        tenant_rows = list(reversed(tenant_rows[:max_records]))
        auth_rows = list(reversed(
            self.auth.audit_for_tenant(tenant_id, 500)))
        return {
            'pilot_audit': [{
                'tenant_id': tenant_id,
                'sequence': index,
                'at': row.get('at'),
                'actor': row.get('actor'),
                'action': row.get('action'),
                'entity_id': row.get('entity_id'),
                'detail': row.get('detail'),
            } for index, row in enumerate(pilot_rows, 1)],
            'tenant_audit': [{
                'tenant_id': tenant_id,
                'sequence': index,
                'at': row.get('at'),
                'actor': row.get('actor'),
                'action': row.get('action'),
                'entity_id': row.get('entity_id'),
                'detail': row.get('detail'),
            } for index, row in enumerate(tenant_rows, 1)],
            'auth_audit': [{
                'tenant_id': tenant_id,
                'sequence': index,
                'at': row.get('at'),
                'actor': row.get('user_id') or 'system',
                'action': row.get('event'),
                'entity_id': None,
                'detail': row.get('detail'),
            } for index, row in enumerate(auth_rows, 1)],
        }

    def pilot_audit_integrity(self, principal):
        """A331 own-tenant audit-integrity projection/verification wiring."""
        principal = self._pilot_require_tenant_principal(principal)
        tenant_id = principal['tenant_id']
        try:
            records_by_source = self._pilot_tenant_audit_records(tenant_id)
            sources = {}
            total_checked = 0
            first_failure = None
            for name in ('pilot_audit', 'tenant_audit', 'auth_audit'):
                chain = pilot_audit_integrity.build_tenant_audit_chain(
                    tenant_id, records_by_source[name])
                verdict = pilot_audit_integrity.verify_tenant_audit_chain(
                    tenant_id, chain)
                sources[name] = verdict
                total_checked += int(verdict.get('checked', 0))
                if not verdict.get('ok') and first_failure is None:
                    first_failure = verdict
            stored_chains = {}
            stored_reasons = {}
            for name, verify in (
                    ('pilot_audit', self.pilot_store.verify_audit_chain),
                    ('tenant_audit', self.tenant_audit.verify_chain),
                    ('auth_audit', self.auth.verify_audit_chain)):
                try:
                    stored_verdict = verify()
                except Exception:
                    stored_verdict = {'ok': False,
                                      'reason': 'entry_hash_mismatch'}
                stored_chains[name] = bool(stored_verdict.get('ok'))
                stored_reasons[name] = stored_verdict.get('reason')
            stored_chain_ok = all(stored_chains.values())
            if first_failure is not None:
                integrity = {
                    'ok': False,
                    'checked': total_checked,
                    'broken_at': first_failure.get('broken_at'),
                    'reason': first_failure.get('reason'),
                }
            elif not stored_chain_ok:
                reason = next(
                    (value for name, value in stored_reasons.items()
                     if not stored_chains[name]
                     and value in pilot_audit_integrity.FAILURE_REASONS),
                    'entry_hash_mismatch')
                integrity = {'ok': False, 'checked': total_checked,
                             'broken_at': None, 'reason': reason}
            else:
                integrity = {'ok': True, 'checked': total_checked,
                             'broken_at': None, 'reason': None}
            return {
                'integrity': integrity,
                'integrity_sources': {
                    name: {'ok': bool(item['ok']),
                           'checked': int(item['checked']),
                           'broken_at': item['broken_at'],
                           'reason': item['reason']}
                    for name, item in sources.items()},
                'stored_chain_ok': stored_chain_ok,
                'stored_chains': stored_chains,
            }, 200
        except pilot_audit_integrity.AuditIntegrityError:
            return {'error': 'Audit integrity check unavailable'}, 503

    # ---- A344 wiring: A332 onboarding, A333 integration health, A334 residency,
    # A335 consent, A337 quota policy, A338 notification preferences ----
    @staticmethod
    def _pilot_user_id_from_principal(principal):
        user_id = principal.get('user_id') if isinstance(principal, dict) else None
        if not isinstance(user_id, str) or not user_id:
            raise AuthError('Not authorised')
        return user_id

    @staticmethod
    def _pilot_call_store(operation, error_type, mapper):
        try:
            return operation(), None
        except error_type as error:
            return None, mapper(error)
        except sqlite3.Error:
            return None, ({'error': 'Storage unavailable'}, 503)

    @staticmethod
    def _pilot_status_error_response(error, *, default_status=400,
                                      storage_message='Storage unavailable'):
        status = int(getattr(error, 'status', default_status) or default_status)
        message = storage_message if status == 503 else str(error)
        return {'error': message}, status

    @staticmethod
    def _pilot_onboarding_error_response(error):
        if isinstance(error, pilot_onboarding_progress.OnboardingValidationError):
            return {'error': str(error)}, 422
        if isinstance(error, pilot_onboarding_progress.OnboardingNotFound):
            return {'error': str(error)}, 404
        if isinstance(error, pilot_onboarding_progress.OnboardingStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(error, (
                pilot_onboarding_progress.OnboardingConflict,
                pilot_onboarding_progress.OnboardingStateError,
                pilot_onboarding_progress.OnboardingDependencyError)):
            return {'error': str(error)}, 409
        return {'error': 'Invalid onboarding request'}, 400

    @staticmethod
    def _pilot_integration_health_error_response(error):
        if isinstance(error, pilot_integration_health.IntegrationHealthValidationError):
            return {'error': str(error)}, 422
        if isinstance(error, pilot_integration_health.IntegrationHealthNotFound):
            return {'error': str(error)}, 404
        if isinstance(error, pilot_integration_health.IntegrationHealthConflict):
            return {'error': str(error)}, 409
        return {'error': 'Invalid integration health request'}, 400

    @staticmethod
    def _pilot_consent_error_response(error):
        if isinstance(error, pilot_consent_registry.ConsentValidationError):
            return {'error': str(error)}, 422
        if isinstance(error, pilot_consent_registry.ConsentSupersededVersionError):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_consent_registry.ConsentNotFound):
            return {'error': str(error)}, 404
        if isinstance(error, pilot_consent_registry.ConsentConflict):
            return {'error': str(error)}, 409
        return {'error': 'Invalid consent registry request'}, 400

    @staticmethod
    def _pilot_quota_policy_error_response(error):
        if isinstance(error, pilot_quota_policy.QuotaPolicyValidationError):
            return {'error': str(error)}, 422
        if isinstance(error, pilot_quota_policy.QuotaPolicyNotFoundError):
            return {'error': str(error)}, 404
        if isinstance(error, pilot_quota_policy.QuotaPolicyStorageError):
            return {'error': 'Storage unavailable'}, 503
        return {'error': 'Invalid quota policy request'}, 400

    # A332 onboarding progress (authenticated own-tenant service wiring)
    def pilot_create_onboarding_checklist(self, principal, steps):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.onboarding_progress.create_checklist(
                principal['tenant_id'], steps, actor=actor),
            pilot_onboarding_progress.OnboardingError,
            self._pilot_onboarding_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(principal, 'onboarding_checklist_created')
        return result, 201

    def pilot_add_onboarding_step(self, principal, step_key, *, label='',
                                  depends_on=(), position=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.onboarding_progress.add_step(
                principal['tenant_id'], step_key, label=label,
                depends_on=depends_on, position=position, actor=actor),
            pilot_onboarding_progress.OnboardingError,
            self._pilot_onboarding_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'onboarding_step_added', entity_id=step_key)
        return result, 201

    def pilot_update_onboarding_step(self, principal, step_key, status, *,
                                     reason=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.onboarding_progress.update_step(
                principal['tenant_id'], step_key, status, reason=reason,
                actor=actor),
            pilot_onboarding_progress.OnboardingError,
            self._pilot_onboarding_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'onboarding_step_updated', entity_id=step_key,
            detail={'status': status})
        return result, 200

    def pilot_get_onboarding_step(self, principal, step_key):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.onboarding_progress.get_step(
                principal['tenant_id'], step_key),
            pilot_onboarding_progress.OnboardingError,
            self._pilot_onboarding_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Onboarding step not found'}, 404
        return result, 200

    def pilot_get_onboarding_checklist(self, principal):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.onboarding_progress.get_checklist(
                principal['tenant_id']),
            pilot_onboarding_progress.OnboardingError,
            self._pilot_onboarding_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_list_onboarding_audit(self, principal, *, step_key=None,
                                    limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.onboarding_progress.list_audit(
                principal['tenant_id'], step_key, limit=limit, offset=offset),
            pilot_onboarding_progress.OnboardingError,
            self._pilot_onboarding_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    # A333 integration health registry (authenticated own-tenant service wiring)
    def pilot_register_integration_endpoint(
            self, principal, name, integration_type, *, endpoint_url=None,
            stale_after_seconds=(
                pilot_integration_health.DEFAULT_STALE_AFTER_SECONDS),
            down_after_failures=(
                pilot_integration_health.DEFAULT_DOWN_AFTER_FAILURES),
            escalation_after_failures=(
                pilot_integration_health.DEFAULT_ESCALATION_AFTER_FAILURES)):
        principal = self._pilot_require_admin_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.integration_health.register_endpoint(
                principal['tenant_id'], name, integration_type,
                endpoint_url=endpoint_url,
                stale_after_seconds=stale_after_seconds,
                down_after_failures=down_after_failures,
                escalation_after_failures=escalation_after_failures),
            pilot_integration_health.IntegrationHealthError,
            self._pilot_integration_health_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'integration_endpoint_registered', entity_id=name,
            detail={'integration_type': integration_type})
        return result, 201

    def pilot_record_integration_health_check(
            self, principal, name, success, *, check_id=None, checked_at=None,
            latency_ms=None):
        principal = self._pilot_require_admin_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.integration_health.record_check(
                principal['tenant_id'], name, success, check_id=check_id,
                checked_at=checked_at, latency_ms=latency_ms),
            pilot_integration_health.IntegrationHealthError,
            self._pilot_integration_health_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'integration_health_check_recorded', entity_id=name,
            detail={'success': bool(success)})
        return result, 201

    def pilot_get_integration_endpoint(self, principal, name):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.integration_health.get_endpoint(
                principal['tenant_id'], name),
            pilot_integration_health.IntegrationHealthError,
            self._pilot_integration_health_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Endpoint not found'}, 404
        return result, 200

    def pilot_evaluate_integration_endpoint(self, principal, name):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.integration_health.evaluate_endpoint(
                principal['tenant_id'], name),
            pilot_integration_health.IntegrationHealthError,
            self._pilot_integration_health_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_list_integration_endpoints(self, principal, *,
                                         integration_type=None, status=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.integration_health.list_endpoints(
                principal['tenant_id'], integration_type=integration_type,
                status=status),
            pilot_integration_health.IntegrationHealthError,
            self._pilot_integration_health_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_get_integration_health_check(self, principal, check_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.integration_health.get_check(
                principal['tenant_id'], check_id),
            pilot_integration_health.IntegrationHealthError,
            self._pilot_integration_health_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Health check not found'}, 404
        return result, 200

    def pilot_list_integration_health_checks(self, principal, name, *,
                                             limit=100, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.integration_health.list_checks(
                principal['tenant_id'], name, limit=limit, offset=offset),
            pilot_integration_health.IntegrationHealthError,
            self._pilot_integration_health_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_evaluate_integration_health(self, principal):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.integration_health.evaluate_all(
                principal['tenant_id']),
            pilot_integration_health.IntegrationHealthError,
            self._pilot_integration_health_error_response)
        if error is not None:
            return error
        return result, 200

    # A334 data residency registry (authenticated own-tenant service wiring)
    def pilot_data_residency_allowlist(self, principal):
        self._pilot_require_tenant_principal(principal)
        return {
            'allowed_regions': list(self.data_residency.allowed_regions),
            'allowlist_example_only': bool(
                self.data_residency.allowlist_is_example),
            'allowlist_label': self.data_residency.allowlist_label,
            'allowlist_notice': self.data_residency.allowlist_notice,
        }, 200

    def pilot_set_data_residency_policy(self, principal, *, allowed_regions,
                                        primary_region=None, reason=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.data_residency.set_policy(
                principal['tenant_id'], allowed_regions=allowed_regions,
                actor=actor, primary_region=primary_region, reason=reason),
            pilot_data_residency.ResidencyError,
            lambda issue: self._pilot_status_error_response(issue))
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'data_residency_policy_set',
            detail={'policy_version': result.get('policy_version'),
                    'allowlist_example_only': bool(
                        result.get('allowlist_example_only'))})
        return result, 200

    def pilot_get_data_residency_policy(self, principal):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.data_residency.get_policy(
                principal['tenant_id']),
            pilot_data_residency.ResidencyError,
            lambda issue: self._pilot_status_error_response(issue))
        if error is not None:
            return error
        if result is None:
            return {'error': 'Data residency policy not found'}, 404
        return result, 200

    def pilot_list_data_residency_history(self, principal, *, limit=200,
                                          offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.data_residency.policy_history(
                principal['tenant_id'], limit=limit, offset=offset),
            pilot_data_residency.ResidencyError,
            lambda issue: self._pilot_status_error_response(issue))
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_check_data_residency(self, principal, *, proposed_region):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.data_residency.check_compliance(
                principal['tenant_id'], proposed_region=proposed_region),
            pilot_data_residency.ResidencyError,
            lambda issue: self._pilot_status_error_response(issue))
        if error is not None:
            return error
        return result, 200

    # A335 consent acknowledgement registry (authenticated own-tenant service wiring)
    def pilot_register_consent_document(self, principal, document_type,
                                        version):
        principal = self._pilot_require_admin_principal(principal)
        actor_id = self._pilot_user_id_from_principal(principal)
        actor_role = principal.get('role')
        result, error = self._pilot_call_store(
            lambda: self.consent_registry.register_document(
                principal['tenant_id'], document_type, version,
                actor_role=actor_role, actor_id=actor_id),
            pilot_consent_registry.ConsentRegistryError,
            self._pilot_consent_error_response)
        if error is not None:
            return error
        if result.get('version_changed'):
            self._audit_tenant_event(
                principal, 'consent_document_registered',
                entity_id=document_type, detail={'version': version})
        return result, 200

    def pilot_get_consent_document(self, principal, document_type):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.consent_registry.get_document(
                principal['tenant_id'], document_type),
            pilot_consent_registry.ConsentRegistryError,
            self._pilot_consent_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Consent document not found'}, 404
        return result, 200

    def pilot_list_consent_documents(self, principal):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.consent_registry.list_documents(
                principal['tenant_id']),
            pilot_consent_registry.ConsentRegistryError,
            self._pilot_consent_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_list_consent_document_versions(self, principal, *,
                                             document_type=None, limit=100,
                                             offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.consent_registry.list_document_versions(
                principal['tenant_id'], document_type=document_type,
                limit=limit, offset=offset),
            pilot_consent_registry.ConsentRegistryError,
            self._pilot_consent_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_acknowledge_consent(self, principal, document_type,
                                  document_version, *,
                                  acknowledgement_id=None,
                                  allow_superseded=False):
        principal = self._pilot_require_tenant_principal(principal)
        actor_role = principal.get('role')
        actor_id = self._pilot_user_id_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.consent_registry.acknowledge(
                principal['tenant_id'], document_type, document_version,
                actor_role, actor_id,
                acknowledgement_id=acknowledgement_id,
                allow_superseded=allow_superseded),
            pilot_consent_registry.ConsentRegistryError,
            self._pilot_consent_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'consent_acknowledged',
            entity_id=result.get('acknowledgement_id'),
            detail={'document_type': document_type,
                    'document_version': document_version})
        return result, 201

    def pilot_get_consent_acknowledgement(self, principal,
                                          acknowledgement_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.consent_registry.get_acknowledgement(
                principal['tenant_id'], acknowledgement_id),
            pilot_consent_registry.ConsentRegistryError,
            self._pilot_consent_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Acknowledgement not found'}, 404
        return result, 200

    def pilot_list_consent_acknowledgements(
            self, principal, *, document_type=None, document_version=None,
            actor_id=None, status=None, limit=100, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.consent_registry.list_acknowledgements(
                principal['tenant_id'], document_type=document_type,
                document_version=document_version, actor_id=actor_id,
                status=status, limit=limit, offset=offset),
            pilot_consent_registry.ConsentRegistryError,
            self._pilot_consent_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_detect_superseded_consent(self, principal, *,
                                        document_type=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.consent_registry.detect_superseded(
                principal['tenant_id'], document_type=document_type),
            pilot_consent_registry.ConsentRegistryError,
            self._pilot_consent_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_withdraw_consent_acknowledgement(
            self, principal, acknowledgement_id, *, reason=None,
            withdrawal_id=None):
        principal = self._pilot_require_tenant_principal(principal)
        actor_role = principal.get('role')
        actor_id = self._pilot_user_id_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.consent_registry.withdraw_acknowledgement(
                principal['tenant_id'], acknowledgement_id,
                actor_role=actor_role, actor_id=actor_id, reason=reason,
                withdrawal_id=withdrawal_id),
            pilot_consent_registry.ConsentRegistryError,
            self._pilot_consent_error_response)
        if error is not None:
            return error
        withdrawal = result.get('withdrawal') if isinstance(result, dict) else {}
        if result.get('changed'):
            self._audit_tenant_event(
                principal, 'consent_withdrawn',
                entity_id=(withdrawal or {}).get('withdrawal_id'))
        return result, 200

    def pilot_get_consent_withdrawal(self, principal, withdrawal_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.consent_registry.get_withdrawal(
                principal['tenant_id'], withdrawal_id),
            pilot_consent_registry.ConsentRegistryError,
            self._pilot_consent_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Withdrawal not found'}, 404
        return result, 200

    def pilot_list_consent_withdrawals(self, principal, *,
                                       acknowledgement_id=None, limit=100,
                                       offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.consent_registry.list_withdrawals(
                principal['tenant_id'],
                acknowledgement_id=acknowledgement_id, limit=limit,
                offset=offset),
            pilot_consent_registry.ConsentRegistryError,
            self._pilot_consent_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    # A337 quota policy registry (authenticated own-tenant service wiring)
    def pilot_set_quota_policy(self, principal, resource_name, *, limit,
                               window):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.quota_policies.set_policy(
                principal['tenant_id'], resource_name, limit=limit,
                window=window, actor=actor),
            pilot_quota_policy.QuotaPolicyError,
            self._pilot_quota_policy_error_response)
        if error is not None:
            return error
        if result.get('changed'):
            self._audit_tenant_event(
                principal, 'quota_policy_set', entity_id=resource_name,
                detail={'changed': True})
        return result, 200

    def pilot_get_quota_policy(self, principal, resource_name):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.quota_policies.get_policy(
                principal['tenant_id'], resource_name),
            pilot_quota_policy.QuotaPolicyError,
            self._pilot_quota_policy_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Quota policy not found'}, 404
        return result, 200

    def pilot_list_quota_policies(self, principal, *, window=None, limit=200,
                                  offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.quota_policies.list_policies(
                principal['tenant_id'], window=window, limit=limit,
                offset=offset),
            pilot_quota_policy.QuotaPolicyError,
            self._pilot_quota_policy_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_list_quota_policy_history(self, principal, *,
                                        resource_name=None, limit=200,
                                        offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.quota_policies.list_history(
                principal['tenant_id'], resource_name=resource_name,
                limit=limit, offset=offset),
            pilot_quota_policy.QuotaPolicyError,
            self._pilot_quota_policy_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_check_quota_usage(self, principal, resource_name, used, *,
                                warning_percent=(
                                    pilot_quota_policy.DEFAULT_WARNING_PERCENT)):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.quota_policies.check_usage(
                principal['tenant_id'], resource_name, used,
                warning_percent=warning_percent),
            pilot_quota_policy.QuotaPolicyError,
            self._pilot_quota_policy_error_response)
        if error is not None:
            return error
        return result, 200

    # A338 notification preferences (authenticated own-tenant self-service wiring)
    def pilot_set_notification_preferences(
            self, principal, *, email_enabled, webhook_enabled,
            in_app_enabled,
            severity_floor=pilot_notification_prefs.DEFAULT_SEVERITY_FLOOR,
            quiet_hours_start=None, quiet_hours_end=None,
            quiet_hours_timezone=(
                pilot_notification_prefs.DEFAULT_TIMEZONE_LABEL)):
        principal = self._pilot_require_tenant_principal(principal)
        user_id = self._pilot_user_id_from_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.notification_prefs.set_preferences(
                principal['tenant_id'], user_id,
                email_enabled=email_enabled,
                webhook_enabled=webhook_enabled,
                in_app_enabled=in_app_enabled, actor=actor,
                severity_floor=severity_floor,
                quiet_hours_start=quiet_hours_start,
                quiet_hours_end=quiet_hours_end,
                quiet_hours_timezone=quiet_hours_timezone),
            pilot_notification_prefs.NotificationPreferenceError,
            lambda issue: self._pilot_status_error_response(issue))
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'notification_preferences_updated', entity_id=user_id,
            detail={'revision': result.get('revision')})
        return result, 200

    def pilot_get_notification_preferences(self, principal):
        principal = self._pilot_require_tenant_principal(principal)
        user_id = self._pilot_user_id_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.notification_prefs.get_preferences(
                principal['tenant_id'], user_id),
            pilot_notification_prefs.NotificationPreferenceError,
            lambda issue: self._pilot_status_error_response(issue))
        if error is not None:
            return error
        if result is None:
            return {'error': 'Notification preferences not found'}, 404
        return result, 200

    def pilot_list_notification_preferences(self, principal, *, limit=200,
                                            offset=0):
        principal = self._pilot_require_admin_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.notification_prefs.list_preferences(
                principal['tenant_id'], limit=limit, offset=offset),
            pilot_notification_prefs.NotificationPreferenceError,
            lambda issue: self._pilot_status_error_response(issue))
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_evaluate_notification(self, principal, *, channel, severity):
        principal = self._pilot_require_tenant_principal(principal)
        user_id = self._pilot_user_id_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.notification_prefs.evaluate_notification(
                principal['tenant_id'], user_id, channel=channel,
                severity=severity),
            pilot_notification_prefs.NotificationPreferenceError,
            lambda issue: self._pilot_status_error_response(issue))
        if error is not None:
            return error
        return result, 200

    # ---- A356 wiring: A345 fuel thresholds, A346 site registry,
    # A347 delivery confirmations, A348 access reviews, A349 SLA policy ----
    @staticmethod
    def _pilot_fuel_threshold_error_response(error):
        if isinstance(error, pilot_fuel_thresholds.FuelThresholdStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(error, pilot_fuel_thresholds.FuelThresholdNotFoundError):
            return {'error': str(error)}, 404
        if isinstance(error, pilot_fuel_thresholds.FuelThresholdScopeError):
            return {'error': str(error)}, 403
        if isinstance(error, pilot_fuel_thresholds.FuelThresholdLimitError):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_fuel_thresholds.FuelThresholdValidationError):
            return {'error': str(error)}, 422
        return {'error': 'Invalid fuel threshold request'}, 400

    @staticmethod
    def _pilot_site_registry_error_response(error):
        status = int(getattr(error, 'status', 400) or 400)
        if status == 503:
            return {'error': 'Storage unavailable'}, 503
        return {'error': str(error)}, status

    @staticmethod
    def _pilot_delivery_confirmation_error_response(error):
        if isinstance(error, pilot_delivery_confirmations.DeliveryStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(error, pilot_delivery_confirmations.DeliveryNotFound):
            return {'error': str(error)}, 404
        if isinstance(error, (
                pilot_delivery_confirmations.DeliveryConflict,
                pilot_delivery_confirmations.DeliveryStateError)):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_delivery_confirmations.DeliveryValidationError):
            return {'error': str(error)}, 422
        return {'error': 'Invalid delivery confirmation request'}, 400

    @staticmethod
    def _pilot_access_review_error_response(error):
        if isinstance(error, pilot_access_reviews.AccessReviewStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(error, pilot_access_reviews.AccessReviewNotFoundError):
            return {'error': str(error)}, 404
        if isinstance(error, pilot_access_reviews.AccessReviewConflictError):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_access_reviews.AccessReviewStateError):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_access_reviews.AccessReviewValidationError):
            return {'error': str(error)}, 422
        return {'error': 'Invalid access review request'}, 400

    @staticmethod
    def _pilot_sla_policy_error_response(error):
        if isinstance(error, pilot_sla_policy.SlaPolicyNotFound):
            return {'error': str(error)}, 404
        if isinstance(error, pilot_sla_policy.SlaPolicyScopeError):
            return {'error': str(error)}, 403
        if isinstance(error, pilot_sla_policy.SlaPolicyValidationError):
            return {'error': str(error)}, 422
        if isinstance(error, (
                pilot_sla_policy.SlaPolicyConflict,
                pilot_sla_policy.SlaPolicyQuotaExceeded)):
            return {'error': str(error)}, 409
        return {'error': 'Invalid SLA policy request'}, 400

    # A345 fuel threshold rules/state/history (authenticated own-tenant wiring)
    def pilot_set_fuel_threshold_rule(
            self, principal, site_id, warning_hours, critical_hours, *,
            hysteresis_hours=pilot_fuel_thresholds.DEFAULT_HYSTERESIS_HOURS,
            cooldown_seconds=pilot_fuel_thresholds.DEFAULT_COOLDOWN_SECONDS,
            escalation_tiers=pilot_fuel_thresholds.DEFAULT_ESCALATION_TIERS,
            label=''):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_thresholds.set_rule(
                principal['tenant_id'], site_id, warning_hours,
                critical_hours, hysteresis_hours=hysteresis_hours,
                cooldown_seconds=cooldown_seconds,
                escalation_tiers=escalation_tiers, label=label, actor=actor),
            pilot_fuel_thresholds.FuelThresholdError,
            self._pilot_fuel_threshold_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'fuel_threshold_rule_set', entity_id=site_id,
            detail={'revision': result.get('revision')})
        return result, 200

    def pilot_get_fuel_threshold_rule(self, principal, site_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_thresholds.get_rule(
                principal['tenant_id'], site_id),
            pilot_fuel_thresholds.FuelThresholdError,
            self._pilot_fuel_threshold_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Threshold rule not found'}, 404
        return result, 200

    def pilot_list_fuel_threshold_rules(self, principal):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_thresholds.list_rules(principal['tenant_id']),
            pilot_fuel_thresholds.FuelThresholdError,
            self._pilot_fuel_threshold_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_delete_fuel_threshold_rule(self, principal, site_id):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_thresholds.delete_rule(
                principal['tenant_id'], site_id, actor=actor),
            pilot_fuel_thresholds.FuelThresholdError,
            self._pilot_fuel_threshold_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'fuel_threshold_rule_deleted', entity_id=site_id,
            detail={'deleted': True})
        return result, 200

    def pilot_get_fuel_threshold_state(self, principal, site_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_thresholds.get_state(
                principal['tenant_id'], site_id),
            pilot_fuel_thresholds.FuelThresholdError,
            self._pilot_fuel_threshold_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Fuel threshold state not found'}, 404
        return result, 200

    def pilot_evaluate_fuel_threshold(self, principal, site_id, reading, *,
                                      at=None):
        principal = self._pilot_require_tenant_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_thresholds.evaluate(
                principal['tenant_id'], site_id, reading, at=at, actor=actor),
            pilot_fuel_thresholds.FuelThresholdError,
            self._pilot_fuel_threshold_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'fuel_threshold_evaluated', entity_id=site_id,
            detail={'active_level': result.get('active_level'),
                    'alert_emitted': bool(result.get('alert_emitted')),
                    'dry_run': True})
        return result, 200

    def pilot_list_fuel_threshold_history(
            self, principal, *, site_id=None, action=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_thresholds.list_history(
                principal['tenant_id'], site_id, action=action, limit=limit,
                offset=offset),
            pilot_fuel_thresholds.FuelThresholdError,
            self._pilot_fuel_threshold_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    # A346 tenant site metadata/lifecycle registry (own-tenant wiring)
    def pilot_site_registry_allowlist(self, principal):
        self._pilot_require_tenant_principal(principal)
        return {
            'allowed_regions': list(self.site_registry.allowed_regions),
            'allowlist_example_only': bool(
                self.site_registry.allowlist_is_example),
            'allowlist_label': self.site_registry.allowlist_label,
            'allowlist_notice': self.site_registry.allowlist_notice,
        }, 200

    def pilot_site_registry_create_site(
            self, principal, *, name, region, timezone,
            storage_capacity_litres, reserve_floor_litres, now=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.site_registry.create_site(
                principal['tenant_id'], name=name, region=region,
                timezone=timezone,
                storage_capacity_litres=storage_capacity_litres,
                reserve_floor_litres=reserve_floor_litres, actor=actor,
                now=now),
            pilot_site_registry.SiteRegistryError,
            self._pilot_site_registry_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'site_registry_site_created',
            entity_id=result.get('site_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision')})
        return result, 201

    def pilot_site_registry_update_site(
            self, principal, site_id, *,
            name=_PILOT_SITE_UNSET, region=_PILOT_SITE_UNSET,
            timezone=_PILOT_SITE_UNSET,
            storage_capacity_litres=_PILOT_SITE_UNSET,
            reserve_floor_litres=_PILOT_SITE_UNSET,
            reason=None, now=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        changes = {}
        for key, value in (
                ('name', name), ('region', region), ('timezone', timezone),
                ('storage_capacity_litres', storage_capacity_litres),
                ('reserve_floor_litres', reserve_floor_litres)):
            if value is not _PILOT_SITE_UNSET:
                changes[key] = value
        result, error = self._pilot_call_store(
            lambda: self.site_registry.update_site(
                principal['tenant_id'], site_id, actor=actor, reason=reason,
                now=now, **changes),
            pilot_site_registry.SiteRegistryError,
            self._pilot_site_registry_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'site_registry_site_updated',
            entity_id=result.get('site_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision')})
        return result, 200

    def pilot_site_registry_decommission_site(
            self, principal, site_id, *, reason=None, now=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.site_registry.decommission_site(
                principal['tenant_id'], site_id, actor=actor, reason=reason,
                now=now),
            pilot_site_registry.SiteRegistryError,
            self._pilot_site_registry_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'site_registry_site_decommissioned',
            entity_id=result.get('site_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision')})
        return result, 200

    def pilot_site_registry_reactivate_site(
            self, principal, site_id, *, reason=None, now=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.site_registry.reactivate_site(
                principal['tenant_id'], site_id, actor=actor, reason=reason,
                now=now),
            pilot_site_registry.SiteRegistryError,
            self._pilot_site_registry_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'site_registry_site_reactivated',
            entity_id=result.get('site_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision')})
        return result, 200

    def pilot_site_registry_get_site(self, principal, site_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.site_registry.get_site(
                principal['tenant_id'], site_id),
            pilot_site_registry.SiteRegistryError,
            self._pilot_site_registry_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Site not found'}, 404
        return result, 200

    def pilot_site_registry_list_sites(
            self, principal, *, status=None, region=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.site_registry.list_sites(
                principal['tenant_id'], status=status, region=region,
                limit=limit, offset=offset),
            pilot_site_registry.SiteRegistryError,
            self._pilot_site_registry_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_site_registry_list_events(
            self, principal, *, site_id=None, limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.site_registry.list_events(
                principal['tenant_id'], site_id=site_id, limit=limit,
                offset=offset),
            pilot_site_registry.SiteRegistryError,
            self._pilot_site_registry_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    # A347 delivery expectations/confirmation (own-tenant service wiring)
    def pilot_schedule_delivery(
            self, principal, *, site_id, scheduled_window_start,
            scheduled_window_end, expected_litres, tolerance_litres=0.0,
            delivery_id=None, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.delivery_confirmations.schedule_delivery(
                principal['tenant_id'], site_id=site_id,
                scheduled_window_start=scheduled_window_start,
                scheduled_window_end=scheduled_window_end,
                expected_litres=expected_litres,
                tolerance_litres=tolerance_litres, delivery_id=delivery_id,
                actor=actor, at=at),
            pilot_delivery_confirmations.DeliveryConfirmationError,
            self._pilot_delivery_confirmation_error_response)
        if error is not None:
            return error
        delivery = result.get('delivery') if isinstance(result, dict) else {}
        self._audit_tenant_event(
            principal, 'delivery_expected_scheduled',
            entity_id=(delivery or {}).get('delivery_id'),
            detail={'status': (delivery or {}).get('status')})
        return result, 201

    def pilot_confirm_delivery(
            self, principal, delivery_id, *, confirmed_litres,
            idempotency_key=None, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.delivery_confirmations.confirm_delivery(
                principal['tenant_id'], delivery_id,
                confirmed_litres=confirmed_litres, actor=actor, at=at,
                idempotency_key=idempotency_key),
            pilot_delivery_confirmations.DeliveryConfirmationError,
            self._pilot_delivery_confirmation_error_response)
        if error is not None:
            return error
        if isinstance(result, dict) and result.get('changed'):
            delivery = result.get('delivery') if isinstance(
                result.get('delivery'), dict) else {}
            self._audit_tenant_event(
                principal, 'delivery_confirmed', entity_id=delivery_id,
                detail={'status': delivery.get('status'),
                        'variance_flag': delivery.get('variance_flag')})
        return result, 200

    def pilot_get_delivery(self, principal, delivery_id, *, at=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.delivery_confirmations.get_delivery(
                principal['tenant_id'], delivery_id, at=at),
            pilot_delivery_confirmations.DeliveryConfirmationError,
            self._pilot_delivery_confirmation_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Delivery not found'}, 404
        return result, 200

    def pilot_list_deliveries(
            self, principal, *, site_id=None, status=None, limit=100,
            offset=0, at=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.delivery_confirmations.list_deliveries(
                principal['tenant_id'], site_id=site_id, status=status,
                limit=limit, offset=offset, at=at),
            pilot_delivery_confirmations.DeliveryConfirmationError,
            self._pilot_delivery_confirmation_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_list_delivery_audit(
            self, principal, *, delivery_id=None, limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.delivery_confirmations.list_audit(
                principal['tenant_id'], delivery_id=delivery_id,
                limit=limit, offset=offset),
            pilot_delivery_confirmations.DeliveryConfirmationError,
            self._pilot_delivery_confirmation_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    # A348 access-review campaigns (admin creates, designated reviewer decides)
    def _pilot_tenant_active_users(self, tenant_id):
        """Read-only own-tenant active user snapshot for access-review wiring.

        TenantAuthStore has no public list_users helper; this locked SELECT is
        tenant-filtered and excludes disabled accounts. Callers pass only a
        tenant_id derived from a validated authenticated principal.
        """
        with self.auth._lock:
            rows = self.auth._db.execute(
                "SELECT id, email, role FROM users"
                " WHERE tenant_id=? AND disabled=0 ORDER BY id",
                (tenant_id,)).fetchall()
        return [{'subject_id': row['id'], 'email': row['email'],
                 'role': row['role']} for row in rows]

    def pilot_create_access_review_campaign(
            self, principal, name, *, reviewer=None, due_at):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        tenant_id = principal['tenant_id']

        def operation():
            users = self._pilot_tenant_active_users(tenant_id)
            if reviewer is None:
                reviewer_email = actor.strip().lower()
            else:
                if (not isinstance(reviewer, str) or not reviewer
                        or reviewer != reviewer.strip()):
                    raise pilot_access_reviews.AccessReviewValidationError(
                        'reviewer is invalid')
                reviewer_email = reviewer.lower()
            active_emails = {
                user['email'].strip().lower(): user['email']
                for user in users}
            if reviewer_email not in active_emails:
                raise pilot_access_reviews.AccessReviewValidationError(
                    'reviewer must be an active user in this tenant')
            subjects = [
                {'subject_id': user['subject_id'], 'role': user['role']}
                for user in users]
            return self.access_reviews.create_campaign(
                tenant_id, name, reviewer=active_emails[reviewer_email],
                subjects=subjects, due_at=due_at, actor=actor)

        result, error = self._pilot_call_store(
            operation, pilot_access_reviews.AccessReviewError,
            self._pilot_access_review_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'access_review_campaign_created',
            entity_id=result.get('campaign_id'),
            detail={'subject_count': result.get('subject_count')})
        return result, 201

    def pilot_get_access_review_campaign(self, principal, campaign_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.access_reviews.get_campaign(
                principal['tenant_id'], campaign_id),
            pilot_access_reviews.AccessReviewError,
            self._pilot_access_review_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Access review campaign not found'}, 404
        return result, 200

    def pilot_list_access_review_campaigns(
            self, principal, *, status=None, limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.access_reviews.list_campaigns(
                principal['tenant_id'], status=status, limit=limit,
                offset=offset),
            pilot_access_reviews.AccessReviewError,
            self._pilot_access_review_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_list_access_review_subjects(
            self, principal, campaign_id, *, decision=None, role=None,
            limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.access_reviews.list_subjects(
                principal['tenant_id'], campaign_id, decision=decision,
                role=role, limit=limit, offset=offset),
            pilot_access_reviews.AccessReviewError,
            self._pilot_access_review_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_get_access_review_subject(
            self, principal, campaign_id, subject_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.access_reviews.get_subject(
                principal['tenant_id'], campaign_id, subject_id),
            pilot_access_reviews.AccessReviewError,
            self._pilot_access_review_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Access review subject not found'}, 404
        return result, 200

    def pilot_decide_access_review_subject(
            self, principal, campaign_id, subject_id, *, decision):
        principal = self._pilot_require_tenant_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.access_reviews.decide_subject(
                principal['tenant_id'], campaign_id, subject_id,
                decision=decision, actor=actor),
            pilot_access_reviews.AccessReviewError,
            self._pilot_access_review_error_response)
        if error is not None:
            return error
        if result.get('changed'):
            self._audit_tenant_event(
                principal, 'access_review_subject_decided',
                entity_id=campaign_id,
                detail={'decision': decision,
                        'campaign_completed': bool(
                            result.get('campaign_completed'))})
        return result, 200

    def pilot_access_review_completion_summary(self, principal, campaign_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.access_reviews.completion_summary(
                principal['tenant_id'], campaign_id),
            pilot_access_reviews.AccessReviewError,
            self._pilot_access_review_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_list_access_review_events(
            self, principal, *, campaign_id=None, limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.access_reviews.list_events(
                principal['tenant_id'], campaign_id=campaign_id,
                limit=limit, offset=offset),
            pilot_access_reviews.AccessReviewError,
            self._pilot_access_review_error_response)
        if error is not None:
            return error
        return result, 200

    # A349 tenant SLA target policy/history/evaluation (own-tenant wiring)
    def pilot_set_sla_policy(
            self, principal, *, availability_target_percent,
            response_time_bands,
            label=pilot_sla_policy.DEFAULT_POLICY_LABEL,
            policy_id=pilot_sla_policy.DEFAULT_POLICY_ID):
        principal = self._pilot_require_admin_principal(principal)
        actor_role = principal.get('role')
        actor_id = self._pilot_user_id_from_principal(principal)

        def operation():
            policy = pilot_sla_policy.SlaPolicy(
                availability_target_percent, response_time_bands, label=label)
            return self.sla_policies.set_policy(
                principal['tenant_id'], policy, policy_id=policy_id,
                actor_role=actor_role, actor_id=actor_id)

        result, error = self._pilot_call_store(
            operation, pilot_sla_policy.SlaPolicyError,
            self._pilot_sla_policy_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'sla_policy_set', entity_id=policy_id,
            detail={'policy_id': policy_id})
        return result, 200

    def pilot_get_sla_policy(
            self, principal, policy_id=pilot_sla_policy.DEFAULT_POLICY_ID):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.sla_policies.get_policy(
                principal['tenant_id'], policy_id),
            pilot_sla_policy.SlaPolicyError,
            self._pilot_sla_policy_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'SLA policy not found'}, 404
        return result, 200

    def pilot_list_sla_policies(
            self, principal, *, limit=100, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.sla_policies.list_policies(
                principal['tenant_id'], limit=limit, offset=offset),
            pilot_sla_policy.SlaPolicyError,
            self._pilot_sla_policy_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_delete_sla_policy(
            self, principal, policy_id=pilot_sla_policy.DEFAULT_POLICY_ID):
        principal = self._pilot_require_admin_principal(principal)
        actor_role = principal.get('role')
        actor_id = self._pilot_user_id_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.sla_policies.delete_policy(
                principal['tenant_id'], policy_id, actor_role=actor_role,
                actor_id=actor_id),
            pilot_sla_policy.SlaPolicyError,
            self._pilot_sla_policy_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'sla_policy_deleted', entity_id=policy_id,
            detail={'deleted': True})
        return result, 200

    def pilot_list_sla_policy_history(
            self, principal, *, policy_id=None, limit=100, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.sla_policies.list_history(
                principal['tenant_id'], policy_id=policy_id, limit=limit,
                offset=offset),
            pilot_sla_policy.SlaPolicyError,
            self._pilot_sla_policy_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_get_sla_policy_history(self, principal, history_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.sla_policies.get_history(
                principal['tenant_id'], history_id),
            pilot_sla_policy.SlaPolicyError,
            self._pilot_sla_policy_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'SLA policy history not found'}, 404
        return result, 200

    def pilot_evaluate_sla_policy(
            self, principal, *, policy_id=pilot_sla_policy.DEFAULT_POLICY_ID,
            period_start, period_end=None, uptime_windows=None,
            incident_windows=(), incidents=(), availability_samples=None,
            error_budget_policy=None, at=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.sla_policies.evaluate(
                principal['tenant_id'], policy_id=policy_id,
                period_start=period_start, period_end=period_end,
                uptime_windows=uptime_windows,
                incident_windows=incident_windows, incidents=incidents,
                availability_samples=availability_samples,
                error_budget_policy=error_budget_policy, at=at),
            pilot_sla_policy.SlaPolicyError,
            self._pilot_sla_policy_error_response)
        if error is not None:
            return error
        return result, 200

    # ---- A362 wiring: A351 supplier registry, A352 delivery windows,
    # A353 fuel forecast, A354 contracts, A355 billing ledger ----
    @staticmethod
    def _pilot_supplier_registry_error_response(error):
        status = int(getattr(error, 'status', 400) or 400)
        if status == 503:
            return {'error': 'Storage unavailable'}, 503
        return {'error': str(error)}, status

    @staticmethod
    def _pilot_delivery_window_error_response(error):
        status = int(getattr(error, 'status', 400) or 400)
        if status == 503:
            return {'error': 'Storage unavailable'}, 503
        return {'error': str(error)}, status

    @staticmethod
    def _pilot_fuel_forecast_error_response(error):
        if isinstance(error, pilot_fuel_forecast.ForecastStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(error, pilot_fuel_forecast.ForecastScopeError):
            return {'error': str(error)}, 403
        if isinstance(error, pilot_fuel_forecast.ForecastConflict):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_fuel_forecast.ForecastValidationError):
            return {'error': str(error)}, 422
        return {'error': 'Invalid fuel forecast request'}, 400

    @staticmethod
    def _pilot_contract_error_response(error):
        if isinstance(error, pilot_contracts.ContractStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(error, pilot_contracts.ContractNotFoundError):
            return {'error': str(error)}, 404
        if isinstance(error, pilot_contracts.ContractStateError):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_contracts.ContractValidationError):
            return {'error': str(error)}, 422
        return {'error': 'Invalid contract request'}, 400

    @staticmethod
    def _pilot_billing_ledger_error_response(error):
        if isinstance(error, pilot_billing_ledger.BillingLedgerValidationError):
            return {'error': str(error)}, 422
        if isinstance(error, pilot_billing_ledger.BillingLedgerConflict):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_billing_ledger.BillingLedgerNotFound):
            return {'error': str(error)}, 404
        if isinstance(error, pilot_billing_ledger.BillingLedgerQuotaExceeded):
            return {'error': str(error)}, 409
        return {'error': 'Invalid billing ledger request'}, 400

    # A351 fuel supplier registry (authenticated own-tenant wiring)
    def pilot_supplier_registry_allowlist(self, principal):
        self._pilot_require_tenant_principal(principal)
        return {
            'allowed_service_areas': list(
                self.supplier_registry.allowed_service_areas),
            'contact_role_labels': list(
                self.supplier_registry.contact_role_labels),
            'allowlist_example_only': bool(
                self.supplier_registry.allowlist_is_example),
            'allowlist_label': self.supplier_registry.allowlist_label,
            'allowlist_notice': self.supplier_registry.allowlist_notice,
        }, 200

    def pilot_supplier_registry_create_supplier(
            self, principal, *, name, service_areas, contact_roles,
            capacity_litres_per_day, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.supplier_registry.create_supplier(
                principal['tenant_id'], name=name,
                service_areas=service_areas, contact_roles=contact_roles,
                capacity_litres_per_day=capacity_litres_per_day, actor=actor,
                at=at),
            pilot_supplier_registry.SupplierRegistryError,
            self._pilot_supplier_registry_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'supplier_registry_supplier_created',
            entity_id=result.get('supplier_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision')})
        return result, 201

    def pilot_supplier_registry_update_supplier(
            self, principal, supplier_id, *,
            name=_PILOT_SUPPLIER_UNSET,
            service_areas=_PILOT_SUPPLIER_UNSET,
            contact_roles=_PILOT_SUPPLIER_UNSET,
            capacity_litres_per_day=_PILOT_SUPPLIER_UNSET,
            reason=None, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        changes = {}
        for key, value in (
                ('name', name), ('service_areas', service_areas),
                ('contact_roles', contact_roles),
                ('capacity_litres_per_day', capacity_litres_per_day)):
            if value is not _PILOT_SUPPLIER_UNSET:
                changes[key] = value
        result, error = self._pilot_call_store(
            lambda: self.supplier_registry.update_supplier(
                principal['tenant_id'], supplier_id, actor=actor,
                reason=reason, at=at, **changes),
            pilot_supplier_registry.SupplierRegistryError,
            self._pilot_supplier_registry_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'supplier_registry_supplier_updated',
            entity_id=result.get('supplier_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision')})
        return result, 200

    def pilot_supplier_registry_suspend_supplier(
            self, principal, supplier_id, *, reason=None, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.supplier_registry.suspend_supplier(
                principal['tenant_id'], supplier_id, actor=actor,
                reason=reason, at=at),
            pilot_supplier_registry.SupplierRegistryError,
            self._pilot_supplier_registry_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'supplier_registry_supplier_suspended',
            entity_id=result.get('supplier_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision')})
        return result, 200

    def pilot_supplier_registry_reactivate_supplier(
            self, principal, supplier_id, *, reason=None, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.supplier_registry.reactivate_supplier(
                principal['tenant_id'], supplier_id, actor=actor,
                reason=reason, at=at),
            pilot_supplier_registry.SupplierRegistryError,
            self._pilot_supplier_registry_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'supplier_registry_supplier_reactivated',
            entity_id=result.get('supplier_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision')})
        return result, 200

    def pilot_supplier_registry_get_supplier(self, principal, supplier_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.supplier_registry.get_supplier(
                principal['tenant_id'], supplier_id),
            pilot_supplier_registry.SupplierRegistryError,
            self._pilot_supplier_registry_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Supplier not found'}, 404
        return result, 200

    def pilot_supplier_registry_list_suppliers(
            self, principal, *, status=None, service_area=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.supplier_registry.list_suppliers(
                principal['tenant_id'], status=status,
                service_area=service_area, limit=limit, offset=offset),
            pilot_supplier_registry.SupplierRegistryError,
            self._pilot_supplier_registry_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_supplier_registry_list_history(
            self, principal, *, supplier_id=None, action=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.supplier_registry.list_history(
                principal['tenant_id'], supplier_id, action=action,
                limit=limit, offset=offset),
            pilot_supplier_registry.SupplierRegistryError,
            self._pilot_supplier_registry_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    # A352 recurring delivery windows (authenticated own-tenant wiring)
    def pilot_create_delivery_window(
            self, principal, *, site_id, weekdays, start_time, end_time,
            timezone, blackout_dates=(), label=None, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.delivery_windows.create_window(
                principal['tenant_id'], site_id=site_id, weekdays=weekdays,
                start_time=start_time, end_time=end_time, timezone=timezone,
                blackout_dates=blackout_dates, label=label, actor=actor,
                at=at),
            pilot_delivery_windows.DeliveryWindowError,
            self._pilot_delivery_window_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'delivery_window_created',
            entity_id=result.get('window_id'),
            detail={'site_id': result.get('site_id'),
                    'revision': result.get('revision')})
        return result, 201

    def pilot_update_delivery_window(
            self, principal, window_id, *,
            weekdays=_PILOT_DELIVERY_WINDOW_UNSET,
            start_time=_PILOT_DELIVERY_WINDOW_UNSET,
            end_time=_PILOT_DELIVERY_WINDOW_UNSET,
            timezone=_PILOT_DELIVERY_WINDOW_UNSET,
            blackout_dates=_PILOT_DELIVERY_WINDOW_UNSET,
            label=_PILOT_DELIVERY_WINDOW_UNSET, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        changes = {}
        for key, value in (
                ('weekdays', weekdays), ('start_time', start_time),
                ('end_time', end_time), ('timezone', timezone),
                ('blackout_dates', blackout_dates), ('label', label)):
            if value is not _PILOT_DELIVERY_WINDOW_UNSET:
                changes[key] = value
        result, error = self._pilot_call_store(
            lambda: self.delivery_windows.update_window(
                principal['tenant_id'], window_id, actor=actor, at=at,
                **changes),
            pilot_delivery_windows.DeliveryWindowError,
            self._pilot_delivery_window_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'delivery_window_updated',
            entity_id=result.get('window_id'),
            detail={'site_id': result.get('site_id'),
                    'revision': result.get('revision')})
        return result, 200

    def pilot_delete_delivery_window(
            self, principal, window_id, *, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.delivery_windows.delete_window(
                principal['tenant_id'], window_id, actor=actor, at=at),
            pilot_delivery_windows.DeliveryWindowError,
            self._pilot_delivery_window_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'delivery_window_deleted',
            entity_id=window_id,
            detail={'site_id': result.get('site_id'), 'deleted': True})
        return result, 200

    def pilot_get_delivery_window(self, principal, window_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.delivery_windows.get_window(
                principal['tenant_id'], window_id),
            pilot_delivery_windows.DeliveryWindowError,
            self._pilot_delivery_window_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Delivery window not found'}, 404
        return result, 200

    def pilot_list_delivery_windows(
            self, principal, *, site_id=None, weekday=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.delivery_windows.list_windows(
                principal['tenant_id'], site_id=site_id, weekday=weekday,
                limit=limit, offset=offset),
            pilot_delivery_windows.DeliveryWindowError,
            self._pilot_delivery_window_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_list_delivery_window_history(
            self, principal, *, window_id=None, limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.delivery_windows.list_history(
                principal['tenant_id'], window_id=window_id, limit=limit,
                offset=offset),
            pilot_delivery_windows.DeliveryWindowError,
            self._pilot_delivery_window_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_get_delivery_window_history(self, principal, event_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.delivery_windows.get_history(
                principal['tenant_id'], event_id),
            pilot_delivery_windows.DeliveryWindowError,
            self._pilot_delivery_window_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Delivery window history not found'}, 404
        return result, 200

    def pilot_next_delivery_window(self, principal, site_id, *, at=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.delivery_windows.next_window(
                principal['tenant_id'], site_id, at=at),
            pilot_delivery_windows.DeliveryWindowError,
            self._pilot_delivery_window_error_response)
        if error is not None:
            return error
        return {'occurrence': result}, 200

    # A353 fuel daily usage/forecast (authenticated own-tenant wiring)
    def pilot_record_fuel_usage(
            self, principal, site_id, usage_date, litres, *, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_forecast.record_daily_usage(
                principal['tenant_id'], site_id, usage_date, litres,
                actor=actor, at=at),
            pilot_fuel_forecast.ForecastError,
            self._pilot_fuel_forecast_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'fuel_usage_recorded', entity_id=site_id,
            detail={'usage_date': result.get('usage_date'),
                    'litres': result.get('litres')})
        return result, 201

    def pilot_get_fuel_usage(self, principal, site_id, usage_date):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_forecast.get_daily_usage(
                principal['tenant_id'], site_id, usage_date),
            pilot_fuel_forecast.ForecastError,
            self._pilot_fuel_forecast_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Fuel usage record not found'}, 404
        return result, 200

    def pilot_list_fuel_usage(
            self, principal, site_id, *, start_date=None, end_date=None,
            limit=500, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_forecast.list_daily_usage(
                principal['tenant_id'], site_id, start_date=start_date,
                end_date=end_date, limit=limit, offset=offset),
            pilot_fuel_forecast.ForecastError,
            self._pilot_fuel_forecast_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_fuel_forecast(
            self, principal, site_id, *,
            trailing_days=pilot_fuel_forecast.DEFAULT_TRAILING_DAYS,
            minimum_days=pilot_fuel_forecast.DEFAULT_MINIMUM_DAYS,
            horizon_days=pilot_fuel_forecast.DEFAULT_HORIZON_DAYS,
            at=None):
        principal = self._pilot_require_tenant_principal(principal)
        tenant_id = principal['tenant_id']

        def operation():
            latest = self.pilot_store.latest_reading(tenant_id, site_id)
            return self.fuel_forecast.forecast_site(
                tenant_id, site_id, current_reading=latest,
                trailing_days=trailing_days, minimum_days=minimum_days,
                horizon_days=horizon_days, at=at)

        result, error = self._pilot_call_store(
            operation, pilot_fuel_forecast.ForecastError,
            self._pilot_fuel_forecast_error_response)
        if error is not None:
            return error
        return result, 200

    # A354 pilot contract registry (authenticated own-tenant wiring)
    def pilot_create_contract(
            self, principal, name, *, term_start, term_end,
            renewal_notice_days, document_references=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.contracts.create_contract(
                principal['tenant_id'], name, term_start=term_start,
                term_end=term_end, renewal_notice_days=renewal_notice_days,
                actor=actor, document_references=document_references),
            pilot_contracts.ContractError,
            self._pilot_contract_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'contract_created', entity_id=result.get('contract_id'),
            detail={'status': result.get('status')})
        return result, 201

    def pilot_get_contract(self, principal, contract_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.contracts.get_contract(
                principal['tenant_id'], contract_id),
            pilot_contracts.ContractError,
            self._pilot_contract_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Contract not found'}, 404
        return result, 200

    def pilot_list_contracts(
            self, principal, *, status=None, renewal_due=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.contracts.list_contracts(
                principal['tenant_id'], status=status,
                renewal_due=renewal_due, limit=limit, offset=offset),
            pilot_contracts.ContractError,
            self._pilot_contract_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_activate_contract(self, principal, contract_id):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.contracts.activate_contract(
                principal['tenant_id'], contract_id, actor=actor),
            pilot_contracts.ContractError,
            self._pilot_contract_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'contract_activated', entity_id=contract_id,
            detail={'status': result.get('status')})
        return result, 200

    def pilot_terminate_contract(self, principal, contract_id):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        prior, prior_error = self._pilot_call_store(
            lambda: self.contracts.get_contract(
                principal['tenant_id'], contract_id),
            pilot_contracts.ContractError,
            self._pilot_contract_error_response)
        if prior_error is not None:
            return prior_error
        result, error = self._pilot_call_store(
            lambda: self.contracts.terminate_contract(
                principal['tenant_id'], contract_id, actor=actor),
            pilot_contracts.ContractError,
            self._pilot_contract_error_response)
        if error is not None:
            return error
        if prior is None or prior.get('status') != 'terminated':
            self._audit_tenant_event(
                principal, 'contract_terminated', entity_id=contract_id,
                detail={'status': result.get('status')})
        return result, 200

    def pilot_list_contract_events(
            self, principal, *, contract_id=None, limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.contracts.list_events(
                principal['tenant_id'], contract_id=contract_id,
                limit=limit, offset=offset),
            pilot_contracts.ContractError,
            self._pilot_contract_error_response)
        if error is not None:
            return error
        return result, 200

    # A355 append-only billing ledger (authenticated own-tenant wiring)
    def pilot_record_billing_charge(
            self, principal, idempotency_key, metric, quantity, amount_minor,
            currency_code, *, occurred_at=None, entry_id=None):
        principal = self._pilot_require_admin_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.billing_ledger.record_charge(
                principal['tenant_id'], idempotency_key, metric, quantity,
                amount_minor, currency_code, occurred_at=occurred_at,
                entry_id=entry_id),
            pilot_billing_ledger.BillingLedgerError,
            self._pilot_billing_ledger_error_response)
        if error is not None:
            return error
        if result.get('recorded'):
            self._audit_tenant_event(
                principal, 'billing_charge_recorded',
                entity_id=result.get('entry_id'),
                detail={'metric': result.get('metric'),
                        'currency_code': result.get('currency_code'),
                        'amount_minor': result.get('amount_minor')})
        return result, 201 if result.get('recorded') else 200

    def pilot_reverse_billing_charge(
            self, principal, target_entry_id, idempotency_key, *,
            occurred_at=None, entry_id=None):
        principal = self._pilot_require_admin_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.billing_ledger.reverse_charge(
                principal['tenant_id'], target_entry_id, idempotency_key,
                occurred_at=occurred_at, entry_id=entry_id),
            pilot_billing_ledger.BillingLedgerError,
            self._pilot_billing_ledger_error_response)
        if error is not None:
            return error
        if result.get('recorded'):
            self._audit_tenant_event(
                principal, 'billing_charge_reversed',
                entity_id=result.get('entry_id'),
                detail={'reversal_of': result.get('reversal_of'),
                        'currency_code': result.get('currency_code'),
                        'amount_minor': result.get('amount_minor')})
        return result, 201 if result.get('recorded') else 200

    def pilot_get_billing_entry(self, principal, entry_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.billing_ledger.get_entry(
                principal['tenant_id'], entry_id),
            pilot_billing_ledger.BillingLedgerError,
            self._pilot_billing_ledger_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Billing ledger entry not found'}, 404
        return result, 200

    def pilot_get_billing_entry_by_idempotency_key(
            self, principal, idempotency_key):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.billing_ledger.get_by_idempotency_key(
                principal['tenant_id'], idempotency_key),
            pilot_billing_ledger.BillingLedgerError,
            self._pilot_billing_ledger_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Billing ledger entry not found'}, 404
        return result, 200

    def pilot_list_billing_entries(
            self, principal, *, period=None, at=None, currency_code=None,
            metric=None, limit=100, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.billing_ledger.list_entries(
                principal['tenant_id'], period=period, at=at,
                currency_code=currency_code, metric=metric, limit=limit,
                offset=offset),
            pilot_billing_ledger.BillingLedgerError,
            self._pilot_billing_ledger_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_billing_entries_for_period(
            self, principal, *, period=None, at=None, currency_code=None,
            metric=None, limit=100, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.billing_ledger.entries_for_period(
                principal['tenant_id'], period=period, at=at,
                currency_code=currency_code, metric=metric, limit=limit,
                offset=offset),
            pilot_billing_ledger.BillingLedgerError,
            self._pilot_billing_ledger_error_response)
        if error is not None:
            return error
        return {'items': result, 'count': len(result)}, 200

    def pilot_billing_period_totals(
            self, principal, *, period=pilot_billing_ledger.DEFAULT_PERIOD,
            at=None, currency_code=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.billing_ledger.period_totals(
                principal['tenant_id'], period=period, at=at,
                currency_code=currency_code),
            pilot_billing_ledger.BillingLedgerError,
            self._pilot_billing_ledger_error_response)
        if error is not None:
            return error
        return result, 200

    # ---- A375 wiring: A366 cost centres, A367 inspections, A370 fuel cards,
    # A371 shift roster, A372 fuel prices, A373 permits, A374 disruptions ----
    @staticmethod
    def _pilot_corridor_disruptions_error_response(error):
        if isinstance(error, pilot_corridor_disruptions.DisruptionStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(error, pilot_corridor_disruptions.DisruptionNotFoundError):
            return {'error': str(error)}, 404
        if isinstance(error, pilot_corridor_disruptions.DisruptionStateError):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_corridor_disruptions.DisruptionValidationError):
            return {'error': str(error)}, 422
        return {'error': 'Invalid corridor disruption request'}, 400

    @staticmethod
    def _pilot_shift_roster_error_response(error):
        if isinstance(error, pilot_shift_roster.ShiftStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(error, pilot_shift_roster.ShiftConflictError):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_shift_roster.ShiftValidationError):
            return {'error': str(error)}, 422
        return {'error': 'Invalid shift roster request'}, 400

    @staticmethod
    def _pilot_inspections_error_response(error):
        if isinstance(error, pilot_inspections.InspectionStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(error, pilot_inspections.InspectionNotFoundError):
            return {'error': str(error)}, 404
        if isinstance(error, pilot_inspections.InspectionStateError):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_inspections.InspectionValidationError):
            return {'error': str(error)}, 422
        return {'error': 'Invalid inspection request'}, 400

    @staticmethod
    def _pilot_cost_centres_error_response(error):
        if isinstance(error, pilot_cost_centres.CostCentreStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(error, pilot_cost_centres.CostCentreNotFoundError):
            return {'error': str(error)}, 404
        if isinstance(error, pilot_cost_centres.CostCentreConflictError):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_cost_centres.CostCentreValidationError):
            return {'error': str(error)}, 422
        return {'error': 'Invalid cost centre request'}, 400

    @staticmethod
    def _pilot_fuel_prices_error_response(error):
        if isinstance(error, pilot_fuel_prices.FuelPriceStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(error, pilot_fuel_prices.FuelPriceNotFoundError):
            return {'error': str(error)}, 404
        if isinstance(error, (
                pilot_fuel_prices.FuelPriceOverlapError,
                pilot_fuel_prices.FuelPriceStateError,
                pilot_fuel_prices.FuelPriceLimitError)):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_fuel_prices.FuelPriceValidationError):
            return {'error': str(error)}, 422
        return {'error': 'Invalid fuel price request'}, 400

    @staticmethod
    def _pilot_permits_error_response(error):
        if isinstance(error, pilot_permits.PermitStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(error, pilot_permits.PermitNotFoundError):
            return {'error': str(error)}, 404
        if isinstance(error, (
                pilot_permits.PermitLimitError,
                pilot_permits.PermitStateError,
                pilot_permits.PermitTransitionError)):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_permits.PermitValidationError):
            return {'error': str(error)}, 422
        return {'error': 'Invalid permit request'}, 400

    @staticmethod
    def _pilot_fuel_cards_error_response(error):
        if isinstance(error, pilot_fuel_cards.FuelCardStorageError):
            return {'error': 'Storage unavailable'}, 503
        if isinstance(error, pilot_fuel_cards.FuelCardNotFoundError):
            return {'error': str(error)}, 404
        if isinstance(error, (
                pilot_fuel_cards.FuelCardConflictError,
                pilot_fuel_cards.FuelCardStateError)):
            return {'error': str(error)}, 409
        if isinstance(error, pilot_fuel_cards.FuelCardValidationError):
            return {'error': str(error)}, 422
        return {'error': 'Invalid fuel card request'}, 400

    # A371 shift roster registry (authenticated own-tenant wiring)
    def pilot_shift_roster_create_shift(
            self, principal, driver_label, *, site_label, role_label,
            shift_start, shift_end):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.shift_roster.create_shift(
                principal['tenant_id'], driver_label, site_label=site_label,
                role_label=role_label, shift_start=shift_start,
                shift_end=shift_end, actor=actor),
            pilot_shift_roster.ShiftRosterError,
            self._pilot_shift_roster_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'shift_roster_shift_created',
            entity_id=result.get('shift_id'),
            detail={'site_label': result.get('site_label'),
                    'role_label': result.get('role_label'),
                    'hours': result.get('hours')})
        return result, 201

    def pilot_shift_roster_get_shift(self, principal, shift_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.shift_roster.get_shift(
                principal['tenant_id'], shift_id),
            pilot_shift_roster.ShiftRosterError,
            self._pilot_shift_roster_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Shift not found'}, 404
        return result, 200

    def pilot_shift_roster_list_shifts(
            self, principal, *, driver_label=None, site_label=None,
            role_label=None, limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.shift_roster.list_shifts(
                principal['tenant_id'], driver_label=driver_label,
                site_label=site_label, role_label=role_label, limit=limit,
                offset=offset),
            pilot_shift_roster.ShiftRosterError,
            self._pilot_shift_roster_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_shift_roster_overlapping_shifts(
            self, principal, driver_label, *, shift_start, shift_end):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.shift_roster.overlapping_shifts(
                principal['tenant_id'], driver_label,
                shift_start=shift_start, shift_end=shift_end),
            pilot_shift_roster.ShiftRosterError,
            self._pilot_shift_roster_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_shift_roster_calculate_hours(
            self, principal, *, driver_label=None, site_label=None,
            role_label=None, range_start=None, range_end=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.shift_roster.calculate_hours(
                principal['tenant_id'], driver_label=driver_label,
                site_label=site_label, role_label=role_label,
                range_start=range_start, range_end=range_end),
            pilot_shift_roster.ShiftRosterError,
            self._pilot_shift_roster_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_shift_roster_list_events(
            self, principal, *, shift_id=None, driver_label=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.shift_roster.list_events(
                principal['tenant_id'], shift_id=shift_id,
                driver_label=driver_label, limit=limit, offset=offset),
            pilot_shift_roster.ShiftRosterError,
            self._pilot_shift_roster_error_response)
        if error is not None:
            return error
        return result, 200

    # A367 asset inspection registry (authenticated own-tenant wiring)
    def pilot_inspections_create_inspection(
            self, principal, *, asset_label, asset_kind,
            inspection_type_label, due_date, interval_days,
            completed_date=None, result=None, inspector_label=None, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        record, error = self._pilot_call_store(
            lambda: self.inspections.create_inspection(
                principal['tenant_id'], asset_label=asset_label,
                asset_kind=asset_kind,
                inspection_type_label=inspection_type_label,
                due_date=due_date, interval_days=interval_days,
                completed_date=completed_date, result=result,
                inspector_label=inspector_label, actor=actor, at=at),
            pilot_inspections.InspectionRegistryError,
            self._pilot_inspections_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'inspection_created',
            entity_id=record.get('inspection_id'),
            detail={'status': record.get('status'),
                    'revision': record.get('revision')})
        return record, 201

    def pilot_inspections_complete_inspection(
            self, principal, inspection_id, *, completed_date, result,
            inspector_label, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        record, error = self._pilot_call_store(
            lambda: self.inspections.complete_inspection(
                principal['tenant_id'], inspection_id,
                completed_date=completed_date, result=result,
                inspector_label=inspector_label, actor=actor, at=at),
            pilot_inspections.InspectionRegistryError,
            self._pilot_inspections_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'inspection_completed',
            entity_id=record.get('inspection_id'),
            detail={'status': record.get('status'),
                    'result': record.get('result'),
                    'revision': record.get('revision')})
        return record, 200

    def pilot_inspections_get_inspection(
            self, principal, inspection_id, *, at=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.inspections.get_inspection(
                principal['tenant_id'], inspection_id, at=at),
            pilot_inspections.InspectionRegistryError,
            self._pilot_inspections_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Inspection not found'}, 404
        return result, 200

    def pilot_inspections_list_inspections(
            self, principal, *, status=None, asset_kind=None,
            asset_label=None, inspection_type_label=None, result=None,
            overdue=None, limit=200, offset=0, at=None):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.inspections.list_inspections(
                principal['tenant_id'], status=status, asset_kind=asset_kind,
                asset_label=asset_label,
                inspection_type_label=inspection_type_label, result=result,
                overdue=overdue, limit=limit, offset=offset, at=at),
            pilot_inspections.InspectionRegistryError,
            self._pilot_inspections_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    def pilot_inspections_overdue_inspections(
            self, principal, *, limit=200, offset=0, at=None):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.inspections.overdue_inspections(
                principal['tenant_id'], limit=limit, offset=offset, at=at),
            pilot_inspections.InspectionRegistryError,
            self._pilot_inspections_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    def pilot_inspections_list_history(
            self, principal, inspection_id=None, *, action=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.inspections.list_history(
                principal['tenant_id'], inspection_id, action=action,
                limit=limit, offset=offset),
            pilot_inspections.InspectionRegistryError,
            self._pilot_inspections_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    def pilot_inspections_get_history(
            self, principal, inspection_id, *, action=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.inspections.get_history(
                principal['tenant_id'], inspection_id, action=action,
                limit=limit, offset=offset),
            pilot_inspections.InspectionRegistryError,
            self._pilot_inspections_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    # A366 cost-centre budget registry (authenticated own-tenant wiring)
    def pilot_cost_centres_create_cost_centre(
            self, principal, *, label, site_label, currency_code,
            monthly_cap_minor):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.cost_centres.create_cost_centre(
                principal['tenant_id'], label=label, site_label=site_label,
                currency_code=currency_code,
                monthly_cap_minor=monthly_cap_minor, actor=actor),
            pilot_cost_centres.CostCentreError,
            self._pilot_cost_centres_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'cost_centre_created',
            entity_id=result.get('cost_centre_id'),
            detail={'currency_code': result.get('currency_code'),
                    'site_label': result.get('site_label')})
        return result, 201

    def pilot_cost_centres_get_cost_centre(self, principal, cost_centre_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.cost_centres.get_cost_centre(
                principal['tenant_id'], cost_centre_id),
            pilot_cost_centres.CostCentreError,
            self._pilot_cost_centres_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Cost centre not found'}, 404
        return result, 200

    def pilot_cost_centres_list_cost_centres(
            self, principal, *, site_label=None, currency_code=None,
            limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.cost_centres.list_cost_centres(
                principal['tenant_id'], site_label=site_label,
                currency_code=currency_code, limit=limit, offset=offset),
            pilot_cost_centres.CostCentreError,
            self._pilot_cost_centres_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_cost_centres_post_spend(
            self, principal, cost_centre_id, *, idempotency_key, period_key,
            amount_minor):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.cost_centres.post_spend(
                principal['tenant_id'], cost_centre_id,
                idempotency_key=idempotency_key, period_key=period_key,
                amount_minor=amount_minor, actor=actor),
            pilot_cost_centres.CostCentreError,
            self._pilot_cost_centres_error_response)
        if error is not None:
            return error
        if result.get('posted'):
            self._audit_tenant_event(
                principal, 'cost_centre_spend_posted',
                entity_id=result.get('posting_id'),
                detail={'cost_centre_id': result.get('cost_centre_id'),
                        'period_key': result.get('period_key'),
                        'amount_minor': result.get('amount_minor'),
                        'currency_code': result.get('currency_code')})
        return result, 201 if result.get('posted') else 200

    def pilot_cost_centres_get_posting(self, principal, posting_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.cost_centres.get_posting(
                principal['tenant_id'], posting_id),
            pilot_cost_centres.CostCentreError,
            self._pilot_cost_centres_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Cost centre spend posting not found'}, 404
        return result, 200

    def pilot_cost_centres_list_postings(
            self, principal, cost_centre_id=None, *, period_key=None,
            limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.cost_centres.list_postings(
                principal['tenant_id'], cost_centre_id,
                period_key=period_key, limit=limit, offset=offset),
            pilot_cost_centres.CostCentreError,
            self._pilot_cost_centres_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_cost_centres_budget_status(
            self, principal, cost_centre_id, *, period_key=None, at=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.cost_centres.budget_status(
                principal['tenant_id'], cost_centre_id,
                period_key=period_key, at=at),
            pilot_cost_centres.CostCentreError,
            self._pilot_cost_centres_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_cost_centres_list_budget_statuses(
            self, principal, *, period_key=None, at=None, over_cap=None,
            limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.cost_centres.list_budget_statuses(
                principal['tenant_id'], period_key=period_key, at=at,
                over_cap=over_cap, limit=limit, offset=offset),
            pilot_cost_centres.CostCentreError,
            self._pilot_cost_centres_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_cost_centres_list_events(
            self, principal, *, cost_centre_id=None, action=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.cost_centres.list_events(
                principal['tenant_id'], cost_centre_id=cost_centre_id,
                action=action, limit=limit, offset=offset),
            pilot_cost_centres.CostCentreError,
            self._pilot_cost_centres_error_response)
        if error is not None:
            return error
        return result, 200

    # A372 fuel price registry (authenticated own-tenant wiring)
    def pilot_fuel_prices_allowlist(self, principal):
        self._pilot_require_tenant_principal(principal)
        return {
            'allowed_fuel_grades': list(
                self.fuel_prices.allowed_fuel_grades),
            'allowlist_example_only': bool(
                self.fuel_prices.allowlist_is_example),
            'allowlist_label': self.fuel_prices.allowlist_label,
            'allowlist_notice': self.fuel_prices.allowlist_notice,
        }, 200

    def pilot_fuel_prices_create_price(
            self, principal, *, site_label, supplier_label, fuel_grade,
            price_minor_per_litre, effective_from, effective_to,
            supersede=False, reason=None, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_prices.create_price(
                principal['tenant_id'], site_label=site_label,
                supplier_label=supplier_label, fuel_grade=fuel_grade,
                price_minor_per_litre=price_minor_per_litre,
                effective_from=effective_from, effective_to=effective_to,
                supersede=supersede, actor=actor, at=at, reason=reason),
            pilot_fuel_prices.FuelPriceError,
            self._pilot_fuel_prices_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'fuel_price_created',
            entity_id=result.get('price_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision'),
                    'supersedes': result.get('supersedes')})
        return result, 201

    def pilot_fuel_prices_supersede_price(
            self, principal, price_id, *,
            price_minor_per_litre=_PILOT_FUEL_PRICE_UNSET,
            effective_from=_PILOT_FUEL_PRICE_UNSET,
            effective_to=_PILOT_FUEL_PRICE_UNSET, reason=None, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        changes = {}
        for key, value in (
                ('price_minor_per_litre', price_minor_per_litre),
                ('effective_from', effective_from),
                ('effective_to', effective_to)):
            if value is not _PILOT_FUEL_PRICE_UNSET:
                changes[key] = value
        result, error = self._pilot_call_store(
            lambda: self.fuel_prices.supersede_price(
                principal['tenant_id'], price_id, actor=actor,
                reason=reason, at=at, **changes),
            pilot_fuel_prices.FuelPriceError,
            self._pilot_fuel_prices_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'fuel_price_superseded',
            entity_id=result.get('price_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision'),
                    'supersedes': result.get('supersedes')})
        return result, 201

    def pilot_fuel_prices_get_price(self, principal, price_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_prices.get_price(
                principal['tenant_id'], price_id),
            pilot_fuel_prices.FuelPriceError,
            self._pilot_fuel_prices_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Fuel price not found'}, 404
        return result, 200

    def pilot_fuel_prices_list_prices(
            self, principal, *, site_label=None, supplier_label=None,
            fuel_grade=None, status=None, limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.fuel_prices.list_prices(
                principal['tenant_id'], site_label=site_label,
                supplier_label=supplier_label, fuel_grade=fuel_grade,
                status=status, limit=limit, offset=offset),
            pilot_fuel_prices.FuelPriceError,
            self._pilot_fuel_prices_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    def pilot_fuel_prices_price_as_at(
            self, principal, *, site_label, supplier_label, fuel_grade,
            at=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_prices.price_as_at(
                principal['tenant_id'], site_label=site_label,
                supplier_label=supplier_label, fuel_grade=fuel_grade,
                at=at),
            pilot_fuel_prices.FuelPriceError,
            self._pilot_fuel_prices_error_response)
        if error is not None:
            return error
        return {'price': result}, 200

    def pilot_fuel_prices_list_history(
            self, principal, *, price_id=None, action=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.fuel_prices.list_history(
                principal['tenant_id'], price_id=price_id, action=action,
                limit=limit, offset=offset),
            pilot_fuel_prices.FuelPriceError,
            self._pilot_fuel_prices_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    # A373 permit label registry (authenticated own-tenant wiring)
    def pilot_permits_create_permit(
            self, principal, *, permit_type_label, subject_kind,
            subject_label, issued_date, expiry_date, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.permits.create_permit(
                principal['tenant_id'], permit_type_label=permit_type_label,
                subject_kind=subject_kind, subject_label=subject_label,
                issued_date=issued_date, expiry_date=expiry_date,
                actor=actor, at=at),
            pilot_permits.PermitRegistryError,
            self._pilot_permits_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'permit_created',
            entity_id=result.get('permit_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision'),
                    'subject_kind': result.get('subject_kind'),
                    'labels_only': True})
        return result, 201

    def _pilot_permits_change_status(
            self, principal, permit_id, status, *, reason=None, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        tenant_id = principal['tenant_id']
        prior, error = self._pilot_call_store(
            lambda: self.permits.get_permit(tenant_id, permit_id, at=at),
            pilot_permits.PermitRegistryError,
            self._pilot_permits_error_response)
        if error is not None:
            return error
        result, error = self._pilot_call_store(
            lambda: self.permits.set_status(
                tenant_id, permit_id, status, actor=actor, reason=reason,
                at=at),
            pilot_permits.PermitRegistryError,
            self._pilot_permits_error_response)
        if error is not None:
            return error
        if prior is None or prior.get('revision') != result.get('revision'):
            self._audit_tenant_event(
                principal, 'permit_status_changed',
                entity_id=result.get('permit_id'),
                detail={'status': result.get('status'),
                        'revision': result.get('revision')})
        return result, 200

    def pilot_permits_set_status(
            self, principal, permit_id, status, *, reason=None, at=None):
        return self._pilot_permits_change_status(
            principal, permit_id, status, reason=reason, at=at)

    def pilot_permits_suspend_permit(
            self, principal, permit_id, *, reason=None, at=None):
        return self._pilot_permits_change_status(
            principal, permit_id, 'suspended', reason=reason, at=at)

    def pilot_permits_activate_permit(
            self, principal, permit_id, *, reason=None, at=None):
        return self._pilot_permits_change_status(
            principal, permit_id, 'active', reason=reason, at=at)

    def pilot_permits_revoke_permit(
            self, principal, permit_id, *, reason=None, at=None):
        return self._pilot_permits_change_status(
            principal, permit_id, 'revoked', reason=reason, at=at)

    def pilot_permits_get_permit(self, principal, permit_id, *, at=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.permits.get_permit(
                principal['tenant_id'], permit_id, at=at),
            pilot_permits.PermitRegistryError,
            self._pilot_permits_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Permit not found'}, 404
        return result, 200

    def pilot_permits_list_permits(
            self, principal, *, status=None, subject_kind=None,
            subject_label=None, permit_type_label=None, limit=200, offset=0,
            at=None):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.permits.list_permits(
                principal['tenant_id'], status=status,
                subject_kind=subject_kind, subject_label=subject_label,
                permit_type_label=permit_type_label, limit=limit,
                offset=offset, at=at),
            pilot_permits.PermitRegistryError,
            self._pilot_permits_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    def pilot_permits_expiry_due_permits(
            self, principal, *,
            warning_days=pilot_permits.DEFAULT_WARNING_DAYS,
            include_suspended=False, limit=200, offset=0, at=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.permits.expiry_due_permits(
                principal['tenant_id'], warning_days=warning_days,
                include_suspended=include_suspended, limit=limit,
                offset=offset, at=at),
            pilot_permits.PermitRegistryError,
            self._pilot_permits_error_response)
        if error is not None:
            return error
        return result, 200

    def pilot_permits_list_history(
            self, principal, permit_id=None, *, action=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.permits.list_history(
                principal['tenant_id'], permit_id, action=action,
                limit=limit, offset=offset),
            pilot_permits.PermitRegistryError,
            self._pilot_permits_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    # A370 fuel card registry (authenticated own-tenant wiring)
    def pilot_fuel_cards_create_card(
            self, principal, card_label, *, assigned_driver_label,
            assigned_vehicle_label, monthly_cap_litres, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_cards.create_card(
                principal['tenant_id'], card_label,
                assigned_driver_label=assigned_driver_label,
                assigned_vehicle_label=assigned_vehicle_label,
                monthly_cap_litres=monthly_cap_litres, actor=actor, at=at),
            pilot_fuel_cards.FuelCardError,
            self._pilot_fuel_cards_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'fuel_card_created',
            entity_id=result.get('card_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision'),
                    'card_label_only': True})
        return result, 201

    def pilot_fuel_cards_update_card(
            self, principal, card_id, *,
            card_label=_PILOT_FUEL_CARD_UNSET,
            assigned_driver_label=_PILOT_FUEL_CARD_UNSET,
            assigned_vehicle_label=_PILOT_FUEL_CARD_UNSET,
            monthly_cap_litres=_PILOT_FUEL_CARD_UNSET, reason=None,
            at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        changes = {}
        for key, value in (
                ('card_label', card_label),
                ('assigned_driver_label', assigned_driver_label),
                ('assigned_vehicle_label', assigned_vehicle_label),
                ('monthly_cap_litres', monthly_cap_litres)):
            if value is not _PILOT_FUEL_CARD_UNSET:
                changes[key] = value
        result, error = self._pilot_call_store(
            lambda: self.fuel_cards.update_card(
                principal['tenant_id'], card_id, actor=actor, reason=reason,
                at=at, **changes),
            pilot_fuel_cards.FuelCardError,
            self._pilot_fuel_cards_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'fuel_card_updated',
            entity_id=result.get('card_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision')})
        return result, 200

    def _pilot_fuel_cards_transition(
            self, principal, card_id, method_name, event_action, *,
            reason=None, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        operation = getattr(self.fuel_cards, method_name)
        result, error = self._pilot_call_store(
            lambda: operation(
                principal['tenant_id'], card_id, actor=actor, reason=reason,
                at=at),
            pilot_fuel_cards.FuelCardError,
            self._pilot_fuel_cards_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, event_action,
            entity_id=result.get('card_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision')})
        return result, 200

    def pilot_fuel_cards_block_card(
            self, principal, card_id, *, reason=None, at=None):
        return self._pilot_fuel_cards_transition(
            principal, card_id, 'block_card', 'fuel_card_blocked',
            reason=reason, at=at)

    def pilot_fuel_cards_unblock_card(
            self, principal, card_id, *, reason=None, at=None):
        return self._pilot_fuel_cards_transition(
            principal, card_id, 'unblock_card', 'fuel_card_unblocked',
            reason=reason, at=at)

    def pilot_fuel_cards_cancel_card(
            self, principal, card_id, *, reason=None, at=None):
        return self._pilot_fuel_cards_transition(
            principal, card_id, 'cancel_card', 'fuel_card_cancelled',
            reason=reason, at=at)

    def pilot_fuel_cards_add_usage_posting(
            self, principal, card_id, *, litres, posted_at=None, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_cards.add_usage_posting(
                principal['tenant_id'], card_id, litres=litres, actor=actor,
                posted_at=posted_at, at=at),
            pilot_fuel_cards.FuelCardError,
            self._pilot_fuel_cards_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'fuel_card_usage_posted',
            entity_id=result.get('posting_id'),
            detail={'card_id': result.get('card_id'),
                    'posted_month': result.get('posted_month'),
                    'litres': result.get('litres')})
        return result, 201

    def pilot_fuel_cards_get_card(self, principal, card_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_cards.get_card(
                principal['tenant_id'], card_id),
            pilot_fuel_cards.FuelCardError,
            self._pilot_fuel_cards_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Fuel card not found'}, 404
        return result, 200

    def pilot_fuel_cards_list_cards(
            self, principal, *, status=None, assigned_driver_label=None,
            assigned_vehicle_label=None, limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.fuel_cards.list_cards(
                principal['tenant_id'], status=status,
                assigned_driver_label=assigned_driver_label,
                assigned_vehicle_label=assigned_vehicle_label, limit=limit,
                offset=offset),
            pilot_fuel_cards.FuelCardError,
            self._pilot_fuel_cards_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    def pilot_fuel_cards_get_usage_posting(self, principal, posting_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_cards.get_usage_posting(
                principal['tenant_id'], posting_id),
            pilot_fuel_cards.FuelCardError,
            self._pilot_fuel_cards_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Fuel card usage posting not found'}, 404
        return result, 200

    def pilot_fuel_cards_list_usage_postings(
            self, principal, *, card_id=None, month=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.fuel_cards.list_usage_postings(
                principal['tenant_id'], card_id=card_id, month=month,
                limit=limit, offset=offset),
            pilot_fuel_cards.FuelCardError,
            self._pilot_fuel_cards_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    def pilot_fuel_cards_card_utilisation(
            self, principal, card_id, *, month=None, at=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_cards.card_utilisation(
                principal['tenant_id'], card_id, month=month, at=at),
            pilot_fuel_cards.FuelCardError,
            self._pilot_fuel_cards_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Fuel card not found'}, 404
        return result, 200

    def pilot_fuel_cards_list_utilisation(
            self, principal, *, month=None, status=None, limit=200,
            offset=0, at=None):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.fuel_cards.list_utilisation(
                principal['tenant_id'], month=month, status=status,
                limit=limit, offset=offset, at=at),
            pilot_fuel_cards.FuelCardError,
            self._pilot_fuel_cards_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    def pilot_fuel_cards_list_history(
            self, principal, *, card_id=None, action=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.fuel_cards.list_history(
                principal['tenant_id'], card_id=card_id, action=action,
                limit=limit, offset=offset),
            pilot_fuel_cards.FuelCardError,
            self._pilot_fuel_cards_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    def pilot_fuel_cards_get_history(self, principal, event_id):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.fuel_cards.get_history(
                principal['tenant_id'], event_id),
            pilot_fuel_cards.FuelCardError,
            self._pilot_fuel_cards_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Fuel card history not found'}, 404
        return result, 200

    # A374 corridor disruption registry (authenticated own-tenant wiring)
    def pilot_corridor_disruptions_create_disruption(
            self, principal, *, corridor_route_label,
            disruption_type_label, severity_label, source_label,
            reported_at=None, effective_at=None, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.corridor_disruptions.create_disruption(
                principal['tenant_id'],
                corridor_route_label=corridor_route_label,
                disruption_type_label=disruption_type_label,
                severity_label=severity_label, source_label=source_label,
                reported_at=reported_at, effective_at=effective_at,
                actor=actor, at=at),
            pilot_corridor_disruptions.DisruptionRegistryError,
            self._pilot_corridor_disruptions_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, 'corridor_disruption_reported',
            entity_id=result.get('disruption_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision'),
                    'corridor_route_label': result.get(
                        'corridor_route_label'),
                    'disruption_type_label': result.get(
                        'disruption_type_label'),
                    'caller_supplied_labels_only': True})
        return result, 201

    def _pilot_corridor_disruptions_transition(
            self, principal, disruption_id, method_name, event_action, *,
            cleared_at=None, at=None):
        principal = self._pilot_require_admin_principal(principal)
        actor = self._pilot_actor_from_principal(principal)
        operation = getattr(self.corridor_disruptions, method_name)
        if cleared_at is None:
            result, error = self._pilot_call_store(
                lambda: operation(
                    principal['tenant_id'], disruption_id, actor=actor,
                    at=at),
                pilot_corridor_disruptions.DisruptionRegistryError,
                self._pilot_corridor_disruptions_error_response)
        else:
            result, error = self._pilot_call_store(
                lambda: operation(
                    principal['tenant_id'], disruption_id,
                    cleared_at=cleared_at, actor=actor, at=at),
                pilot_corridor_disruptions.DisruptionRegistryError,
                self._pilot_corridor_disruptions_error_response)
        if error is not None:
            return error
        self._audit_tenant_event(
            principal, event_action,
            entity_id=result.get('disruption_id'),
            detail={'status': result.get('status'),
                    'revision': result.get('revision')})
        return result, 200

    def pilot_corridor_disruptions_confirm_disruption(
            self, principal, disruption_id, *, at=None):
        return self._pilot_corridor_disruptions_transition(
            principal, disruption_id, 'confirm_disruption',
            'corridor_disruption_confirmed', at=at)

    def pilot_corridor_disruptions_clear_disruption(
            self, principal, disruption_id, *, cleared_at=None, at=None):
        return self._pilot_corridor_disruptions_transition(
            principal, disruption_id, 'clear_disruption',
            'corridor_disruption_cleared', cleared_at=cleared_at, at=at)

    def pilot_corridor_disruptions_cancel_disruption(
            self, principal, disruption_id, *, at=None):
        return self._pilot_corridor_disruptions_transition(
            principal, disruption_id, 'cancel_disruption',
            'corridor_disruption_cancelled', at=at)

    def pilot_corridor_disruptions_get_disruption(
            self, principal, disruption_id, *, as_of=None):
        principal = self._pilot_require_tenant_principal(principal)
        result, error = self._pilot_call_store(
            lambda: self.corridor_disruptions.get_disruption(
                principal['tenant_id'], disruption_id, as_of=as_of),
            pilot_corridor_disruptions.DisruptionRegistryError,
            self._pilot_corridor_disruptions_error_response)
        if error is not None:
            return error
        if result is None:
            return {'error': 'Disruption not found'}, 404
        return result, 200

    def pilot_corridor_disruptions_list_disruptions(
            self, principal, *, status=None, corridor_route_label=None,
            disruption_type_label=None, active=None, as_of=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.corridor_disruptions.list_disruptions(
                principal['tenant_id'], status=status,
                corridor_route_label=corridor_route_label,
                disruption_type_label=disruption_type_label, active=active,
                as_of=as_of, limit=limit, offset=offset),
            pilot_corridor_disruptions.DisruptionRegistryError,
            self._pilot_corridor_disruptions_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    def pilot_corridor_disruptions_active_as_of(
            self, principal, as_of=None, *, corridor_route_label=None,
            limit=200, offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.corridor_disruptions.active_as_of(
                principal['tenant_id'], as_of,
                corridor_route_label=corridor_route_label, limit=limit,
                offset=offset),
            pilot_corridor_disruptions.DisruptionRegistryError,
            self._pilot_corridor_disruptions_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    def pilot_corridor_disruptions_list_history(
            self, principal, disruption_id=None, *, action=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.corridor_disruptions.list_history(
                principal['tenant_id'], disruption_id, action=action,
                limit=limit, offset=offset),
            pilot_corridor_disruptions.DisruptionRegistryError,
            self._pilot_corridor_disruptions_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    def pilot_corridor_disruptions_get_history(
            self, principal, disruption_id, *, action=None, limit=200,
            offset=0):
        principal = self._pilot_require_tenant_principal(principal)
        items, error = self._pilot_call_store(
            lambda: self.corridor_disruptions.get_history(
                principal['tenant_id'], disruption_id, action=action,
                limit=limit, offset=offset),
            pilot_corridor_disruptions.DisruptionRegistryError,
            self._pilot_corridor_disruptions_error_response)
        if error is not None:
            return error
        return {'items': items, 'count': len(items)}, 200

    @staticmethod
    def _backup_drill_public(state):
        if state is None:
            return {
                'status': 'not_run', 'synthetic_only': True,
                'started_at': None, 'finished_at': None,
                'run_count': 0, 'last_report': None, 'error': None,
            }
        return copy.deepcopy({
            'status': state.get('status', 'not_run'),
            'synthetic_only': True,
            'started_at': state.get('started_at'),
            'finished_at': state.get('finished_at'),
            'run_count': int(state.get('run_count', 0)),
            'last_report': state.get('last_report'),
            'error': state.get('error'),
        })

    def pilot_backup_drill_status(self, principal):
        """Authenticated tenant-scoped in-process synthetic drill status.

        The state is per-tenant inside this service process (no real customer
        data crosses tenants); HTTP wiring is intentionally deferred to a lane
        allowed to update the exact OpenAPI route-inventory contract tests.
        """
        principal = principal if isinstance(principal, dict) else {}
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        tenant_id = principal['tenant_id']
        with self.lock:
            state = self._backup_drill_states.get(tenant_id)
        return self._backup_drill_public(state), 200

    def pilot_backup_drill_run(self, principal, body=None):
        """Run the synthetic backup/restore proof drill for this tenant call.

        Authenticated pilot principal + tenant scope required; bounded request
        rate and single-flight lock; structural/checksum-only report returned
        (A292 report has no tenant identifiers, paths, secrets or real data).
        """
        principal = principal if isinstance(principal, dict) else {}
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        tenant_id = principal['tenant_id']
        if body is not None and not isinstance(body, dict):
            return {'error': 'Send a bounded JSON body'}, 400
        if body:
            return {'error': 'Backup drill takes no parameters'}, 400
        if self.limited(('pilot-backup-drill', tenant_id), self.pilot_backup_drill_limit):
            return {'error': 'Too many backup drill requests; wait one minute'}, 429
        if not self._backup_drill_run_lock.acquire(blocking=False):
            return {'error': 'Backup drill already running; retry shortly'}, 409
        try:
            started = datetime.now(timezone.utc).isoformat(timespec='microseconds')
            with self.lock:
                prior = self._backup_drill_states.get(tenant_id, {})
                prior_runs = int(prior.get('run_count', 0))
                self._backup_drill_states[tenant_id] = {
                    'status': 'running', 'synthetic_only': True,
                    'started_at': started, 'finished_at': None,
                    'run_count': prior_runs, 'last_report': None, 'error': None,
                }
            report = None
            status = 'pass'
            error = None
            try:
                from . import pilot_backup_drill
                report = pilot_backup_drill.run_backup_restore_drill()
                if (not isinstance(report, dict) or report.get('status') != 'pass'
                        or report.get('synthetic_only') is not True):
                    raise ValueError('unexpected drill report')
            except Exception:
                report = None
                status = 'fail'
                error = 'Synthetic backup drill failed'
            finished = datetime.now(timezone.utc).isoformat(timespec='microseconds')
            state = {
                'status': status, 'synthetic_only': True,
                'started_at': started, 'finished_at': finished,
                'run_count': prior_runs + 1,
                'last_report': copy.deepcopy(report) if report is not None else None,
                'error': error,
            }
            with self.lock:
                self._backup_drill_states[tenant_id] = copy.deepcopy(state)
            self._audit_tenant_event(
                principal, 'backup_drill_run', entity_id=None,
                detail={'status': status})
            return self._backup_drill_public(state), 200 if status == 'pass' else 503
        finally:
            self._backup_drill_run_lock.release()

    def _audit_feedback(self, principal, action, entity_id, detail):
        """Best-effort bounded feedback audit row; never stores message text."""
        try:
            self.auth.require_tenant(principal, principal.get('tenant_id'))
            self.pilot_store.add_audit(principal['tenant_id'], principal['email'],
                                       action, entity_id=entity_id, detail=detail)
        except (AuthError, PilotQuotaExceeded, ValueError, TypeError, OSError, sqlite3.Error):
            pass

    def pilot_add_feedback(self, principal, body):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        tenant_id = principal['tenant_id']
        if self.limited(('pilot-write', tenant_id), self.pilot_write_limit):
            return {'error': 'Too many pilot write requests; wait one minute'}, 429
        feedback, errors = feedback_loop.validate_feedback_submission(body)
        if errors:
            self._reject_pilot_action(principal, 'feedback_rejected',
                                      'validation_failed', len(errors))
            return {'error': 'Feedback validation failed', 'errors': errors}, 422
        try:
            record = self.feedback_store.create_feedback(
                tenant_id, feedback, actor=principal['email'])
        except feedback_loop.FeedbackQuotaExceeded:
            return {'error': 'Feedback storage quota reached; no feedback saved'}, 429
        self._audit_feedback(principal, 'feedback_created', record['id'],
                             {'category': record['category'], 'status': record['status']})
        self._audit_tenant_event(
            principal, 'feedback_created', entity_id=record['id'],
            detail={'category': record['category'], 'status': record['status']})
        return {'feedback': record}, 201

    def pilot_list_feedback(self, principal, *, status=None, category=None,
                            limit=100, offset=0):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        if status is not None and status not in feedback_loop.FEEDBACK_STATUSES:
            return {'error': 'Invalid status filter; use new, triaged, actioned or closed'}, 422
        if category is not None and category not in feedback_loop.FEEDBACK_CATEGORIES:
            return {'error': 'Invalid category filter; use bug, feature, improvement, question or other'}, 422
        items = self.feedback_store.list_feedback(
            principal['tenant_id'], status=status, category=category,
            limit=limit, offset=offset)
        return {'items': items, 'count': len(items)}, 200

    def pilot_feedback_summary(self, principal):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        return self.feedback_store.summary(principal['tenant_id']), 200

    def pilot_update_feedback_status(self, principal, body):
        self.auth.require_tenant(principal, principal.get('tenant_id'))
        tenant_id = principal['tenant_id']
        if self.limited(('pilot-write', tenant_id), self.pilot_write_limit):
            return {'error': 'Too many pilot write requests; wait one minute'}, 429
        body = body if isinstance(body, dict) else {}
        feedback_id = body.get('feedback_id')
        new_status = body.get('status')
        errors = []
        if (not isinstance(feedback_id, str) or not feedback_id
                or len(feedback_id) > feedback_loop.MAX_FEEDBACK_ID
                or any(ord(c) < 32 or ord(c) == 127 for c in feedback_id)):
            errors.append('feedback_id must be a non-empty string up to 128 characters')
        status_error = feedback_loop.validate_feedback_status(new_status)
        if status_error:
            errors.append(status_error)
        if errors:
            self._reject_pilot_action(principal, 'feedback_status_rejected',
                                      'validation_failed', len(errors))
            return {'error': 'Feedback validation failed', 'errors': errors}, 422
        previous_feedback = self.feedback_store.get_feedback(tenant_id, feedback_id)
        try:
            record = self.feedback_store.update_feedback_status(
                tenant_id, feedback_id, new_status, actor=principal['email'])
        except feedback_loop.FeedbackInvalidTransition as error:
            self._reject_pilot_action(principal, 'feedback_status_rejected',
                                      'invalid_transition', 1)
            return {'error': 'Invalid feedback status transition',
                    'errors': [f'status cannot change from {error.current} to {error.requested}']}, 422
        if record is None:
            return {'error': 'Feedback not found'}, 404
        self._audit_feedback(principal, 'feedback_status_changed', record['id'],
                             {'status': record['status']})
        previous_status = previous_feedback['status'] if previous_feedback else None
        self._audit_tenant_feedback_status(principal, record, previous_status)
        return {'feedback': record}, 200

    def handler(self):
        service = self

        class Handler(BaseHTTPRequestHandler):
            # Never advertise the interpreter or stdlib handler version.
            server_version = 'AtlasIQ'
            sys_version = ''

            def version_string(self):
                return self.server_version

            def setup(self):
                super().setup()
                self._request_id = None
                self.connection.settimeout(service.request_timeout)

            def read_body(self, size):
                """Read exactly size bytes under one total per-request deadline."""
                if size < 0:
                    raise ValueError('Invalid body size')
                deadline = time.monotonic() + service.request_timeout
                chunks = []
                remaining = size
                try:
                    while remaining > 0:
                        left = deadline - time.monotonic()
                        if left <= 0:
                            raise BodyReadTimeout()
                        self.connection.settimeout(left)
                        try:
                            chunk = self.rfile.read1(min(remaining, 65536))
                        except TimeoutError:
                            raise BodyReadTimeout() from None
                        if not chunk:
                            raise ValueError('Incomplete body')
                        chunks.append(chunk)
                        remaining -= len(chunk)
                finally:
                    try:
                        self.connection.settimeout(service.request_timeout)
                    except OSError:
                        pass
                return b''.join(chunks)

            def discard_body(self, size, cap=2 * MAX_CSV_BODY):
                """Bounded drain of a rejected body so clients can read the 400 (A28).

                Only bodies no larger than the cap are drained, under a short
                deadline; larger declared bodies close the connection instead
                of tying up a handler thread.
                """
                try:
                    if size <= 0 or size > cap:
                        self.close_connection = True
                        return
                    deadline = time.monotonic() + min(service.request_timeout, 2.0)
                    remaining = size
                    while remaining > 0:
                        left = deadline - time.monotonic()
                        if left <= 0:
                            self.close_connection = True
                            return
                        self.connection.settimeout(left)
                        try:
                            chunk = self.rfile.read1(min(remaining, 65536))
                        except (TimeoutError, OSError):
                            self.close_connection = True
                            return
                        if not chunk:
                            self.close_connection = True
                            return
                        remaining -= len(chunk)
                except Exception:
                    self.close_connection = True
                finally:
                    try:
                        self.connection.settimeout(service.request_timeout)
                    except OSError:
                        pass

            def handle_one_request(self):
                self._request_id = None
                super().handle_one_request()

            @property
            def request_id(self):
                if not self._request_id:
                    supplied = None
                    try:
                        headers = getattr(self, 'headers', None)
                        if headers is not None:
                            supplied = headers.get('X-Request-ID')
                    except Exception:
                        supplied = None
                    self._request_id = pilot_error_envelope.resolve_request_id(supplied)
                return self._request_id

            def log_message(self, *_args):
                pass  # No query strings, tokens, bodies or upstream errors in logs.

            def _cors_origin(self):
                origin = self.headers.get('Origin')
                configured = getattr(service, 'cors_dev_origins', ())
                if not isinstance(origin, str) or not origin or not configured:
                    return None
                return origin if origin in configured else None

            def cors_headers(self, path):
                if not isinstance(path, str) or not path.startswith('/api/'):
                    return {}
                headers = {}
                if getattr(service, 'cors_dev_origins', ()):
                    headers['Vary'] = 'Origin'
                origin = self._cors_origin()
                if origin is not None:
                    headers['Access-Control-Allow-Origin'] = origin
                    headers['Access-Control-Allow-Credentials'] = 'true'
                return headers

            def security_headers(self, path):
                office = path == '/office' or path.startswith('/office/')
                policy = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self' https://tiles.openfreemap.org; worker-src 'self'; img-src 'self' data: https://tiles.openfreemap.org; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
                if office:
                    # Native room/sprite positioning uses React style attributes.
                    # Keep this exception inside the passive, self-hosted office.
                    policy = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'self'; form-action 'none'; object-src 'none'"
                headers = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                           'Referrer-Policy': 'no-referrer', 'Permissions-Policy': PERMISSIONS_POLICY,
                           'X-Frame-Options': 'SAMEORIGIN' if office else 'DENY',
                           'Content-Security-Policy': policy, 'X-Request-ID': self.request_id}
                # HSTS only when an HTTPS public origin is configured (deployment shape);
                # plain-HTTP/no-origin local development never receives it.
                if service.public_origin.startswith('https://'):
                    headers['Strict-Transport-Security'] = HSTS_VALUE
                return headers

            def log_structured_error(self, status, error_class=None):
                # Exactly these four fields; no query, headers, cookies, tokens,
                # bodies, IDs or customer data ever enter the log line.
                record = {'request_id': self.request_id,
                          'route': route_for_log(urlsplit(getattr(self, 'path', '') or '').path),
                          'status': int(status),
                          'error_class': error_class or ERROR_CLASS_BY_STATUS.get(int(status), 'HTTPError')}
                try:
                    print(json.dumps(record, sort_keys=True), file=sys.stderr, flush=True)
                except Exception:
                    pass

            def send_error(self, code, message=None, explain=None):
                # Protocol-level errors use fixed messages: stdlib parse errors
                # can include the raw request line, which must never be echoed.
                try:
                    try:
                        code = int(code)
                    except (TypeError, ValueError):
                        code = 500
                    if not getattr(self, 'request_version', None) or self.request_version == 'HTTP/0.9':
                        self.request_version = self.protocol_version
                    if not hasattr(self, 'path') or self.path is None:
                        self.path = ''
                    path = urlsplit(getattr(self, 'path', '') or '').path
                    # Unsupported methods (PUT/PATCH/OPTIONS/HEAD/etc.) on a
                    # pilot-only blocked legacy path return the same 404 shape
                    # as GET/POST/DELETE instead of leaking a 501 method oracle.
                    if service.pilot_only and service.pilot_only_blocked(path):
                        self.reply({'error': 'Not found'}, 404)
                        return
                    if (code == 501 and getattr(self, 'command', None) == 'OPTIONS'
                            and getattr(service, 'cors_dev_origins', ())):
                        self._handle_cors_preflight(path)
                        return
                    allowed_methods = pilot_route_allowed_methods(path)
                    if code == 501 and allowed_methods:
                        self.reply(
                            {'error': 'Method not allowed'}, 405,
                            headers={'Allow': ', '.join(allowed_methods)},
                            error_class='MethodNotAllowed')
                        return
                    fixed = {400: 'Bad request', 404: 'Not found', 408: 'Request timed out',
                             414: 'Request URI too long', 431: 'Request headers too large',
                             501: 'Method not allowed', 505: 'HTTP version not supported'}
                    self.reply({'error': fixed.get(code, 'Request error')}, code,
                               error_class='UnsupportedMethod' if code == 501 else None)
                except Exception:
                    try:
                        super().send_error(code, 'Request error', 'Request could not be parsed.')
                    except Exception:
                        pass

            def reply(self, value, status=200, mime='application/json', cookie=None, headers=None, error_class=None):
                path = urlsplit(getattr(self, 'path', '') or '').path
                if status >= 400 and mime == 'application/json' and isinstance(value, dict):
                    if pilot_structured_error_requested(getattr(self, 'headers', None), path):
                        category = pilot_envelope_category_for_status(status)
                        value = pilot_error_envelope.build_error_envelope(
                            category=category, request_id=self.request_id)
                        status = int(value['status'])
                    else:
                        value = {**value, 'request_id': self.request_id}
                raw = json.dumps(value, allow_nan=False).encode() if mime == 'application/json' else value
                self.send_response(status)
                for key, val in {'Content-Type': mime, 'Content-Length': str(len(raw)),
                                 **self.security_headers(path),
                                 **self.cors_headers(path)}.items():
                    self.send_header(key, val)
                for key, val in (headers or {}).items():
                    self.send_header(key, val)
                if cookie:
                    self.send_header('Set-Cookie', cookie)
                self.end_headers()
                if status >= 400:
                    self.log_structured_error(status, error_class)
                # HEAD responses must not carry a body on the wire
                # (Content-Length still describes the GET-equivalent error).
                if getattr(self, 'command', None) != 'HEAD':
                    try:
                        self.wfile.write(raw)
                    except (BrokenPipeError, ConnectionResetError):
                        pass

            def _serve(self, action):
                try:
                    action()
                except BodyReadTimeout:
                    self.close_connection = True
                    try:
                        self.reply({'error': 'Request timed out'}, 408)
                    except Exception:
                        pass
                except (BrokenPipeError, ConnectionResetError):
                    pass
                except Exception as exc:
                    try:
                        self.reply({'error': 'Internal server error'}, 500, error_class=type(exc).__name__)
                    except Exception:
                        pass

            def valid_host(self):
                hosts = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
                if service.public_origin:
                    hosts.add(urlsplit(service.public_origin).netloc)
                return self.headers.get('Host') in hosts

            def authenticated(self):
                # Never downgrade a pilot browser to the shared/tokenless demo.
                # Cookie presence (not validity) fails closed, including mixed
                # shared + pilot cookies and expired pilot sessions.
                if self.has_pilot_cookie():
                    return False
                cookies = parse_unique_cookies(self.headers.get('Cookie', ''))
                if cookies is None:
                    return False  # malformed or duplicate cookies fail closed
                if not service.access_token:
                    return True
                session = cookies.get('atlasiq_session')
                if not session:
                    return False
                with service.lock:
                    return service.sessions.get(session, 0) > time.time()

            def has_pilot_cookie(self):
                return any(part.strip().split('=', 1)[0] == PILOT_COOKIE
                           for part in self.headers.get('Cookie', '').split(';'))

            def pilot_gate(self, principal, path):
                """A305/A307 gate; returns True after sending a 429 if denied."""
                allowed, reason, headers = service.pilot_request_gate(
                    principal, path)
                if allowed:
                    return False
                error = ('Too many pilot requests; wait and retry'
                         if reason == 'rate_limit'
                         else 'Pilot usage quota reached; request not processed')
                self.reply({'error': error}, 429, headers=headers or None)
                return True

            def workflow_stream(self, path):
                # A real, bounded SSE connection. Durable event IDs permit replay
                # after disconnect; the same demo gateway auth applies on every
                # reconnection. This is not a multi-tenant permission boundary.
                execution_id = path.split('/')[-2]
                query = parse_qs(urlsplit(self.path).query)
                raw_cursor = self.headers.get('Last-Event-ID') or query.get('after', ['0'])[0]
                try:
                    cursor = int(raw_cursor)
                    if not 0 <= cursor <= 9223372036854775807:
                        raise ValueError
                except ValueError:
                    return self.reply({'error': 'Invalid event cursor'}, 422)
                try:
                    service.workflows.events(execution_id, cursor)
                except ValueError:
                    return self.reply({'error': 'Execution not found'}, 404)
                if service.limited(('workflow-stream', self.client_address[0]), 12):
                    return self.reply({'error': 'Too many stream connections; retry later'}, 429)
                self.send_response(200)
                for key, val in {'Content-Type': 'text/event-stream', 'X-Accel-Buffering': 'no',
                                 **self.security_headers(path)}.items():
                    self.send_header(key, val)
                self.end_headers()
                deadline = time.monotonic() + 25
                closing = getattr(service, 'closing', None)
                try:
                    self.wfile.write(b'retry: 3000\n\n')
                    self.wfile.flush()
                    while (time.monotonic() < deadline
                           and (closing is None or not closing.is_set())
                           and not service.workflows.closed):
                        if not self.authenticated():
                            break
                        for event in service.workflows.events(execution_id, cursor):
                            cursor = event['id']
                            self.wfile.write(f'id: {cursor}\ndata: {json.dumps(event, allow_nan=False)}\n\n'.encode())
                        self.wfile.write(b': heartbeat\n\n')
                        self.wfile.flush()
                        time.sleep(.5)
                except (OSError, ValueError, sqlite3.Error):
                    pass  # Disconnect preserves the authoritative durable cursor.

            def pilot_get(self, path):
                principal = service.pilot_principal(self.headers.get('Cookie', ''))
                if not principal:
                    return self.reply({'error': 'Sign in with a pilot account to continue.'}, 401)
                if service.limited(('pilot-read', principal['tenant_id']),
                                   service.pilot_read_limit):
                    return self.reply(
                        {'error': 'Too many pilot read requests; wait one minute'}, 429)
                if self.pilot_gate(principal, path):
                    return
                if path == '/api/pilot/invites':
                    query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                    try:
                        limit = pilot_query_int(query, 'limit', 200, 1, MAX_LIST_LIMIT)
                    except ValueError:
                        return self.reply({'error': 'Invalid limit; use an integer from 1 to 500'}, 422)
                    try:
                        offset = pilot_query_int(query, 'offset', 0, 0, MAX_LIST_OFFSET)
                    except ValueError:
                        return self.reply(
                            {'error': f'Invalid offset; use an integer from 0 to {MAX_LIST_OFFSET}'}, 422)
                    try:
                        status_filter = pilot_query_choice(
                            query, 'status', pilot_invites.INVITE_STATUSES)
                    except ValueError:
                        return self.reply(
                            {'error': 'Invalid status filter; use active, expired, accepted or revoked'}, 422)
                    try:
                        role_filter = pilot_query_choice(
                            query, 'role', pilot_invites.INVITE_ROLES)
                    except ValueError:
                        return self.reply(
                            {'error': 'Invalid role filter; use admin or member'}, 422)
                    result, status = service.pilot_list_invites(
                        principal, status=status_filter, role=role_filter,
                        limit=limit, offset=offset)
                    return self.reply(result, status)
                if path == '/api/pilot/session':
                    return self.reply({'principal': principal})
                if path == '/api/pilot/agents':
                    result, status = service.pilot_agent_summary(principal)
                    return self.reply(result, status)
                if path == '/api/pilot/operator-summary':
                    result, status = service.pilot_operator_summary(principal)
                    return self.reply(result, status)
                if path == '/api/pilot/approvals':
                    query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                    try:
                        limit = pilot_query_int(query, 'limit', 50, 1, MAX_LIST_LIMIT)
                    except ValueError:
                        return self.reply({'error': 'Invalid limit; use an integer from 1 to 500'}, 422)
                    try:
                        offset = pilot_query_int(query, 'offset', 0, 0, MAX_LIST_OFFSET)
                    except ValueError:
                        return self.reply(
                            {'error': f'Invalid offset; use an integer from 0 to {MAX_LIST_OFFSET}'}, 422)
                    try:
                        status_filter = pilot_query_choice(
                            query, 'status', pilot_workflow.APPROVAL_STATUSES)
                    except ValueError:
                        return self.reply(
                            {'error': 'Invalid status filter; use pending, approved, rejected, expired or voided'}, 422)
                    try:
                        gate_filter = pilot_query_choice(
                            query, 'gate', pilot_workflow.GATES)
                    except ValueError:
                        return self.reply(
                            {'error': 'Invalid gate filter; use spend, dispatch or lodgement'}, 422)
                    result, status = service.pilot_list_approvals(
                        principal, status=status_filter or 'pending',
                        gate=gate_filter, limit=limit, offset=offset)
                    return self.reply(result, status)
                if path == '/api/pilot/sites':
                    result, status = service.pilot_list_sites(principal)
                    return self.reply(result, status)
                if path == '/api/pilot/corridors':
                    result, status = service.pilot_corridor_summary(principal)
                    return self.reply(result, status)
                if path == '/api/pilot/weather':
                    result, status = service.pilot_weather_summary(principal)
                    return self.reply(result, status)
                if path == '/api/pilot/hazards':
                    result, status = service.pilot_hazard_summary(principal)
                    return self.reply(result, status)
                if path == '/api/pilot/feedback':
                    query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                    try:
                        limit = pilot_query_int(query, 'limit', 100, 1, MAX_LIST_LIMIT)
                    except ValueError:
                        return self.reply({'error': 'Invalid limit; use an integer from 1 to 500'}, 422)
                    try:
                        offset = pilot_query_int(query, 'offset', 0, 0, MAX_LIST_OFFSET)
                    except ValueError:
                        return self.reply(
                            {'error': f'Invalid offset; use an integer from 0 to {MAX_LIST_OFFSET}'}, 422)
                    try:
                        status_filter = pilot_query_choice(
                            query, 'status', feedback_loop.FEEDBACK_STATUSES)
                    except ValueError:
                        return self.reply(
                            {'error': 'Invalid status filter; use new, triaged, actioned or closed'}, 422)
                    try:
                        category_filter = pilot_query_choice(
                            query, 'category', feedback_loop.FEEDBACK_CATEGORIES)
                    except ValueError:
                        return self.reply(
                            {'error': 'Invalid category filter; use bug, feature, improvement, question or other'}, 422)
                    result, status = service.pilot_list_feedback(
                        principal, status=status_filter, category=category_filter,
                        limit=limit, offset=offset)
                    return self.reply(result, status)
                if path == '/api/pilot/feedback/summary':
                    result, status = service.pilot_feedback_summary(principal)
                    return self.reply(result, status)
                if path == '/api/pilot/readings':
                    query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                    try:
                        limit = pilot_query_int(query, 'limit', 100, 1, MAX_LIST_LIMIT)
                    except ValueError:
                        return self.reply({'error': 'Invalid limit; use an integer from 1 to 500'}, 422)
                    try:
                        offset = pilot_query_int(query, 'offset', 0, 0, MAX_LIST_OFFSET)
                    except ValueError:
                        return self.reply(
                            {'error': f'Invalid offset; use an integer from 0 to {MAX_LIST_OFFSET}'}, 422)
                    site_values = query.get('site_id')
                    if site_values is not None and len(site_values) != 1:
                        return self.reply(
                            {'error': 'Invalid site_id filter; use one value'}, 422)
                    site_id = site_values[0] if site_values is not None else None
                    if site_id == '':
                        site_id = None  # preserve previous blank-site_id behaviour (all sites)
                    if site_id is not None and (len(site_id) > 128 or any(ord(c) < 32 for c in site_id)):
                        return self.reply({'error': 'Site not found'}, 404)
                    result, status = service.pilot_list_readings(principal, site_id, limit, offset)
                    return self.reply(result, status)
                if path.startswith('/api/pilot/readings/'):
                    record_id = unquote(path[len('/api/pilot/readings/'):])
                    if not record_id or '/' in record_id or len(record_id) > 128:
                        return self.reply({'error': 'Reading not found'}, 404)
                    result, status = service.pilot_get_reading(principal, record_id)
                    return self.reply(result, status)
                if path == '/api/pilot/audit':
                    query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                    try:
                        limit = pilot_query_int(query, 'limit', 200, 1, MAX_LIST_LIMIT)
                    except ValueError:
                        return self.reply({'error': 'Invalid limit; use an integer from 1 to 500'}, 422)
                    try:
                        offset = pilot_query_int(query, 'offset', 0, 0, MAX_LIST_OFFSET)
                    except ValueError:
                        return self.reply(
                            {'error': f'Invalid offset; use an integer from 0 to {MAX_LIST_OFFSET}'}, 422)
                    integrity_requested = False
                    if 'integrity' in query or 'verify' in query:
                        values = (query.get('integrity', []) +
                                  query.get('verify', []))
                        if (len(values) != 1 or
                                values[0].strip().lower() not in ('1', 'true', 'yes')):
                            return self.reply(
                                {'error': 'Invalid integrity flag; use integrity=1'}, 422)
                        integrity_requested = True
                    result, status = service.pilot_audit(principal, limit, offset)
                    if integrity_requested:
                        integrity_payload, integrity_status = (
                            service.pilot_audit_integrity(principal))
                        if integrity_status != 200:
                            return self.reply(
                                integrity_payload, integrity_status)
                        result = {**result, **integrity_payload}
                    return self.reply(result, status)
                if path == '/api/pilot/export.csv':
                    query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                    export_request_id = None
                    if 'export_request_id' in query:
                        values = query['export_request_id']
                        if len(values) != 1 or not values[0] or len(values[0]) > 80:
                            return self.reply({'error': 'Invalid export request id'}, 422)
                        export_request_id = values[0]
                    result, status = service.pilot_export(
                        principal, None, request_id=self.request_id,
                        export_request_id=export_request_id)
                    if status != 200:
                        return self.reply(result, status)
                    return self.reply(result['csv'].encode('utf-8'), 200, mime='text/csv; charset=utf-8',
                                      headers={'Content-Disposition': f"attachment; filename=\"{result['filename']}\""})
                if path.startswith('/api/pilot/sites/'):
                    rest = path[len('/api/pilot/sites/'):]
                    parts = rest.split('/')
                    if len(parts) == 2 and parts[0] and parts[1] in ('runway', 'export.csv'):
                        site_id = unquote(parts[0])
                        if len(site_id) > 128 or any(ord(c) < 32 for c in site_id):
                            return self.reply({'error': 'No ingested readings for this site'}, 404)
                        if parts[1] == 'runway':
                            query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                            try:
                                options_params = pilot_options.parse_options_query(query)
                            except pilot_options.OptionsParameterError as error:
                                return self.reply({'error': str(error)}, 422)
                            result, status = service.pilot_runway(
                                principal, site_id, options_params)
                            return self.reply(result, status)
                        query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                        export_request_id = None
                        if 'export_request_id' in query:
                            values = query['export_request_id']
                            if len(values) != 1 or not values[0] or len(values[0]) > 80:
                                return self.reply({'error': 'Invalid export request id'}, 422)
                            export_request_id = values[0]
                        result, status = service.pilot_export(
                            principal, site_id, request_id=self.request_id,
                            export_request_id=export_request_id)
                        if status != 200:
                            return self.reply(result, status)
                        return self.reply(result['csv'].encode('utf-8'), 200, mime='text/csv; charset=utf-8',
                                          headers={'Content-Disposition': f"attachment; filename=\"{result['filename']}\""})
                return self.reply({'error': 'Not found'}, 404)

            def _handle_cors_preflight(self, path):
                if not self.valid_host():
                    return self.reply({'error': 'Host not allowed'}, 403)
                if service.pilot_only and service.pilot_only_blocked(path):
                    return self.reply({'error': 'Not found'}, 404)
                origin = self._cors_origin()
                if origin is None or not path.startswith('/api/'):
                    return self.reply({'error': 'CORS origin not allowed'}, 403)
                requested_method = self.headers.get('Access-Control-Request-Method')
                allowed_methods = ('GET', 'POST', 'DELETE')
                if (requested_method is not None
                        and requested_method.upper() not in allowed_methods):
                    return self.reply({'error': 'CORS method not allowed'}, 403)
                allowed_headers = {
                    'accept', 'content-type', 'x-atlasiq-token',
                    'x-atlasiq-error-envelope', 'x-request-id'}
                requested_headers = self.headers.get('Access-Control-Request-Headers')
                if requested_headers:
                    names = [name.strip().lower()
                             for name in requested_headers.split(',')]
                    if (not names or any(not name or name not in allowed_headers
                                         for name in names)):
                        return self.reply({'error': 'CORS header not allowed'}, 403)
                headers = {
                    **self.security_headers(path),
                    **self.cors_headers(path),
                    'Access-Control-Allow-Methods': ', '.join(allowed_methods),
                    'Access-Control-Allow-Headers':
                        'Accept, Content-Type, X-AtlasIQ-Token, '
                        'X-AtlasIQ-Error-Envelope, X-Request-ID',
                    'Access-Control-Max-Age': '600',
                    'Content-Length': '0',
                }
                self.send_response(204)
                for key, val in headers.items():
                    self.send_header(key, val)
                self.end_headers()

            def do_GET(self):
                self._serve(self._handle_get)

            def do_POST(self):
                self._serve(self._handle_post)

            def _handle_get(self):
                if not self.valid_host():
                    return self.reply({'error': 'Host not allowed'}, 403)
                path = urlsplit(self.path).path
                if service.pilot_only and service.pilot_only_blocked(path):
                    return self.reply({'error': 'Not found'}, 404)
                if service.pilot_only:
                    canonical = canonical_gate_path(path)
                    if canonical in ('/', '/mining', '/pilot'):
                        path = canonical
                if path == '/api/health':
                    return self.reply({'service': 'AtlasIQ mining demo', 'status': 'ok', 'mode': 'synthetic'})
                if path == '/api/ready':
                    result, status = service.readiness_status()
                    return self.reply(result, status)
                if path in ('/', '/mining'):
                    html = (ASSETS / 'mining.html').read_text().replace('__MINING_TOKEN__', service.csrf)
                    return self.reply(html.encode(), mime='text/html; charset=utf-8')
                if path in ('/pilot', '/pilot/'):
                    html = (ASSETS / 'pilot.html').read_text().replace('__MINING_TOKEN__', service.csrf)
                    return self.reply(html.encode(), mime='text/html; charset=utf-8')
                if path in ('/dashboard', '/dashboard/'):
                    html = (ASSETS / 'dashboard.html').read_text().replace('__MINING_TOKEN__', service.csrf)
                    return self.reply(html.encode(), mime='text/html; charset=utf-8')
                names = {'/assets/dashboard.js': 'text/javascript',
                         '/assets/dashboard.css': 'text/css',
                         '/assets/pilot.js': 'text/javascript',
                         '/assets/pilot.css': 'text/css',
                         '/assets/evidence-replays.js': 'text/javascript',
                         '/assets/evidence-replays.css': 'text/css',
                         '/assets/mining.js': 'text/javascript',
                         '/assets/reroute-demo.js': 'text/javascript',
                         '/assets/reroute-demo.css': 'text/css',
                         '/assets/sissingue-replay.js': 'text/javascript',
                         '/assets/sissingue-regional.js': 'text/javascript',
                         '/assets/sissingue-value.js': 'text/javascript',
                         '/assets/sissingue-replay.css': 'text/css',
                         '/assets/workspace.js': 'application/javascript',
                         '/assets/formatters.js': 'application/javascript',
                         '/assets/planning.js': 'application/javascript',
                         '/assets/mining-map.mjs': 'text/javascript',
                         '/assets/vendor/maplibre-gl.mjs': 'text/javascript',
                         '/assets/vendor/maplibre-gl-shared.mjs': 'text/javascript',
                         '/assets/vendor/maplibre-gl-worker.mjs': 'text/javascript',
                         '/assets/vendor/maplibre-gl.css': 'text/css',
                         '/assets/vendor/deck-gl9.4.2.mjs': 'text/javascript',
                         '/assets/vendor/deck-LICENSES.txt': 'text/plain',
                         '/assets/vendor/maplibre-LICENSE.txt': 'text/plain', '/assets/mining.css': 'text/css',
                         '/assets/live-agents.js': 'text/javascript',
                         '/assets/agent-dashboard.css': 'text/css',
                         '/assets/atlas-glass.css': 'text/css',
                         '/assets/atlas-operations.css': 'text/css',
                         '/assets/atlas-navigation.js': 'text/javascript',
                         '/assets/workflows.js': 'text/javascript',
                         '/assets/workflows.css': 'text/css',
                         '/assets/map-controls.js': 'text/javascript',
                         '/assets/map-controls.css': 'text/css',
                         '/assets/mining-world.geojson': 'application/geo+json',
                         '/assets/mining-brand.svg': 'image/svg+xml',
                         '/assets/mining-font.ttf': 'font/ttf',
                         '/assets/mining-font-LICENSE.txt': 'text/plain'}
                if path in names:
                    folder = ASSETS / 'vendor' if path.startswith('/assets/vendor/') else ASSETS
                    return self.reply((folder / Path(path).name).read_bytes(), mime=names[path])
                if path == '/api/pilot/csrf':
                    # Public Host-validated CSRF bootstrap for API clients; same
                    # origin-bound token as the /pilot HTML meta tag, no cookie,
                    # no session/CSRF required, no-store security headers.
                    if service.limited(('pilot-csrf-peer', self.client_address[0]),
                                       service.pilot_read_peer_limit):
                        return self.reply(
                            {'error': 'Too many pilot read requests; wait one minute'}, 429)
                    return self.reply({'csrf_token': service.csrf})
                if path.startswith('/api/pilot/'):
                    try:
                        return self.pilot_get(path)
                    except AuthError:
                        return self.reply({'error': 'Not authorised'}, 403)
                    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                        return self.reply({'error': 'Invalid request'}, 400)
                    except (OSError, sqlite3.Error):
                        return self.reply({'error': 'Storage unavailable'}, 503)
                if not self.authenticated():
                    return self.reply({'error': 'Enter the demo access token'}, 401)
                if path == '/evidence-replays':
                    return self.reply((ASSETS / 'evidence-replays.html').read_bytes(), mime='text/html; charset=utf-8')
                if path == '/api/historical-replays':
                    from .historical_replays import replay_cases
                    try:
                        return self.reply(replay_cases())
                    except (OSError, ValueError, KeyError, TypeError):
                        return self.reply({'error': 'Historical evidence could not be loaded. No result is assumed.'}, 503)
                if path == '/sissingue-replay':
                    return self.reply((ASSETS / 'sissingue-replay.html').read_bytes(), mime='text/html; charset=utf-8')
                if path == '/reroute-demo':
                    return self.reply((ASSETS / 'reroute-demo.html').read_bytes(), mime='text/html; charset=utf-8')
                if path == '/office' or path.startswith('/office/'):
                    root = (ASSETS / 'office').resolve()
                    relative = unquote(path.removeprefix('/office')).lstrip('/') or 'index.html'
                    target = (root / relative).resolve()
                    if not target.is_relative_to(root) or not target.is_file():
                        return self.reply({'error': 'Office asset not found'}, 404)
                    allowed = {'.html', '.js', '.css', '.png', '.jpg', '.webp', '.svg', '.json', '.ttf', '.woff2', '.txt'}
                    if target.suffix not in allowed and target.name not in {'LICENSE', 'NOTICE.md'}:
                        return self.reply({'error': 'Office asset not found'}, 404)
                    mime = mimetypes.guess_type(str(target))[0] or 'application/octet-stream'
                    raw = target.read_bytes()
                    if target.name == 'index.html':
                        raw = raw.replace(b'__MINING_TOKEN__', service.csrf.encode())
                    return self.reply(raw, mime=mime)
                if path.startswith('/api/v1/workflows/executions/') and path.endswith('/stream'):
                    return self.workflow_stream(path)
                if path.startswith('/api/v1/'):
                    result, status = service.typed_request('GET', self.path, self.headers)
                    return self.reply(result, status)
                if path == '/api/mining/demo':
                    result = service.store.save(mining.demo_scenario())
                    result['ai'] = configuration()
                    return self.reply(result)
                if path == '/api/mining/jobs':
                    return self.reply({'jobs': self.jobs_public()})
                if path.startswith('/api/mining/jobs/'):
                    try:
                        return self.reply(service.jobs.get(path.rsplit('/', 1)[-1]))
                    except ValueError:
                        return self.reply({'error': 'Investigation not found'}, 404)
                if path == '/api/mining/monitor':
                    return self.reply(service.monitor.status())
                if path == '/api/mining/history':
                    return self.reply(service.store.history())
                if path == '/api/mining/ai/connection':
                    return self.reply({**service.live_agents.connection_status(),
                                       'local_setup_allowed': not bool(service.public_origin)})
                if path == '/api/mining/live-agents':
                    return self.reply(service.live_agents.status(include_snapshots=False))
                if path == '/api/mining/network':
                    return self.reply(service.domain.network())
                if path.startswith('/api/mining/assessments/'):
                    try:
                        result = service.store.load(path.rsplit('/', 1)[-1])
                        result['ai'] = configuration()
                        return self.reply(result)
                    except ValueError:
                        return self.reply({'error': 'Assessment not found'}, 404)
                return self.reply({'error': 'Not found'}, 404)

            def jobs_public(self):
                # Full event/artifact snapshots live behind their explicit job route.
                return [{k: v for k, v in job.items() if k != 'result'} for job in service.jobs.list()[:50]]

            def _handle_post(self):
                origins = {f'http://127.0.0.1:{self.server.server_port}', f'http://localhost:{self.server.server_port}'}
                if service.public_origin:
                    origins.add(service.public_origin)
                origins.update(getattr(service, 'cors_dev_origins', ()))
                csrf = self.headers.get('X-AtlasIQ-Token', '')
                path = urlsplit(self.path).path
                if not self.valid_host():
                    return self.reply({'error': 'Host not allowed'}, 403)
                if service.pilot_only and service.pilot_only_blocked(path):
                    return self.reply({'error': 'Not found'}, 404)
                if (self.headers.get('Origin') not in origins
                        or not csrf.isascii() or len(csrf) != len(service.csrf)
                        or not secrets.compare_digest(csrf, service.csrf)):
                    return self.reply({'error': 'Same-origin authorization required. Reload the page.'}, 403)
                if not path.startswith('/api/pilot/') and self.has_pilot_cookie():
                    return self.reply({'error': 'Pilot sessions cannot access demo APIs'}, 401)
                if path == '/api/pilot/logout':
                    # Logout is idempotent and body-optional (A28 P1-5): a bare or
                    # empty POST signs out; a supplied body must still be one
                    # bounded JSON object, with the same Host/Origin/CSRF gate.
                    if self.headers.get('Transfer-Encoding'):
                        return self.reply({'error': 'Send a bounded JSON body'}, 400)
                    try:
                        size = int(self.headers.get('Content-Length', '0'))
                    except (TypeError, ValueError):
                        return self.reply({'error': 'Send a bounded JSON body'}, 400)
                    if size < 0:
                        return self.reply({'error': 'Send a bounded JSON body'}, 400)
                    if size > MAX_BODY:
                        self.discard_body(size)
                        return self.reply({'error': 'Invalid request. Check required fields and send one bounded JSON object.'}, 400)
                    if size:
                        if self.headers.get_content_type() != 'application/json':
                            self.discard_body(size)
                            return self.reply({'error': 'Send a bounded JSON body'}, 400)
                        try:
                            raw = self.read_body(size)
                            if len(raw) != size:
                                raise ValueError('Incomplete body')
                            def unique_logout_object(pairs):
                                result = {}
                                for key, value in pairs:
                                    if key in result:
                                        raise ValueError('Duplicate JSON field')
                                    result[key] = value
                                return result
                            body = json.loads(
                                raw, object_pairs_hook=unique_logout_object,
                                parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite JSON')))
                            if not isinstance(body, dict):
                                raise ValueError('Expected an object')
                        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                            return self.reply({'error': 'Invalid request. Check required fields and send one bounded JSON object.'}, 400)
                        except BodyReadTimeout:
                            raise
                    try:
                        service.pilot_logout(self.headers.get('Cookie', ''))
                    except (OSError, sqlite3.Error):
                        return self.reply({'error': 'Storage unavailable; no successful save confirmed'}, 503)
                    return self.reply({'status': 'signed_out'}, cookie=service.pilot_cookie('', clear=True))
                if path == '/api/pilot/readings/import':
                    principal = service.pilot_principal(self.headers.get('Cookie', ''))
                    if not principal:
                        return self.reply({'error': 'Sign in with a pilot account to continue.'}, 401)
                    if self.pilot_gate(principal, path):
                        return
                    if self.headers.get_content_type() not in ('text/csv', 'application/csv') or self.headers.get('Transfer-Encoding'):
                        service.pilot_record_rejection(principal, 'csv_import_rejected', 'invalid_content_type')
                        return self.reply({'error': 'Send a UTF-8 CSV body (Content-Type: text/csv)'}, 400)
                    try:
                        size = int(self.headers.get('Content-Length', '0'))
                        if not 0 < size <= MAX_CSV_BODY:
                            self.discard_body(size)
                            service.pilot_record_rejection(principal, 'csv_import_rejected', 'invalid_size')
                            return self.reply({'error': 'CSV must be 1–1000000 bytes'}, 400)
                        raw = self.read_body(size)
                        if len(raw) != size:
                            raise ValueError('Incomplete body')
                        try:
                            text = raw.decode('utf-8-sig')
                        except UnicodeDecodeError:
                            service.pilot_record_rejection(principal, 'csv_import_rejected', 'invalid_encoding')
                            return self.reply({'error': 'CSV must be valid UTF-8'}, 400)
                        result, status = service.pilot_import_csv(
                            principal, text, request_id=self.request_id)
                        if status < 400:
                            service.pilot_record_api_call(
                                principal, request_id=self.request_id)
                        return self.reply(result, status)
                    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, csv.Error):
                        service.pilot_record_rejection(principal, 'csv_import_rejected', 'invalid_csv')
                        return self.reply({'error': 'Invalid CSV request'}, 400)
                    except sqlite3.Error:
                        return self.reply({'error': 'Storage unavailable; no successful import confirmed'}, 503)
                if self.headers.get_content_type() != 'application/json' or self.headers.get('Transfer-Encoding'):
                    return self.reply({'error': 'Send a bounded JSON body'}, 400)
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size <= MAX_BODY:
                        self.discard_body(size)
                        raise ValueError('Request must be 1–32768 bytes')
                    raw = self.read_body(size)
                    if len(raw) != size:
                        raise ValueError('Incomplete body')
                    def unique_object(pairs):
                        result = {}
                        for key, value in pairs:
                            if key in result:
                                raise ValueError('Duplicate JSON field')
                            result[key] = value
                        return result
                    body = json.loads(raw, object_pairs_hook=unique_object,
                                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite JSON')))
                    if not isinstance(body, dict):
                        raise ValueError('Expected an object')
                    if self.path == '/api/login':
                        if service.limited('login', 10):
                            return self.reply({'error': 'Too many attempts; wait one minute'}, 429)
                        supplied = body.get('token', '')
                        if not isinstance(supplied, str) or not service.access_token or not secrets.compare_digest(supplied, service.access_token):
                            return self.reply({'error': 'Access token not accepted'}, 401)
                        session = secrets.token_urlsafe(32)
                        with service.lock:
                            service.sessions = {s: expiry for s, expiry in service.sessions.items() if expiry > time.time()}
                            service.sessions[session] = time.time() + 28800
                        secure = '; Secure' if service.public_origin.startswith('https://') else ''
                        return self.reply({'status': 'authenticated'}, cookie=f'atlasiq_session={session}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800{secure}')
                    if path == '/api/pilot/login':
                        # Hybrid per-peer + per-account limits. In HTTPS public
                        # deployments the socket peer is the TLS proxy, so the
                        # shared-peer bucket is raised; X-Forwarded-For is never
                        # trusted. Local/plain HTTP keeps the strict 20/min bucket.
                        if service.limited(('pilot-login-peer', self.client_address[0]),
                                           service.pilot_login_peer_limit()):
                            return self.reply({'error': 'Too many sign-in attempts; wait one minute'}, 429)
                        email, password = body.get('email'), body.get('password')
                        if not isinstance(email, str) or not isinstance(password, str):
                            raise ValueError('Email and password are required')
                        account_key = hashlib.sha256(
                            email.strip().lower()[:254].encode('utf-8', 'replace')).hexdigest()
                        if service.limited(('pilot-login-account', account_key),
                                           service.pilot_login_account_limit):
                            return self.reply({'error': 'Too many sign-in attempts; wait one minute'}, 429)
                        try:
                            token, principal = service.pilot_login(email, password)
                        except PilotCredentialRotationRequired:
                            envelope = pilot_error_envelope.build_error_envelope(
                                category='forbidden', request_id=self.request_id)
                            return self.reply(
                                envelope, envelope['status'],
                                error_class='CredentialRotationRequired')
                        except pilot_credential_rotation.CredentialRotationError:
                            return self.reply(
                                {'error': 'Sign-in is temporarily unavailable'}, 503,
                                error_class='CredentialRotationUnavailable')
                        except AuthError:
                            return self.reply({'error': 'Invalid email or password'}, 401)
                        service.pilot_record_api_call(
                            principal, request_id=self.request_id)
                        return self.reply({'status': 'authenticated', 'principal': principal},
                                          cookie=service.pilot_cookie(token))
                    if path == '/api/pilot/logout':
                        service.pilot_logout(self.headers.get('Cookie', ''))
                        return self.reply({'status': 'signed_out'}, cookie=service.pilot_cookie('', clear=True))
                    if path.startswith('/api/pilot/'):
                        principal = service.pilot_principal(self.headers.get('Cookie', ''))
                        if not principal:
                            return self.reply({'error': 'Sign in with a pilot account to continue.'}, 401)
                        if path == '/api/pilot/invites':
                            if self.pilot_gate(principal, path):
                                return
                            if set(body) != {'role'}:
                                return self.reply(
                                    {'error': 'Unsupported fields are not accepted'}, 422)
                            result, status = service.pilot_create_invite(
                                principal, body.get('role'))
                            if status < 400:
                                service.pilot_record_api_call(
                                    principal, request_id=self.request_id)
                            return self.reply(result, status)
                        if path.startswith('/api/pilot/invites/'):
                            if self.pilot_gate(principal, path):
                                return
                            rest = path[len('/api/pilot/invites/'):].split('/')
                            if (len(rest) != 2 or not rest[0]
                                    or rest[1] not in ('resend', 'revoke')):
                                return self.reply({'error': 'Not found'}, 404)
                            if body:
                                return self.reply(
                                    {'error': 'Unsupported fields are not accepted'}, 422)
                            invite_id = unquote(rest[0])
                            if rest[1] == 'resend':
                                result, status = service.pilot_resend_invite(
                                    principal, invite_id)
                            else:
                                result, status = service.pilot_revoke_invite(
                                    principal, invite_id)
                            if status < 400:
                                service.pilot_record_api_call(
                                    principal, request_id=self.request_id)
                            return self.reply(result, status)
                        if path == '/api/pilot/password-resets':
                            if self.pilot_gate(principal, path):
                                return
                            if set(body) != {'account_label'}:
                                return self.reply(
                                    {'error': 'Unsupported fields are not accepted'}, 422)
                            result, status = service.pilot_request_password_reset(
                                principal, body.get('account_label'))
                            if status < 400:
                                service.pilot_record_api_call(
                                    principal, request_id=self.request_id)
                            return self.reply(result, status)
                        if path == '/api/pilot/password-resets/consume':
                            if self.pilot_gate(principal, path):
                                return
                            if set(body) != {'reset_token'}:
                                return self.reply(
                                    {'error': 'Unsupported fields are not accepted'}, 422)
                            result, status = service.pilot_consume_password_reset(
                                principal, body.get('reset_token'))
                            if status < 400:
                                service.pilot_record_api_call(
                                    principal, request_id=self.request_id)
                            return self.reply(result, status)
                        if path == '/api/pilot/approvals':
                            if self.pilot_gate(principal, path):
                                return
                            if body:
                                return self.reply(
                                    {'error': 'Unsupported fields are not accepted'}, 422)
                            result, status = service.pilot_seed_approval_case(
                                principal)
                            if status < 400:
                                service.pilot_record_api_call(
                                    principal, request_id=self.request_id)
                            return self.reply(result, status)
                        if path.startswith('/api/pilot/approvals/'):
                            if self.pilot_gate(principal, path):
                                return
                            rest = path[len('/api/pilot/approvals/'):].split('/')
                            if (len(rest) != 2 or not rest[0]
                                    or rest[1] != 'decide'):
                                return self.reply({'error': 'Not found'}, 404)
                            if (not set(body) <= {'decision', 'reason',
                                                  'stale_override_reason'}
                                    or 'decision' not in body):
                                return self.reply(
                                    {'error': 'Unsupported fields are not accepted'}, 422)
                            approval_id = unquote(rest[0])
                            result, status = service.pilot_decide_approval(
                                principal, approval_id, body)
                            if status < 400:
                                service.pilot_record_api_call(
                                    principal, request_id=self.request_id)
                            return self.reply(result, status)
                        if path == '/api/pilot/readings':
                            if self.pilot_gate(principal, path):
                                return
                            result, status = service.pilot_add_reading(
                                principal, body, request_id=self.request_id)
                            if status < 400:
                                service.pilot_record_api_call(
                                    principal, request_id=self.request_id)
                            return self.reply(result, status)
                        if path == '/api/pilot/feedback':
                            if self.pilot_gate(principal, path):
                                return
                            result, status = service.pilot_add_feedback(principal, body)
                            if status < 400:
                                service.pilot_record_api_call(
                                    principal, request_id=self.request_id)
                            return self.reply(result, status)
                        if path == '/api/pilot/feedback/status':
                            if self.pilot_gate(principal, path):
                                return
                            result, status = service.pilot_update_feedback_status(principal, body)
                            if status < 400:
                                service.pilot_record_api_call(
                                    principal, request_id=self.request_id)
                            return self.reply(result, status)
                        return self.reply({'error': 'Not found'}, 404)
                    if not self.authenticated():
                        return self.reply({'error': 'Enter the demo access token'}, 401)
                    if self.path.startswith('/api/v1/'):
                        result, status = service.typed_request('POST', self.path, self.headers, body)
                        return self.reply(result, status)
                    if self.path == '/api/mining/ai/connection':
                        if service.public_origin or self.client_address[0] != '127.0.0.1':
                            return self.reply({'error': 'Configure cloud credentials through the host secret manager. Local setup is loopback-only.'}, 403)
                        from .mining_credentials import save_credentials
                        key, model = body.get('key'), body.get('model')
                        saved = save_credentials(key, model)
                        if service._live_agents is not None:
                            service._live_agents.configure(False)
                        os.environ['OPENAI_API_KEY'], os.environ['OPENAI_MODEL'] = key, model
                        if service._live_agents is not None:
                            service._live_agents.invalidate_connection()
                        return self.reply({**saved, 'verified': False, 'notice': 'Saved privately on this Mac. No model call made yet. Enable live agents to validate on live data.'})
                    if self.path == '/api/mining/live-agents':
                        if not isinstance(body.get('enabled'), bool):
                            raise ValueError('Provide boolean enabled')
                        return self.reply(service.live_agents.configure(body['enabled'], body.get('max_runs_per_day')))
                    if self.path == '/api/mining/jobs':
                        if service.limited('jobs', 6):
                            return self.reply({'error': 'Investigation queue limited to six requests per minute'}, 429)
                        use_ai, refresh = body.get('use_ai', False), body.get('refresh_sources', False)
                        if not isinstance(use_ai, bool) or not isinstance(refresh, bool):
                            raise ValueError('Job flags must be boolean')
                        if use_ai and service.limited('ai', 3):
                            return self.reply({'error': 'AI limited to three investigations per minute'}, 429)
                        if refresh and service.limited('sources', 3):
                            return self.reply({'error': 'Source refresh limited to three per minute'}, 429)
                        return self.reply(service.jobs.submit(body.get('assessment_id', ''), use_ai=use_ai, refresh_sources=refresh), 202)
                    if self.path == '/api/mining/monitor':
                        if set(body) != {'enabled'} or not isinstance(body['enabled'], bool):
                            raise ValueError('Provide a boolean enabled flag')
                        service.monitor.configure(body['enabled'])
                        return self.reply(service.monitor.status())
                    if self.path == '/api/mining/calculate':
                        scenario = mining.demo_scenario()
                        scenario['inputs'] = body['inputs']
                        scenario['options'] = body.get('options', scenario['options'])
                        if not isinstance(scenario['inputs'], dict) or not isinstance(scenario['options'], list) or len(scenario['options']) > 10:
                            raise ValueError('Expected inputs object and at most ten options')
                        result = service.store.save(scenario)
                        result['ai'] = configuration()
                        return self.reply(result)
                    if self.path.startswith('/api/mining/incidents/') and self.path.endswith('/transition'):
                        return self.reply(service.domain.transition(self.path.split('/')[-2], body))
                    if self.path == '/api/mining/approval':
                        return self.reply(service.store.approve(body), 201)
                    if self.path == '/api/mining/sources':
                        if service.limited('sources', 3):
                            return self.reply({'error': 'Source refresh limited to three per minute'}, 429)
                        return self.reply(service.refresh_sources())
                    if self.path == '/api/mining/investigate':
                        assessment = service.store.load(body.get('assessment_id', ''))
                        with service.lock:
                            evidence = copy.deepcopy(service.source_state['evidence'])
                        result = mining.investigate(assessment['scenario'], evidence)
                        result['gaps'].append('No verified weather disruption, road closure, mine impact or supplier delivery commitment has been supplied. USGS context cannot establish these facts.')
                        ai = {**configuration(), 'status': 'not_requested', 'narrative': '', 'tool_trace': []}
                        if body.get('use_ai') is True:
                            if service.limited('ai', 3):
                                return self.reply({'error': 'AI limited to three investigations per minute'}, 429)
                            ai = investigate_with_ai(assessment, result['evidence'])
                        record = service.store.save_investigation({'assessment_id': assessment['assessment_id'],
                            'investigation': result, 'evidence': result['evidence'], 'ai': ai})
                        return self.reply(record)
                    return self.reply({'error': 'Not found'}, 404)
                except AuthError:
                    return self.reply({'error': 'Not authorised'}, 403)
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                    message = ('Invalid request. Check required fields and send one bounded JSON object.'
                               if path.startswith('/api/pilot/') else
                               'Invalid request. Check numeric inputs, required fields and assessment selection.')
                    return self.reply({'error': message}, 400)
                except (OSError, sqlite3.Error):
                    return self.reply({'error': 'Storage unavailable; no successful save confirmed'}, 503)

            def do_DELETE(self):
                origins = {f'http://127.0.0.1:{self.server.server_port}', f'http://localhost:{self.server.server_port}'}
                if service.public_origin:
                    origins.add(service.public_origin)
                origins.update(getattr(service, 'cors_dev_origins', ()))
                csrf = self.headers.get('X-AtlasIQ-Token', '')
                path = urlsplit(self.path).path
                # Pilot-only gate runs before Origin/CSRF (for a valid Host) so
                # blocked legacy paths return the same 404 regardless of headers.
                if service.pilot_only and service.pilot_only_blocked(path) and self.valid_host():
                    return self.reply({'error': 'Not found'}, 404)
                if (not self.valid_host() or self.headers.get('Origin') not in origins
                        or not csrf.isascii() or len(csrf) != len(service.csrf)
                        or not secrets.compare_digest(csrf, service.csrf)):
                    return self.reply({'error': 'Same-origin authorization required. Reload the page.'}, 403)
                if service.pilot_only and service.pilot_only_blocked(path):
                    return self.reply({'error': 'Not found'}, 404)
                if not path.startswith('/api/pilot/'):
                    return self.reply({'error': 'Not found'}, 404)
                principal = service.pilot_principal(self.headers.get('Cookie', ''))
                if not principal:
                    return self.reply({'error': 'Sign in with a pilot account to continue.'}, 401)
                parts = (path[len('/api/pilot/sites/'):].split('/')
                         if path.startswith('/api/pilot/sites/') else [])
                if len(parts) != 2 or not parts[0] or parts[1] != 'readings':
                    return self.reply({'error': 'Not found'}, 404)
                site_id = unquote(parts[0])
                if not site_id or len(site_id) > 128 or any(ord(c) < 32 for c in site_id):
                    return self.reply({'error': 'No ingested readings for this site'}, 404)
                if self.headers.get('Transfer-Encoding'):
                    service.pilot_record_rejection(principal, 'data_deletion_rejected', 'invalid_body')
                    return self.reply({'error': 'Send a bounded JSON body'}, 400)
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if size < 0 or size > MAX_BODY:
                        self.discard_body(size)
                        raise ValueError('Request must be 1–32768 bytes')
                    raw = self.read_body(size) if size else b''
                    if len(raw) != size:
                        raise ValueError('Incomplete body')
                    if raw and self.headers.get_content_type() != 'application/json':
                        service.pilot_record_rejection(principal, 'data_deletion_rejected', 'invalid_content_type')
                        return self.reply({'error': 'Send a bounded JSON body'}, 400)
                    if not raw:
                        body = {}
                    else:
                        def unique_object(pairs):
                            result = {}
                            for key, value in pairs:
                                if key in result:
                                    raise ValueError('Duplicate JSON field')
                                result[key] = value
                            return result
                        body = json.loads(raw, object_pairs_hook=unique_object,
                                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite JSON')))
                    if not isinstance(body, dict):
                        raise ValueError('Expected an object')
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                    service.pilot_record_rejection(principal, 'data_deletion_rejected', 'invalid_body')
                    return self.reply({'error': 'Invalid request'}, 400)
                confirm = body.get('confirm')
                if not isinstance(confirm, str) or confirm != site_id:
                    service.pilot_record_rejection(principal, 'data_deletion_rejected', 'confirmation_mismatch')
                    return self.reply({
                        'error': 'Deletion confirmation required',
                        'detail': 'Send JSON {"confirm":"<site_id>"} with the exact site id from the URL; nothing was deleted.'}, 422)
                try:
                    if self.pilot_gate(principal, path):
                        return
                    result, status = service.pilot_delete_site_readings(principal, site_id)
                    if status < 400:
                        service.pilot_record_api_call(
                            principal, request_id=self.request_id)
                    return self.reply(result, status)
                except AuthError:
                    return self.reply({'error': 'Not authorised'}, 403)
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                    return self.reply({'error': 'Invalid request'}, 400)
                except (OSError, sqlite3.Error):
                    return self.reply({'error': 'Storage unavailable; deletion was not confirmed'}, 503)
        return Handler


def run_local_service(service, host, port, monitor=False, stop_event=None, server_factory=None):
    """Run the local HTTP server with cooperative shutdown and cleanup.

    Returns 0 after a requested/signal shutdown, or 1 if the HTTP loop exits
    unexpectedly. The service is always closed exactly once (idempotently).
    """
    if server_factory is None:
        class LocalServer(ThreadingHTTPServer):
            daemon_threads = False
        server_factory = LocalServer
    stop = stop_event or threading.Event()
    server = None
    thread = None
    failure = []
    try:
        server = server_factory((host, port), service.handler())
        if monitor:
            service.monitor.configure(True)
            service.global_intelligence.start()
            service.hazard_intelligence.start()
            service.open_operations.start()
            service.news_intelligence.start()
        print(f'AtlasIQ synthetic mining demo: http://{host}:{port}', flush=True)

        def serve():
            try:
                server.serve_forever(poll_interval=.2)
                if not stop.is_set():
                    failure.append('http')
            except Exception:
                failure.append('http')
            finally:
                stop.set()

        thread = threading.Thread(target=serve, name='AtlasIQ-local-http', daemon=True)
        thread.start()
        while not stop.wait(.2):
            if not thread.is_alive():
                break
        return 1 if failure else 0
    finally:
        stop.set()
        if getattr(service, 'closing', None) is not None:
            service.closing.set()
        if server is not None:
            if thread is not None and thread.is_alive():
                server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=10)
        service.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8780)
    parser.add_argument('--monitor', action='store_true', help='Enable real point-weather checks every 15 minutes while this service runs')
    args = parser.parse_args()
    token = os.environ.get('ATLASIQ_ACCESS_TOKEN', '')
    raw_origin = os.environ.get('ATLASIQ_PUBLIC_ORIGIN', '')
    try:
        pilot_only = parse_pilot_only(os.environ.get('ATLASIQ_PILOT_ONLY', 'false'))
        origin = validate_local_config(args.host, token, raw_origin)
        dev_origins = parse_dev_origins(
            os.environ.get('ATLASIQ_CORS_DEV_ORIGINS', ''))
        if origin and dev_origins:
            raise ValueError('ATLASIQ_CORS_DEV_ORIGINS is not allowed with ATLASIQ_PUBLIC_ORIGIN')
    except ValueError as exc:
        parser.error(str(exc))
    stop = threading.Event()

    def halt(_signum, _frame):
        stop.set()

    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, halt)
    from .mining_credentials import load_credentials
    load_credentials()
    service = None
    try:
        service_kwargs = {'pilot_only': pilot_only}
        if dev_origins:
            service_kwargs['cors_dev_origins'] = dev_origins
        service = MiningService(os.environ.get('ATLASIQ_DATA_DIR', 'output/mining'), token, origin, **service_kwargs)
        service.chief.start()
        service.live_agents.start()
        service.chief_monitor.start()
        return run_local_service(service, args.host, args.port, args.monitor, stop)
    except (OSError, sqlite3.Error, ValueError):
        print('AtlasIQ local service could not start; check configuration and data directory permissions.', flush=True)
        return 2
    finally:
        if service is not None:
            service.close()


if __name__ == '__main__':
    raise SystemExit(main())
