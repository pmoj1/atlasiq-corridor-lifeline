"""Tenant-scoped signed webhook delivery over the A306 event outbox (A310).

Audit of existing code before this module (2026-12-21):
- A306 ``corridor_lifeline/pilot_event_outbox.py`` provides the append-only
  tenant-scoped event queue, idempotency keys, delivery-state transitions
  (pending/sent/failed/dead), ``list_due`` and deterministic capped exponential
  backoff via ``compute_backoff``/``backoff_schedule``. It deliberately does not
  send anything.
- No webhook sender, HMAC webhook signing, endpoint registry or delivery-attempt
  ledger exists in ``corridor_lifeline``. ``alerts.py`` drafts plain-text email
  content without sending; ``pilot.py``/``roadwatch.py``/``road_cloud.py``/
  ``hazard_intelligence.py`` perform read-only public evidence HTTP fetches.
  Other ``hmac`` uses (``pilot_pagination.py``/``pilot_retention.py``) are
  cursor/export integrity checks, not webhook signatures.
- This is a new standalone backend module; no existing live module or call site
  is edited. It imports only stdlib plus ``prepare_private_sqlite`` (private
  SQLite file creation) and consumes an outbox object by duck-typed methods
  (``list_due``/``mark_sent``/``mark_failed``). It contains no network client:
  callers MUST inject a ``transport`` callable; a future wiring lane supplies
  the HTTPS transport adapter. Tests inject a synthetic in-memory transport and
  make zero real network calls.

Design guarantees:
- Signed dispatch of due outbox events only; HMAC-SHA256 signature over
  ``<integer timestamp>.<canonical JSON body>`` with a per-endpoint secret. The
  secret is never placed in requests, headers, bodies, attempt records, errors,
  public endpoint metadata, repr, logs or return values. Transport exception
  messages are never stored (fixed safe error codes only).
- Deterministic injectable clock (``now`` callable) and injectable transport;
  no sleeps, background threads or wall-clock timing in tests. Retry/backoff is
  governed by the A306 outbox transitions (pending/failed -> failed/dead/sent);
  dispatch records the resulting ``next_attempt_at`` in attempt rows.
- Delivery attempt records live in a private append-only SQLite table
  (``pilot_webhook_delivery_attempts``; 0600 file, ``:memory:`` supported) and
  every query requires and filters by tenant_id. Tenant A's endpoints, events
  and attempts are isolated from tenant B's.
- Endpoints are validated HTTPS-only URLs without credentials, query or
  fragment. Endpoint secrets are held only in the in-memory endpoint registry
  (never persisted) and are validated with fixed non-echoing errors.

Synthetic/local only. ``NOT YET READY FOR PILOTS`` retained.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import hmac
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Optional
from urllib.parse import urlsplit

from .tenant_auth import prepare_private_sqlite

TABLE = 'pilot_webhook_delivery_attempts'
MAX_TENANT_ID_LENGTH = 200
MAX_ENDPOINT_ID_LENGTH = 64
MAX_URL_LENGTH = 2048
MAX_SECRET_LENGTH = 256
MIN_SECRET_LENGTH = 16
MAX_EVENT_TYPES = 50
MAX_QUERY_LIMIT = 500
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_OFFSET = 100000
MAX_DISPATCH_LIMIT = 500
DEFAULT_DISPATCH_LIMIT = 100
RETRYABLE_HTTP_STATUSES = frozenset((408, 425, 429))
_ENDPOINT_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$')
_EVENT_TYPE = re.compile(r'^[a-z][a-z0-9_.:-]{0,63}$')
_SIGNATURE = re.compile(r'^sha256=[0-9a-f]{64}$')
_HOST = re.compile(
    r'^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
    r'(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$')
_ATTEMPTS_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    id INTEGER PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    event_id INTEGER NOT NULL CHECK(event_id >= 1),
    endpoint_id TEXT NOT NULL,
    attempt INTEGER NOT NULL CHECK(attempt >= 1),
    outcome TEXT NOT NULL CHECK(outcome IN ('succeeded','failed')),
    response_status INTEGER,
    error_code TEXT,
    retryable INTEGER NOT NULL CHECK(retryable IN (0,1)),
    attempted_at REAL NOT NULL,
    next_attempt_at REAL
);
CREATE INDEX IF NOT EXISTS idx_pilot_webhook_attempts_tenant_event
    ON {TABLE}(tenant_id, event_id, endpoint_id, id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_webhook_attempts_no_delete
    BEFORE DELETE ON {TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot webhook attempts are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_webhook_attempts_no_update
    BEFORE UPDATE ON {TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot webhook attempts are append-only'); END;
"""


