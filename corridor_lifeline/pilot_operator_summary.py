"""Tenant-scoped pilot operator summary composer (A525, stdlib only).

Read-only backend integration over the existing A504 read-only agent facade,
A520 agent health aggregator and A521 tenant audit mirror verification. It is
NOT another registry and does not edit, duplicate or bypass those modules,
``mining_server.py``/OpenAPI/CLI/frontend or any sibling lane.

Audited public contracts before composing (read-only):
- ``pilot_agent_facade.PilotAgentFacade(path, *, now=None)`` exposes
  deterministic own-tenant ``tenant_summary(tenant_id, *, principal_tenant=None,
  at=None)`` content: fixed ``agent_order``, per-agent counts/status, preserved
  modelled/measured/synthetic labels and no raw record content. The facade
  constructor opens its five stores, so this composer probes the path
  read-only for the required agent tables first and never opens a missing,
  corrupt or schema-incomplete database through the facade (which would create
  schema).
- ``pilot_agent_health.PilotAgentHealthAggregator(path, *, now=None)`` exposes
  read-only ``tenant_health(tenant_id, *, at=None)`` with fixed
  healthy/degraded/unavailable component statuses and fixed secret-free reasons
  (missing/corrupt/unavailable/schema) and ``agent_runtime`` explicitly
  degraded ``runtime_state_not_tenant_scoped``; it opens SQLite read-only and
  never mutates a store.
- ``pilot_tenant_audit_mirror.PilotTenantAuditMirror(path, *, now=None)``
  exposes tenant-scoped ``verify_chain(tenant_id)`` returning ``{'ok',
  'checked', 'broken_at', 'reason', 'tenant_id'}`` with fixed tamper reasons
  ``sequence_gap``/``prev_hash_mismatch``/``hash_mismatch``. Its constructor
  creates schema, so this composer probes the mirror path read-only first and
  never constructs it for missing/corrupt/incomplete paths.

Public contract:
- ``PilotOperatorSummaryComposer(path, *, health_path=None,
  audit_mirror_path=None, now=None)`` (aliases ``OperatorSummaryComposer``,
  ``PilotOperatorSummary``) stores paths/clock only; constructor does not open
  or create files. ``tenant_summary(tenant_id, *, principal_tenant=None,
  at=None)`` (aliases ``summary``, ``operator_summary``, ``get_summary``,
  ``compose``) composes one deterministic operator view with fixed section
  order ``('agents', 'health', 'audit_integrity')``:
  * ``agents`` — facade tenant summary nested under ``summary`` when available
    (status ``ok``); otherwise ``status='unavailable'`` with ``summary=None``
    and a fixed secret-free reason (``store_missing``/``store_unavailable``/
    ``store_corrupt``/``schema_incomplete``/``component_unavailable``).
  * ``health`` — full own-tenant health aggregator envelope nested under
    ``summary``, section ``status`` equal to its ``overall_status``
    (``healthy``/``degraded``/``unavailable``); when unavailable a fixed
    secret-free section ``reason`` is derived from the components.
  * ``audit_integrity`` — mirror ``verify_chain(tenant_id)`` projection:
    ``status='verified'`` (``ok=True``), ``status='tampered'`` (``ok=False``,
    ``tamper_detected=True``, fixed tamper reason and ``broken_at``) or
    ``status='unavailable'`` with fixed reason. Tamper status is per-tenant
    and surfaced honestly; no entry rows/content are returned.
  Component failures are isolated: a missing/corrupt/incomplete component
  degrades only its section while other sections still report.
- Overall status: ``tampered`` if audit chain tampered; else ``unavailable``
  if all three sections unavailable; else ``healthy`` only when agents
  ``ok``/health ``healthy``/audit ``verified``; else ``degraded``.
- Every output is deterministic for the same tenant/paths/clock/at, carries
  fixed ``sections_order``/``agent_order``/component labels, explicit
  ``read_only``/``mutation_performed``/``external_calls=0``/``network_used=
  False``/``llm_used=False``/``synthetic_only``/``pilot_ready=False``/
  ``not_yet_ready_for_pilots=True`` flags and preserved nested modelled/
  synthetic labels. No sending, network, provider/LLM, email, deployment or
  external call exists. Secrets are never stored or echoed; fixed secret-free
  errors expose ``status``/``code``. Synthetic/local use only; **NOT YET READY
  FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path
import re
import sqlite3
import time

from . import pilot_access_agent as access
from . import pilot_agent_facade as facade
from . import pilot_agent_health as health
from . import pilot_closure_predictor as predictor
from . import pilot_decision_briefs as briefs
from . import pilot_signal_watcher as watcher
from . import pilot_supplier_chaser as chaser
from . import pilot_tenant_audit_mirror as mirror

SUMMARY_FORMAT = 'atlasiq-pilot-operator-summary'
SUMMARY_VERSION = 1
SECTION_ORDER = ('agents', 'health', 'audit_integrity')
AGENT_ORDER = facade.AGENT_ORDER
HEALTH_AGENT_ORDER = health.AGENT_NAMES
OVERALL_STATUSES = ('healthy', 'degraded', 'tampered', 'unavailable')
REASONS = (
    'store_missing',
    'store_unavailable',
    'store_corrupt',
    'schema_incomplete',
    'component_unavailable',
)
TAMPER_REASONS = ('sequence_gap', 'prev_hash_mismatch', 'hash_mismatch')
MAX_TENANT_ID_LENGTH = 200
MAX_PATH_LENGTH = 4096
LABELS = ['synthetic_only', 'modelled', 'read_only']
OPERATOR_NOTICE = (
    'Read-only tenant-scoped operator summary composed from existing agent '
    'facade, agent health and tenant audit mirror verification status only; '
    'no mutation, network, LLM/provider, email, sending or external action; '
    'synthetic/modelled labels preserved; NOT YET READY FOR PILOTS.'
)
AGENTS_UNAVAILABLE_NOTICE = (
    'Agent facade section unavailable; no tenant agent data returned.'
)
HEALTH_UNAVAILABLE_NOTICE = (
    'Agent health section unavailable; fixed secret-free reason only.'
)
AUDIT_UNAVAILABLE_NOTICE = (
    'Tenant audit mirror verification unavailable; fixed secret-free reason only.'
)

_AGENT_REQUIRED_TABLES = frozenset({
    watcher.SIGNALS_TABLE, watcher.EVENTS_TABLE,
    access.RULES_TABLE, access.ROUTE_READINESS_TABLE,
    access.CONDITIONS_TABLE, access.CLEARANCES_TABLE, access.PACKS_TABLE,
    access.PACK_DOCUMENTS_TABLE, access.EVENTS_TABLE,
    briefs.DECISIONS_TABLE, briefs.OUTCOMES_TABLE, briefs.LEDGER_TABLE,
    briefs.EVENTS_TABLE,
    predictor.EVENTS_TABLE, predictor.PREDICTIONS_TABLE,
    predictor.OUTCOMES_TABLE, predictor.AUDIT_TABLE,
    chaser.ITEMS_TABLE, chaser.DRAFTS_TABLE, chaser.RESPONSES_TABLE,
    chaser.EVENTS_TABLE,
})
_MIRROR_REQUIRED_OBJECTS = frozenset({
    mirror.MIRROR_TABLE,
    'idx_pilot_tenant_audit_mirror_tenant',
    'idx_pilot_tenant_audit_mirror_module',
    'trg_pilot_tenant_audit_mirror_no_update',
    'trg_pilot_tenant_audit_mirror_no_delete',
})
_ALLOWED_COMPONENT_REASONS = frozenset(REASONS)

_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}|'
    r'eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
)


class OperatorSummaryError(ValueError):
    """Fixed secret-free operator summary error base."""

    status = 400
    code = 'operator_summary_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class OperatorSummaryValidationError(OperatorSummaryError):
    status = 422
    code = 'operator_summary_validation_error'


class OperatorSummarySecretError(OperatorSummaryError):
    status = 400
    code = 'operator_summary_secret_rejected'


class OperatorSummaryNotFoundError(OperatorSummaryError):
    status = 404
    code = 'operator_summary_not_found'


class OperatorSummaryStorageError(OperatorSummaryError):
    status = 503
    code = 'operator_summary_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _clean_tenant_id(tenant_id, label='tenant_id'):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or not _valid_utf8(tenant_id)
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise OperatorSummaryValidationError(
            f'A valid {label} is required')
    if _SECRET_TEXT.search(tenant_id):
        raise OperatorSummarySecretError(
            f'{label} must not contain secret-like values')
    return tenant_id


def _clean_path(value, label='path'):
    if (not isinstance(value, (str, Path)) or not str(value)
            or len(str(value)) > MAX_PATH_LENGTH):
        raise OperatorSummaryValidationError(f'{label} is invalid')
    try:
        return Path(value)
    except (TypeError, ValueError):
        raise OperatorSummaryValidationError(f'{label} is invalid') from None


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80 or _has_control(value):
            raise ValueError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ValueError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ValueError(label) from None
    else:
        raise ValueError(label)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(label)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError(label) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _probe_sqlite(path, required_objects):
    """Read-only existence/corruption/schema probe; never writes or creates."""
    p = Path(path)
    try:
        if p.is_symlink():
            return 'store_unavailable'
        if not p.exists():
            return 'store_missing'
        if not p.is_file():
            return 'store_unavailable'
        uri = p.absolute().as_uri() + '?mode=ro'
        connection = sqlite3.connect(uri, uri=True, timeout=1.0)
    except (OSError, ValueError, sqlite3.Error):
        return 'store_corrupt'
    try:
        connection.execute('PRAGMA query_only=ON')
        rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','index','trigger')"
        ).fetchall()
        names = {row[0] for row in rows if isinstance(row[0], str)}
    except sqlite3.Error:
        return 'store_corrupt'
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass
    if not set(required_objects) <= names:
        return 'schema_incomplete'
    return None


def _common_reason(reasons):
    reasons = [r for r in reasons if isinstance(r, str)]
    if reasons and all(r == reasons[0] for r in reasons):
        if reasons[0] in _ALLOWED_COMPONENT_REASONS:
            return reasons[0]
    return 'component_unavailable'


class PilotOperatorSummaryComposer:
    """Compose read-only facade, health and audit-mirror verification sections."""

    SECTION_ORDER = SECTION_ORDER
    LABELS = tuple(LABELS)

    def __init__(self, path, *, health_path=None, audit_mirror_path=None,
                 now=None):
        if now is not None and not callable(now):
            raise OperatorSummaryValidationError('now must be callable')
        self._path = _clean_path(path, 'path')
        self._health_path = (
            self._path if health_path is None
            else _clean_path(health_path, 'health_path'))
        self._audit_mirror_path = (
            self._path if audit_mirror_path is None
            else _clean_path(audit_mirror_path, 'audit_mirror_path'))
        self._now = time.time if now is None else now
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
            raise OperatorSummaryStorageError(
                'Operator summary composer is closed')

    def _resolve_instant(self, at):
        if at is None:
            try:
                raw = self._now()
            except Exception:
                raise OperatorSummaryValidationError(
                    'Operator summary clock is invalid') from None
            try:
                return _coerce_instant(raw, 'clock')
            except ValueError:
                raise OperatorSummaryValidationError(
                    'Operator summary clock is invalid') from None
        try:
            return _coerce_instant(at, 'at')
        except ValueError:
            raise OperatorSummaryValidationError(
                'at must be a timezone-aware timestamp') from None

    @staticmethod
    def list_sections():
        return list(SECTION_ORDER)

    @staticmethod
    def operator_info():
        return {
            'format': SUMMARY_FORMAT,
            'version': SUMMARY_VERSION,
            'section_order': list(SECTION_ORDER),
            'section_count': len(SECTION_ORDER),
            'read_only': True,
            'mutation_performed': False,
            'external_calls': 0,
            'network_used': False,
            'llm_used': False,
            'synthetic_only': True,
            'modelled_labels_preserved': True,
            'pilot_ready': False,
            'not_yet_ready_for_pilots': True,
            'notice': OPERATOR_NOTICE,
        }

    @staticmethod
    def _section_envelope(section, status, *, available, reason,
                          notice, **payload):
        result = {
            'section': section,
            'status': status,
            'available': available,
            'reason': reason,
            'read_only': True,
            'synthetic_only': True,
            'external_calls': 0,
            'labels': list(LABELS),
            'notice': notice,
        }
        result.update(payload)
        return result

    def _unavailable_agents_section(self, reason):
        return self._section_envelope(
            'agents', 'unavailable', available=False, reason=reason,
            notice=AGENTS_UNAVAILABLE_NOTICE, summary=None,
            agent_order=list(AGENT_ORDER), agent_count=len(AGENT_ORDER))

    def _agents_section(self, tenant_id, moment):
        reason = _probe_sqlite(self._path, _AGENT_REQUIRED_TABLES)
        if reason is not None:
            return self._unavailable_agents_section(reason)
        facade_obj = None
        try:
            facade_obj = facade.PilotAgentFacade(
                self._path, now=self._now)
            summary = facade_obj.tenant_summary(
                tenant_id, principal_tenant=tenant_id, at=moment)
            if (not isinstance(summary, dict)
                    or summary.get('tenant_id') != tenant_id
                    or summary.get('agent_order') != list(AGENT_ORDER)):
                return self._unavailable_agents_section(
                    'component_unavailable')
        except Exception:
            return self._unavailable_agents_section('component_unavailable')
        finally:
            if facade_obj is not None:
                try:
                    facade_obj.close()
                except Exception:
                    pass
        return self._section_envelope(
            'agents', 'ok', available=True, reason=None,
            notice=summary.get('notice', facade.FACADE_NOTICE),
            summary=summary,
            agent_order=list(summary['agent_order']),
            agent_count=summary['agent_count'],
            modelled_and_measured_labels_preserved=bool(
                summary.get('modelled_and_measured_labels_preserved')))

    def _health_section(self, tenant_id, moment):
        try:
            aggregator = health.PilotAgentHealthAggregator(
                self._health_path, now=self._now)
            envelope = aggregator.tenant_health(tenant_id, at=moment)
        except Exception:
            return self._section_envelope(
                'health', 'unavailable', available=False,
                reason='component_unavailable',
                notice=HEALTH_UNAVAILABLE_NOTICE, summary=None,
                agent_order=list(HEALTH_AGENT_ORDER),
                agent_count=len(HEALTH_AGENT_ORDER),
                counts={'healthy': 0, 'degraded': 0, 'unavailable': 6})
        status = envelope.get('overall_status')
        if status not in health.STATUSES:
            status = 'unavailable'
        reason = None
        if status == 'unavailable':
            reason = _common_reason([
                component.get('reason') for component in envelope.get(
                    'agents', [])])
        return self._section_envelope(
            'health', status, available=(status != 'unavailable'),
            reason=reason, notice=envelope.get(
                'notice', health.HEALTH_NOTICE),
            summary=envelope,
            agent_order=[component['agent']
                         for component in envelope.get('agents', [])],
            agent_count=len(envelope.get('agents', [])),
            counts=envelope.get('counts'),
            labels_preserved=envelope.get('labels'),
            pilot_ready=False)

    def _unavailable_audit_section(self, reason):
        return self._section_envelope(
            'audit_integrity', 'unavailable', available=False,
            reason=reason, notice=AUDIT_UNAVAILABLE_NOTICE, ok=None,
            tamper_detected=None, checked=None, broken_at=None,
            local_hash_chain=None, tamper_reason=None)

    def _audit_section(self, tenant_id):
        reason = _probe_sqlite(
            self._audit_mirror_path, _MIRROR_REQUIRED_OBJECTS)
        if reason is not None:
            return self._unavailable_audit_section(reason)
        mirror_obj = None
        try:
            mirror_obj = mirror.PilotTenantAuditMirror(
                self._audit_mirror_path, now=self._now)
            verified = mirror_obj.verify_chain(tenant_id)
            if (not isinstance(verified, dict)
                    or type(verified.get('ok')) is not bool
                    or verified.get('tenant_id') != tenant_id):
                return self._unavailable_audit_section(
                    'component_unavailable')
        except Exception:
            return self._unavailable_audit_section('component_unavailable')
        finally:
            if mirror_obj is not None:
                try:
                    mirror_obj.close()
                except Exception:
                    pass
        checked = verified.get('checked')
        if type(checked) is not int or checked < 0:
            checked = None
        if verified['ok']:
            return self._section_envelope(
                'audit_integrity', 'verified', available=True, reason=None,
                notice=mirror.MIRROR_NOTICE, ok=True,
                tamper_detected=False, checked=checked, broken_at=None,
                local_hash_chain=True, tamper_reason=None,
                tenant_id=tenant_id)
        tamper_reason = verified.get('reason')
        if tamper_reason not in TAMPER_REASONS:
            tamper_reason = 'hash_mismatch'
        broken_at = verified.get('broken_at')
        if type(broken_at) is not int or broken_at < 0:
            broken_at = None
        return self._section_envelope(
            'audit_integrity', 'tampered', available=True,
            reason=tamper_reason, notice=mirror.MIRROR_NOTICE, ok=False,
            tamper_detected=True, checked=checked, broken_at=broken_at,
            local_hash_chain=True, tamper_reason=tamper_reason,
            tenant_id=tenant_id)

    def tenant_summary(self, tenant_id, *, principal_tenant=None, at=None):
        """Compose one deterministic own-tenant read-only operator view."""
        self._require_open()
        tenant_id = _clean_tenant_id(tenant_id, 'tenant_id')
        if principal_tenant is not None:
            principal_tenant = _clean_tenant_id(
                principal_tenant, 'principal_tenant')
            if principal_tenant != tenant_id:
                raise OperatorSummaryNotFoundError(
                    'Tenant operator summary not found')
        moment = self._resolve_instant(at)
        sections = {
            'agents': self._agents_section(tenant_id, moment),
            'health': self._health_section(tenant_id, moment),
            'audit_integrity': self._audit_section(tenant_id),
        }
        ordered = {name: sections[name] for name in SECTION_ORDER}
        agents_status = ordered['agents']['status']
        health_status = ordered['health']['status']
        audit_status = ordered['audit_integrity']['status']
        if audit_status == 'tampered':
            overall = 'tampered'
        elif (agents_status == 'unavailable'
              and health_status == 'unavailable'
              and audit_status == 'unavailable'):
            overall = 'unavailable'
        elif (agents_status == 'ok' and health_status == 'healthy'
              and audit_status == 'verified'):
            overall = 'healthy'
        else:
            overall = 'degraded'
        available_sections = sum(
            1 for name in SECTION_ORDER if ordered[name]['available'])
        return {
            'format': SUMMARY_FORMAT,
            'version': SUMMARY_VERSION,
            'tenant_id': tenant_id,
            'evaluated_at': _iso(moment),
            'scope': 'tenant',
            'overall_status': overall,
            'section_order': list(SECTION_ORDER),
            'section_count': len(SECTION_ORDER),
            'sections': ordered,
            'counts': {
                'sections_total': len(SECTION_ORDER),
                'sections_available': available_sections,
                'sections_unavailable': len(SECTION_ORDER) - available_sections,
                'sections_ok': sum(
                    1 for name in SECTION_ORDER
                    if ordered[name]['status'] in (
                        'ok', 'healthy', 'verified')),
            },
            'labels': list(LABELS),
            'read_only': True,
            'mutation_performed': False,
            'external_calls': 0,
            'network_used': False,
            'llm_used': False,
            'synthetic_only': True,
            'modelled_labels_preserved': True,
            'pilot_ready': False,
            'not_yet_ready_for_pilots': True,
            'notice': OPERATOR_NOTICE,
        }

    summary = tenant_summary
    operator_summary = tenant_summary
    get_summary = tenant_summary
    compose = tenant_summary


OperatorSummaryComposer = PilotOperatorSummaryComposer
PilotOperatorSummary = PilotOperatorSummaryComposer

__all__ = [
    'SUMMARY_FORMAT', 'SUMMARY_VERSION', 'SECTION_ORDER', 'AGENT_ORDER',
    'HEALTH_AGENT_ORDER', 'OVERALL_STATUSES', 'REASONS', 'TAMPER_REASONS',
    'MAX_TENANT_ID_LENGTH', 'MAX_PATH_LENGTH', 'LABELS',
    'OPERATOR_NOTICE', 'AGENTS_UNAVAILABLE_NOTICE',
    'HEALTH_UNAVAILABLE_NOTICE', 'AUDIT_UNAVAILABLE_NOTICE',
    'OperatorSummaryError', 'OperatorSummaryValidationError',
    'OperatorSummarySecretError', 'OperatorSummaryNotFoundError',
    'OperatorSummaryStorageError', 'PilotOperatorSummaryComposer',
    'OperatorSummaryComposer', 'PilotOperatorSummary',
]
