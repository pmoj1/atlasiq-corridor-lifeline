"""Pilot API request-id handling and safe structured error envelopes (A302).

Pure stdlib backend utility. It is intentionally not wired into the HTTP
server by this lane; existing server handlers can call these helpers at the
wiring points listed in the A294/A302 handoff without changing response
payloads until a coordinated API migration.

Public contract:
  * ``build_error_envelope(...)`` always returns exactly four keys:
    ``error_code``, ``message``, ``request_id`` and ``status``.
  * Messages are fixed per error category and never include the original
    exception text, traceback, file paths, SQL or secret values.
  * A safe client-supplied request id is preserved; missing, unsafe or
    oversized ids are replaced with a freshly generated 32-char lowercase hex
    id (or a validated deterministic id from an injected generator for tests).
"""
import re
import secrets

REQUEST_ID_BYTES = 16
MAX_CLIENT_REQUEST_ID_LENGTH = 128
ERROR_ENVELOPE_FIELDS = ('error_code', 'message', 'request_id', 'status')

_GENERATED_REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
_SAFE_CLIENT_REQUEST_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$')

# Stable public catalog: category -> fixed status, machine code and message.
ERROR_CATALOG = {
    'validation': {
        'status': 422,
        'error_code': 'validation_error',
        'message': 'Request validation failed.',
    },
    'authentication': {
        'status': 401,
        'error_code': 'authentication_required',
        'message': 'Authentication required.',
    },
    'forbidden': {
        'status': 403,
        'error_code': 'forbidden',
        'message': 'Not authorised.',
    },
    'not_found': {
        'status': 404,
        'error_code': 'not_found',
        'message': 'Resource not found.',
    },
    'conflict': {
        'status': 409,
        'error_code': 'conflict',
        'message': 'Request conflicts with existing state.',
    },
    'rate_limit': {
        'status': 429,
        'error_code': 'rate_limited',
        'message': 'Too many requests; retry later.',
    },
    'storage_unavailable': {
        'status': 503,
        'error_code': 'storage_unavailable',
        'message': 'Storage is temporarily unavailable.',
    },
    'internal': {
        'status': 500,
        'error_code': 'internal_error',
        'message': 'Internal server error.',
    },
}

_CATEGORY_ALIASES = {
    'validation': 'validation',
    'validation_error': 'validation',
    'invalid': 'validation',
    'auth': 'authentication',
    'authentication': 'authentication',
    'authentication_required': 'authentication',
    'unauthenticated': 'authentication',
    'unauthorised': 'authentication',
    'unauthorized': 'authentication',
    'forbidden': 'forbidden',
    'permission_denied': 'forbidden',
    'access_denied': 'forbidden',
    'not_found': 'not_found',
    'notfound': 'not_found',
    'missing': 'not_found',
    'resource_not_found': 'not_found',
    'conflict': 'conflict',
    'already_exists': 'conflict',
    'duplicate': 'conflict',
    'rate_limit': 'rate_limit',
    'ratelimit': 'rate_limit',
    'rate_limited': 'rate_limit',
    'too_many_requests': 'rate_limit',
    'quota': 'rate_limit',
    'quota_exceeded': 'rate_limit',
    'storage_unavailable': 'storage_unavailable',
    'storage': 'storage_unavailable',
    'database_unavailable': 'storage_unavailable',
    'internal': 'internal',
    'internal_error': 'internal',
    'server_error': 'internal',
    'unexpected': 'internal',
    'unknown': 'internal',
}

_STATUS_TO_CATEGORY = {
    401: 'authentication',
    403: 'forbidden',
    404: 'not_found',
    409: 'conflict',
    422: 'validation',
    429: 'rate_limit',
    500: 'internal',
    503: 'storage_unavailable',
}

_EXCEPTION_CATEGORY_BY_NAME = {
    'ValueError': 'validation',
    'TypeError': 'validation',
    'ValidationError': 'validation',
    'OptionsParameterError': 'validation',
    'AuthError': 'authentication',
    'AuthenticationError': 'authentication',
    'UnauthorizedError': 'authentication',
    'UnauthenticatedError': 'authentication',
    'PermissionError': 'forbidden',
    'ForbiddenError': 'forbidden',
    'AccessDeniedError': 'forbidden',
    'NotFoundError': 'not_found',
    'FileNotFoundError': 'not_found',
    'LookupError': 'not_found',
    'KeyError': 'not_found',
    'ConflictError': 'conflict',
    'AlreadyExistsError': 'conflict',
    'RateLimitError': 'rate_limit',
    'TooManyRequestsError': 'rate_limit',
    'PilotQuotaExceeded': 'rate_limit',
    'FeedbackQuotaExceeded': 'rate_limit',
    'PilotDocumentQuotaExceeded': 'rate_limit',
    'QuotaExceeded': 'rate_limit',
    'StorageUnavailableError': 'storage_unavailable',
    'PilotDocumentStoreError': 'storage_unavailable',
    'PilotDocumentStoreCorruptError': 'storage_unavailable',
    'PilotDocumentCorruptError': 'storage_unavailable',
    'DatabaseUnavailableError': 'storage_unavailable',
}


