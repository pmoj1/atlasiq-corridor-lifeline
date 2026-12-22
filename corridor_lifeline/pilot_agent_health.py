"""Tenant-scoped pilot agent health/readiness aggregator (A520, stdlib only).

Audit of the five new agent modules plus the agent runtime before adding this
module (read-only, 2026-12-23):
- ``pilot_signal_watcher.py`` (A499) exposes tenant-scoped private SQLite
  tables ``pilot_signal_watcher_signals`` / ``pilot_signal_watcher_events``;
  its public API provides deterministic parsing, lifecycle/severity and audit
  read methods. It creates/opens its store via ``prepare_private_sqlite`` when
  instantiated, so a read-only health probe must NOT call its constructor on a
  missing/corrupt path.
- ``pilot_access_agent.py`` (A500) stores tenant-scoped ``pilot_access_agent_*``
  tables (rules, route readiness, operating conditions, clearances, permit
  packs/documents, events) for caller-supplied synthetic RAV legality/readiness
  state.
- ``pilot_decision_briefs.py`` (A501) stores tenant-scoped decisions, outcomes,
  modelled/measured savings ledger and events.
- ``pilot_closure_predictor.py`` (A502) stores tenant-scoped historical events,
  predictions, prediction outcomes and audit events; its estimates explicitly
  report empirical frequency only, not calibrated probability/accuracy.
- ``pilot_supplier_chaser.py`` (A503) stores tenant-scoped chase items, drafts,
  responses and events with chase statuses (including open exceptions).
- ``pilot_agent_runtime.py`` (A509) persists ``pilot_agent_runs``,
  ``pilot_agent_events`` and ``pilot_agent_approvals`` in its private SQLite
  audit ledger, but **has no tenant_id column or tenant-scoped public read
  API**: runs/approvals are shared-ledger rows, not tenant-attributable state.
  Reading/counting those rows for one tenant could leak or count another
  tenant's runtime activity. This aggregator therefore never selects runtime
  run/event/approval rows: it checks only that the runtime audit schema is
  readable and reports ``degraded`` with fixed reason
  ``runtime_state_not_tenant_scoped`` (or ``unavailable`` when missing/corrupt).
  This is an honest documented gap, not a claim that runtime is tenant-scoped.
- ``pilot_agent_facade.py`` (A504) is a read-only facade over the five modules;
  this module does not depend on it or duplicate its summary API.

Public contract (stdlib only; read-only; synthetic/local use):
- Constants: ``AGENT_NAMES=('signal_watcher','access_agent','decision_briefs',
  'closure_predictor','supplier_chaser','agent_runtime')``,
  ``STATUSES=('healthy','degraded','unavailable')``,
  ``HEALTH_FORMAT='atlasiq-pilot-agent-health'``, ``HEALTH_VERSION=1``,
  fixed reason constants and ``HEALTH_NOTICE``. All records carry
  ``synthetic_only`` / ``modelled`` / ``read_only`` labels, ``pilot_ready=False``,
  ``external_calls=0``, ``network_used=False`` and ``llm_used=False``.
- ``PilotAgentHealthAggregator(path, *, now=None)`` (aliases
  ``AgentHealthAggregator``, ``PilotAgentHealth``, ``AgentHealthStore``) keeps
  only the caller-supplied path and injected clock; it opens SQLite read-only
  (``file:...?mode=ro`` + ``PRAGMA query_only=ON``) per summary and never
  creates, chmods, migrates, writes, deletes or triggers agent state/audit.
  Missing path returns all six components ``unavailable`` with fixed reason
  ``store_missing``; non-regular/symlink path returns ``store_unavailable``;
  corrupt/unreadable database returns ``store_corrupt``; missing required
  tables per component returns ``schema_incomplete``. Reasons are fixed,
  secret-free and never include the path, raw exception text, tenant IDs or
  record content.
- ``tenant_health(tenant_id, *, at=None)`` (aliases ``get_tenant_health``,
  ``health_summary``, ``summary``) returns a deterministic summary envelope
  evaluated at the injected clock/``at``: ``tenant_id``, ``evaluated_at``,
  ``format``, ``version``, ``scope='tenant'``, ``labels``, ``notice``,
  ``pilot_ready=False``, ``overall_status``, ``counts`` (healthy/degraded/
  unavailable component counts), ``agents`` (ordered component list) and
  ``external_calls=0`` / ``network_used=False`` / ``llm_used=False``.
- ``agent_health(tenant_id, agent_name, *, at=None)`` (alias
  ``get_agent_health``) returns one ordered component record for a validated
  agent name; ``list_agents()`` returns the fixed ordered agent names.
- Per-agent deterministic status policy from own-tenant seeded state only:
  * ``signal_watcher``: healthy when own signals exist and at least one is
    ``detected``/``active``; degraded ``no_active_signals`` when only terminal
    signals exist, or ``no_tenant_data`` when none.
  * ``access_agent``: healthy when own rules, route readiness and operating
    conditions all exist; degraded ``access_state_incomplete`` when some own
    state exists but one is missing, or ``no_tenant_data`` when none.
  * ``decision_briefs``: healthy when own decisions include an ``executed``
    decision and a recorded outcome; degraded ``no_executed_decisions`` /
    ``no_recorded_outcomes`` / ``no_tenant_data`` in that order.
  * ``closure_predictor``: healthy when own historical events, predictions and
    prediction outcomes exist; degraded ``no_prediction_snapshots`` /
    ``no_recorded_outcomes`` / ``no_tenant_data`` in that order.
  * ``supplier_chaser``: healthy when own chases exist, none are in
    ``exception`` status and at least one is active (``open``/``escalated``/
    ``responded``); degraded ``open_chaser_exceptions`` /
    ``no_active_chases`` / ``no_tenant_data``.
  * ``agent_runtime``: after runtime tables exist, always degraded
    ``runtime_state_not_tenant_scoped`` with ``tenant_scoped=False``,
    ``scope='shared'`` and no run counts/content selected (see audit gap).
- Component records include ``agent``, ``status``, ``reason``,
  ``tenant_scoped``, ``scope``, ``read_only``, ``labels``, ``external_calls``,
  and own-tenant ``counts`` (``None`` for unavailable/unscoped runtime);
  integer counts are strictly selected with ``WHERE tenant_id=?`` for the five
  agent modules, so another tenant's rows are never counted or returned.
  Overall status is ``healthy`` only if all six components are healthy,
  ``unavailable`` if all six are unavailable, otherwise ``degraded``.
- Errors for invalid tenant ID, agent name, clock/``at``, constructor path/type
  or closed aggregator are fixed secret-free messages with ``status``/``code``
  attributes; secret-like tenant IDs are rejected without echo. No network,
  HTTP, provider, LLM, email, sending, deployment or external action exists in
  this module; no HTTP wiring is added (A517 owns wiring). Synthetic/modelled
  evidence only; **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path
import re
import sqlite3
import time

from . import pilot_access_agent as access
from . import pilot_closure_predictor as predictor
from . import pilot_decision_briefs as briefs
from . import pilot_signal_watcher as watcher
from . import pilot_supplier_chaser as chaser

HEALTH_FORMAT = 'atlasiq-pilot-agent-health'
HEALTH_VERSION = 1
AGENT_NAMES = (
    'signal_watcher', 'access_agent', 'decision_briefs',
    'closure_predictor', 'supplier_chaser', 'agent_runtime',
)
STATUSES = ('healthy', 'degraded', 'unavailable')

REASON_STATE_READABLE = 'state_readable'
REASON_NO_TENANT_DATA = 'no_tenant_data'
REASON_STORE_MISSING = 'store_missing'
REASON_STORE_UNAVAILABLE = 'store_unavailable'
REASON_STORE_CORRUPT = 'store_corrupt'
REASON_SCHEMA_INCOMPLETE = 'schema_incomplete'
REASON_NO_ACTIVE_SIGNALS = 'no_active_signals'
REASON_ACCESS_STATE_INCOMPLETE = 'access_state_incomplete'
REASON_NO_EXECUTED_DECISIONS = 'no_executed_decisions'
REASON_NO_RECORDED_OUTCOMES = 'no_recorded_outcomes'
REASON_NO_PREDICTION_SNAPSHOTS = 'no_prediction_snapshots'
REASON_OPEN_CHASER_EXCEPTIONS = 'open_chaser_exceptions'
REASON_NO_ACTIVE_CHASES = 'no_active_chases'
REASON_RUNTIME_NOT_TENANT_SCOPED = 'runtime_state_not_tenant_scoped'
REASONS = (
    REASON_STATE_READABLE, REASON_NO_TENANT_DATA, REASON_STORE_MISSING,
    REASON_STORE_UNAVAILABLE, REASON_STORE_CORRUPT, REASON_SCHEMA_INCOMPLETE,
    REASON_NO_ACTIVE_SIGNALS, REASON_ACCESS_STATE_INCOMPLETE,
    REASON_NO_EXECUTED_DECISIONS, REASON_NO_RECORDED_OUTCOMES,
    REASON_NO_PREDICTION_SNAPSHOTS, REASON_OPEN_CHASER_EXCEPTIONS,
    REASON_NO_ACTIVE_CHASES, REASON_RUNTIME_NOT_TENANT_SCOPED,
)
HEALTH_NOTICE = (
    'Read-only modelled synthetic agent health summary from caller-supplied '
    'private SQLite state only; not a live service probe, not a readiness or '
    'pilot approval claim, no external action or network/provider/LLM call.'
)
MAX_TENANT_ID_LENGTH = 200
MAX_PATH_LENGTH = 4096
_AGENT_TABLE_SETS = {
    'signal_watcher': (
        watcher.SIGNALS_TABLE, watcher.EVENTS_TABLE,
    ),
    'access_agent': (
        access.RULES_TABLE, access.ROUTE_READINESS_TABLE,
        access.CONDITIONS_TABLE, access.CLEARANCES_TABLE,
        access.PACKS_TABLE, access.PACK_DOCUMENTS_TABLE,
        access.EVENTS_TABLE,
    ),
    'decision_briefs': (
        briefs.DECISIONS_TABLE, briefs.OUTCOMES_TABLE,
        briefs.LEDGER_TABLE, briefs.EVENTS_TABLE,
    ),
    'closure_predictor': (
        predictor.EVENTS_TABLE, predictor.PREDICTIONS_TABLE,
        predictor.OUTCOMES_TABLE, predictor.AUDIT_TABLE,
    ),
    'supplier_chaser': (
        chaser.ITEMS_TABLE, chaser.DRAFTS_TABLE, chaser.RESPONSES_TABLE,
        chaser.EVENTS_TABLE,
    ),
    'agent_runtime': (
        'pilot_agent_runs', 'pilot_agent_events', 'pilot_agent_approvals',
    ),
}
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


class AgentHealthError(ValueError):
    """Fixed secret-free agent-health error base."""

    status = 400
    code = 'agent_health_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class AgentHealthValidationError(AgentHealthError):
    status = 422
    code = 'agent_health_validation_error'


class AgentHealthSecretError(AgentHealthValidationError):
    code = 'agent_health_secret_error'


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _clean_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise AgentHealthValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise AgentHealthSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_agent_name(agent_name):
    if not isinstance(agent_name, str) or agent_name not in AGENT_NAMES:
        raise AgentHealthValidationError(
            'agent_name must be one of: ' + ', '.join(AGENT_NAMES))
    return agent_name


def _parse_instant(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ValueError('timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ValueError('timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError('timestamp')
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ValueError('timestamp') from None
    else:
        raise ValueError('timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError('timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError('timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _component(agent, status, reason, counts, *, tenant_scoped=True,
               scope='tenant'):
    return {
        'agent': agent,
        'status': status,
        'reason': reason,
        'tenant_scoped': tenant_scoped,
        'scope': scope,
        'read_only': True,
        'labels': ['synthetic_only', 'modelled'],
        'external_calls': 0,
        'counts': counts,
    }


class _ReadFailure(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class PilotAgentHealthAggregator:
    """Read-only tenant-scoped health/readiness aggregator over six agents."""

    def __init__(self, path, *, now=None):
        if now is not None and not callable(now):
            raise AgentHealthValidationError('now must be callable')
        self._now = time.time if now is None else now
        if not isinstance(path, (str, Path)) or not str(path):
            raise AgentHealthValidationError('path is invalid')
        if len(str(path)) > MAX_PATH_LENGTH:
            raise AgentHealthValidationError('path is invalid')
        try:
            self._path = Path(path)
        except (TypeError, ValueError):
            raise AgentHealthValidationError('path is invalid') from None
        self._closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        self._closed = True

    def _require_open(self):
        if self._closed:
            raise AgentHealthError('Agent health aggregator is closed')

    def _resolve_moment(self, at):
        if at is None:
            try:
                raw = self._now()
            except Exception:
                raise AgentHealthError(
                    'Agent health clock is invalid') from None
            try:
                return _parse_instant(raw)
            except ValueError:
                raise AgentHealthError(
                    'Agent health clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise AgentHealthValidationError(
                'at must be a timezone-aware timestamp') from None

    @staticmethod
    def list_agents():
        """Return fixed deterministic ordered agent names."""
        return tuple(AGENT_NAMES)

    def _open_readonly(self):
        path = self._path
        try:
            if path.is_symlink():
                raise _ReadFailure(REASON_STORE_UNAVAILABLE)
            if not path.exists():
                raise _ReadFailure(REASON_STORE_MISSING)
            if not path.is_file():
                raise _ReadFailure(REASON_STORE_UNAVAILABLE)
            uri = path.absolute().as_uri() + '?mode=ro'
            connection = sqlite3.connect(uri, uri=True, timeout=1.0)
        except _ReadFailure:
            raise
        except (OSError, ValueError, sqlite3.Error):
            raise _ReadFailure(REASON_STORE_CORRUPT) from None
        try:
            connection.execute('PRAGMA query_only=ON')
            rows = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            tables = {row[0] for row in rows if isinstance(row[0], str)}
        except sqlite3.Error:
            try:
                connection.close()
            except sqlite3.Error:
                pass
            raise _ReadFailure(REASON_STORE_CORRUPT) from None
        return connection, tables

    @staticmethod
    def _count(connection, table, tenant_id, where='', params=()):
        sql = f'SELECT COUNT(*) FROM "{table}" WHERE tenant_id=?'
        if where:
            sql += ' AND ' + where
        try:
            row = connection.execute(sql, (tenant_id, *params)).fetchone()
            return int(row[0])
        except (sqlite3.Error, TypeError, ValueError):
            raise _ReadFailure(REASON_STORE_CORRUPT) from None

    def _evaluate_signal(self, connection, tables, tenant_id):
        required = _AGENT_TABLE_SETS['signal_watcher']
        if not set(required) <= tables:
            return _component(
                'signal_watcher', 'unavailable', REASON_SCHEMA_INCOMPLETE,
                None)
        signals = self._count(
            connection, watcher.SIGNALS_TABLE, tenant_id)
        active = self._count(
            connection, watcher.SIGNALS_TABLE, tenant_id,
            "state IN ('detected','active')")
        events = self._count(
            connection, watcher.EVENTS_TABLE, tenant_id)
        counts = {
            'signals': signals,
            'active_or_detected': active,
            'events': events,
        }
        if signals == 0:
            return _component(
                'signal_watcher', 'degraded', REASON_NO_TENANT_DATA, counts)
        if active == 0:
            return _component(
                'signal_watcher', 'degraded', REASON_NO_ACTIVE_SIGNALS,
                counts)
        return _component(
            'signal_watcher', 'healthy', REASON_STATE_READABLE, counts)

    def _evaluate_access(self, connection, tables, tenant_id):
        if not set(_AGENT_TABLE_SETS['access_agent']) <= tables:
            return _component(
                'access_agent', 'unavailable', REASON_SCHEMA_INCOMPLETE,
                None)
        counts = {
            'rules': self._count(connection, access.RULES_TABLE, tenant_id),
            'route_readiness': self._count(
                connection, access.ROUTE_READINESS_TABLE, tenant_id),
            'operating_conditions': self._count(
                connection, access.CONDITIONS_TABLE, tenant_id),
            'clearances': self._count(
                connection, access.CLEARANCES_TABLE, tenant_id),
            'permit_packs': self._count(
                connection, access.PACKS_TABLE, tenant_id),
            'pack_documents': self._count(
                connection, access.PACK_DOCUMENTS_TABLE, tenant_id),
            'events': self._count(connection, access.EVENTS_TABLE, tenant_id),
        }
        if not any(counts.values()):
            return _component(
                'access_agent', 'degraded', REASON_NO_TENANT_DATA, counts)
        if (counts['rules'] > 0 and counts['route_readiness'] > 0
                and counts['operating_conditions'] > 0):
            return _component(
                'access_agent', 'healthy', REASON_STATE_READABLE, counts)
        return _component(
            'access_agent', 'degraded', REASON_ACCESS_STATE_INCOMPLETE,
            counts)

    def _evaluate_decision(self, connection, tables, tenant_id):
        if not set(_AGENT_TABLE_SETS['decision_briefs']) <= tables:
            return _component(
                'decision_briefs', 'unavailable', REASON_SCHEMA_INCOMPLETE,
                None)
        counts = {
            'decisions': self._count(
                connection, briefs.DECISIONS_TABLE, tenant_id),
            'executed_decisions': self._count(
                connection, briefs.DECISIONS_TABLE, tenant_id,
                "status='executed'"),
            'outcomes': self._count(
                connection, briefs.OUTCOMES_TABLE, tenant_id),
            'ledger_entries': self._count(
                connection, briefs.LEDGER_TABLE, tenant_id),
            'events': self._count(
                connection, briefs.EVENTS_TABLE, tenant_id),
        }
        if counts['decisions'] == 0:
            return _component(
                'decision_briefs', 'degraded', REASON_NO_TENANT_DATA, counts)
        if counts['executed_decisions'] == 0:
            return _component(
                'decision_briefs', 'degraded',
                REASON_NO_EXECUTED_DECISIONS, counts)
        if counts['outcomes'] == 0:
            return _component(
                'decision_briefs', 'degraded', REASON_NO_RECORDED_OUTCOMES,
                counts)
        return _component(
            'decision_briefs', 'healthy', REASON_STATE_READABLE, counts)

    def _evaluate_prediction(self, connection, tables, tenant_id):
        if not set(_AGENT_TABLE_SETS['closure_predictor']) <= tables:
            return _component(
                'closure_predictor', 'unavailable', REASON_SCHEMA_INCOMPLETE,
                None)
        counts = {
            'historical_events': self._count(
                connection, predictor.EVENTS_TABLE, tenant_id),
            'predictions': self._count(
                connection, predictor.PREDICTIONS_TABLE, tenant_id),
            'outcomes': self._count(
                connection, predictor.OUTCOMES_TABLE, tenant_id),
            'events': self._count(
                connection, predictor.AUDIT_TABLE, tenant_id),
        }
        if counts['historical_events'] == 0:
            return _component(
                'closure_predictor', 'degraded', REASON_NO_TENANT_DATA,
                counts)
        if counts['predictions'] == 0:
            return _component(
                'closure_predictor', 'degraded',
                REASON_NO_PREDICTION_SNAPSHOTS, counts)
        if counts['outcomes'] == 0:
            return _component(
                'closure_predictor', 'degraded', REASON_NO_RECORDED_OUTCOMES,
                counts)
        return _component(
            'closure_predictor', 'healthy', REASON_STATE_READABLE, counts)

    def _evaluate_chaser(self, connection, tables, tenant_id):
        if not set(_AGENT_TABLE_SETS['supplier_chaser']) <= tables:
            return _component(
                'supplier_chaser', 'unavailable', REASON_SCHEMA_INCOMPLETE,
                None)
        counts = {
            'chases': self._count(
                connection, chaser.ITEMS_TABLE, tenant_id),
            'active_chases': self._count(
                connection, chaser.ITEMS_TABLE, tenant_id,
                "status IN ('open','escalated','responded')"),
            'exceptions': self._count(
                connection, chaser.ITEMS_TABLE, tenant_id,
                "status='exception'"),
            'drafts': self._count(
                connection, chaser.DRAFTS_TABLE, tenant_id),
            'responses': self._count(
                connection, chaser.RESPONSES_TABLE, tenant_id),
            'events': self._count(
                connection, chaser.EVENTS_TABLE, tenant_id),
        }
        if counts['chases'] == 0:
            return _component(
                'supplier_chaser', 'degraded', REASON_NO_TENANT_DATA, counts)
        if counts['exceptions'] > 0:
            return _component(
                'supplier_chaser', 'degraded', REASON_OPEN_CHASER_EXCEPTIONS,
                counts)
        if counts['active_chases'] == 0:
            return _component(
                'supplier_chaser', 'degraded', REASON_NO_ACTIVE_CHASES,
                counts)
        return _component(
            'supplier_chaser', 'healthy', REASON_STATE_READABLE, counts)

    def _evaluate_runtime(self, tables):
        if not set(_AGENT_TABLE_SETS['agent_runtime']) <= tables:
            return _component(
                'agent_runtime', 'unavailable', REASON_SCHEMA_INCOMPLETE,
                None, tenant_scoped=False, scope='shared')
        # Deliberately does not read pilot_agent_runs/events/approvals:
        # runtime rows carry no tenant_id and are shared ledger state.
        return _component(
            'agent_runtime', 'degraded', REASON_RUNTIME_NOT_TENANT_SCOPED,
            None, tenant_scoped=False, scope='shared')

    def _components(self, connection, tables, tenant_id):
        return [
            self._evaluate_signal(connection, tables, tenant_id),
            self._evaluate_access(connection, tables, tenant_id),
            self._evaluate_decision(connection, tables, tenant_id),
            self._evaluate_prediction(connection, tables, tenant_id),
            self._evaluate_chaser(connection, tables, tenant_id),
            self._evaluate_runtime(tables),
        ]

    @staticmethod
    def _envelope(tenant_id, moment, components):
        summary = {'healthy': 0, 'degraded': 0, 'unavailable': 0}
        for component in components:
            summary[component['status']] += 1
        if summary['unavailable'] == len(AGENT_NAMES):
            overall = 'unavailable'
        elif summary['healthy'] == len(AGENT_NAMES):
            overall = 'healthy'
        else:
            overall = 'degraded'
        return {
            'format': HEALTH_FORMAT,
            'version': HEALTH_VERSION,
            'tenant_id': tenant_id,
            'evaluated_at': _iso(moment),
            'scope': 'tenant',
            'overall_status': overall,
            'counts': summary,
            'agents': components,
            'labels': ['synthetic_only', 'modelled', 'read_only'],
            'notice': HEALTH_NOTICE,
            'pilot_ready': False,
            'read_only': True,
            'external_calls': 0,
            'network_used': False,
            'llm_used': False,
        }

    def _unavailable_envelope(self, tenant_id, moment, reason):
        components = [
            _component(
                name, 'unavailable', reason, None,
                tenant_scoped=(name != 'agent_runtime'),
                scope=('shared' if name == 'agent_runtime' else 'tenant'))
            for name in AGENT_NAMES
        ]
        return self._envelope(tenant_id, moment, components)

    def tenant_health(self, tenant_id, *, at=None):
        """Return deterministic own-tenant per-agent health summary."""
        self._require_open()
        tenant_id = _clean_tenant_id(tenant_id)
        moment = self._resolve_moment(at)
        try:
            connection, tables = self._open_readonly()
        except _ReadFailure as failure:
            return self._unavailable_envelope(
                tenant_id, moment, failure.reason)
        try:
            try:
                components = self._components(connection, tables, tenant_id)
            except _ReadFailure as failure:
                return self._unavailable_envelope(
                    tenant_id, moment, failure.reason)
        finally:
            try:
                connection.close()
            except sqlite3.Error:
                pass
        return self._envelope(tenant_id, moment, components)

    get_tenant_health = tenant_health
    health_summary = tenant_health
    summary = tenant_health

    def agent_health(self, tenant_id, agent_name, *, at=None):
        """Return one named component from the deterministic tenant health."""
        self._require_open()
        _clean_agent_name(agent_name)
        envelope = self.tenant_health(tenant_id, at=at)
        for component in envelope['agents']:
            if component['agent'] == agent_name:
                return component
        raise AgentHealthError('Agent health component unavailable')

    get_agent_health = agent_health


AgentHealthAggregator = PilotAgentHealthAggregator
PilotAgentHealth = PilotAgentHealthAggregator
AgentHealthStore = PilotAgentHealthAggregator

__all__ = [
    'AGENT_NAMES',
    'AgentHealthAggregator',
    'AgentHealthError',
    'AgentHealthSecretError',
    'AgentHealthStore',
    'AgentHealthValidationError',
    'HEALTH_FORMAT',
    'HEALTH_NOTICE',
    'HEALTH_VERSION',
    'PilotAgentHealth',
    'PilotAgentHealthAggregator',
    'REASONS',
    'REASON_ACCESS_STATE_INCOMPLETE',
    'REASON_NO_ACTIVE_CHASES',
    'REASON_NO_ACTIVE_SIGNALS',
    'REASON_NO_EXECUTED_DECISIONS',
    'REASON_NO_PREDICTION_SNAPSHOTS',
    'REASON_NO_RECORDED_OUTCOMES',
    'REASON_NO_TENANT_DATA',
    'REASON_OPEN_CHASER_EXCEPTIONS',
    'REASON_RUNTIME_NOT_TENANT_SCOPED',
    'REASON_SCHEMA_INCOMPLETE',
    'REASON_STATE_READABLE',
    'REASON_STORE_CORRUPT',
    'REASON_STORE_MISSING',
    'REASON_STORE_UNAVAILABLE',
    'STATUSES',
]