class WebhookError(ValueError):
    """Safe, secret-free webhook delivery error base."""


class WebhookValidationError(WebhookError):
    """Invalid tenant/endpoint/url/secret/query/transport input."""


class WebhookStorageError(WebhookError):
    """Private SQLite delivery-attempt storage unavailable or failed safely."""


@dataclass(frozen=True)
class WebhookEndpoint:
    """Tenant-scoped webhook endpoint; secret is never shown in repr/metadata."""

    tenant_id: str
    endpoint_id: str
    url: str
    secret: str = field(repr=False, compare=False)
    event_types: Optional[tuple] = None
    enabled: bool = True

    def public(self):
        return {
            'tenant_id': self.tenant_id,
            'endpoint_id': self.endpoint_id,
            'url': self.url,
            'event_types': self.event_types,
            'enabled': self.enabled,
        }


@dataclass(frozen=True)
class WebhookRequest:
    """Transport-facing request containing no endpoint secret."""

    url: str
    headers: dict
    body: bytes
    event_id: int
    event_type: str
    tenant_id: str
    endpoint_id: str
    attempt: int
    method: str = 'POST'


@dataclass(frozen=True)
class WebhookResponse:
    """Synthetic transport response carrying only an HTTP status code."""

    status_code: int

    def __post_init__(self):
        if type(self.status_code) is not int or not 100 <= self.status_code <= 599:
            raise WebhookValidationError(
                'response status_code must be an integer from 100 to 599')


@dataclass(frozen=True)
class DeliveryReport:
    """Per-event dispatch outcome; contains no secret or request bodies."""

    event_id: int
    status: str
    endpoint_ids: tuple
    attempts_recorded: int
    next_attempt_at: Optional[float]


@dataclass(frozen=True)
class _AttemptOutcome:
    succeeded: bool
    response_status: Optional[int]
    error_code: Optional[str]
    retryable: bool


def _bounded_text(value, label, max_length):
    if not isinstance(value, str):
        raise WebhookValidationError(f'{label} is required')
    if not value:
        raise WebhookValidationError(f'{label} is required')
    if len(value) > max_length:
        raise WebhookValidationError(f'{label} is too long')
    if value != value.strip():
        raise WebhookValidationError(f'{label} must not have surrounding whitespace')
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise WebhookValidationError(f'{label} contains control characters')
    return value


def _clean_tenant_id(tenant_id):
    return _bounded_text(tenant_id, 'Tenant id', MAX_TENANT_ID_LENGTH)


def _clean_endpoint_id(endpoint_id):
    if (not isinstance(endpoint_id, str)
            or not _ENDPOINT_ID.fullmatch(endpoint_id)):
        raise WebhookValidationError(
            'endpoint_id must be 1-64 letters, digits, _, ., : or -')
    return endpoint_id


def _clean_event_type(event_type):
    if not isinstance(event_type, str) or not _EVENT_TYPE.fullmatch(event_type):
        raise WebhookValidationError(
            'event_type must be 1-64 lowercase letters, digits, _, ., : or -')
    return event_type


def _clean_event_types(event_types):
    if event_types is None:
        return None
    if isinstance(event_types, (str, bytes)) or not isinstance(
            event_types, (list, tuple, set, frozenset)):
        raise WebhookValidationError('event_types must be a list of event types')
    if not event_types or len(event_types) > MAX_EVENT_TYPES:
        raise WebhookValidationError(
            'event_types must contain 1-50 event types')
    cleaned = sorted({_clean_event_type(item) for item in event_types})
    return tuple(cleaned)


def _clean_url(url):
    if not isinstance(url, str) or not 1 <= len(url) <= MAX_URL_LENGTH:
        raise WebhookValidationError(
            'endpoint url must be an HTTPS URL without query, fragment or credentials')
    if any(ord(char) <= 32 or ord(char) == 127 or char == '\\' for char in url):
        raise WebhookValidationError(
            'endpoint url must be an HTTPS URL without query, fragment or credentials')
    if '?' in url or '#' in url:
        raise WebhookValidationError(
            'endpoint url must be an HTTPS URL without query, fragment or credentials')
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise WebhookValidationError(
            'endpoint url must be an HTTPS URL without query, fragment or credentials') from None
    host = parts.hostname
    valid = (
        parts.scheme == 'https'
        and parts.username is None
        and parts.password is None
        and not parts.query
        and not parts.fragment
        and isinstance(host, str)
        and _HOST.fullmatch(host) is not None
        and (port is None or 1 <= port <= 65535)
    )
    if not valid:
        raise WebhookValidationError(
            'endpoint url must be an HTTPS URL without query, fragment or credentials')
    return url


