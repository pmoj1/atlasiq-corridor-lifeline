"""Tenant-scoped pilot weighbridge ticket registry backend (A386, stdlib only).

Audit of consignment/stocktake/fuel-batch code before this module (2026-12-22):
- ``pilot_consignments.py`` (A384) stores tenant consignment/load labels,
  cargo/carrier/vehicle labels, mass_kg/volume_litres, due timestamps and a
  booked/in_transit/delivered/cancelled lifecycle; it has no weighbridge ticket
  labels, and no gross/tare/net mass balance validation or caller-supplied
  expected-net/tolerance discrepancy flags. It is not duplicated here.
- ``pilot_stocktake.py`` (A361) reconciles tenant/site recorded vs physical
  litres with variance percent, tolerance and submit/approve/reject lifecycle;
  it has no weighbridge gross/tare/net ticket records, opaque site/vehicle
  labels, mass-balance identity or recorded/verified/disputed/voided lifecycle.
- ``pilot_fuel_batches.py`` (A364) stores fuel batches/lots, grade allowlist,
  received-date quality lifecycle and remaining-litre drawdown; it has no
  weighbridge tickets, gross/tare/net mass values or discrepancy flags.
- ``pilot_permits.py``/``pilot_business_calendar.py``/other registries cover
  permit, calendar, driver/vehicle/site/route/fuel domains and contain no
  tenant weighbridge ticket capability; repo-wide grep found no weighbridge
  registry and the suggested paths were absent. No existing capability was
  found to extend or duplicate, so A386 adds ONE new standalone stdlib module +
  NEW synthetic tests without editing ``mining_server.py``, ``scripts/atlasiq``,
  OpenAPI or any other lane's files.

Honesty boundary: tickets are **caller-supplied synthetic labels and values
only**. This module never talks to a weighbridge, scale, telematics device,
ticketing system, authority or external feed, performs no live scale
integration and makes no external calls. Every public record carries
``record_source='caller_supplied_synthetic'``, ``live_scale_integration=False``
and ``external_calls=0``. No real weights, customers, prices, costs, currencies
or contacts are invented.

Public contract (stdlib only; synthetic/local use):
- Constants: ``TICKETS_TABLE='pilot_weighbridge_tickets'``,
  ``EVENTS_TABLE='pilot_weighbridge_ticket_events'``,
  ``TICKET_ID_PREFIX='wbt_'``, ``TICKET_ID_PATTERN=r'^wbt_[0-9a-f]{24}$'``,
  ``STATUSES=('recorded','verified','disputed','voided')``,
  ``LEGAL_TRANSITIONS={'recorded':('verified','disputed','voided'),
  'disputed':('verified','voided'),'verified':(),'voided':()}``,
  ``EVENT_ACTIONS=('created','status_changed')``,
  ``TICKET_SOURCE='caller_supplied_synthetic'``,
  ``MAX_MASS_KG=Decimal('1000000000')``, ``MAX_DECIMAL_PLACES=6``,
  ``DEFAULT_MAX_TICKETS_PER_TENANT=5000`` /
  ``HARD_MAX_TICKETS_PER_TENANT=20000``, label/length/list bounds,
  ``REDACTED='[REDACTED]'``.
- ``PilotWeighbridgeTicketRegistry(path, *, now=None, id_generator=None,
  max_tickets_per_tenant=5000)`` (aliases ``WeighbridgeTicketRegistry``,
  ``PilotWeighbridgeTicketStore``, ``WeighbridgeTicketStore``) persists tables
  ``pilot_weighbridge_tickets`` and append-only
  ``pilot_weighbridge_ticket_events`` in private SQLite via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass an isolated test path or the existing private ``pilot.sqlite3`` path
  for future wiring so existing backup sets include both tables without a new
  database file. Ticket ids are generated ``wbt_<24 lowercase hex>`` by
  default or via optional ``id_generator(prefix)`` with bounded collision
  retry; explicit optional ``ticket_id`` must match the same pattern. Identity
  is scoped by ``(tenant_id, ticket_id)`` and ticket labels are unique per
  tenant after NFKC/whitespace/casefold keying; the same id/label may exist
  independently in another tenant. Schema has no price, cost, currency,
  customer, contact, email, phone, address, secret, token, password,
  free-text-note or authority/feed columns.
- ``create_ticket(tenant_id, *, ticket_label, site_label, vehicle_label,
  gross_mass_kg, tare_mass_kg, net_mass_kg, expected_net_mass_kg=None,
  tolerance_kg=0, actor=None, at=None, ticket_id=None, **extra)`` validates
  clean bounded tenant, non-empty bounded UTF-8/control-free/secret-free
  ``ticket_label`` (trimmed display; NFKC/whitespace/casefold key for
  uniqueness), opaque bounded ASCII ``site_label``/``vehicle_label``
  (``^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$``), bounded non-negative plain
  decimals ``gross_mass_kg``, ``tare_mass_kg``, ``net_mass_kg``, optional
  ``expected_net_mass_kg`` and ``tolerance_kg`` (Decimal/int/finite float/plain
  string normalized to canonical plain string, <=``MAX_MASS_KG``, <=6
  fractional decimal places, never bool/NaN/inf/negative), actor (default
  ``system``; secret-like text stored ``[REDACTED]``), and injected clock or
  explicit aware ``at``. Mass rules are strict: ``gross_mass_kg > 0``,
  ``net_mass_kg > 0``, ``gross_mass_kg >= tare_mass_kg`` and
  ``net_mass_kg == gross_mass_kg - tare_mass_kg`` exactly (no tolerance
  masking of the mass balance). ``expected_net_mass_kg`` is optional; when
  supplied, ``variance_kg = net_mass_kg - expected_net_mass_kg`` and
  ``absolute_variance_kg = abs(variance_kg)``; callers supply
  ``tolerance_kg`` (default 0) and discrepancy flags are
  ``within_tolerance = absolute_variance_kg <= tolerance_kg`` (exact boundary
  is within tolerance) and ``discrepancy_flag = not within_tolerance`` with
  ``discrepancy_assessed=True``. When expected net is omitted,
  ``variance_kg``/``absolute_variance_kg`` are None,
  ``discrepancy_assessed=False``, ``within_tolerance=True`` and
  ``discrepancy_flag=False`` (never a claim that a real scale measurement was
  assessed). Extra keyword fields (price/cost/currency/customer/contact/
  email/secret/etc.) are rejected with fixed secret-free
  ``'Unsupported fields are not accepted'``. Creates an immutable recorded
  ticket revision 1 with UTC created/updated/status_changed timestamps,
  bounded per-tenant count, duplicate id/label conflict
  ``'Weighbridge ticket already exists'``, and one ``created`` event
  atomically; failures write neither ticket nor event.
- Pure helper ``compute_weighbridge_discrepancy(net_mass_kg,
  expected_net_mass_kg=None, tolerance_kg=0)`` exposes the same canonical
  validation and flags without persistence.
- Status lifecycle: ``update_status(tenant_id, ticket_id, status, *,
  actor=None, at=None)`` plus convenience wrappers ``verify_ticket``,
  ``dispute_ticket`` and ``void_ticket`` validate target status
  (``recorded``/``verified``/``disputed``/``voided``) and perform only legal
  transitions: ``recorded -> verified/disputed/voided`` and
  ``disputed -> verified/voided``; ``verified``/``voided`` are terminal.
  Same-status or any illegal transition raises
  ``WeighbridgeTicketStateError`` with fixed controlled-status message and
  no mutation. Legal transitions increment revision, set updated/status-change
  metadata and the matching verified/disputed/voided timestamp, and append
  one ``status_changed`` event atomically. Missing/foreign tickets raise
  generic ``WeighbridgeTicketNotFoundError('Weighbridge ticket not found')``.
  SQLite triggers retain ticket rows (block DELETE), protect immutable
  identity/label/site/vehicle/mass/expected/tolerance/created fields, require
  revision to increase by exactly one, restrict status updates to legal
  transitions, and block event UPDATE/DELETE.
- Reads: ``get_ticket(tenant_id, ticket_id)`` returns own-tenant public ticket
  metadata or None for missing/foreign ids. ``list_tickets(tenant_id, *,
  status=None, discrepancy=None, site_label=None, vehicle_label=None,
  limit=200, offset=0)`` returns ``{'items','count'}`` ordered deterministically
  ``created_at DESC, ticket_id ASC`` with validated status/boolean discrepancy
  filter/opaque label filters and strict bounded pagination. Public keys:
  ``ticket_id``, ``tenant_id``, ``ticket_label``, ``site_label``,
  ``vehicle_label``, ``gross_mass_kg``, ``tare_mass_kg``, ``net_mass_kg``,
  ``expected_net_mass_kg``, ``tolerance_kg``, ``variance_kg``,
  ``absolute_variance_kg``, ``within_tolerance``, ``discrepancy_flag``,
  ``discrepancy_assessed``, ``status``, ``is_recorded``, ``is_verified``,
  ``is_disputed``, ``is_voided``, ``created_at``, ``created_by``,
  ``updated_at``, ``updated_by``, ``status_changed_at``, ``verified_at``,
  ``disputed_at``, ``voided_at``, ``revision``, ``record_source``,
  ``live_scale_integration=False`` and ``external_calls=0``.
  ``status_summary(tenant_id)`` returns deterministic own-tenant counts
  ``{'tenant_id','total','recorded','verified','disputed','voided',
  'discrepancies','not_assessed'}``.
- Audit history: ``list_history(tenant_id, ticket_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_audit``/``list_events``/
  ``ticket_history``) returns own-tenant chronological append-only rows with
  fixed keys ``event_id``, ``tenant_id``, ``ticket_id``, ``action``, ``actor``,
  ``at``, ``detail`` (structural created snapshot/discrepancy flags or status
  transition summary only; no secrets/raw input echo) and strict bounded
  pagination/filters.
- All validation/secret/notfound/conflict/state/limit/storage/clock/id-
  generator errors are fixed secret-free messages with status/code attributes
  and never echo raw inputs, labels, numerical inputs, ids, reasons or paths.
  No network, email, buyer/supplier contact, sending, live scale/weighbridge
  integration, authority feed, payment, provider, deployment, background
  thread or external action occurs. Synthetic local fixtures only.
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import unicodedata

from .tenant_auth import prepare_private_sqlite

TICKETS_TABLE = 'pilot_weighbridge_tickets'
EVENTS_TABLE = 'pilot_weighbridge_ticket_events'
TICKET_ID_PREFIX = 'wbt_'
TICKET_ID_PATTERN = r'^wbt_[0-9a-f]{24}$'
STATUSES = ('recorded', 'verified', 'disputed', 'voided')
LEGAL_TRANSITIONS = {
    'recorded': ('verified', 'disputed', 'voided'),
    'disputed': ('verified', 'voided'),
    'verified': (),
    'voided': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
TICKET_SOURCE = 'caller_supplied_synthetic'
MAX_MASS_KG = Decimal('1000000000')
MAX_DECIMAL_PLACES = 6
DEFAULT_MAX_TICKETS_PER_TENANT = 5000
HARD_MAX_TICKETS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_TICKET_LABEL_CHARS = 160
MAX_OPAQUE_LABEL_CHARS = 64
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_TICKET_ID_RE = re.compile(TICKET_ID_PATTERN)
_OPAQUE_LABEL_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$')
_UNSIGNED_DECIMAL_RE = re.compile(r'^[0-9]+(?:\.[0-9]+)?$')
_SIGNED_DECIMAL_RE = re.compile(r'^-?[0-9]+(?:\.[0-9]+)?$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|csrf|otp|bearer|signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_weighbridge_tickets (
    tenant_id TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    ticket_label TEXT NOT NULL,
    ticket_label_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    vehicle_label TEXT NOT NULL,
    gross_mass_kg TEXT NOT NULL,
    tare_mass_kg TEXT NOT NULL,
    net_mass_kg TEXT NOT NULL,
    expected_net_mass_kg TEXT,
    tolerance_kg TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('recorded','verified','disputed','voided')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    verified_at TEXT,
    disputed_at TEXT,
    voided_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, ticket_id),
    UNIQUE(tenant_id, ticket_label_key)
);
CREATE INDEX IF NOT EXISTS idx_pilot_weighbridge_tickets_tenant_created
    ON pilot_weighbridge_tickets(tenant_id, created_at DESC, ticket_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_weighbridge_tickets_tenant_status
    ON pilot_weighbridge_tickets(tenant_id, status);
CREATE TABLE IF NOT EXISTS pilot_weighbridge_ticket_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_weighbridge_ticket_events_tenant
    ON pilot_weighbridge_ticket_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_weighbridge_tickets_no_delete
    BEFORE DELETE ON pilot_weighbridge_tickets
    BEGIN SELECT RAISE(ABORT, 'pilot weighbridge tickets are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_weighbridge_tickets_immutable
    BEFORE UPDATE ON pilot_weighbridge_tickets
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.ticket_id IS NOT OLD.ticket_id
      OR NEW.ticket_label IS NOT OLD.ticket_label
      OR NEW.ticket_label_key IS NOT OLD.ticket_label_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.vehicle_label IS NOT OLD.vehicle_label
      OR NEW.gross_mass_kg IS NOT OLD.gross_mass_kg
      OR NEW.tare_mass_kg IS NOT OLD.tare_mass_kg
      OR NEW.net_mass_kg IS NOT OLD.net_mass_kg
      OR NEW.expected_net_mass_kg IS NOT OLD.expected_net_mass_kg
      OR NEW.tolerance_kg IS NOT OLD.tolerance_kg
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.revision != OLD.revision + 1
    BEGIN SELECT RAISE(ABORT, 'pilot weighbridge ticket immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_weighbridge_tickets_status_transition
    BEFORE UPDATE OF status ON pilot_weighbridge_tickets
    WHEN NOT (
        (OLD.status = 'recorded' AND NEW.status IN ('verified','disputed','voided'))
        OR (OLD.status = 'disputed' AND NEW.status IN ('verified','voided'))
    )
    BEGIN SELECT RAISE(ABORT, 'pilot weighbridge ticket invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_weighbridge_ticket_events_no_update
    BEFORE UPDATE ON pilot_weighbridge_ticket_events
    BEGIN SELECT RAISE(ABORT, 'pilot weighbridge ticket events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_weighbridge_ticket_events_no_delete
    BEFORE DELETE ON pilot_weighbridge_ticket_events
    BEGIN SELECT RAISE(ABORT, 'pilot weighbridge ticket events are append-only'); END;
"""


