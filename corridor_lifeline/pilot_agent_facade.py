"""Tenant-scoped read-only pilot agent facade (A504, stdlib only).

Integration facade ONLY (not another agent registry, not a database table
owner). Audited public read APIs of the five new agent modules before writing:
- ``pilot_signal_watcher`` (A499): ``PilotSignalWatcherRegistry`` persists
  tenant signals/events; read methods used: ``list_signals`` (plain list),
  ``list_history``/``list_audit`` (plain list). Public signal records carry
  caller-supplied-label flags, extraction basis (``deterministic_parser`` or
  ``llm_injected_transport``) and transport counts; no live feed/licence claim.
- ``pilot_access_agent`` (A500): ``PilotAccessAgent`` read methods used:
  ``list_rules``, ``list_route_readiness``, ``list_operating_conditions``,
  ``list_clearances``, ``list_permit_pack_drafts``, ``list_audit`` (dict with
  ``total``) and read-only ``assess_alternate_routes``; modelled RAV decisions
  are caller-rule based and never real legal advice.
- ``pilot_decision_briefs`` (A501): ``PilotDecisionBriefsRegistry`` read
  methods used: ``list_decisions``, ``savings_summary``, ``list_events``;
  savings stay strictly separated into ``modelled`` and ``measured`` bases and
  decisions never send/execute externally.
- ``pilot_closure_predictor`` (A502): ``PilotClosurePredictorStore`` read
  methods used: ``list_historical_events``, ``list_predictions``,
  ``estimate_duration_for_tenant``, ``run_calibration``, ``list_events``;
  results carry ``calibrated_probability=False`` / ``accuracy_claimed=False``
  and caller-supplied synthetic record labels.
- ``pilot_supplier_chaser`` (A503): ``PilotSupplierChaserStore`` read methods
  used: ``status_summary``, ``list_drafts``, ``list_responses``,
  ``list_events``; drafts are manual-copy human-approval metadata only, never
  sent, and no network/email call exists.

What this module provides:
- ``PilotAgentFacade(path, *, now=None)`` (aliases ``AgentFacade``,
  ``PilotAgentSummaryFacade``) opens the five existing private stores against
  ONE caller-supplied private SQLite path (future wiring passes the existing
  private ``pilot.sqlite3`` so existing backups cover all tables) and exposes
  only read-only composition helpers. It never calls create/ingest/record/
  approve/reject/execute/log/generate/set/delete methods on the agents.
- ``tenant_summary(tenant_id, *, principal_tenant=None, at=None)`` (aliases
  ``summary``/``agent_summary``/``summarize_tenant``/``get_summary``) returns
  one deterministic per-tenant summary with per-agent status, counts, compact
  modelled/measured/synthetic labels preserved from the source agents, and
  aggregate counts. Output contains counts/status/metadata only - never raw
  records, message bodies, notice text or identifiers.
- ``summarize_agent(tenant_id, agent_name, *, principal_tenant=None, at=None)``
  returns one agent section from the same read-only composition.
- Cross-tenant boundary: every underlying call filters by ``tenant_id``;
  optional ``principal_tenant`` is a caller-supplied boundary claim (NOT
  authentication - real HTTP wiring must derive it from the authenticated
  session) and a mismatch raises fixed generic
  ``AgentFacadeNotFoundError('Tenant agent summary not found')`` (404) with no
  tenant/data echo. Invalid/secret-like tenant ids raise fixed secret-free
  validation errors and never echo raw input.
- Fixed secret-free errors: ``AgentFacadeError``,
  ``AgentFacadeValidationError``, ``AgentFacadeSecretError``,
  ``AgentFacadeNotFoundError`` (404), ``AgentFacadeStorageError`` (503). Any
  underlying read/storage failure is wrapped into the fixed storage error;
  raw paths, SQLite details, tenant ids and secrets are never echoed.
- No mutation of agent state: summary calls only the read methods listed
  above; no audit row, counter, timestamp or record is written. Tests snapshot
  every table before/after and compare file bytes.
- Honesty: read-only, modelled/caller-supplied/synthetic labels preserved,
  no network/LLM/provider/email/sending/lodgement, no invented customers/
  licences/prices/accuracy, **NOT YET READY FOR PILOTS** retained.
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
import time

from . import pilot_access_agent
from . import pilot_closure_predictor
from . import pilot_decision_briefs
from . import pilot_signal_watcher
from . import pilot_supplier_chaser

SUMMARY_FORMAT = 'atlasiq-pilot-agent-facade-summary'
SUMMARY_VERSION = 1
AGENT_ORDER = (
    'signal_watcher',
    'access_agent',
    'decision_briefs',
    'closure_predictor',
    'supplier_chaser',
)
AGENTS = AGENT_ORDER
AGENT_MODULES = {
    'signal_watcher': 'corridor_lifeline.pilot_signal_watcher',
    'access_agent': 'corridor_lifeline.pilot_access_agent',
    'decision_briefs': 'corridor_lifeline.pilot_decision_briefs',
    'closure_predictor': 'corridor_lifeline.pilot_closure_predictor',
    'supplier_chaser': 'corridor_lifeline.pilot_supplier_chaser',
}
MAX_TENANT_ID_LENGTH = 200
DEFAULT_PAGE_LIMIT = 500
MAX_PAGES_PER_READ = 100
MAX_LIST_LIMIT = 500

FACADE_NOTICE = (
    'Read-only tenant agent summary composed from existing pilot agent '
    'modules; caller-supplied synthetic/modelled labels are preserved; no '
    'mutation, network, LLM, email, sending or lodgement is performed; NOT '
    'YET READY FOR PILOTS.'
)
LABEL_NOTICE = (
    'Modelled and measured labels are preserved exactly from the source '
    'agents; modelled values are never presented as measured or verified.'
)

_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|session|otp|bearer|'
    r'signature)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\bwhsec_[A-Za-z0-9_]+'
)


class AgentFacadeError(ValueError):
    """Base fixed secret-free facade error."""

    status = 400
    code = 'agent_facade_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class AgentFacadeValidationError(AgentFacadeError):
    status = 400
    code = 'agent_facade_validation_error'


class AgentFacadeSecretError(AgentFacadeValidationError):
    status = 400
    code = 'agent_facade_secret_rejected'


class AgentFacadeNotFoundError(AgentFacadeError):
    status = 404
    code = 'agent_facade_not_found'


class AgentFacadeStorageError(AgentFacadeError):
    status = 503
    code = 'agent_facade_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _clean_tenant_id(tenant_id, label='tenant_id'):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or not _valid_utf8(tenant_id)
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise AgentFacadeValidationError(f'A valid {label} is required')
    if _SECRET_TEXT.search(tenant_id):
        raise AgentFacadeSecretError(
            f'{label} must not contain secret-like values')
    return tenant_id


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise AgentFacadeValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise AgentFacadeValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not (number == number and abs(number) != float('inf')):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise AgentFacadeValidationError(label) from None
    else:
        raise AgentFacadeValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise AgentFacadeValidationError(label) from None


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


def _page_items(call):
    items = []
    limit = DEFAULT_PAGE_LIMIT
    for page_index in range(MAX_PAGES_PER_READ):
        result = call(limit, page_index * limit)
        if isinstance(result, dict) and isinstance(result.get('items'), list):
            page = result['items']
        elif isinstance(result, list):
            page = result
        else:
            raise AgentFacadeStorageError(
                'Agent facade storage unavailable')
        items.extend(page)
        if len(page) < limit:
            return items
    raise AgentFacadeStorageError('Agent facade storage unavailable')


def _page_count(call):
    return len(_page_items(call))


def _access_total(call):
    result = call(limit=1, offset=0)
    if isinstance(result, dict):
        total = result.get('total')
        if type(total) is int and total >= 0:
            return total
        items = result.get('items')
        if isinstance(items, list):
            if len(items) < 1:
                return 0
            # Access agent list methods always expose total; fall back to paging
            # only if a future read method omits it.
            return len(_page_items(
                lambda limit, offset: call(limit=limit, offset=offset)))
    raise AgentFacadeStorageError('Agent facade storage unavailable')


def _pick(mapping, keys):
    return {key: mapping.get(key) for key in keys}


class PilotAgentFacade:
    """Read-only facade composing the five tenant agent modules."""

    AGENT_ORDER = AGENT_ORDER
    AGENTS = AGENTS

    def __init__(self, path, *, now=None):
        if now is not None and not callable(now):
            raise AgentFacadeValidationError('now must be callable')
        self._now = time.time if now is None else now
        self._lock = None
        self._closed = False
        stores = []
        try:
            self.signal_watcher = (
                pilot_signal_watcher.PilotSignalWatcherRegistry(
                    path, now=now))
            stores.append(self.signal_watcher)
            self.access_agent = pilot_access_agent.PilotAccessAgent(
                path, now=now)
            stores.append(self.access_agent)
            self.decision_briefs = (
                pilot_decision_briefs.PilotDecisionBriefsRegistry(
                    path, now=now))
            stores.append(self.decision_briefs)
            self.closure_predictor = (
                pilot_closure_predictor.PilotClosurePredictorStore(
                    path, now=now))
            stores.append(self.closure_predictor)
            self.supplier_chaser = (
                pilot_supplier_chaser.PilotSupplierChaserStore(
                    path, now=now))
            stores.append(self.supplier_chaser)
            self._attr_map = {
                'signal_watcher': self.signal_watcher,
                'access_agent': self.access_agent,
                'decision_briefs': self.decision_briefs,
                'closure_predictor': self.closure_predictor,
                'supplier_chaser': self.supplier_chaser,
            }
        except Exception:
            for store in stores:
                try:
                    store.close()
                except Exception:
                    pass
            self._closed = True
            self._attr_map = {}
            raise AgentFacadeStorageError(
                'Agent facade storage unavailable') from None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        if self._closed:
            return
        self._closed = True
        for name in AGENT_ORDER:
            store = getattr(self, name, None)
            if store is not None:
                try:
                    store.close()
                except Exception:
                    pass

    def _require_open(self):
        if self._closed or not self._attr_map:
            raise AgentFacadeStorageError(
                'Agent facade storage is closed')

    def _clock_instant(self):
        try:
            raw = self._now()
        except Exception:
            raise AgentFacadeValidationError(
                'Agent facade clock is invalid') from None
        return _coerce_instant(raw, 'Agent facade clock is invalid')

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at must be a timezone-aware timestamp')

    def facade_info(self):
        """Return fixed read-only facade metadata."""
        return {
            'format': SUMMARY_FORMAT,
            'version': SUMMARY_VERSION,
            'agent_order': list(AGENT_ORDER),
            'agent_count': len(AGENT_ORDER),
            'agent_modules': dict(AGENT_MODULES),
            'read_only': True,
            'mutation_performed': False,
            'network_used': False,
            'llm_used': False,
            'external_calls': 0,
            'synthetic_only': True,
            'modelled_and_measured_labels_preserved': True,
            'not_yet_ready_for_pilots': True,
            'notice': FACADE_NOTICE,
        }

    @staticmethod
    def agent_names():
        return list(AGENT_ORDER)

    def _check_principal(self, tenant_id, principal_tenant):
        if principal_tenant is None:
            return
        principal = _clean_tenant_id(principal_tenant, 'principal_tenant')
        if principal != tenant_id:
            raise AgentFacadeNotFoundError(
                'Tenant agent summary not found')

    # ------------------------------------------------------------------
    # Per-agent read-only summaries
    # ------------------------------------------------------------------
    def _signal_watcher_section(self, tenant_id, at_iso):
        store = self.signal_watcher
        signals = _page_items(
            lambda limit, offset: store.list_signals(
                tenant_id, limit=limit, offset=offset))
        states = {
            state: sum(1 for item in signals if item.get('state') == state)
            for state in pilot_signal_watcher.LIFECYCLE_STATES
        }
        severities = {
            severity: sum(
                1 for item in signals if item.get('severity') == severity)
            for severity in pilot_signal_watcher.SEVERITIES
        }
        source_types = {
            source: sum(
                1 for item in signals if item.get('source_type') == source)
            for source in pilot_signal_watcher.SOURCE_TYPES
        }
        extraction_bases = {
            basis: sum(
                1 for item in signals
                if item.get('extraction_basis') == basis)
            for basis in pilot_signal_watcher.EXTRACTION_BASES
        }
        transport_calls = sum(
            int(item.get('transport_calls') or 0) for item in signals)
        events_total = _page_count(
            lambda limit, offset: store.list_history(
                tenant_id, limit=limit, offset=offset))
        total = len(signals)
        return {
            'agent': 'signal_watcher',
            'module': AGENT_MODULES['signal_watcher'],
            'status': 'ok',
            'data_state': 'empty' if total == 0 else 'populated',
            'read_only': True,
            'counts': {
                'signals_total': total,
                'by_state': states,
                'by_severity': severities,
                'by_source_type': source_types,
                'by_extraction_basis': extraction_bases,
                'active_signals': states.get('active', 0),
                'open_signals': (states.get('detected', 0)
                                 + states.get('active', 0)),
                'transport_calls_total': transport_calls,
                'audit_events': events_total,
            },
            'labels': {
                'caller_supplied_labels_only': True,
                'licence_verified': False,
                'live_feed_verified': False,
                'extraction_bases_preserved': dict(extraction_bases),
                'external_calls': 0,
            },
            'notice': pilot_signal_watcher.HONESTY_NOTICE,
        }

    def _access_agent_section(self, tenant_id, at_iso):
        store = self.access_agent
        rules_total = _access_total(
            lambda **kw: store.list_rules(tenant_id, **kw))
        readiness_snapshots = _access_total(
            lambda **kw: store.list_route_readiness(tenant_id, **kw))
        condition_snapshots = _access_total(
            lambda **kw: store.list_operating_conditions(tenant_id, **kw))
        clearances_total = _access_total(
            lambda **kw: store.list_clearances(tenant_id, **kw))
        packs_total = _access_total(
            lambda **kw: store.list_permit_pack_drafts(tenant_id, **kw))
        audit_total = _access_total(
            lambda **kw: store.list_audit(tenant_id, **kw))
        readiness = store.assess_alternate_routes(tenant_id, at=at_iso)
        readiness_summary = {
            'readiness': readiness.get('readiness'),
            'has_data': bool(readiness.get('has_data')),
            'group_count': readiness.get('count'),
            'route_count': readiness.get('route_count'),
            'alternate_usable': bool(readiness.get('alternate_usable')),
            'group_readiness_counts': dict(
                readiness.get('group_readiness_counts') or {}),
            'effective_state_counts': dict(
                readiness.get('effective_state_counts') or {}),
            'modelled': bool(readiness.get('modelled', True)),
            'synthetic_only': bool(readiness.get('synthetic_only', True)),
            'real_road_status_verified': bool(
                readiness.get('real_road_status_verified', False)),
            'external_calls': int(readiness.get('external_calls', 0)),
        }
        total_records = (
            rules_total + readiness_snapshots + condition_snapshots
            + clearances_total + packs_total)
        return {
            'agent': 'access_agent',
            'module': AGENT_MODULES['access_agent'],
            'status': 'ok',
            'data_state': 'empty' if total_records == 0 else 'populated',
            'read_only': True,
            'counts': {
                'rules_total': rules_total,
                'route_readiness_snapshots': readiness_snapshots,
                'operating_condition_snapshots': condition_snapshots,
                'clearances_total': clearances_total,
                'permit_pack_drafts': packs_total,
                'audit_events': audit_total,
            },
            'alternate_route_readiness': readiness_summary,
            'legality_engine': {
                'rules_engine': 'caller_supplied_rules_engine',
                'decision_source': 'caller_supplied_rules_only',
                'llm_used': False,
                'llm_decided': False,
                'modelled': True,
                'synthetic_only': True,
                'real_legal_advice': False,
                'real_authority_verified': False,
            },
            'permit_packs': {
                'drafts_total': packs_total,
                'draft_only': True,
                'lodged_count': 0,
                'lodgement_status': 'not_lodged',
                'human_lodges': True,
                'network_used': False,
            },
            'labels': {
                'modelled': True,
                'synthetic_only': True,
                'real_legal_advice': False,
                'real_permit_verified': False,
                'real_road_status_verified': False,
                'llm_used': False,
                'external_calls': 0,
            },
            'notice': pilot_access_agent.MODELLED_ONLY_NOTICE,
        }

    def _decision_briefs_section(self, tenant_id, at_iso):
        store = self.decision_briefs
        by_status = {
            status: _page_count(
                lambda limit, offset, status=status: store.list_decisions(
                    tenant_id, status=status, limit=limit, offset=offset))
            for status in pilot_decision_briefs.DECISION_STATUSES
        }
        total = sum(by_status.values())
        executed_items = _page_items(
            lambda limit, offset: store.list_decisions(
                tenant_id, status='executed', limit=limit, offset=offset))
        outcomes_logged = sum(
            1 for item in executed_items if item.get('outcome_logged'))
        savings = store.savings_summary(tenant_id)
        savings_public = {
            'modelled': savings.get('modelled'),
            'measured': savings.get('measured'),
            'strictly_separated': bool(savings.get('strictly_separated')),
            'combined_total_returned': bool(
                savings.get('combined_total_returned')),
            'notice': savings.get('notice'),
        }
        modelled_count = int(
            ((savings.get('modelled') or {}).get('entry_count')) or 0)
        measured_count = int(
            ((savings.get('measured') or {}).get('entry_count')) or 0)
        events_total = _page_count(
            lambda limit, offset: store.list_events(
                tenant_id, limit=limit, offset=offset))
        return {
            'agent': 'decision_briefs',
            'module': AGENT_MODULES['decision_briefs'],
            'status': 'ok',
            'data_state': 'empty' if total == 0 else 'populated',
            'read_only': True,
            'counts': {
                'decisions_total': total,
                'by_status': by_status,
                'outcomes_logged': outcomes_logged,
                'savings_entries_modelled': modelled_count,
                'savings_entries_measured': measured_count,
                'audit_events': events_total,
            },
            'savings_summary': savings_public,
            'labels': {
                'modelled_and_measured_strictly_separated': bool(
                    savings.get('strictly_separated')),
                'combined_total_returned': bool(
                    savings.get('combined_total_returned')),
                'modelled_basis_label': 'modelled',
                'measured_basis_label': 'measured',
                'predicted_label': 'modelled',
                'actual_label': 'measured',
                'record_source': 'caller_supplied_synthetic',
                'labels_only': True,
                'no_sending': True,
                'external_execution_performed': False,
                'measurement_verified': False,
            },
            'notice': pilot_decision_briefs.LEDGER_SUMMARY_NOTICE,
        }

    def _closure_predictor_section(self, tenant_id, at_iso):
        store = self.closure_predictor
        events_total = _page_count(
            lambda limit, offset: store.list_historical_events(
                tenant_id, limit=limit, offset=offset))
        predictions_total = _page_count(
            lambda limit, offset: store.list_predictions(
                tenant_id, limit=limit, offset=offset))
        audit_total = _page_count(
            lambda limit, offset: store.list_events(
                tenant_id, limit=limit, offset=offset))
        estimate = store.estimate_duration_for_tenant(tenant_id)
        calibration = store.run_calibration(tenant_id)
        estimate_public = _pick(estimate, (
            'status', 'reason', 'sample_count', 'p50_hours', 'p80_hours',
            'p25_hours', 'p75_hours', 'mean_hours', 'min_hours', 'max_hours',
            'iqr_hours', 'p50_p80_gap_hours', 'estimator', 'sparse_data',
            'honesty_flags', 'calibrated_probability', 'accuracy_claimed',
            'modelled_only', 'synthetic_only', 'record_source',
            'external_calls',
        ))
        calibration_public = _pick(calibration, (
            'status', 'reason', 'case_count', 'predictions_considered',
            'outcomes_matched', 'mean_predicted_probability',
            'observed_breach_rate', 'brier_score', 'expected_calibration_error',
            'sparse_data', 'honesty_flags', 'calibration_claimed',
            'calibrated_probability', 'accuracy_claimed', 'modelled_only',
            'synthetic_only', 'record_source', 'external_calls',
        ))
        total_records = events_total + predictions_total
        return {
            'agent': 'closure_predictor',
            'module': AGENT_MODULES['closure_predictor'],
            'status': 'ok',
            'data_state': 'empty' if total_records == 0 else 'populated',
            'read_only': True,
            'counts': {
                'historical_events': events_total,
                'predictions_total': predictions_total,
                'outcomes_matched': calibration.get('outcomes_matched'),
                'predictions_considered': calibration.get(
                    'predictions_considered'),
                'audit_events': audit_total,
            },
            'duration_estimate': estimate_public,
            'calibration': calibration_public,
            'labels': {
                'modelled_only': bool(estimate.get('modelled_only', True)),
                'synthetic_only': bool(estimate.get('synthetic_only', True)),
                'calibrated_probability': bool(
                    estimate.get('calibrated_probability', False)),
                'accuracy_claimed': bool(
                    estimate.get('accuracy_claimed', False)),
                'calibration_claimed': bool(
                    calibration.get('calibration_claimed', False)),
                'record_source': estimate.get('record_source'),
                'caller_supplied_only': True,
                'real_outcome_verified': False,
                'external_calls': 0,
            },
            'notice': pilot_closure_predictor.BACKTEST_NOTICE,
        }

    def _supplier_chaser_section(self, tenant_id, at_iso):
        store = self.supplier_chaser
        status_summary = store.status_summary(tenant_id, at=at_iso)
        drafts_by_status = {
            status: _page_count(
                lambda limit, offset, status=status: store.list_drafts(
                    tenant_id, status=status, limit=limit, offset=offset))
            for status in pilot_supplier_chaser.DRAFT_STATUSES
        }
        drafts_total = sum(drafts_by_status.values())
        responses_total = _page_count(
            lambda limit, offset: store.list_responses(
                tenant_id, limit=limit, offset=offset))
        events_total = _page_count(
            lambda limit, offset: store.list_events(
                tenant_id, limit=limit, offset=offset))
        chases_total = int(status_summary.get('total', 0))
        total_records = chases_total + drafts_total + responses_total
        return {
            'agent': 'supplier_chaser',
            'module': AGENT_MODULES['supplier_chaser'],
            'status': 'ok',
            'data_state': 'empty' if total_records == 0 else 'populated',
            'read_only': True,
            'counts': {
                'chases_total': chases_total,
                'by_status': {
                    status: int(status_summary.get(status, 0))
                    for status in pilot_supplier_chaser.CHASE_STATUSES
                },
                'by_timer_state': {
                    timer: int(status_summary.get(timer, 0))
                    for timer in ('scheduled', 'due', 'overdue')
                },
                'drafts_total': drafts_total,
                'drafts_by_status': drafts_by_status,
                'responses_total': responses_total,
                'audit_events': events_total,
            },
            'labels': {
                'caller_supplied_labels_only': True,
                'draft_approval_only': True,
                'sending_enabled': False,
                'human_approval_required': True,
                'approved_drafts_are_not_sent': True,
                'network_used': False,
                'draft_statuses': list(
                    pilot_supplier_chaser.DRAFT_STATUSES),
                'external_calls': 0,
            },
            'notice': (
                'Supplier chase records and draft messages are caller-supplied '
                'synthetic labels only; drafts require human approval and are '
                'never sent; no network or email action exists.'
            ),
        }

    def _agent_section(self, tenant_id, agent_name, at_iso):
        if agent_name == 'signal_watcher':
            return self._signal_watcher_section(tenant_id, at_iso)
        if agent_name == 'access_agent':
            return self._access_agent_section(tenant_id, at_iso)
        if agent_name == 'decision_briefs':
            return self._decision_briefs_section(tenant_id, at_iso)
        if agent_name == 'closure_predictor':
            return self._closure_predictor_section(tenant_id, at_iso)
        if agent_name == 'supplier_chaser':
            return self._supplier_chaser_section(tenant_id, at_iso)
        raise AgentFacadeValidationError('agent_name is invalid')

    def summarize_agent(self, tenant_id, agent_name, *,
                        principal_tenant=None, at=None):
        """Return one read-only agent section for an own tenant."""
        self._require_open()
        tenant_id = _clean_tenant_id(tenant_id)
        self._check_principal(tenant_id, principal_tenant)
        if not isinstance(agent_name, str) or agent_name not in AGENT_ORDER:
            raise AgentFacadeValidationError('agent_name is invalid')
        instant = self._resolve_instant(at)
        stamp = _iso(instant)
        try:
            return self._agent_section(tenant_id, agent_name, stamp)
        except AgentFacadeError:
            raise
        except Exception:
            raise AgentFacadeStorageError(
                'Agent facade storage unavailable') from None

    def tenant_summary(self, tenant_id, *, principal_tenant=None, at=None):
        """Return deterministic read-only per-tenant summary of all agents."""
        self._require_open()
        tenant_id = _clean_tenant_id(tenant_id)
        self._check_principal(tenant_id, principal_tenant)
        instant = self._resolve_instant(at)
        stamp = _iso(instant)
        agents = {}
        try:
            for name in AGENT_ORDER:
                agents[name] = self._agent_section(tenant_id, name, stamp)
        except AgentFacadeError:
            raise
        except Exception:
            raise AgentFacadeStorageError(
                'Agent facade storage unavailable') from None
        signal_counts = agents['signal_watcher']['counts']
        access_counts = agents['access_agent']['counts']
        decision_counts = agents['decision_briefs']['counts']
        closure_counts = agents['closure_predictor']['counts']
        chaser_counts = agents['supplier_chaser']['counts']
        total_records = (
            signal_counts['signals_total']
            + access_counts['rules_total']
            + access_counts['route_readiness_snapshots']
            + access_counts['operating_condition_snapshots']
            + access_counts['clearances_total']
            + access_counts['permit_pack_drafts']
            + decision_counts['decisions_total']
            + closure_counts['historical_events']
            + closure_counts['predictions_total']
            + chaser_counts['chases_total']
            + chaser_counts['drafts_total']
            + chaser_counts['responses_total'])
        total_audit_events = (
            signal_counts['audit_events']
            + access_counts['audit_events']
            + decision_counts['audit_events']
            + closure_counts['audit_events']
            + chaser_counts['audit_events'])
        return {
            'format': SUMMARY_FORMAT,
            'version': SUMMARY_VERSION,
            'tenant_id': tenant_id,
            'evaluated_at': stamp,
            'read_only': True,
            'mutation_performed': False,
            'network_used': False,
            'llm_used': False,
            'external_calls': 0,
            'synthetic_only': True,
            'modelled_and_measured_labels_preserved': True,
            'not_yet_ready_for_pilots': True,
            'notice': FACADE_NOTICE,
            'label_notice': LABEL_NOTICE,
            'agent_order': list(AGENT_ORDER),
            'agent_count': len(AGENT_ORDER),
            'agents': agents,
            'per_agent_status': {
                name: agents[name]['status'] for name in AGENT_ORDER},
            'per_agent_data_state': {
                name: agents[name]['data_state'] for name in AGENT_ORDER},
            'aggregate': {
                'agents_ok': sum(
                    1 for name in AGENT_ORDER
                    if agents[name]['status'] == 'ok'),
                'agents_unavailable': sum(
                    1 for name in AGENT_ORDER
                    if agents[name]['status'] != 'ok'),
                'agents_with_data': sum(
                    1 for name in AGENT_ORDER
                    if agents[name]['data_state'] == 'populated'),
                'total_tracked_records': total_records,
                'total_audit_events': total_audit_events,
                'has_any_data': total_records > 0 or total_audit_events > 0,
            },
            'labels': {
                'preserved': True,
                'modelled_and_measured_separated': bool(
                    agents['decision_briefs']['savings_summary']
                    ['strictly_separated']),
                'modelled_labels': [
                    'access_agent.modelled decisions',
                    'decision_briefs.savings_summary.modelled',
                    'decision_briefs.predicted_label=modelled',
                    'closure_predictor.modelled_only',
                    'signal_watcher.caller_supplied_labels_only',
                    'supplier_chaser.draft_approval_only',
                ],
                'measured_labels': [
                    'decision_briefs.savings_summary.measured',
                    'decision_briefs.actual_label=measured',
                ],
                'synthetic_labels': [
                    'all agents: synthetic_only/caller_supplied source flags',
                    'closure_predictor.record_source=caller_supplied_synthetic',
                ],
                'draft_only_labels': [
                    'access_agent.permit_packs.lodgement_status=not_lodged',
                    'supplier_chaser.draft_approval_only',
                    'supplier_chaser.sending_enabled=False',
                ],
                'no_verification_claims': [
                    'signal_watcher.licence_verified=False',
                    'signal_watcher.live_feed_verified=False',
                    'access_agent.real_legal_advice=False',
                    'access_agent.real_road_status_verified=False',
                    'decision_briefs.measurement_verified=False',
                    'closure_predictor.calibrated_probability=False',
                    'closure_predictor.accuracy_claimed=False',
                    'supplier_chaser.sending_enabled=False',
                ],
                'external_calls': 0,
                'network_used': False,
                'llm_used': False,
            },
        }

    summary = tenant_summary
    agent_summary = tenant_summary
    summarize_tenant = tenant_summary
    get_summary = tenant_summary
    summarize = tenant_summary


AgentFacade = PilotAgentFacade
PilotAgentSummaryFacade = PilotAgentFacade
PilotAgentFacadeStore = PilotAgentFacade

__all__ = [
    'SUMMARY_FORMAT', 'SUMMARY_VERSION', 'AGENT_ORDER', 'AGENTS',
    'AGENT_MODULES', 'MAX_TENANT_ID_LENGTH', 'DEFAULT_PAGE_LIMIT',
    'MAX_PAGES_PER_READ', 'MAX_LIST_LIMIT', 'FACADE_NOTICE', 'LABEL_NOTICE',
    'AgentFacadeError', 'AgentFacadeValidationError', 'AgentFacadeSecretError',
    'AgentFacadeNotFoundError', 'AgentFacadeStorageError',
    'PilotAgentFacade', 'AgentFacade', 'PilotAgentSummaryFacade',
    'PilotAgentFacadeStore',
]