def _clean_secret(secret):
    if not isinstance(secret, str):
        raise WebhookValidationError('endpoint secret is invalid')
    if not MIN_SECRET_LENGTH <= len(secret) <= MAX_SECRET_LENGTH:
        raise WebhookValidationError('endpoint secret is invalid')
    if secret != secret.strip():
        raise WebhookValidationError('endpoint secret is invalid')
    if any(ord(char) < 32 or ord(char) == 127 for char in secret):
        raise WebhookValidationError('endpoint secret is invalid')
    try:
        secret.encode('utf-8')
    except UnicodeError:
        raise WebhookValidationError('endpoint secret is invalid') from None
    return secret


def _validate_timestamp(timestamp):
    if type(timestamp) is not int:
        raise WebhookValidationError('timestamp must be an integer')
    return timestamp


def _validate_body(body):
    if not isinstance(body, (bytes, bytearray, memoryview)):
        raise WebhookValidationError('body must be bytes')
    return bytes(body)


def compute_signature(secret, timestamp, body):
    """Return ``sha256=<hex>`` HMAC-SHA256 over ``timestamp.body``."""
    secret = _clean_secret(secret)
    timestamp = _validate_timestamp(timestamp)
    body = _validate_body(body)
    base = str(timestamp).encode('ascii') + b'.' + body
    digest = hmac.new(secret.encode('utf-8'), base, hashlib.sha256).hexdigest()
    return 'sha256=' + digest


def verify_signature(secret, timestamp, body, signature, *,
                     tolerance_seconds=None, now=None):
    """Constant-time signature verification with optional timestamp skew bound."""
    secret = _clean_secret(secret)
    timestamp = _validate_timestamp(timestamp)
    body = _validate_body(body)
    if not isinstance(signature, str) or not _SIGNATURE.fullmatch(signature):
        return False
    expected = compute_signature(secret, timestamp, body)
    valid = hmac.compare_digest(expected, signature)
    if tolerance_seconds is not None:
        if (isinstance(tolerance_seconds, bool)
                or not isinstance(tolerance_seconds, (int, float))
                or not math.isfinite(float(tolerance_seconds))
                or float(tolerance_seconds) < 0):
            raise WebhookValidationError(
                'tolerance_seconds must be a non-negative finite number')
        if (isinstance(now, bool) or not isinstance(now, (int, float))
                or not math.isfinite(float(now))):
            raise WebhookValidationError(
                'now must be a finite number when tolerance_seconds is set')
        if abs(float(now) - float(timestamp)) > float(tolerance_seconds):
            return False
    return valid


def classify_response(status_code):
    """Map an HTTP status to ``(succeeded, retryable, error_code)``."""
    if type(status_code) is not int or not 100 <= status_code <= 599:
        raise WebhookValidationError(
            'response status_code must be an integer from 100 to 599')
    if 200 <= status_code <= 299:
        return True, False, None
    retryable = (status_code in RETRYABLE_HTTP_STATUSES
                 or 500 <= status_code <= 599)
    return False, retryable, f'http_{status_code}'


