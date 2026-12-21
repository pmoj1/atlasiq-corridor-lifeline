"""Tenant-scoped pilot CSV import column-mapping template registry (A341).

Audit of existing import/mapping validation code before this module
(2026-12-21):
- ``pilot_import_validation.py`` (A313) already owns the typed canonical
  import schemas/allowlists for ``corridor``/``site``/``fuel``
  (``SCHEMAS[kind]["required"]``/``["optional"]``), canonical field value
  validation, duplicate/existing-record detection, byte/row caps, dry-run
  result metadata and no-partial-commit semantics via
  ``validate_import_rows``/``validate_import_csv``; ``fuel_ingestion.py``
  owns the canonical fuel readings template/``validate_reading`` rules. This
  module reuses those schemas and calls
  ``pilot_import_validation.validate_import_rows`` for every preview; it
  duplicates no field/type/range/duplicate validation and never edits either
  file.
- ``pilot_document_ingestion.py`` (``propose_column_mappings``) is a heuristic
  header classifier producing in-memory confidence proposals for document
  extraction review; it has no tenant-scoped named persistent mapping
  templates, no required-coverage enforcement over import schemas, no
  versioning/superseded versions and no apply-mapping preview over synthetic
  header/rows calling the A313 validator. ``pilot_document_store.py`` stores
  upload metadata/review state, not import mapping templates.
- Repo-wide grep found no tenant-scoped named CSV import column-mapping
  template registry and no ``pilot_import_mappings.py``. A341 therefore adds
  ONE new standalone stdlib module + NEW tests only, importing
  ``pilot_import_validation`` (schemas/kind allowlist + dry-run row validator)
  and the existing ``prepare_private_sqlite`` helper from ``tenant_auth.py``;
  no ``mining_server.py``, CLI, store or other lane file is edited.

``PilotImportMappingRegistry(path, *, now=None, id_generator=None)`` stores
tenant-scoped named templates in a caller-supplied private SQLite file
prepared via ``prepare_private_sqlite`` (0600 file / 0700 parent; ``:memory:``
supported; wiring should pass the existing private ``pilot.sqlite3`` so
existing backup/restore snapshots include the table) in
``pilot_import_mapping_templates``:
- ``tenant_id``, stable ``template_id`` (``imt_`` + 24 hex, optional
  deterministic ``id_generator`` with collision retry), unique per-tenant
  ``name`` (lowercase bounded pattern), ``kind`` in the existing A313
  ``corridor``/``site``/``fuel`` allowlist, monotonic ``version`` (1, 2, ...),
  ``status`` in ``active``/``superseded``, canonical JSON ``mapping_json``
  (source column -> canonical field), ``created_at`` and ``created_by``.
- Composite key ``(tenant_id, template_id, version)``, unique
  ``(tenant_id, name, version)`` and a partial unique index enforcing one
  ``active`` version per ``(tenant_id, name)``. SQLite triggers abort every
  DELETE and abort any UPDATE except changing an active row's status to
  ``superseded`` while all immutable fields stay identical, so superseded
  versions are preserved as tamper-resistant history. Same template names and
  same generated template ids may exist independently in different tenants;
  every lookup/version/list/preview filters by ``tenant_id`` and missing or
  foreign targets return ``None`` or the same generic not-found error without
  leaking names/tenants/actors.

Template contract:
- ``check_required_coverage(kind, mapping)`` is a pure helper validating
  ``kind``/mapping shape/allowlist/conflicts and returning
  ``{'kind', 'required_fields', 'covered_fields', 'missing_fields',
  'complete'}`` using the existing A313 ``SCHEMAS[kind]['required']`` names.
- ``set_template(tenant_id, name, *, kind, mapping, actor)`` validates tenant,
  bounded lowercase name, kind, mapping (non-empty object of unique source
  column strings -> canonical fields from the A313 allowlist for this kind),
  rejects duplicate/conflicting canonical targets and missing required-field
  coverage with clear fixed errors, and requires an explicit actor. First save
  creates version 1 ``active`` with unchanged template id and returns
  ``{'template': <public active record>, 'changed': True, 'superseded': None,
  'previous_version': None}``. Saving identical kind+mapping again is an
  idempotent no-op (``changed: False``, no new version/timestamp/actor
  mutation). Saving a changed kind or mapping creates the next active version
  with the same template id, marks the previous active version ``superseded``
  and returns the new active record plus the superseded public record and
  ``previous_version`` in one SQLite transaction.
- ``get_template(tenant_id, name, *, version=None)`` returns the active
  latest public template by default or one exact version (active or
  superseded) for the own tenant, or ``None`` for missing/foreign names/
  versions.
- ``list_templates(tenant_id, *, kind=None, limit=200, offset=0)`` returns
  own-tenant active templates sorted by name ascending with optional kind
  filter and bounded pagination. ``list_versions(tenant_id, name, *,
  limit=200, offset=0)`` returns all own-tenant versions (active and
  superseded) for one name sorted by version ascending.
- Public template record keys are ``template_id``, ``tenant_id``, ``name``,
  ``kind``, ``version``, ``status``, ``mapping`` (sorted source->canonical
  dict), ``required_fields`` (existing A313 required names),
  ``coverage_complete`` (computed bool), ``created_at``, ``created_by``. No
  raw source/import rows, free-text notes, prices, customer commitments or
  secret values are stored in templates.

Apply-mapping preview (synthetic in-memory data only):
- ``preview_mapping(tenant_id, name, headers, rows, *, version=None,
  existing_records=None, max_bytes=None, max_rows=None)`` looks up the own
  tenant's active template (or exact requested version, including superseded
  for replay/audit), validates a list/tuple of unique non-empty source
  ``headers`` (<= ``MAX_PREVIEW_COLUMNS``) that contains every source column
  referenced by the template mapping, then maps each synthetic row (a mapping
  keyed by source header or a list/tuple of values aligned to ``headers``)
  into a canonical row dict keyed only by allowlisted canonical fields.
  Unmapped extra headers are ignored (reported only as a count, never echoed).
  The mapped rows are handed to
  ``pilot_import_validation.validate_import_rows`` with the template's own
  ``kind`` and validated own ``tenant_id`` so all field/number/timestamp/
  duplicate/existing-record/row/byte-cap validation and dry-run metadata come
  from the existing A313/fuel_ingestion code path.
- The preview result is the A313 dry-run result dict (``dry_run: True``,
  ``commit_performed: False``, ``writes_performed: 0``,
  ``no_partial_commit: True``, ``status``, ``valid_rows``,
  ``committable_rows``, ``errors``, ``duplicates``, ``limits``, counts,
  ``tenant_id``, ``kind``) augmented with ``preview_only: True``,
  ``persisted: False``, ``raw_data_persisted: False``, template identity
  (``template_id``/``template_name``/``template_version``/
  ``template_status``/``mapping``), source/mapped/ignored column counts and
  ``previewed_at`` from the injected clock. Nothing from ``headers``/``rows``
  (mapped or unmapped) is written to SQLite, templates, versions or any other
  store; preview calls never mutate templates or existing records.
- Structural input errors (invalid identifiers/versions, malformed headers or
  rows, missing mapped source header, row length mismatch, missing/foreign
  template) raise fixed secret-free errors that never echo caller-supplied
  header names, row values, source columns, names, tenants or actors. All
  validation of imported field values is delegated to A313, whose fixed
  messages are reused unchanged.

Injected clock controls template ``created_at`` and preview ``previewed_at``
(no wall-clock reads when supplied). Storage errors, closed stores, invalid
clocks and invalid id generators fail closed with fixed secret-free errors;
permissions are private 0700/0600 and templates/versions survive reopen.
Synthetic tests only; **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from . import pilot_import_validation
from .tenant_auth import prepare_private_sqlite

TEMPLATES_TABLE = 'pilot_import_mapping_templates'
TEMPLATE_ID_PREFIX = 'imt_'
TEMPLATE_ID_BYTES = 12
TEMPLATE_ID_PATTERN = r'^imt_[0-9a-f]{24}$'
_TEMPLATE_ID_RE = re.compile(TEMPLATE_ID_PATTERN)
TEMPLATE_NAME_PATTERN = r'^[a-z][a-z0-9_.-]{0,63}$'
_TEMPLATE_NAME_RE = re.compile(TEMPLATE_NAME_PATTERN)
TEMPLATE_STATUSES = ('active', 'superseded')
SUPPORTED_KINDS = pilot_import_validation.SUPPORTED_KINDS
MAX_TENANT_ID_LENGTH = 200
MAX_NAME_LENGTH = 64
MAX_ACTOR_LENGTH = 254
MAX_SOURCE_COLUMN_LENGTH = 128
MAX_PREVIEW_COLUMNS = 256
MAX_VERSION = 1_000_000
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TEMPLATES_TABLE} (
    tenant_id TEXT NOT NULL,
    template_id TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('corridor','site','fuel')),
    version INTEGER NOT NULL CHECK(version >= 1),
    status TEXT NOT NULL CHECK(status IN ('active','superseded')),
    mapping_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, template_id, version),
    UNIQUE(tenant_id, name, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pilot_import_mapping_templates_active
    ON {TEMPLATES_TABLE}(tenant_id, name) WHERE status = 'active';
CREATE INDEX IF NOT EXISTS idx_pilot_import_mapping_templates_tenant
    ON {TEMPLATES_TABLE}(tenant_id, status, kind, name);
CREATE TRIGGER IF NOT EXISTS trg_pilot_import_mapping_templates_no_delete
    BEFORE DELETE ON {TEMPLATES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot import mapping templates are versioned'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_import_mapping_templates_supersede_only
    BEFORE UPDATE ON {TEMPLATES_TABLE}
    WHEN NOT (
        OLD.status = 'active' AND NEW.status = 'superseded'
        AND NEW.tenant_id = OLD.tenant_id
        AND NEW.template_id = OLD.template_id
        AND NEW.name = OLD.name
        AND NEW.kind = OLD.kind
        AND NEW.version = OLD.version
        AND NEW.mapping_json = OLD.mapping_json
        AND NEW.created_at = OLD.created_at
        AND NEW.created_by = OLD.created_by
    )
    BEGIN SELECT RAISE(ABORT, 'pilot import mapping templates are immutable except superseding'); END;
"""


