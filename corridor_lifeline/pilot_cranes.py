"""Tenant-scoped pilot crane registry backend (A410, stdlib only; composes A405).

Audit of related pilot lifting/asset/inspection modules before this module
(2026-12-22):
- ``pilot_lifting_equipment.py`` (A405, ``PilotLiftingEquipmentRegistry:617``)
  ALREADY implements tenant-scoped lifting-equipment records with the exact
  underlying capability requested for cranes: caller-supplied bounded
  ``asset_label``/``equipment_type_label``/``site_label``, strictly positive
  bounded ``rated_capacity_value`` + ``capacity_unit_label``,
  ``inspection_due_date``, caller-supplied ``warning_days``, deterministic
  due/overdue flags, ``in_service``/``quarantined``/``retired`` registers,
  list/filter/pagination, due/overdue queries, append-only history and
  deterministic site/type/status rollups in private SQLite 0600/0700 via
  ``prepare_private_sqlite`` with strict tenant isolation and no delete.
  A410 therefore **composes A405 instead of duplicating its storage,
  validation, due arithmetic, rollups or triggers**, adds NO new tables/IDs
  and does not edit A405. Crane records are persisted in the existing private
  ``pilot_lifting_equipment`` rows and ``pilot_lifting_equipment_events``
  history (sharing the existing ``pilot.sqlite3`` backup/restore data set).
- ``pilot_scaffolding.py`` (A406) stores scaffolding structure/site/type
  labels with erected/in_use/quarantined/dismantled lifecycle and warning
  windows; it has no crane asset/rated-capacity/unit metadata. It is not
  duplicated or edited.
- ``pilot_inspections.py`` (A367) stores asset inspection due/completed dates
  and results; ``pilot_permits.py`` (A373) stores permit labels/dates;
  ``pilot_equipment_hire.py`` (A394) stores equipment hire windows/rates;
  neither stores crane rated-capacity/unit assets or crane site/type/status
  rollups. Repo-wide grep found no ``pilot_cranes.py``/crane-registry
  capability and both new paths were free on origin.

Honesty boundary (caller-supplied labels/values only):
- A410 exposes a crane-oriented facade over A405's exact caller-supplied
  metadata: asset label, crane-type label, site label, rated-capacity value
  and unit label, inspection-due date label, warning-days window,
  in_service/quarantined/retired status label. No real inspection,
  certification, load test, compliance/regulatory determination, safety
  sign-off, authority contact or external call is made or claimed; all due
  flags are deterministic calendar arithmetic against the injected clock or
  explicit aware ``at``. Public views preserve A405 honesty flags
  (``record_source='caller_supplied_synthetic'``, ``caller_supplied_only=True``,
  ``real_inspection_verified=False``, ``live_equipment_integration=False``,
  ``caller_supplied_notice`` and ``external_calls=0``). No real people/PII,
  contacts, secrets, customers, prices, costs, currencies, certificate/serial
  numbers or free-text notes exist.

Public composed contract (stdlib only; synthetic/local use):
- Re-exported A405 constants/aliases: ``CRANE_STATUSES=(
  'in_service','quarantined','retired')``,
  ``CRANE_LEGAL_TRANSITIONS={'in_service':('quarantined','retired'),
  'quarantined':('in_service','retired'),'retired':()}``,
  ``CRANE_DUE_STATES=('not_due','due_soon','due_today','overdue')``,
  ``CRANE_GROUP_BYS=('site','crane_type','status')``,
  ``DEFAULT_WARNING_DAYS=30``, ``MAX_WARNING_DAYS=3650``,
  ``MAX_RATED_CAPACITY=Decimal('1000000000')``, ``MAX_DECIMAL_PLACES=6``,
  ``DEFAULT_MAX_CRANES_PER_TENANT=2000`` /
  ``HARD_MAX_CRANES_PER_TENANT=5000``, ``CRANE_ID_PREFIX='lft_'`` (composed
  A405 storage ids retained), ``CRANE_ID_PATTERN=r'^lft_[0-9a-f]{24}$'``,
  ``CALLER_SUPPLIED_NOTICE`` and label/list bounds.
- ``CraneError``/``CraneValidationError``/``CraneSecretError``/
  ``CranePIIError``/``CraneNotFoundError``/``CraneConflictError``/
  ``CraneStateError``/``CraneLimitError``/``CraneStorageError`` are exact
  aliases of A405's fixed secret-free error classes (one error taxonomy; raw
  inputs never echoed).
- ``PilotCraneRegistry(path, *, now=None, id_generator=None,
  max_cranes_per_tenant=2000)`` (aliases ``CraneRegistry``,
  ``PilotCraneStore``, ``CraneStore``) owns an internal
  ``PilotLiftingEquipmentRegistry`` sharing existing private SQLite prepared
  via ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  fail closed; closed stores refuse work; per-tenant crane cap). No new
  database file or table is created; future wiring may pass existing private
  ``pilot.sqlite3`` so existing backup sets already include both A405 tables.
- ``create_crane(tenant_id, *, asset_label, crane_type_label, site_label,
  rated_capacity_value, capacity_unit_label, inspection_due_date,
  warning_days=30, actor=None, at=None, crane_id=None, **extra)`` rejects
  unsupported extra fields with fixed ``'Unsupported fields are not
  accepted'`` and delegates all A405 validation/storage (unique asset label
  and explicit id per tenant -> ``CraneConflictError``; cap ->
  ``CraneLimitError``). Returns the crane view of the public record with
  ``crane_id`` (same stored ``lft_...`` id) and ``crane_type_label`` instead
  of A405's equipment names; all other keys/flags/due fields unchanged.
- ``get_crane(tenant_id, crane_id, *, at=None)`` returns crane view or None
  foreign/missing. ``list_cranes(tenant_id, *, status=None,
  crane_type_label=None, site_label=None, due=None, limit=200, offset=0,
  at=None)`` returns ``{'items','count','evaluated_at'}`` ordered
  ``created_at DESC, crane_id ASC`` with A405-validated status, normalized
  crane-type/site filters, boolean due filter and strict pagination.
- ``list_due_cranes(tenant_id, *, overdue_only=False, include_retired=False,
  site_label=None, crane_type_label=None, limit=200, offset=0, at=None)``
  (aliases ``due_cranes``/``inspection_due``) returns due-soon/overdue crane
  views ordered ``(days_until_due ASC, crane_id ASC)`` (retired excluded
  unless ``include_retired=True``; overdue-only when ``overdue_only=True``).
- Lifecycle: ``update_status(tenant_id, crane_id, status, *, actor=None,
  at=None, **extra)`` plus wrappers ``quarantine_crane``,
  ``reinstate_crane``/``return_to_service`` and ``retire_crane`` delegate
  A405 legal transitions (in_service -> quarantined|retired, quarantined ->
  in_service|retired, retired terminal; same status idempotent no-op);
  illegal/retired transitions raise ``CraneStateError``; unknown/foreign id
  raises generic ``CraneNotFoundError('Lifting equipment not found')``.
- ``rollup_cranes(tenant_id, *, group_by='site', status=None,
  crane_type_label=None, site_label=None, due=None, at=None)`` (aliases
  ``rollup``/``summary``) accepts group_by in ``('site','crane_type',
  'status')`` (also ``'type'``/``'equipment_type'`` aliases normalized to
  ``crane_type``) and returns the A405 deterministic rollup with crane count
  keys: ``tenant_id``, ``evaluated_at``, ``group_by``, ``groups`` (each
  ``group_key``, ``label``, ``crane_count``, ``in_service_count``,
  ``quarantined_count``, ``retired_count``, ``due_soon_count``,
  ``overdue_count``, ``due_count``), ``group_count``, ``total_cranes``,
  status counts, due/overdue/due counts. Wrappers ``site_rollup``,
  ``type_rollup`` and ``status_rollup`` delegate.
- ``list_events(tenant_id, *, crane_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns
  ``{'items','count'}`` chronological own-tenant append-only crane audit
  events (event keys ``event_id``, ``tenant_id``, ``crane_id``, ``action``,
  ``actor``, ``at``, ``detail``); detail keys are A405 structural snapshots
  with ``equipment_type_label`` -> ``crane_type_label`` and ``raw_status``
  -> ``status`` renames only.
- Strict tenant isolation, retention/no-delete, SQLite append-only/immutable
  triggers, injected UTC clock and explicit aware ``at`` precision, fixed
  secret-free errors and synthetic-only honesty all come directly from A405
  without reimplementation. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from . import pilot_lifting_equipment as _lifting
from .pilot_lifting_equipment import (
    CALLER_SUPPLIED_NOTICE,
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_EQUIPMENT_PER_TENANT,
    DEFAULT_WARNING_DAYS,
    DUE_STATES,
    EQUIPMENT_ID_PATTERN,
    EQUIPMENT_ID_PREFIX,
    EQUIPMENT_TABLE,
    EVENTS_TABLE,
    GROUP_BYS,
    HARD_MAX_EQUIPMENT_PER_TENANT,
    LEGAL_TRANSITIONS,
    MAX_ACTOR_CHARS,
    MAX_CAPACITY,
    MAX_DECIMAL_PLACES,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_TENANT_ID_LENGTH,
    MAX_UNIT_LABEL_CHARS,
    MAX_WARNING_DAYS,
    REDACTED,
    STATUSES,
    LiftingEquipmentConflictError,
    LiftingEquipmentError,
    LiftingEquipmentLimitError,
    LiftingEquipmentNotFoundError,
    LiftingEquipmentPIIError,
    LiftingEquipmentSecretError,
    LiftingEquipmentStateError,
    LiftingEquipmentStorageError,
    LiftingEquipmentValidationError,
    PilotLiftingEquipmentRegistry,
)

CRANE_STATUSES = STATUSES
CRANE_LEGAL_TRANSITIONS = LEGAL_TRANSITIONS
CRANE_DUE_STATES = DUE_STATES
CRANE_GROUP_BYS = ('site', 'crane_type', 'status')
MAX_RATED_CAPACITY = MAX_CAPACITY
DEFAULT_MAX_CRANES_PER_TENANT = DEFAULT_MAX_EQUIPMENT_PER_TENANT
HARD_MAX_CRANES_PER_TENANT = HARD_MAX_EQUIPMENT_PER_TENANT
CRANE_ID_PREFIX = EQUIPMENT_ID_PREFIX
CRANE_ID_PATTERN = EQUIPMENT_ID_PATTERN
CRANE_TABLE = EQUIPMENT_TABLE
CRANE_EVENTS_TABLE = EVENTS_TABLE

CraneError = LiftingEquipmentError
CraneValidationError = LiftingEquipmentValidationError
CraneSecretError = LiftingEquipmentSecretError
CranePIIError = LiftingEquipmentPIIError
CraneNotFoundError = LiftingEquipmentNotFoundError
CraneConflictError = LiftingEquipmentConflictError
CraneStateError = LiftingEquipmentStateError
CraneLimitError = LiftingEquipmentLimitError
CraneStorageError = LiftingEquipmentStorageError

_GROUP_BY_MAP = {
    'site': 'site',
    'crane_type': 'equipment_type',
    'type': 'equipment_type',
    'equipment_type': 'equipment_type',
    'status': 'status',
}


class PilotCraneRegistry:
    """Crane-oriented facade over the A405 tenant lifting-equipment backend."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_cranes_per_tenant=DEFAULT_MAX_CRANES_PER_TENANT):
        self._inner = PilotLiftingEquipmentRegistry(
            path, now=now, id_generator=id_generator,
            max_equipment_per_tenant=max_cranes_per_tenant)
        self.path = self._inner.path
        self.max_cranes_per_tenant = self._inner.max_equipment_per_tenant
        self.max_equipment_per_tenant = self._inner.max_equipment_per_tenant
        self._closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        self._closed = True
        self._inner.close()

    @staticmethod
    def _crane_view(item):
        if item is None:
            return None
        view = dict(item)
        view['crane_id'] = view.pop('equipment_id')
        view['crane_type_label'] = view.pop('equipment_type_label')
        return view

    @staticmethod
    def _event_view(event):
        view = dict(event)
        view['crane_id'] = view.pop('equipment_id')
        detail = dict(view.get('detail') or {})
        if 'equipment_type_label' in detail:
            detail['crane_type_label'] = detail.pop(
                'equipment_type_label')
        if 'raw_status' in detail:
            detail['status'] = detail.pop('raw_status')
        view['detail'] = detail
        return view

    def create_crane(self, tenant_id, *, asset_label, crane_type_label,
                     site_label, rated_capacity_value, capacity_unit_label,
                     inspection_due_date, warning_days=DEFAULT_WARNING_DAYS,
                     actor=None, at=None, crane_id=None, **extra):
        """Delegate one caller-supplied crane record to A405, crane view."""
        if extra:
            raise CraneValidationError('Unsupported fields are not accepted')
        record = self._inner.create_equipment(
            tenant_id, asset_label=asset_label,
            equipment_type_label=crane_type_label, site_label=site_label,
            rated_capacity_value=rated_capacity_value,
            capacity_unit_label=capacity_unit_label,
            inspection_due_date=inspection_due_date,
            warning_days=warning_days, actor=actor, at=at,
            equipment_id=crane_id)
        return self._crane_view(record)

    def get_crane(self, tenant_id, crane_id, *, at=None):
        """Return own-tenant crane view or None foreign/missing."""
        return self._crane_view(
            self._inner.get_equipment(tenant_id, crane_id, at=at))

    def list_cranes(self, tenant_id, *, status=None, crane_type_label=None,
                    site_label=None, due=None, limit=DEFAULT_LIST_LIMIT,
                    offset=0, at=None):
        """List own-tenant crane views deterministically with computed flags."""
        result = self._inner.list_equipment(
            tenant_id, status=status,
            equipment_type_label=crane_type_label, site_label=site_label,
            due=due, limit=limit, offset=offset, at=at)
        return {
            'items': [self._crane_view(item) for item in result['items']],
            'count': result['count'],
            'evaluated_at': result['evaluated_at'],
        }

    def list_due_cranes(self, tenant_id, *, overdue_only=False,
                        include_retired=False, site_label=None,
                        crane_type_label=None, limit=DEFAULT_LIST_LIMIT,
                        offset=0, at=None):
        """List due-soon/overdue own-tenant crane views deterministically."""
        result = self._inner.list_due_equipment(
            tenant_id, overdue_only=overdue_only,
            include_retired=include_retired, site_label=site_label,
            equipment_type_label=crane_type_label, limit=limit,
            offset=offset, at=at)
        return {
            'items': [self._crane_view(item) for item in result['items']],
            'count': result['count'],
            'evaluated_at': result['evaluated_at'],
        }

    due_cranes = list_due_cranes
    inspection_due = list_due_cranes

    def update_status(self, tenant_id, crane_id, status, *, actor=None,
                      at=None, **extra):
        """Delegate one legal crane status transition to A405."""
        if extra:
            raise CraneValidationError('Unsupported fields are not accepted')
        return self._crane_view(self._inner.set_status(
            tenant_id, crane_id, status, actor=actor, at=at))

    def quarantine_crane(self, tenant_id, crane_id, *, actor=None, at=None,
                         **extra):
        return self.update_status(
            tenant_id, crane_id, 'quarantined', actor=actor, at=at, **extra)

    def reinstate_crane(self, tenant_id, crane_id, *, actor=None, at=None,
                        **extra):
        return self.update_status(
            tenant_id, crane_id, 'in_service', actor=actor, at=at, **extra)

    def retire_crane(self, tenant_id, crane_id, *, actor=None, at=None,
                     **extra):
        return self.update_status(
            tenant_id, crane_id, 'retired', actor=actor, at=at, **extra)

    return_to_service = reinstate_crane
    mark_in_service = reinstate_crane

    def rollup_cranes(self, tenant_id, *, group_by='site', status=None,
                      crane_type_label=None, site_label=None, due=None,
                      at=None):
        """Delegate deterministic crane rollups to A405 rollup_equipment."""
        if not isinstance(group_by, str) or group_by not in _GROUP_BY_MAP:
            raise CraneValidationError(
                'group_by must be one of: site, crane_type, status')
        inner_group = _GROUP_BY_MAP[group_by]
        raw = self._inner.rollup_equipment(
            tenant_id, group_by=inner_group, status=status,
            equipment_type_label=crane_type_label, site_label=site_label,
            due=due, at=at)
        groups = []
        for group in raw['groups']:
            item = dict(group)
            item['crane_count'] = item.pop('equipment_count')
            groups.append(item)
        return {
            'tenant_id': raw['tenant_id'],
            'evaluated_at': raw['evaluated_at'],
            'group_by': 'crane_type' if inner_group == 'equipment_type'
                        else inner_group,
            'groups': groups,
            'group_count': raw['group_count'],
            'total_cranes': raw['total_equipment'],
            'in_service_count': raw['in_service_count'],
            'quarantined_count': raw['quarantined_count'],
            'retired_count': raw['retired_count'],
            'due_soon_count': raw['due_soon_count'],
            'overdue_count': raw['overdue_count'],
            'due_count': raw['due_count'],
        }

    rollup = rollup_cranes
    summary = rollup_cranes

    def site_rollup(self, tenant_id, *, status=None, crane_type_label=None,
                    site_label=None, due=None, at=None):
        return self.rollup_cranes(
            tenant_id, group_by='site', status=status,
            crane_type_label=crane_type_label, site_label=site_label,
            due=due, at=at)

    def type_rollup(self, tenant_id, *, status=None, crane_type_label=None,
                    site_label=None, due=None, at=None):
        return self.rollup_cranes(
            tenant_id, group_by='crane_type', status=status,
            crane_type_label=crane_type_label, site_label=site_label,
            due=due, at=at)

    def status_rollup(self, tenant_id, *, status=None, crane_type_label=None,
                      site_label=None, due=None, at=None):
        return self.rollup_cranes(
            tenant_id, group_by='status', status=status,
            crane_type_label=crane_type_label, site_label=site_label,
            due=due, at=at)

    def list_events(self, tenant_id, *, crane_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only crane event views."""
        rows = self._inner.list_history(
            tenant_id, crane_id, action=action, limit=limit, offset=offset)
        items = [self._event_view(row) for row in rows]
        return {'items': items, 'count': len(items)}

    list_history = list_events
    list_audit = list_events


CraneRegistry = PilotCraneRegistry
PilotCraneStore = PilotCraneRegistry
CraneStore = PilotCraneRegistry

__all__ = [
    'CALLER_SUPPLIED_NOTICE',
    'CRANE_DUE_STATES',
    'CRANE_EVENTS_TABLE',
    'CRANE_GROUP_BYS',
    'CRANE_ID_PATTERN',
    'CRANE_ID_PREFIX',
    'CRANE_LEGAL_TRANSITIONS',
    'CRANE_STATUSES',
    'CRANE_TABLE',
    'CraneConflictError',
    'CraneError',
    'CraneLimitError',
    'CraneNotFoundError',
    'CranePIIError',
    'CraneRegistry',
    'CraneSecretError',
    'CraneStateError',
    'CraneStorageError',
    'CraneStore',
    'CraneValidationError',
    'DEFAULT_LIST_LIMIT',
    'DEFAULT_MAX_CRANES_PER_TENANT',
    'DEFAULT_WARNING_DAYS',
    'HARD_MAX_CRANES_PER_TENANT',
    'MAX_ACTOR_CHARS',
    'MAX_DECIMAL_PLACES',
    'MAX_LABEL_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'MAX_RATED_CAPACITY',
    'MAX_TENANT_ID_LENGTH',
    'MAX_UNIT_LABEL_CHARS',
    'MAX_WARNING_DAYS',
    'PilotCraneRegistry',
    'PilotCraneStore',
    'REDACTED',
]