class WeighbridgeTicketError(ValueError):
    """Fixed, secret-free weighbridge ticket error base."""

    status = 400
    code = 'weighbridge_ticket_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


WeighbridgeError = WeighbridgeTicketError


class WeighbridgeTicketValidationError(WeighbridgeTicketError):
    status = 422
    code = 'weighbridge_ticket_validation_error'


class WeighbridgeTicketSecretError(WeighbridgeTicketValidationError):
    code = 'weighbridge_ticket_secret_error'


class WeighbridgeTicketNotFoundError(WeighbridgeTicketError):
    status = 404
    code = 'weighbridge_ticket_not_found'


class WeighbridgeTicketConflictError(WeighbridgeTicketError):
    status = 409
    code = 'weighbridge_ticket_conflict'


class WeighbridgeTicketStateError(WeighbridgeTicketError):
    status = 409
    code = 'weighbridge_ticket_state_error'


class WeighbridgeTicketLimitError(WeighbridgeTicketError):
    status = 409
    code = 'weighbridge_ticket_limit_reached'


class WeighbridgeTicketStorageError(WeighbridgeTicketError):
    status = 503
    code = 'weighbridge_ticket_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
               for char in tenant_id)
    ):
        raise WeighbridgeTicketValidationError(
            'A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise WeighbridgeTicketSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_TICKET_LABEL_CHARS):
    if not isinstance(value, str):
        raise WeighbridgeTicketValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise WeighbridgeTicketValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise WeighbridgeTicketValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise WeighbridgeTicketValidationError(
            f'{label} must be at most {max_chars} characters')
    if _SECRET_TEXT.search(cleaned):
        raise WeighbridgeTicketSecretError(
            label + ' must not contain secret-like values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise WeighbridgeTicketValidationError(label + ' is invalid')
    return cleaned, key


def _clean_opaque_label(value, label):
    if not isinstance(value, str) or _OPAQUE_LABEL_RE.fullmatch(value) is None:
        raise WeighbridgeTicketValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(value):
        raise WeighbridgeTicketSecretError(
            label + ' must not contain secret-like values')
    return value


def _clean_ticket_id(value):
    if not isinstance(value, str) or _TICKET_ID_RE.fullmatch(value) is None:
        raise WeighbridgeTicketValidationError('ticket_id is invalid')
    return value


def _format_decimal(parsed):
    text = format(parsed, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    if text in ('', '-0'):
        text = '0'
    return text


def _canonical_decimal(value, label, *, signed=False):
    if isinstance(value, bool) or value is None:
        raise WeighbridgeTicketValidationError(
            label + ' must be a bounded decimal')
    parsed = None
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise WeighbridgeTicketValidationError(
                label + ' must be a finite bounded decimal')
        parsed = Decimal(str(value))
    elif isinstance(value, str):
        pattern = _SIGNED_DECIMAL_RE if signed else _UNSIGNED_DECIMAL_RE
        if (not value or value != value.strip() or len(value) > 80
                or pattern.fullmatch(value) is None):
            raise WeighbridgeTicketValidationError(
                label + ' must be a plain bounded decimal string')
        try:
            parsed = Decimal(value)
        except (InvalidOperation, ValueError, TypeError, OverflowError):
            raise WeighbridgeTicketValidationError(
                label + ' must be a plain bounded decimal string') from None
    else:
        raise WeighbridgeTicketValidationError(
            label + ' must be a bounded decimal')
    if not parsed.is_finite():
        raise WeighbridgeTicketValidationError(
            label + ' must be a finite bounded decimal')
    if not signed and parsed < 0:
        raise WeighbridgeTicketValidationError(
            label + ' must be a zero-or-more bounded decimal')
    if abs(parsed) > MAX_MASS_KG:
        raise WeighbridgeTicketValidationError(
            label + ' exceeds the configured bound')
    text = _format_decimal(parsed)
    fractional = text.lstrip('-').split('.', 1)
    if len(fractional) == 2 and len(fractional[1]) > MAX_DECIMAL_PLACES:
        raise WeighbridgeTicketValidationError(
            label + ' has too many fractional decimal places (maximum %d)'
            % MAX_DECIMAL_PLACES)
    return text


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise WeighbridgeTicketValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise WeighbridgeTicketValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise WeighbridgeTicketValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise WeighbridgeTicketValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise WeighbridgeTicketValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise WeighbridgeTicketValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise WeighbridgeTicketValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise WeighbridgeTicketValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise WeighbridgeTicketValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise WeighbridgeTicketValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise WeighbridgeTicketValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise WeighbridgeTicketValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise WeighbridgeTicketValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise WeighbridgeTicketValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise WeighbridgeTicketValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _discrepancy_flags(net_text, expected_text, tolerance_text):
    net = Decimal(net_text)
    tolerance = Decimal(tolerance_text)
    if expected_text is None:
        return {
            'expected_net_mass_kg': None,
            'tolerance_kg': tolerance_text,
            'variance_kg': None,
            'absolute_variance_kg': None,
            'within_tolerance': True,
            'discrepancy_flag': False,
            'discrepancy_assessed': False,
        }
    expected = Decimal(expected_text)
    variance = net - expected
    absolute = abs(variance)
    within = absolute <= tolerance
    return {
        'expected_net_mass_kg': expected_text,
        'tolerance_kg': tolerance_text,
        'variance_kg': _format_decimal(variance),
        'absolute_variance_kg': _format_decimal(absolute),
        'within_tolerance': within,
        'discrepancy_flag': not within,
        'discrepancy_assessed': True,
    }


def compute_weighbridge_discrepancy(net_mass_kg, expected_net_mass_kg=None,
                                    tolerance_kg=0):
    """Pure canonical validation/flag helper for caller-supplied ticket data."""
    net = _canonical_decimal(net_mass_kg, 'net_mass_kg')
    if Decimal(net) <= 0:
        raise WeighbridgeTicketValidationError(
            'net_mass_kg must be greater than zero')
    if expected_net_mass_kg is None:
        expected = None
    else:
        expected = _canonical_decimal(
            expected_net_mass_kg, 'expected_net_mass_kg')
    tolerance = _canonical_decimal(tolerance_kg, 'tolerance_kg')
    flags = _discrepancy_flags(net, expected, tolerance)
    flags['net_mass_kg'] = net
    return flags


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotWeighbridgeTicketRegistry:
    """Private SQLite-backed tenant weighbridge ticket registry + history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_tickets_per_tenant=DEFAULT_MAX_TICKETS_PER_TENANT):
        if now is not None and not callable(now):
            raise WeighbridgeTicketValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise WeighbridgeTicketValidationError(
                'id_generator must be callable')
        if (type(max_tickets_per_tenant) is not int
                or not 1 <= max_tickets_per_tenant
                <= HARD_MAX_TICKETS_PER_TENANT):
            raise WeighbridgeTicketValidationError(
                'max_tickets_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_TICKETS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_tickets_per_tenant = max_tickets_per_tenant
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
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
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
            raise WeighbridgeTicketStorageError(
                'Weighbridge ticket registry storage unavailable') from None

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
            raise WeighbridgeTicketStorageError(
                'Weighbridge ticket registry storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _clock_instant(self):
        try:
            raw = self._now()
        except Exception:
            raise WeighbridgeTicketValidationError(
                'Weighbridge ticket registry clock is invalid') from None
        try:
            return _coerce_instant(
                raw, 'Weighbridge ticket registry clock is invalid')
        except WeighbridgeTicketValidationError:
            raise WeighbridgeTicketValidationError(
                'Weighbridge ticket registry clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = TICKET_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(TICKET_ID_PREFIX)
                except Exception:
                    raise WeighbridgeTicketValidationError(
                        'Weighbridge ticket id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _TICKET_ID_RE.fullmatch(candidate) is None):
                    raise WeighbridgeTicketValidationError(
                        'Weighbridge ticket id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {TICKETS_TABLE}'
                ' WHERE tenant_id=? AND ticket_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise WeighbridgeTicketStorageError(
            'Could not allocate weighbridge ticket id')

    def _fetch_locked(self, tenant_id, ticket_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {TICKETS_TABLE}'
                ' WHERE tenant_id=? AND ticket_id=?',
                (tenant_id, ticket_id)).fetchone()
        except sqlite3.Error:
            raise WeighbridgeTicketStorageError(
                'Weighbridge ticket registry storage unavailable') from None

    @staticmethod
    def _public(row):
        try:
            flags = _discrepancy_flags(
                row['net_mass_kg'], row['expected_net_mass_kg'],
                row['tolerance_kg'])
        except (InvalidOperation, ValueError, TypeError):
            raise WeighbridgeTicketStorageError(
                'Weighbridge ticket registry storage unavailable') from None
        status = row['status']
        return {
            'ticket_id': row['ticket_id'],
            'tenant_id': row['tenant_id'],
            'ticket_label': row['ticket_label'],
            'site_label': row['site_label'],
            'vehicle_label': row['vehicle_label'],
            'gross_mass_kg': row['gross_mass_kg'],
            'tare_mass_kg': row['tare_mass_kg'],
            'net_mass_kg': row['net_mass_kg'],
            'expected_net_mass_kg': flags['expected_net_mass_kg'],
            'tolerance_kg': flags['tolerance_kg'],
            'variance_kg': flags['variance_kg'],
            'absolute_variance_kg': flags['absolute_variance_kg'],
            'within_tolerance': flags['within_tolerance'],
            'discrepancy_flag': flags['discrepancy_flag'],
            'discrepancy_assessed': flags['discrepancy_assessed'],
            'status': status,
            'is_recorded': status == 'recorded',
            'is_verified': status == 'verified',
            'is_disputed': status == 'disputed',
            'is_voided': status == 'voided',
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'verified_at': row['verified_at'],
            'disputed_at': row['disputed_at'],
            'voided_at': row['voided_at'],
            'revision': int(row['revision']),
            'record_source': TICKET_SOURCE,
            'live_scale_integration': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise WeighbridgeTicketStorageError(
                'Weighbridge ticket registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise WeighbridgeTicketStorageError(
                'Weighbridge ticket registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'ticket_id': row['ticket_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, ticket_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id, ticket_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, ticket_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise WeighbridgeTicketStorageError(
                'Weighbridge ticket registry storage unavailable') from None

    def create_ticket(
            self, tenant_id, *, ticket_label, site_label, vehicle_label,
            gross_mass_kg, tare_mass_kg, net_mass_kg,
            expected_net_mass_kg=None, tolerance_kg=0, actor=None, at=None,
            ticket_id=None, **extra):
        """Create one caller-supplied synthetic own-tenant weighbridge ticket."""
        if extra:
            raise WeighbridgeTicketValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        ticket_label, label_key = _clean_label(
            ticket_label, 'ticket_label', MAX_TICKET_LABEL_CHARS)
        site_label = _clean_opaque_label(site_label, 'site_label')
        vehicle_label = _clean_opaque_label(vehicle_label, 'vehicle_label')
        gross_text = _canonical_decimal(gross_mass_kg, 'gross_mass_kg')
        tare_text = _canonical_decimal(tare_mass_kg, 'tare_mass_kg')
        net_text = _canonical_decimal(net_mass_kg, 'net_mass_kg')
        gross = Decimal(gross_text)
        tare = Decimal(tare_text)
        net = Decimal(net_text)
        if gross <= 0:
            raise WeighbridgeTicketValidationError(
                'gross_mass_kg must be greater than zero')
        if net <= 0:
            raise WeighbridgeTicketValidationError(
                'net_mass_kg must be greater than zero')
        if gross < tare:
            raise WeighbridgeTicketValidationError(
                'gross_mass_kg must be greater than or equal to tare_mass_kg')
        if net != gross - tare:
            raise WeighbridgeTicketValidationError(
                'net_mass_kg must equal gross_mass_kg minus tare_mass_kg')
        if expected_net_mass_kg is None:
            expected_text = None
        else:
            expected_text = _canonical_decimal(
                expected_net_mass_kg, 'expected_net_mass_kg')
        tolerance_text = _canonical_decimal(tolerance_kg, 'tolerance_kg')
        flags = _discrepancy_flags(net_text, expected_text, tolerance_text)
        actor = _clean_actor(actor)
        explicit_id = (
            None if ticket_id is None else _clean_ticket_id(ticket_id))
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                duplicate = self._db.execute(
                    f'SELECT 1 FROM {TICKETS_TABLE}'
                    ' WHERE tenant_id=? AND ticket_label_key=?',
                    (tenant_id, label_key)).fetchone()
                if duplicate is not None:
                    self._rollback_quietly()
                    raise WeighbridgeTicketConflictError(
                        'Weighbridge ticket already exists')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {TICKETS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_tickets_per_tenant:
                    self._rollback_quietly()
                    raise WeighbridgeTicketLimitError(
                        'Weighbridge ticket limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {TICKETS_TABLE}'
                        ' WHERE tenant_id=? AND ticket_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise WeighbridgeTicketConflictError(
                            'Weighbridge ticket already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {TICKETS_TABLE}('
                    'tenant_id, ticket_id, ticket_label, ticket_label_key,'
                    ' site_label, vehicle_label, gross_mass_kg, tare_mass_kg,'
                    ' net_mass_kg, expected_net_mass_kg, tolerance_kg, status,'
                    ' created_at, created_by, updated_at, updated_by,'
                    ' status_changed_at, revision)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, allocated_id, ticket_label, label_key,
                     site_label, vehicle_label, gross_text, tare_text,
                     net_text, expected_text, tolerance_text, 'recorded',
                     at_iso, actor, at_iso, actor, at_iso, 1))
                created_detail = {
                    'ticket_label': ticket_label,
                    'site_label': site_label,
                    'vehicle_label': vehicle_label,
                    'gross_mass_kg': gross_text,
                    'tare_mass_kg': tare_text,
                    'net_mass_kg': net_text,
                    'expected_net_mass_kg': flags['expected_net_mass_kg'],
                    'tolerance_kg': flags['tolerance_kg'],
                    'variance_kg': flags['variance_kg'],
                    'absolute_variance_kg': flags['absolute_variance_kg'],
                    'within_tolerance': flags['within_tolerance'],
                    'discrepancy_flag': flags['discrepancy_flag'],
                    'discrepancy_assessed': flags['discrepancy_assessed'],
                    'revision': 1,
                }
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso,
                    created_detail)
                row = self._fetch_locked(tenant_id, allocated_id)
                self._db.commit()
            except WeighbridgeTicketError:
                self._rollback_quietly()
                raise
            except sqlite3.IntegrityError:
                self._rollback_quietly()
                raise WeighbridgeTicketConflictError(
                    'Weighbridge ticket already exists') from None
            except sqlite3.Error:
                self._rollback_quietly()
                raise WeighbridgeTicketStorageError(
                    'Weighbridge ticket registry storage unavailable') from None
            if row is None:
                raise WeighbridgeTicketStorageError(
                    'Weighbridge ticket registry storage unavailable')
            return self._public(row)

    def get_ticket(self, tenant_id, ticket_id):
        """Return one own-tenant public ticket or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        ticket_id = _clean_ticket_id(ticket_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, ticket_id)
            return None if row is None else self._public(row)

    def update_status(self, tenant_id, ticket_id, status, *, actor=None,
                      at=None):
        """Apply one legal lifecycle transition and append an audit event."""
        tenant_id = _clean_tenant_id(tenant_id)
        ticket_id = _clean_ticket_id(ticket_id)
        new_status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            try:
                at_iso = _iso(self._resolve_instant(at))
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, ticket_id)
                if row is None:
                    self._rollback_quietly()
                    raise WeighbridgeTicketNotFoundError(
                        'Weighbridge ticket not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS[old_status]:
                    self._rollback_quietly()
                    raise WeighbridgeTicketStateError(
                        'Invalid weighbridge ticket status transition from '
                        f'{old_status} to {new_status}')
                revision = int(row['revision']) + 1
                verified_at = (
                    at_iso if new_status == 'verified' else row['verified_at'])
                disputed_at = (
                    at_iso if new_status == 'disputed' else row['disputed_at'])
                voided_at = (
                    at_iso if new_status == 'voided' else row['voided_at'])
                self._db.execute(
                    f'UPDATE {TICKETS_TABLE} SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' verified_at=?, disputed_at=?, voided_at=?'
                    ' WHERE tenant_id=? AND ticket_id=? AND status=?',
                    (new_status, revision, at_iso, actor, at_iso,
                     verified_at, disputed_at, voided_at, tenant_id,
                     ticket_id, old_status))
                self._append_event_locked(
                    tenant_id, ticket_id, 'status_changed', actor, at_iso, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(tenant_id, ticket_id)
                self._db.commit()
            except WeighbridgeTicketError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise WeighbridgeTicketStorageError(
                    'Weighbridge ticket registry storage unavailable') from None
            if updated is None:
                raise WeighbridgeTicketStorageError(
                    'Weighbridge ticket registry storage unavailable')
            return self._public(updated)

    def verify_ticket(self, tenant_id, ticket_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, ticket_id, 'verified', actor=actor, at=at)

    def dispute_ticket(self, tenant_id, ticket_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, ticket_id, 'disputed', actor=actor, at=at)

    def void_ticket(self, tenant_id, ticket_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, ticket_id, 'voided', actor=actor, at=at)

    def list_tickets(self, tenant_id, *, status=None, discrepancy=None,
                     site_label=None, vehicle_label=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant tickets deterministically with validated filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        if discrepancy is not None and type(discrepancy) is not bool:
            raise WeighbridgeTicketValidationError(
                'discrepancy must be a boolean')
        site = None
        if site_label is not None:
            site = _clean_opaque_label(site_label, 'site_label')
        vehicle = None
        if vehicle_label is not None:
            vehicle = _clean_opaque_label(vehicle_label, 'vehicle_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if site is not None:
            clauses.append('site_label=?')
            params.append(site)
        if vehicle is not None:
            clauses.append('vehicle_label=?')
            params.append(vehicle)
        query = (
            f'SELECT * FROM {TICKETS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, ticket_id ASC')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise WeighbridgeTicketStorageError(
                    'Weighbridge ticket registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            if discrepancy is not None:
                items = [item for item in items
                         if item['discrepancy_flag'] is discrepancy]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def status_summary(self, tenant_id):
        """Return deterministic own-tenant status/discrepancy counts."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {TICKETS_TABLE} WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise WeighbridgeTicketStorageError(
                    'Weighbridge ticket registry storage unavailable') from None
            items = [self._public(row) for row in rows]
            counts = {name: 0 for name in STATUSES}
            for item in items:
                counts[item['status']] += 1
            return {
                'tenant_id': tenant_id,
                'total': len(items),
                'recorded': counts['recorded'],
                'verified': counts['verified'],
                'disputed': counts['disputed'],
                'voided': counts['voided'],
                'discrepancies': sum(
                    1 for item in items if item['discrepancy_flag']),
                'not_assessed': sum(
                    1 for item in items
                    if not item['discrepancy_assessed']),
            }

    def list_history(self, tenant_id, ticket_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only ticket history."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if ticket_id is not None:
            clauses.append('ticket_id=?')
            params.append(_clean_ticket_id(ticket_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise WeighbridgeTicketStorageError(
                    'Weighbridge ticket registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    list_events = list_history
    ticket_history = list_history


WeighbridgeTicketRegistry = PilotWeighbridgeTicketRegistry
PilotWeighbridgeTicketStore = PilotWeighbridgeTicketRegistry
WeighbridgeTicketStore = PilotWeighbridgeTicketRegistry