class ImportMappingError(ValueError):
    """Safe base error for pilot import mapping template operations."""


class ImportMappingValidationError(ImportMappingError):
    """Invalid identifier/kind/mapping/preview input (never echoes raw values)."""


class ImportMappingCoverageError(ImportMappingValidationError):
    """Template mapping does not cover every required canonical field."""


class ImportMappingConflictError(ImportMappingValidationError):
    """Multiple source columns target the same canonical field."""


class ImportMappingPreviewError(ImportMappingValidationError):
    """Structural preview input mismatch (headers/rows), fixed message."""


class ImportMappingNotFoundError(ImportMappingError):
    """Generic own-tenant template-not-found error (foreign and missing alike)."""


class ImportMappingStorageError(ImportMappingError):
    """Private import mapping storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ImportMappingValidationError(label + " is invalid")
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise ImportMappingValidationError(label + " is invalid")
    return value


def _clean_tenant_id(value):
    return _clean_text(value, "tenant_id", MAX_TENANT_ID_LENGTH)


def _clean_actor(value):
    return _clean_text(value, "actor", MAX_ACTOR_LENGTH)


def _clean_name(value):
    if (not isinstance(value, str) or len(value) > MAX_NAME_LENGTH
            or not _TEMPLATE_NAME_RE.fullmatch(value)):
        raise ImportMappingValidationError("name is invalid")
    return value


def _clean_kind(value):
    if not isinstance(value, str) or value not in SUPPORTED_KINDS:
        raise ImportMappingValidationError(
            "kind must be one of: " + ", ".join(SUPPORTED_KINDS))
    return value


def _clean_version(value):
    if type(value) is not int or not 1 <= value <= MAX_VERSION:
        raise ImportMappingValidationError(
            "version must be an integer from 1 to %d" % MAX_VERSION)
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise ImportMappingValidationError(
            "limit must be an integer from 1 to %d" % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise ImportMappingValidationError(
            "offset must be an integer from 0 to %d" % MAX_QUERY_OFFSET)
    return limit, offset


def _valid_source_column(value):
    return (isinstance(value, str) and bool(value)
            and len(value) <= MAX_SOURCE_COLUMN_LENGTH
            and value == value.strip()
            and not any(ord(char) < 32 or ord(char) == 127 for char in value))


def _normalize_mapping(kind, mapping):
    kind = _clean_kind(kind)
    if not isinstance(mapping, Mapping):
        raise ImportMappingValidationError(
            "mapping must be an object of source columns to canonical fields")
    schema = pilot_import_validation.SCHEMAS[kind]
    allowed = set(schema['required']) | set(schema['optional'])
    targets = {}
    for source, target in mapping.items():
        if not _valid_source_column(source):
            raise ImportMappingValidationError(
                "mapping contains an invalid source column")
        if not isinstance(target, str) or target not in allowed:
            raise ImportMappingValidationError(
                "mapping contains an invalid canonical field")
        if target in targets:
            raise ImportMappingConflictError(
                "mapping conflicts: multiple source columns map to the same "
                "canonical field")
        targets[target] = source
    return {source: mapping[source] for source in sorted(mapping)}


def check_required_coverage(kind, mapping):
    """Pure required canonical-field coverage check using A313 schemas."""
    kind = _clean_kind(kind)
    normalized = _normalize_mapping(kind, mapping)
    required = list(pilot_import_validation.SCHEMAS[kind]['required'])
    covered = [field for field in required if field in normalized.values()]
    missing = [field for field in required if field not in covered]
    return {
        'kind': kind,
        'required_fields': required,
        'covered_fields': covered,
        'missing_fields': missing,
        'complete': not missing,
    }


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


def _coerce_clock(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ImportMappingError("Import mapping clock is invalid")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ImportMappingError("Import mapping clock is invalid") from None
    if not math.isfinite(number):
        raise ImportMappingError("Import mapping clock is invalid")
    return number


def _clean_headers(headers):
    if not isinstance(headers, (list, tuple)) or not headers:
        raise ImportMappingValidationError(
            "headers must be a list of unique non-empty column names")
    if len(headers) > MAX_PREVIEW_COLUMNS:
        raise ImportMappingValidationError(
            "headers contains too many columns")
    cleaned = []
    for header in headers:
        if not _valid_source_column(header) or header in cleaned:
            raise ImportMappingValidationError(
                "headers must be a list of unique non-empty column names")
        cleaned.append(header)
    return cleaned


def _decode_mapping(raw):
    try:
        mapping = json.loads(raw)
    except (TypeError, ValueError):
        raise ImportMappingStorageError(
            'Import mapping storage unavailable') from None
    if (not isinstance(mapping, dict) or not mapping
            or any(not isinstance(key, str) or not isinstance(value, str)
                   for key, value in mapping.items())):
        raise ImportMappingStorageError(
            'Import mapping storage unavailable')
    return mapping


class PilotImportMappingRegistry:
    """Private SQLite-backed tenant-scoped import mapping template registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ImportMappingValidationError('now must be callable')
        self._id_generator = id_generator
        if id_generator is not None and not callable(id_generator):
            raise ImportMappingValidationError(
                'id_generator must be callable')
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA)
            self._db.commit()
        except (OSError, sqlite3.Error, ValueError):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise ImportMappingStorageError(
                'Import mapping storage unavailable') from None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        with self._lock:
            self._closed = True
            if getattr(self, '_db', None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, '_db', None) is None:
            raise ImportMappingStorageError(
                'Import mapping storage unavailable')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _now_epoch(self):
        try:
            value = self._now()
        except Exception:
            raise ImportMappingError(
                "Import mapping clock is invalid") from None
        return _coerce_clock(value)

    def _new_template_id(self):
        if self._id_generator is None:
            return TEMPLATE_ID_PREFIX + secrets.token_hex(TEMPLATE_ID_BYTES)
        try:
            value = self._id_generator()
        except Exception:
            raise ImportMappingError(
                "Import mapping id generator is invalid") from None
        if not isinstance(value, str) or not _TEMPLATE_ID_RE.fullmatch(value):
            raise ImportMappingError(
                "Import mapping id generator is invalid")
        return value

    @staticmethod
    def _public_template(row):
        try:
            kind = row['kind']
            status = row['status']
            version = int(row['version'])
            mapping = _decode_mapping(row['mapping_json'])
        except (TypeError, ValueError, KeyError):
            raise ImportMappingStorageError(
                'Import mapping storage unavailable') from None
        if (kind not in pilot_import_validation.SUPPORTED_KINDS
                or status not in TEMPLATE_STATUSES or version < 1):
            raise ImportMappingStorageError(
                'Import mapping storage unavailable')
        schema = pilot_import_validation.SCHEMAS[kind]
        required = list(schema['required'])
        allowed = set(required) | set(schema['optional'])
        if any(value not in allowed for value in mapping.values()):
            raise ImportMappingStorageError(
                'Import mapping storage unavailable')
        covered = {value for value in mapping.values()}
        return {
            'template_id': row['template_id'],
            'tenant_id': row['tenant_id'],
            'name': row['name'],
            'kind': kind,
            'version': version,
            'status': status,
            'mapping': mapping,
            'required_fields': required,
            'coverage_complete': all(field in covered for field in required),
            'created_at': row['created_at'],
            'created_by': row['created_by'],
        }

    def _fetch_active_locked(self, tenant_id, name):
        try:
            return self._db.execute(
                "SELECT * FROM " + TEMPLATES_TABLE +
                " WHERE tenant_id=? AND name=? AND status='active'"
                " ORDER BY version DESC LIMIT 1",
                (tenant_id, name)).fetchone()
        except sqlite3.Error:
            raise ImportMappingStorageError(
                'Import mapping storage unavailable') from None

    def _fetch_version_locked(self, tenant_id, name, version):
        try:
            return self._db.execute(
                "SELECT * FROM " + TEMPLATES_TABLE +
                " WHERE tenant_id=? AND name=? AND version=?",
                (tenant_id, name, version)).fetchone()
        except sqlite3.Error:
            raise ImportMappingStorageError(
                'Import mapping storage unavailable') from None

    def _fetch_latest_locked(self, tenant_id, name):
        try:
            return self._db.execute(
                "SELECT * FROM " + TEMPLATES_TABLE +
                " WHERE tenant_id=? AND name=?"
                " ORDER BY version DESC LIMIT 1",
                (tenant_id, name)).fetchone()
        except sqlite3.Error:
            raise ImportMappingStorageError(
                'Import mapping storage unavailable') from None

    def set_template(self, tenant_id, name, *, kind, mapping, actor):
        """Create or version one own-tenant named mapping template."""
        tenant_id = _clean_tenant_id(tenant_id)
        name = _clean_name(name)
        kind = _clean_kind(kind)
        normalized_mapping = _normalize_mapping(kind, mapping)
        actor = _clean_actor(actor)
        coverage = check_required_coverage(kind, normalized_mapping)
        if not coverage['complete']:
            raise ImportMappingCoverageError(
                "mapping does not cover required fields: "
                + ", ".join(coverage['missing_fields']))
        mapping_json = _canonical_json(normalized_mapping)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            latest = self._fetch_latest_locked(tenant_id, name)
            if latest is not None:
                if latest['status'] != 'active':
                    raise ImportMappingStorageError(
                        'Import mapping storage unavailable')
                latest_public = self._public_template(latest)
                if (latest_public['kind'] == kind
                        and latest_public['mapping'] == normalized_mapping):
                    return {'template': latest_public, 'changed': False,
                            'superseded': None, 'previous_version': None}
                previous_version = latest_public['version']
                new_version = previous_version + 1
                if new_version > MAX_VERSION:
                    raise ImportMappingValidationError(
                        "version must be an integer from 1 to %d" % MAX_VERSION)
                template_id = latest_public['template_id']
                try:
                    self._db.execute("BEGIN IMMEDIATE")
                    self._db.execute(
                        "UPDATE " + TEMPLATES_TABLE +
                        " SET status='superseded'"
                        " WHERE tenant_id=? AND template_id=? AND version=?"
                        " AND status='active'",
                        (tenant_id, template_id, previous_version))
                    self._db.execute(
                        "INSERT INTO " + TEMPLATES_TABLE +
                        "(tenant_id,template_id,name,kind,version,status,"
                        "mapping_json,created_at,created_by)"
                        " VALUES(?,?,?,?,?,'active',?,?,?)",
                        (tenant_id, template_id, name, kind, new_version,
                         mapping_json, now, actor))
                    new_row = self._fetch_version_locked(
                        tenant_id, name, new_version)
                    previous_row = self._fetch_version_locked(
                        tenant_id, name, previous_version)
                    self._db.commit()
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise ImportMappingStorageError(
                        'Import mapping storage unavailable') from None
                return {
                    'template': self._public_template(new_row),
                    'changed': True,
                    'superseded': self._public_template(previous_row),
                    'previous_version': previous_version,
                }
            for _attempt in range(5):
                template_id = self._new_template_id()
                try:
                    self._db.execute("BEGIN IMMEDIATE")
                    self._db.execute(
                        "INSERT INTO " + TEMPLATES_TABLE +
                        "(tenant_id,template_id,name,kind,version,status,"
                        "mapping_json,created_at,created_by)"
                        " VALUES(?,?,?,?,1,'active',?,?,?)",
                        (tenant_id, template_id, name, kind, mapping_json,
                         now, actor))
                    row = self._fetch_version_locked(tenant_id, name, 1)
                    self._db.commit()
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise ImportMappingStorageError(
                        'Import mapping storage unavailable') from None
                return {'template': self._public_template(row),
                        'changed': True, 'superseded': None,
                        'previous_version': None}
        raise ImportMappingStorageError(
            'Could not allocate import mapping template id')

    def get_template(self, tenant_id, name, *, version=None):
        """Return own-tenant active latest template or one exact version."""
        tenant_id = _clean_tenant_id(tenant_id)
        name = _clean_name(name)
        if version is not None:
            version = _clean_version(version)
        with self._lock:
            self._require_open()
            if version is None:
                row = self._fetch_active_locked(tenant_id, name)
            else:
                row = self._fetch_version_locked(tenant_id, name, version)
            return None if row is None else self._public_template(row)

    def list_templates(self, tenant_id, *, kind=None, limit=DEFAULT_QUERY_LIMIT,
                       offset=0):
        """List own-tenant active templates sorted by name ascending."""
        tenant_id = _clean_tenant_id(tenant_id)
        if kind is not None:
            kind = _clean_kind(kind)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                if kind is None:
                    rows = self._db.execute(
                        "SELECT * FROM " + TEMPLATES_TABLE +
                        " WHERE tenant_id=? AND status='active'"
                        " ORDER BY name ASC",
                        (tenant_id,)).fetchall()
                else:
                    rows = self._db.execute(
                        "SELECT * FROM " + TEMPLATES_TABLE +
                        " WHERE tenant_id=? AND status='active' AND kind=?"
                        " ORDER BY name ASC",
                        (tenant_id, kind)).fetchall()
            except sqlite3.Error:
                raise ImportMappingStorageError(
                    'Import mapping storage unavailable') from None
            items = [self._public_template(row) for row in rows]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def list_versions(self, tenant_id, name, *, limit=DEFAULT_QUERY_LIMIT,
                      offset=0):
        """List all own-tenant template versions (active + superseded)."""
        tenant_id = _clean_tenant_id(tenant_id)
        name = _clean_name(name)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + TEMPLATES_TABLE +
                    " WHERE tenant_id=? AND name=? ORDER BY version ASC"
                    " LIMIT ? OFFSET ?",
                    (tenant_id, name, limit, offset)).fetchall()
            except sqlite3.Error:
                raise ImportMappingStorageError(
                    'Import mapping storage unavailable') from None
            return {'items': [self._public_template(row) for row in rows],
                    'count': len(rows)}

    def preview_mapping(self, tenant_id, name, headers, rows, *, version=None,
                        existing_records=None, max_bytes=None, max_rows=None):
        """Apply mapping to synthetic headers/rows via A313 validation (no writes)."""
        tenant_id = _clean_tenant_id(tenant_id)
        name = _clean_name(name)
        if version is not None:
            version = _clean_version(version)
        cleaned_headers = _clean_headers(headers)
        if not isinstance(rows, (list, tuple)):
            raise ImportMappingValidationError(
                "rows must be a list of row objects or value lists")
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            if version is None:
                row = self._fetch_active_locked(tenant_id, name)
            else:
                row = self._fetch_version_locked(tenant_id, name, version)
            if row is None:
                raise ImportMappingNotFoundError(
                    "Import mapping template not found")
            template = self._public_template(row)
        mapping = template['mapping']
        if any(source not in cleaned_headers for source in mapping):
            raise ImportMappingPreviewError(
                "header is missing mapped source columns")
        positions = {header: index for index, header in enumerate(cleaned_headers)}
        mapping_items = sorted(mapping.items())
        canonical_rows = []
        for raw_row in rows:
            canonical_row = {}
            if isinstance(raw_row, Mapping):
                for source, target in mapping_items:
                    if source in raw_row:
                        canonical_row[target] = raw_row[source]
            elif isinstance(raw_row, (list, tuple)):
                if len(raw_row) != len(cleaned_headers):
                    raise ImportMappingPreviewError(
                        "row length does not match header")
                for source, target in mapping_items:
                    canonical_row[target] = raw_row[positions[source]]
            else:
                raise ImportMappingValidationError(
                    "rows must be a list of row objects or value lists")
            canonical_rows.append(canonical_row)
        validation = pilot_import_validation.validate_import_rows(
            canonical_rows, kind=template['kind'], tenant_id=tenant_id,
            existing_records=existing_records, max_bytes=max_bytes,
            max_rows=max_rows)
        result = dict(validation)
        result.update({
            'preview_only': True,
            'persisted': False,
            'raw_data_persisted': False,
            'template_id': template['template_id'],
            'template_name': template['name'],
            'template_version': template['version'],
            'template_status': template['status'],
            'mapping': dict(mapping),
            'source_column_count': len(cleaned_headers),
            'mapped_column_count': len(mapping),
            'ignored_column_count': len(
                set(cleaned_headers) - set(mapping)),
            'previewed_at': now,
        })
        return result


__all__ = [
    "DEFAULT_QUERY_LIMIT",
    "ImportMappingConflictError",
    "ImportMappingCoverageError",
    "ImportMappingError",
    "ImportMappingNotFoundError",
    "ImportMappingPreviewError",
    "ImportMappingStorageError",
    "ImportMappingValidationError",
    "MAX_PREVIEW_COLUMNS",
    "MAX_QUERY_LIMIT",
    "MAX_QUERY_OFFSET",
    "MAX_VERSION",
    "PilotImportMappingRegistry",
    "SUPPORTED_KINDS",
    "TEMPLATE_ID_PATTERN",
    "TEMPLATE_NAME_PATTERN",
    "TEMPLATE_STATUSES",
    "TEMPLATES_TABLE",
    "check_required_coverage",
]