class PilotWebhookDelivery:
    """Signed tenant-scoped webhook dispatcher over an A306 event outbox."""

    def __init__(self, outbox, path, *, transport, now=None):
        if not callable(getattr(outbox, 'list_due', None)) or not callable(
                getattr(outbox, 'mark_sent', None)) or not callable(
                getattr(outbox, 'mark_failed', None)):
            raise WebhookValidationError(
                'outbox must provide list_due, mark_sent and mark_failed')
        if not callable(transport):
            raise WebhookValidationError('transport must be callable')
        if now is not None and not callable(now):
            raise WebhookValidationError('now must be callable')
        self._outbox = outbox
        self._transport = transport
        self._now = time.time if now is None else now
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._lock = threading.RLock()
        self._closed = False
        self._endpoints = {}
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            with self._lock:
                self._db.executescript(_ATTEMPTS_SCHEMA)
                self._db.commit()
        except (OSError, ValueError, sqlite3.Error):
            raise WebhookStorageError(
                'Webhook delivery storage unavailable') from None

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._db.close()
            except sqlite3.Error:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def _timestamp(self):
        try:
            value = float(self._now())
        except (TypeError, ValueError, OverflowError):
            raise WebhookStorageError('Webhook clock is invalid') from None
        if not math.isfinite(value):
            raise WebhookStorageError('Webhook clock is invalid')
        return value

    def _require_open_locked(self):
        if self._closed:
            raise WebhookStorageError('Webhook delivery storage unavailable')

    def register_endpoint(self, tenant_id, endpoint_id, url, secret, *,
                          event_types=None, enabled=True):
        """Register/replace a tenant-scoped webhook endpoint; returns public data."""
        tenant_id = _clean_tenant_id(tenant_id)
        endpoint_id = _clean_endpoint_id(endpoint_id)
        url = _clean_url(url)
        secret = _clean_secret(secret)
        event_types = _clean_event_types(event_types)
        if type(enabled) is not bool:
            raise WebhookValidationError('enabled must be true or false')
        endpoint = WebhookEndpoint(
            tenant_id=tenant_id, endpoint_id=endpoint_id, url=url,
            secret=secret, event_types=event_types, enabled=enabled)
        with self._lock:
            self._require_open_locked()
            self._endpoints.setdefault(tenant_id, {})[endpoint_id] = endpoint
        return endpoint.public()

    def list_endpoints(self, tenant_id):
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open_locked()
            endpoints = self._endpoints.get(tenant_id, {})
            return [endpoints[key].public() for key in sorted(endpoints)]

    def _matching_endpoints_locked(self, tenant_id, event_type):
        endpoints = self._endpoints.get(tenant_id, {})
        return [
            endpoints[key] for key in sorted(endpoints)
            if endpoints[key].enabled
            and (endpoints[key].event_types is None
                 or event_type in endpoints[key].event_types)
        ]

    def _next_attempt_number_locked(self, tenant_id, event_id, endpoint_id):
        try:
            row = self._db.execute(
                f'SELECT COALESCE(MAX(attempt), 0) + 1 FROM {TABLE}'
                ' WHERE tenant_id=? AND event_id=? AND endpoint_id=?',
                (tenant_id, event_id, endpoint_id)).fetchone()
        except sqlite3.Error:
            raise WebhookStorageError(
                'Webhook delivery storage unavailable') from None
        return int(row[0])

    @staticmethod
    def _envelope_body(tenant_id, event):
        try:
            envelope = {
                'event_id': event['id'],
                'event_type': event['event_type'],
                'idempotency_key': event['idempotency_key'],
                'tenant_id': tenant_id,
                'created_at': event['created_at'],
                'payload': event['payload'],
            }
            return json.dumps(
                envelope, sort_keys=True, allow_nan=False,
                separators=(',', ':')).encode('utf-8')
        except (KeyError, TypeError, ValueError, OverflowError):
            raise WebhookValidationError('outbox event is invalid') from None

    def _attempt_once(self, endpoint, tenant_id, event, body, timestamp,
                      attempt_number):
        headers = {
            'Content-Type': 'application/json',
            'User-Agent': 'Atlasiq-Pilot-Webhook/1',
            'X-Atlasiq-Event-Id': str(event['id']),
            'X-Atlasiq-Event-Type': event['event_type'],
            'X-Atlasiq-Delivery-Id': (
                f"{event['id']}:{endpoint.endpoint_id}:{attempt_number}"),
            'X-Atlasiq-Timestamp': str(timestamp),
            'X-Atlasiq-Signature': compute_signature(
                endpoint.secret, timestamp, body),
        }
        request = WebhookRequest(
            url=endpoint.url, headers=headers, body=body,
            event_id=int(event['id']), event_type=event['event_type'],
            tenant_id=tenant_id, endpoint_id=endpoint.endpoint_id,
            attempt=attempt_number)
        try:
            response = self._transport(request)
        except Exception:
            return _AttemptOutcome(False, None, 'transport_error', True)
        if not isinstance(response, WebhookResponse):
            return _AttemptOutcome(False, None, 'invalid_response', False)
        succeeded, retryable, error_code = classify_response(
            response.status_code)
        return _AttemptOutcome(
            succeeded, response.status_code, error_code,
            False if succeeded else retryable)

    def _insert_attempts_locked(self, now, tenant_id, event_id, rows):
        if not rows:
            return
        try:
            self._db.execute('BEGIN IMMEDIATE')
            for endpoint_id, attempt_number, outcome, next_attempt_at in rows:
                self._db.execute(
                    f'INSERT INTO {TABLE}'
                    '(tenant_id,event_id,endpoint_id,attempt,outcome,'
                    ' response_status,error_code,retryable,attempted_at,'
                    ' next_attempt_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, event_id, endpoint_id, attempt_number,
                     'succeeded' if outcome.succeeded else 'failed',
                     outcome.response_status, outcome.error_code,
                     1 if outcome.retryable else 0, now, next_attempt_at))
            self._db.commit()
        except sqlite3.Error:
            try:
                self._db.rollback()
            except sqlite3.Error:
                pass
            raise WebhookStorageError(
                'Webhook delivery storage unavailable') from None

    def _process_event_locked(self, tenant_id, event):
        event_id = event['id']
        matched = self._matching_endpoints_locked(tenant_id, event['event_type'])
        if not matched:
            return DeliveryReport(
                event_id=int(event_id), status='unmatched', endpoint_ids=(),
                attempts_recorded=0, next_attempt_at=None)
        body = self._envelope_body(tenant_id, event)
        now = self._timestamp()
        timestamp = int(math.floor(now))
        results = []
        for endpoint in matched:
            attempt_number = self._next_attempt_number_locked(
                tenant_id, event_id, endpoint.endpoint_id)
            outcome = self._attempt_once(
                endpoint, tenant_id, event, body, timestamp, attempt_number)
            results.append((endpoint.endpoint_id, attempt_number, outcome))
        failed = [item for item in results if not item[2].succeeded]
        if not failed:
            updated = self._outbox.mark_sent(tenant_id, event_id)
        else:
            permanent = [item for item in failed if not item[2].retryable]
            chosen = permanent[0] if permanent else failed[0]
            updated = self._outbox.mark_failed(
                tenant_id, event_id, error=chosen[2].error_code,
                retryable=not permanent)
        resulting_status = updated['status']
        next_attempt_at = updated['next_attempt_at']
        rows = [
            (endpoint_id, attempt_number, outcome,
             next_attempt_at if (not outcome.succeeded
                                 and outcome.retryable
                                 and resulting_status == 'failed') else None)
            for endpoint_id, attempt_number, outcome in results
        ]
        self._insert_attempts_locked(now, tenant_id, event_id, rows)
        return DeliveryReport(
            event_id=int(event_id), status=resulting_status,
            endpoint_ids=tuple(endpoint.endpoint_id for endpoint in matched),
            attempts_recorded=len(rows), next_attempt_at=next_attempt_at)

    def dispatch_due(self, tenant_id, *, limit=DEFAULT_DISPATCH_LIMIT):
        """Dispatch due outbox events for one tenant to its matching endpoints."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(limit) is not int or not 1 <= limit <= MAX_DISPATCH_LIMIT:
            raise WebhookValidationError(
                f'limit must be an integer from 1 to {MAX_DISPATCH_LIMIT}')
        with self._lock:
            self._require_open_locked()
            events = self._outbox.list_due(tenant_id, limit=limit)
            return [self._process_event_locked(tenant_id, event)
                    for event in events]

    @staticmethod
    def _clamp_limit(limit):
        try:
            return max(1, min(int(limit), MAX_QUERY_LIMIT))
        except (TypeError, ValueError, OverflowError):
            return DEFAULT_QUERY_LIMIT

    @staticmethod
    def _clamp_offset(offset):
        try:
            return max(0, min(int(offset), MAX_QUERY_OFFSET))
        except (TypeError, ValueError, OverflowError):
            return 0

    @staticmethod
    def _attempt_row(row):
        return {
            'id': row['id'], 'tenant_id': row['tenant_id'],
            'event_id': row['event_id'], 'endpoint_id': row['endpoint_id'],
            'attempt': row['attempt'], 'outcome': row['outcome'],
            'response_status': row['response_status'],
            'error_code': row['error_code'],
            'retryable': bool(row['retryable']),
            'attempted_at': row['attempted_at'],
            'next_attempt_at': row['next_attempt_at'],
        }

    def list_attempts(self, tenant_id, *, event_id=None, endpoint_id=None,
                      limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List tenant-scoped append-only delivery attempt records."""
        tenant_id = _clean_tenant_id(tenant_id)
        if event_id is not None:
            if type(event_id) is not int or event_id < 1:
                raise WebhookValidationError('event_id must be a positive integer')
        if endpoint_id is not None:
            endpoint_id = _clean_endpoint_id(endpoint_id)
        limit = self._clamp_limit(limit)
        offset = self._clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if event_id is not None:
            clauses.append('event_id=?')
            params.append(event_id)
        if endpoint_id is not None:
            clauses.append('endpoint_id=?')
            params.append(endpoint_id)
        params.extend([limit, offset])
        query = (f'SELECT * FROM {TABLE} WHERE ' + ' AND '.join(clauses)
                 + ' ORDER BY id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise WebhookStorageError(
                    'Webhook delivery storage unavailable') from None
        return [self._attempt_row(row) for row in rows]