def _normalise_category_name(category):
    if not isinstance(category, str):
        raise ValueError('Unknown error category')
    key = re.sub(r'[\s-]+', '_', category.strip().lower())
    canonical = _CATEGORY_ALIASES.get(key)
    if canonical is None:
        raise ValueError('Unknown error category')
    return canonical


normalize_category = _normalise_category_name
normalise_category = _normalise_category_name


def validate_request_id(value):
    """Return True when *value* is a safe, bounded client request id string."""
    if not isinstance(value, str):
        return False
    if not value or len(value) > MAX_CLIENT_REQUEST_ID_LENGTH:
        return False
    return _SAFE_CLIENT_REQUEST_ID_RE.fullmatch(value) is not None


is_safe_request_id = validate_request_id


def generate_request_id(*, generator=None):
    """Return a 32-char lowercase hex request id.

    ``generator`` is an optional test seam matching ``secrets.token_hex``:
    it receives ``REQUEST_ID_BYTES`` and must return a 32-char lowercase hex
    string. Invalid generator output falls back to ``secrets.token_hex`` so a
    production response can never receive an unsafe id.
    """
    if generator is not None:
        try:
            candidate = generator(REQUEST_ID_BYTES)
        except Exception:
            candidate = None
        if isinstance(candidate, str) and _GENERATED_REQUEST_ID_RE.fullmatch(candidate):
            return candidate
    return secrets.token_hex(REQUEST_ID_BYTES)


def resolve_request_id(client_request_id=None, *, generator=None):
    """Preserve a safe client id, otherwise generate a replacement id."""
    if validate_request_id(client_request_id):
        return client_request_id
    return generate_request_id(generator=generator)


make_request_id = generate_request_id


def classify_error(error=None, *, category=None):
    """Map an explicit category or exception to a canonical safe category.

    The original exception message is never inspected, avoiding accidental
    classification from attacker-controlled text or secret-bearing internals.
    Unrecognised objects/exceptions fall back to ``internal``.
    """
    if category is not None:
        return _normalise_category_name(category)
    if error is None:
        return 'internal'
    if isinstance(error, str):
        try:
            return _normalise_category_name(error)
        except ValueError:
            return 'internal'
    for attribute in ('error_category', 'category'):
        value = getattr(error, attribute, None)
        if isinstance(value, str):
            try:
                return _normalise_category_name(value)
            except ValueError:
                pass
    for attribute in ('status_code', 'status'):
        value = getattr(error, attribute, None)
        if type(value) is int and value in _STATUS_TO_CATEGORY:
            return _STATUS_TO_CATEGORY[value]
    for cls in type(error).__mro__:
        mapped = _EXCEPTION_CATEGORY_BY_NAME.get(cls.__name__)
        if mapped is not None:
            return mapped
        if getattr(cls, '__module__', '') == 'sqlite3':
            return 'storage_unavailable'
    if isinstance(error, (OSError, ConnectionError)):
        return 'storage_unavailable'
    return 'internal'


def map_error(error=None, *, category=None):
    """Return the fixed ``status``, ``error_code`` and ``message`` mapping.

    The returned dict contains only those three safe fields; no exception
    message, class internals, paths or traceback details are copied.
    """
    canonical = classify_error(error, category=category)
    spec = ERROR_CATALOG[canonical]
    return {
        'status': spec['status'],
        'error_code': spec['error_code'],
        'message': spec['message'],
    }


def build_error_envelope(error=None, *, category=None, request_id=None, generator=None):
    """Build the stable four-field pilot API error envelope.

    Keys are exactly ``error_code``, ``message``, ``request_id`` and ``status``.
    Unsafe/oversized ``request_id`` input is replaced via ``resolve_request_id``;
    safe client ids are preserved. The result is strict-JSON serialisable and
    contains no original exception text, traceback, file path or secret.
    """
    mapping = map_error(error, category=category)
    safe_request_id = resolve_request_id(request_id, generator=generator)
    return {
        'error_code': mapping['error_code'],
        'message': mapping['message'],
        'request_id': safe_request_id,
        'status': mapping['status'],
    }


error_envelope = build_error_envelope
