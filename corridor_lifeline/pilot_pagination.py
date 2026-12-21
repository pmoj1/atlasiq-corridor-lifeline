"""Tenant-scoped pilot API pagination and filtering backend (A303).

Audit of existing capabilities before adding this module (2026-12-21):
- ``PilotStore.list_readings`` / ``PilotStore.list_audit`` (``pilot_data.py``),
  ``FeedbackStore.list_feedback`` (``feedback_loop.py``),
  ``TenantAuditLog.query`` (``tenant_audit.py``) and
  ``PilotDocumentStore.list_uploads`` (``pilot_document_store.py``) already
  clamp caller-supplied ``limit`` and ``offset`` and filter by tenant_id.
- Their public list methods return only a bare list of rows; the HTTP service
  methods in ``mining_server.py`` return ``{'items': ..., 'count': ...}`` with
  no ``total``/``has_next``/cursor metadata, and query parameters are only
  fixed exact-value filters (for example feedback status/category and reading
  site_id). They do not expose a reusable allowlisted field/operator filter
  validator or keyset cursors.
- This module fills that gap as a pure stdlib backend utility. It is NOT wired
  into the HTTP server or stores by this lane; exact wiring points are listed
  in the A303 handoff.

Public contract:
- ``ResourceSchema`` allowlists filter fields, their value kinds and allowed
  operators, sortable fields, default sort/order and hard page-size/offset
  limits. ``tenant_id`` and reserved query parameter names can never be filter
  fields, and filters never select or change tenant scope.
- ``parse_page_params`` parses a mapping of query parameters (such as
  ``parse_qs`` output) with strict single-value checks, strict integer parsing,
  allowlisted ``field=value`` equality filters, ``field__operator=value``
  operator filters (comma-separated values for ``__in``), ``sort`` and
  ``order``. Unknown parameters, fields or operators are rejected with static
  errors that never echo caller input.
- ``build_page_request`` / ``normalise_filters`` provide the same validation
  for programmatic callers using native Python values.
- ``paginate_records`` applies tenant scope first, then validated filters,
  deterministic ordering (requested sort field plus unique id tie-breaker) and
  either offset or keyset-cursor slicing. It returns own-tenant ``items`` plus
  ``count``/``total``/``has_next``/``has_previous``/``next_offset``/
  ``next_cursor`` metadata. Foreign-tenant rows are never returned and never
  contribute to ``total`` or ``has_next``.
- Cursors are opaque base64url JSON encoding the last sort key + id and a
  SHA-256 fingerprint of tenant, sort, order and normalized filters. Malformed,
  oversized, tampered or cross-tenant/cross-query cursors fail closed with a
  static error. Cursors are positional pagination tokens, not authentication
  tokens or encrypted values; callers must still authorize every request from
  the authenticated session and never take tenant_id from a cursor/filter.
- Page size has a hard global cap ``MAX_PAGE_SIZE`` (500) even if a schema sets
  a larger ``max_limit``; offset has a hard global cap ``MAX_OFFSET``. This
  module does not sanitize record payloads/field contents; existing stores and
  services remain responsible for what fields they return.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import base64
import binascii
import hashlib
import hmac
import json
import re
from typing import Any

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 500
HARD_MAX_PAGE_SIZE = MAX_PAGE_SIZE
MAX_OFFSET = 100_000
MAX_CURSOR_LENGTH = 1024
MAX_FILTERS = 12
MAX_IN_VALUES = 50
MAX_FILTER_VALUE_LENGTH = 500
MAX_QUERY_PARAMS = 32
MAX_QUERY_VALUE_LENGTH = 2000
MAX_TENANT_ID_LENGTH = 200
MAX_ID_LENGTH = 128
MAX_INT = 2 ** 63 - 1
MIN_INT = -(2 ** 63)
TENANT_FIELD = "tenant_id"
CURSOR_VERSION = 1

_FIELD_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_CURSOR_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_HEX32_RE = re.compile(r"^[0-9a-f]{32}$")
_QUERY_INT_RE = re.compile(r"^-?[0-9]{1,19}$")
_QUERY_UINT_RE = re.compile(r"^[0-9]{1,12}$")
_RESERVED_PARAMS = frozenset({
    "limit", "offset", "cursor", "sort", "order", "filter", TENANT_FIELD,
})
_VALID_KINDS = frozenset({"str", "int", "bool", "instant"})
_VALID_ID_KINDS = frozenset({"str", "int"})
_VALID_ORDERS = frozenset({"asc", "desc"})
DEFAULT_OPERATORS = {
    "str": ("eq", "ne", "in", "contains", "startswith", "gt", "gte", "lt", "lte"),
    "int": ("eq", "ne", "in", "gt", "gte", "lt", "lte"),
    "bool": ("eq", "ne", "in"),
    "instant": ("eq", "ne", "in", "gt", "gte", "lt", "lte"),
}
ALL_OPERATORS = frozenset(
    operator for operators in DEFAULT_OPERATORS.values() for operator in operators
)


class PaginationError(ValueError):
    """Invalid pagination/filter/sort/cursor request with a static message."""

    status = 422
    code = "pagination_error"

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class PaginationScopeError(PaginationError):
    """Missing/invalid authenticated tenant scope or forbidden tenant filter."""

    status = 403
    code = "tenant_scope_required"


@dataclass(frozen=True)
class FieldSpec:
    """Allowlisted field kind, operators, optional choices and value length."""

    kind: str = "str"
    operators: tuple[str, ...] | None = None
    choices: tuple[Any, ...] | None = None
    max_length: int = MAX_FILTER_VALUE_LENGTH


@dataclass(frozen=True)
class ResourceSchema:
    """Allowlist and limits for one tenant-scoped pilot list resource."""

    name: str
    filter_fields: Mapping[str, FieldSpec]
    sort_fields: Mapping[str, FieldSpec]
    default_sort: str
    default_order: str = "desc"
    id_field: str = "id"
    id_kind: str = "str"
    default_limit: int = DEFAULT_PAGE_SIZE
    max_limit: int = MAX_PAGE_SIZE
    max_offset: int = MAX_OFFSET


@dataclass(frozen=True)
class Filter:
    """Normalized allowlisted filter condition; value is typed/normalized."""

    field: str
    op: str
    value: Any


@dataclass(frozen=True)
class PageRequest:
    """Validated page request returned by build_page_request/parse_page_params."""

    limit: int
    offset: int = 0
    cursor: str | None = None
    sort: str = ""
    order: str = "desc"
    filters: tuple[Filter, ...] = ()

    @property
    def mode(self):
        return "cursor" if self.cursor is not None else "offset"


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_field_name(value):
    return (
        isinstance(value, str)
        and bool(_FIELD_NAME_RE.fullmatch(value))
        and "__" not in value
    )


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _coerce_typed(kind, value, max_length=None):
    """Normalize one scalar according to schema kind; raise ValueError if bad."""
    if kind == "str":
        if not isinstance(value, str) or _has_control(value):
            raise ValueError
        if max_length is not None and len(value) > max_length:
            raise ValueError
        return value
    if kind == "int":
        if not _is_int(value) or value < MIN_INT or value > MAX_INT:
            raise ValueError
        return value
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError
        return value
    if kind == "instant":
        if not isinstance(value, str) or len(value) > 64 or _has_control(value):
            raise ValueError
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError
            return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")
        except (ValueError, TypeError, OverflowError):
            raise ValueError from None
    raise ValueError


def _coerce_id_value(id_kind, value):
    if id_kind == "str":
        if (
            not isinstance(value, str)
            or not value
            or len(value) > MAX_ID_LENGTH
            or _has_control(value)
        ):
            raise ValueError
        return value
    if id_kind == "int":
        if not _is_int(value) or value < MIN_INT or value > MAX_INT:
            raise ValueError
        return value
    raise ValueError


def _jsonable(value):
    if isinstance(value, tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    return value


def _canonical_json(value):
    return json.dumps(
        _jsonable(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _allowed_ops(spec):
    return DEFAULT_OPERATORS[spec.kind] if spec.operators is None else tuple(spec.operators)


def _normalise_choices(spec):
    if spec.choices is None:
        return None
    return tuple(
        _coerce_typed(spec.kind, choice, spec.max_length) for choice in spec.choices
    )


def _validate_schema(schema):
    """Validate schema configuration and return effective (max_limit, max_offset)."""
    if not isinstance(schema, ResourceSchema):
        raise PaginationError("Invalid pagination schema")
    if (
        not isinstance(schema.name, str)
        or not schema.name
        or len(schema.name) > 64
        or _has_control(schema.name)
    ):
        raise PaginationError("Invalid pagination schema")
    if not isinstance(schema.filter_fields, Mapping):
        raise PaginationError("Invalid pagination schema")
    if not isinstance(schema.sort_fields, Mapping):
        raise PaginationError("Invalid pagination schema")
    for mapping in (schema.filter_fields, schema.sort_fields):
        for field_name, spec in mapping.items():
            if (
                not _is_field_name(field_name)
                or field_name in _RESERVED_PARAMS
                or not isinstance(spec, FieldSpec)
                or spec.kind not in _VALID_KINDS
            ):
                raise PaginationError("Invalid pagination schema")
            operators = spec.operators
            if operators is None:
                operators = DEFAULT_OPERATORS[spec.kind]
            if not isinstance(operators, (tuple, list)) or not operators:
                raise PaginationError("Invalid pagination schema")
            if (
                len(set(operators)) != len(operators)
                or any(
                    not isinstance(operator, str)
                    or operator not in DEFAULT_OPERATORS[spec.kind]
                    for operator in operators
                )
            ):
                raise PaginationError("Invalid pagination schema")
            if (
                not _is_int(spec.max_length)
                or spec.max_length < 1
                or spec.max_length > MAX_QUERY_VALUE_LENGTH
            ):
                raise PaginationError("Invalid pagination schema")
            if spec.choices is not None:
                if not isinstance(spec.choices, (tuple, list)) or not spec.choices:
                    raise PaginationError("Invalid pagination schema")
                normalized_choices = []
                for choice in spec.choices:
                    try:
                        normalized_choices.append(
                            _coerce_typed(spec.kind, choice, spec.max_length)
                        )
                    except ValueError:
                        raise PaginationError("Invalid pagination schema") from None
                if len({_canonical_json(choice) for choice in normalized_choices}) != len(
                    normalized_choices
                ):
                    raise PaginationError("Invalid pagination schema")
    if not _is_field_name(schema.id_field) or schema.id_field in _RESERVED_PARAMS:
        raise PaginationError("Invalid pagination schema")
    if schema.id_kind not in _VALID_ID_KINDS:
        raise PaginationError("Invalid pagination schema")
    if schema.id_field in schema.sort_fields:
        id_spec = schema.sort_fields[schema.id_field]
        if id_spec.kind != schema.id_kind:
            raise PaginationError("Invalid pagination schema")
    if not isinstance(schema.default_sort, str) or schema.default_sort not in schema.sort_fields:
        raise PaginationError("Invalid pagination schema")
    if schema.default_order not in _VALID_ORDERS:
        raise PaginationError("Invalid pagination schema")
    if not _is_int(schema.max_limit) or schema.max_limit < 1:
        raise PaginationError("Invalid pagination schema")
    effective_max_limit = min(schema.max_limit, HARD_MAX_PAGE_SIZE)
    if (
        not _is_int(schema.default_limit)
        or schema.default_limit < 1
        or schema.default_limit > effective_max_limit
    ):
        raise PaginationError("Invalid pagination schema")
    if not _is_int(schema.max_offset) or schema.max_offset < 0:
        raise PaginationError("Invalid pagination schema")
    effective_max_offset = min(schema.max_offset, MAX_OFFSET)
    return effective_max_limit, effective_max_offset


def _validate_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace() for char in tenant_id)
    ):
        raise PaginationScopeError("Authenticated tenant scope is required")
    return tenant_id


def _parse_mapping_filter_key(key, schema):
    if not isinstance(key, str):
        raise PaginationError("Unsupported filter field")
    if key == TENANT_FIELD:
        raise PaginationScopeError("Filtering by tenant scope is not allowed")
    if key in schema.filter_fields:
        return key, "eq"
    if "__" in key:
        field_name, _, operator = key.partition("__")
        if field_name == TENANT_FIELD:
            raise PaginationScopeError("Filtering by tenant scope is not allowed")
        if field_name not in schema.filter_fields:
            raise PaginationError("Unsupported filter field")
        if not operator or "__" in operator:
            raise PaginationError("Unsupported filter operator")
        return field_name, operator
    raise PaginationError("Unsupported filter field")


def _normalise_filter_value(op, value, spec):
    if not isinstance(op, str) or op not in _allowed_ops(spec):
        raise PaginationError("Unsupported filter operator")
    if op in ("contains", "startswith"):
        if not isinstance(value, str) or not value:
            raise PaginationError("Invalid filter value")
        try:
            return _coerce_typed("str", value, spec.max_length)
        except ValueError:
            raise PaginationError("Invalid filter value") from None
    choices = _normalise_choices(spec)
    if op == "in":
        if (
            isinstance(value, (str, bytes, bytearray, Mapping))
            or not isinstance(value, Iterable)
        ):
            raise PaginationError("Invalid filter value")
        try:
            values = list(value)
        except TypeError:
            raise PaginationError("Invalid filter value") from None
        if not values or len(values) > MAX_IN_VALUES:
            raise PaginationError("Invalid filter value")
        normalized = []
        for item in values:
            try:
                item_value = _coerce_typed(spec.kind, item, spec.max_length)
            except ValueError:
                raise PaginationError("Invalid filter value") from None
            if spec.kind == "str" and item_value == "":
                raise PaginationError("Invalid filter value")
            if choices is not None and item_value not in choices:
                raise PaginationError("Invalid filter value")
            normalized.append(item_value)
        unique = []
        seen = set()
        for item_value in sorted(normalized, key=_canonical_json):
            marker = (type(item_value).__name__, item_value)
            if marker not in seen:
                seen.add(marker)
                unique.append(item_value)
        return tuple(unique)
    try:
        normalized = _coerce_typed(spec.kind, value, spec.max_length)
    except ValueError:
        raise PaginationError("Invalid filter value") from None
    if spec.kind == "str" and normalized == "":
        raise PaginationError("Invalid filter value")
    if choices is not None and normalized not in choices:
        raise PaginationError("Invalid filter value")
    return normalized


def _coerce_query_scalar(spec, raw):
    if not isinstance(raw, str) or raw == "":
        raise PaginationError("Invalid filter value")
    if spec.kind == "str":
        try:
            return _coerce_typed("str", raw, spec.max_length)
        except ValueError:
            raise PaginationError("Invalid filter value") from None
    if spec.kind == "int":
        if not _QUERY_INT_RE.fullmatch(raw):
            raise PaginationError("Invalid filter value")
        try:
            return _coerce_typed("int", int(raw), spec.max_length)
        except ValueError:
            raise PaginationError("Invalid filter value") from None
    if spec.kind == "bool":
        if raw not in ("true", "false"):
            raise PaginationError("Invalid filter value")
        return raw == "true"
    if spec.kind == "instant":
        if raw != raw.strip():
            raise PaginationError("Invalid filter value")
        try:
            return _coerce_typed("instant", raw, spec.max_length)
        except ValueError:
            raise PaginationError("Invalid filter value") from None
    raise PaginationError("Invalid filter value")


def _filter_from_query(field_name, operator, raw, schema):
    spec = schema.filter_fields[field_name]
    if not isinstance(operator, str) or operator not in _allowed_ops(spec):
        raise PaginationError("Unsupported filter operator")
    if not isinstance(raw, str) or raw == "" or len(raw) > MAX_QUERY_VALUE_LENGTH:
        raise PaginationError("Invalid filter value")
    if operator == "in":
        parts = raw.split(",")
        if (
            not parts
            or len(parts) > MAX_IN_VALUES
            or any(part == "" for part in parts)
        ):
            raise PaginationError("Invalid filter value")
        values = [_coerce_query_scalar(spec, part) for part in parts]
        return Filter(field_name, operator, _normalise_filter_value(operator, values, spec))
    value = _coerce_query_scalar(spec, raw)
    return Filter(field_name, operator, _normalise_filter_value(operator, value, spec))


def normalise_filters(filters, *, schema):
    """Validate programmatic filters (mapping or sequence of Filter objects)."""
    _validate_schema(schema)
    if filters is None:
        return ()
    if isinstance(filters, Mapping):
        raw_items = []
        for key, value in filters.items():
            field_name, operator = _parse_mapping_filter_key(key, schema)
            raw_items.append((field_name, operator, value))
    elif isinstance(filters, (list, tuple)):
        raw_items = []
        for entry in filters:
            if not isinstance(entry, Filter):
                raise PaginationError("Invalid filter specification")
            raw_items.append((entry.field, entry.op, entry.value))
    else:
        raise PaginationError("Invalid filter specification")
    if len(raw_items) > MAX_FILTERS:
        raise PaginationError("Too many filters")
    normalized_filters = []
    for field_name, operator, value in raw_items:
        if not isinstance(field_name, str):
            raise PaginationError("Unsupported filter field")
        if field_name == TENANT_FIELD:
            raise PaginationScopeError("Filtering by tenant scope is not allowed")
        if field_name not in schema.filter_fields:
            raise PaginationError("Unsupported filter field")
        spec = schema.filter_fields[field_name]
        normalized_value = _normalise_filter_value(operator, value, spec)
        normalized_filters.append(Filter(field_name, operator, normalized_value))
    return tuple(normalized_filters)


def build_page_request(
    *,
    schema,
    limit=None,
    offset=0,
    cursor=None,
    sort=None,
    order=None,
    filters=None,
):
    """Validate programmatic page options and return a PageRequest."""
    max_limit, max_offset = _validate_schema(schema)
    if limit is None:
        limit = schema.default_limit
    if not _is_int(limit) or not (1 <= limit <= max_limit):
        raise PaginationError("Invalid limit")
    if not _is_int(offset) or not (0 <= offset <= max_offset):
        raise PaginationError("Invalid offset")
    if cursor is not None:
        if (
            not isinstance(cursor, str)
            or not cursor
            or len(cursor) > MAX_CURSOR_LENGTH
            or not _CURSOR_RE.fullmatch(cursor)
        ):
            raise PaginationError("Invalid pagination cursor")
        if offset != 0:
            raise PaginationError("Use either cursor or offset, not both")
    if sort is None:
        sort = schema.default_sort
    if not isinstance(sort, str) or sort not in schema.sort_fields:
        raise PaginationError("Unsupported sort field")
    if order is None:
        order = schema.default_order
    if not isinstance(order, str) or order not in _VALID_ORDERS:
        raise PaginationError("Invalid sort order")
    normalized_filters = normalise_filters(filters, schema=schema)
    return PageRequest(
        limit=limit,
        offset=offset,
        cursor=cursor,
        sort=sort,
        order=order,
        filters=normalized_filters,
    )


def _query_single_value(raw):
    if isinstance(raw, str):
        return raw
    if isinstance(raw, (list, tuple)):
        if len(raw) != 1:
            raise PaginationError("Multiple values are not allowed")
        item = raw[0]
        if not isinstance(item, str):
            raise PaginationError("Invalid query parameter")
        return item
    raise PaginationError("Invalid query parameter")


def parse_page_params(params, *, schema):
    """Parse query-style params (mapping key -> str/list[str]) into PageRequest."""
    max_limit, max_offset = _validate_schema(schema)
    if params is None:
        params = {}
    if not isinstance(params, Mapping):
        raise PaginationError("Query parameters must be a mapping")
    if len(params) > MAX_QUERY_PARAMS:
        raise PaginationError("Too many query parameters")
    raw_limit = None
    raw_offset = None
    offset_present = False
    raw_cursor = None
    raw_sort = None
    raw_order = None
    query_filters = []
    reserved_pagination = {"limit", "offset", "cursor", "sort", "order"}
    for key, raw in params.items():
        if not isinstance(key, str) or not key or len(key) > 80:
            raise PaginationError("Invalid query parameter")
        if key in reserved_pagination:
            value = _query_single_value(raw)
            if len(value) > MAX_QUERY_VALUE_LENGTH:
                raise PaginationError("Query parameter value is too long")
            if key == "limit":
                raw_limit = value
            elif key == "offset":
                raw_offset = value
                offset_present = True
            elif key == "cursor":
                raw_cursor = value
            elif key == "sort":
                raw_sort = value
            else:
                raw_order = value
            continue
        if key == TENANT_FIELD:
            raise PaginationScopeError("Filtering by tenant scope is not allowed")
        if key in schema.filter_fields:
            field_name, operator = key, "eq"
        elif "__" in key:
            field_name, _, operator = key.partition("__")
            if field_name == TENANT_FIELD:
                raise PaginationScopeError("Filtering by tenant scope is not allowed")
            if field_name not in schema.filter_fields:
                raise PaginationError("Unsupported filter field")
            if not operator or "__" in operator:
                raise PaginationError("Unsupported filter operator")
        else:
            raise PaginationError("Unknown query parameter")
        value = _query_single_value(raw)
        if len(value) > MAX_QUERY_VALUE_LENGTH:
            raise PaginationError("Filter value is too long")
        query_filters.append(_filter_from_query(field_name, operator, value, schema))
        if len(query_filters) > MAX_FILTERS:
            raise PaginationError("Too many filters")
    if raw_limit is None:
        limit = schema.default_limit
    else:
        if not _QUERY_UINT_RE.fullmatch(raw_limit):
            raise PaginationError("Invalid limit")
        limit = int(raw_limit)
        if not (1 <= limit <= max_limit):
            raise PaginationError("Invalid limit")
    if raw_offset is None:
        offset = 0
    else:
        if not _QUERY_UINT_RE.fullmatch(raw_offset):
            raise PaginationError("Invalid offset")
        offset = int(raw_offset)
        if offset > max_offset:
            raise PaginationError("Invalid offset")
    cursor = raw_cursor
    if cursor is not None:
        if (
            not cursor
            or len(cursor) > MAX_CURSOR_LENGTH
            or not _CURSOR_RE.fullmatch(cursor)
        ):
            raise PaginationError("Invalid pagination cursor")
        if offset_present:
            raise PaginationError("Use either cursor or offset, not both")
    if raw_sort is None:
        sort = schema.default_sort
    else:
        if raw_sort not in schema.sort_fields:
            raise PaginationError("Unsupported sort field")
        sort = raw_sort
    if raw_order is None:
        order = schema.default_order
    else:
        if raw_order not in _VALID_ORDERS:
            raise PaginationError("Invalid sort order")
        order = raw_order
    return PageRequest(
        limit=limit,
        offset=offset,
        cursor=cursor,
        sort=sort,
        order=order,
        filters=tuple(query_filters),
    )


def _fingerprint(tenant_id, sort, order, filters):
    items = []
    for flt in filters:
        value = flt.value
        if isinstance(value, tuple):
            value = list(value)
        items.append([flt.field, flt.op, value])
    items.sort(key=_canonical_json)
    material = {
        "tenant": tenant_id,
        "sort": sort,
        "order": order,
        "filters": items,
    }
    return hashlib.sha256(_canonical_json(material).encode("utf-8")).hexdigest()[:32]


def _encode_cursor(tenant_id, schema, request, filters, key):
    sort_value, id_value = key
    payload = {
        "v": CURSOR_VERSION,
        "q": _fingerprint(tenant_id, request.sort, request.order, filters),
        "k": sort_value,
        "i": id_value,
    }
    raw = _canonical_json(payload).encode("utf-8")
    token = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    if len(token) > MAX_CURSOR_LENGTH:
        raise PaginationError("Pagination cursor is too large")
    return token


def _no_duplicate_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError


def _decode_cursor(token, *, tenant_id, schema, request, filters):
    if (
        not isinstance(token, str)
        or not token
        or len(token) > MAX_CURSOR_LENGTH
        or len(token) % 4 == 1
        or not _CURSOR_RE.fullmatch(token)
    ):
        raise PaginationError("Invalid pagination cursor")
    padded = token + "=" * (-len(token) % 4)
    try:
        raw = base64.b64decode(
            padded.encode("ascii"), altchars=b"-_", validate=True
        )
    except (binascii.Error, ValueError, UnicodeEncodeError):
        raise PaginationError("Invalid pagination cursor") from None
    if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != token:
        raise PaginationError("Invalid pagination cursor")
    try:
        payload = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_no_duplicate_pairs,
            parse_constant=_reject_constant,
        )
    except (UnicodeDecodeError, ValueError, TypeError):
        raise PaginationError("Invalid pagination cursor") from None
    if not isinstance(payload, dict) or set(payload) != {"v", "q", "k", "i"}:
        raise PaginationError("Invalid pagination cursor")
    if type(payload["v"]) is not int or payload["v"] != CURSOR_VERSION:
        raise PaginationError("Invalid pagination cursor")
    expected = _fingerprint(tenant_id, request.sort, request.order, filters)
    query_hash = payload["q"]
    if (
        not isinstance(query_hash, str)
        or not _HEX32_RE.fullmatch(query_hash)
        or not hmac.compare_digest(query_hash, expected)
    ):
        raise PaginationError("Invalid pagination cursor")
    sort_spec = schema.sort_fields[request.sort]
    try:
        sort_value = _coerce_typed(sort_spec.kind, payload["k"], sort_spec.max_length)
        id_value = _coerce_id_value(schema.id_kind, payload["i"])
    except ValueError:
        raise PaginationError("Invalid pagination cursor") from None
    return sort_value, id_value


def _record_id(schema, row):
    try:
        return _coerce_id_value(schema.id_kind, row.get(schema.id_field))
    except ValueError:
        raise PaginationError("Invalid record identifier") from None


def _row_matches_filters(row, filters, schema):
    for flt in filters:
        if flt.field not in row:
            return False
        raw_value = row.get(flt.field)
        if raw_value is None:
            return False
        spec = schema.filter_fields[flt.field]
        try:
            value = _coerce_typed(spec.kind, raw_value, None)
        except ValueError:
            return False
        target = flt.value
        if flt.op == "eq":
            matched = value == target
        elif flt.op == "ne":
            matched = value != target
        elif flt.op == "in":
            matched = value in target
        elif flt.op == "contains":
            matched = isinstance(value, str) and target in value
        elif flt.op == "startswith":
            matched = isinstance(value, str) and value.startswith(target)
        elif flt.op == "gt":
            matched = value > target
        elif flt.op == "gte":
            matched = value >= target
        elif flt.op == "lt":
            matched = value < target
        elif flt.op == "lte":
            matched = value <= target
        else:  # pragma: no cover - schema/filter validation prevents this
            raise PaginationError("Unsupported filter operator")
        if not matched:
            return False
    return True


def _record_sort_key(row, schema, sort):
    spec = schema.sort_fields[sort]
    if sort not in row:
        raise PaginationError("Record is missing sort field")
    try:
        sort_value = _coerce_typed(spec.kind, row.get(sort), spec.max_length)
    except ValueError:
        raise PaginationError("Record sort value is invalid") from None
    return sort_value, _record_id(schema, row)


def paginate_records(records, *, tenant_id, schema, request):
    """Apply tenant scope, filters, stable order and cursor/offset pagination."""
    tenant = _validate_tenant_id(tenant_id)
    max_limit, max_offset = _validate_schema(schema)
    if not isinstance(request, PageRequest):
        raise PaginationError("A PageRequest is required")
    if not _is_int(request.limit) or not (1 <= request.limit <= max_limit):
        raise PaginationError("Invalid limit")
    if not _is_int(request.offset) or not (0 <= request.offset <= max_offset):
        raise PaginationError("Invalid offset")
    if request.cursor is not None:
        if (
            not isinstance(request.cursor, str)
            or not request.cursor
            or len(request.cursor) > MAX_CURSOR_LENGTH
            or not _CURSOR_RE.fullmatch(request.cursor)
        ):
            raise PaginationError("Invalid pagination cursor")
        if request.offset != 0:
            raise PaginationError("Use either cursor or offset, not both")
    if not isinstance(request.sort, str) or request.sort not in schema.sort_fields:
        raise PaginationError("Unsupported sort field")
    if not isinstance(request.order, str) or request.order not in _VALID_ORDERS:
        raise PaginationError("Invalid sort order")
    filters = normalise_filters(request.filters, schema=schema)
    if records is None:
        rows = []
    elif isinstance(records, (str, bytes, bytearray, Mapping)):
        raise PaginationError("Records must be an iterable of objects")
    else:
        try:
            rows = list(records)
        except TypeError:
            raise PaginationError("Records must be an iterable of objects") from None
    own_rows = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise PaginationError("Record must be an object")
        if row.get(TENANT_FIELD) != tenant:
            continue
        own_rows.append(row)
    matched_rows = [
        row for row in own_rows if _row_matches_filters(row, filters, schema)
    ]
    keyed = []
    seen_ids = set()
    for row in matched_rows:
        key = _record_sort_key(row, schema, request.sort)
        marker = (type(key[1]).__name__, key[1])
        if marker in seen_ids:
            raise PaginationError("Duplicate record identifier")
        seen_ids.add(marker)
        keyed.append((key, row))
    keyed.sort(key=lambda item: item[0], reverse=(request.order == "desc"))
    total = len(keyed)
    if request.cursor is None:
        page = keyed[request.offset:request.offset + request.limit + 1]
        page_items = page[:request.limit]
        has_next = len(page) > request.limit
        has_previous = request.offset > 0
        next_offset = (
            request.offset + len(page_items) if has_next else None
        )
    else:
        cursor_key = _decode_cursor(
            request.cursor,
            tenant_id=tenant,
            schema=schema,
            request=request,
            filters=filters,
        )
        if request.order == "asc":
            remaining = [item for item in keyed if item[0] > cursor_key]
        else:
            remaining = [item for item in keyed if item[0] < cursor_key]
        page = remaining[:request.limit + 1]
        page_items = page[:request.limit]
        has_next = len(remaining) > request.limit
        has_previous = (total - len(remaining)) > 0
        next_offset = None
    next_cursor = None
    if has_next and page_items:
        next_cursor = _encode_cursor(
            tenant, schema, request, filters, page_items[-1][0]
        )
    return {
        "items": [deepcopy(item[1]) for item in page_items],
        "count": len(page_items),
        "limit": request.limit,
        "offset": request.offset,
        "total": total,
        "has_next": has_next,
        "has_previous": has_previous,
        "next_offset": next_offset,
        "next_cursor": next_cursor,
        "sort": request.sort,
        "order": request.order,
        "mode": request.mode,
    }


def paginate_query(records, *, tenant_id, schema, params=None):
    """Convenience wiring helper: validate tenant, parse query params, paginate."""
    _validate_tenant_id(tenant_id)
    request = parse_page_params(params, schema=schema)
    return paginate_records(records, tenant_id=tenant_id, schema=schema, request=request)
