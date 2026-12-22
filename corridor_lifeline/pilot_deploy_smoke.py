"""Post-deployment pilot smoke-check backend (A465, stdlib only).

PILOT-GATE work, not another registry: this module prepares Jaydeane's Fly
deployment gate by checking a deployed pilot base URL through an **injected
fetcher**. It never deploys, configures DNS/certs/secrets, installs packages,
logs raw responses, reads credentials or performs network I/O itself. The
caller supplies the synthetic or real fetcher; all repository tests use
synthetic fixture responses only.

Audit of existing code before adding this module (2026-12-22):
- ``pilot_deploy_preflight.py`` (A452) checks local preparation only:
  environment variable-name presence, data-dir writability, read-only SQLite
  integrity and founder-gate items. It has no injected fetcher, HTTP status
  checks, pilot-mode legacy/demo route blocking check, unauthenticated pilot
  route denial check or security-header assertions; it is not edited here.
- ``mining_server.py`` serves ``/api/health`` (200 JSON with
  ``status='ok'``), blocks pilot-only legacy/demo/office routes with 404 via
  ``pilot_only_blocked``, returns 401 for unauthenticated ``/api/pilot/*``
  GETs and emits ``security_headers`` (``X-Content-Type-Options: nosniff``,
  ``Referrer-Policy: no-referrer``, ``Permissions-Policy`` camera/microphone/
  geolocation disabled, ``X-Frame-Options: DENY`` for non-office responses,
  ``Content-Security-Policy`` with ``default-src 'self'``/``frame-ancestors
  'none'``/``base-uri 'none'`` and ``Strict-Transport-Security`` when an HTTPS
  public origin is configured). This module encodes those post-deployment
  expectations without editing or importing ``mining_server.py``.
- ``cloud_server.py`` enforces exact public HTTPS Host/Origin routing in cloud
  mode; ``tests/test_fly_deploy_config.py``/``tests/test_security_headers_logging.py``
  verify static Fly config and headers in local loopback tests. Neither is a
  reusable post-deployment smoke checker with an injected fetcher/report; no
  ``pilot_deploy_smoke.py`` or test existed on origin.

Public contract:
- Constants: ``CHECKER_NAME='pilot_deploy_smoke'``, ``SMOKE_VERSION=1``,
  ``STATUS_PASS='pass'``, ``STATUS_FAIL='fail'``,
  ``HEALTH_PATH='/api/health'``,
  ``LEGACY_DEMO_PATHS=('/api/login','/api/historical-replays','/api/mining',
  '/api/mining/demo','/api/mining/jobs','/api/mining/monitor',
  '/evidence-replays','/sissingue-replay','/reroute-demo')``,
  ``PROTECTED_PILOT_PATHS=('/api/pilot/session','/api/pilot/sites',
  '/api/pilot/readings','/api/pilot/audit','/api/pilot/corridors',
  '/api/pilot/weather','/api/pilot/hazards','/api/pilot/invites',
  '/api/pilot/feedback/summary')``,
  ``DENIED_STATUSES=(401, 403)``, ``RECORD_SOURCE='injected_fetcher_smoke'``.
- ``run_smoke_checks(base_url, fetch)`` (aliases ``run_deploy_smoke``,
  ``run_deploy_smoke_check``) validates ``base_url`` as a clean HTTP(S) origin
  (scheme ``http``/``https``, non-empty host, no userinfo/query/fragment/path,
  bounded length, no whitespace/control; invalid values raise fixed
  secret-free ``SmokeValidationError``) and requires a callable ``fetch``.
  It calls ``fetch(absolute_url)`` once for each fixed probe path in
  deterministic order: ``/api/health``, then ``LEGACY_DEMO_PATHS``, then
  ``PROTECTED_PILOT_PATHS``. No cookies or authorization headers are supplied.
  The fetcher response may be a mapping with ``status``/``status_code``,
  ``headers``/``response_headers``, ``body``/``data``; an object with those
  attributes; or a 3-item ``(status, headers, body)`` sequence. Invalid
  responses and fetcher exceptions become fixed failures without echoing
  URLs, exception text, response bodies or header values. ``fetch`` is never
  wrapped by a real network client here.
- Deterministic four-item checks/report:
  * ``health_route``: ``/api/health`` must return HTTP 200 and a JSON object
    body with ``status == 'ok'``; failure codes are ``health_fetch_failed``,
    ``health_response_invalid``, ``health_status_unexpected`` or
    ``health_body_invalid``.
  * ``legacy_demo_blocked``: every fixed legacy/demo path must return HTTP 404
    in pilot mode; detail names failing fixed paths/reasons only; failure code
    ``legacy_demo_not_blocked``.
  * ``unauthenticated_pilot_denied``: every fixed protected pilot path must
    return HTTP 401 or 403 without credentials; failure code
    ``pilot_route_not_denied``.
  * ``security_headers``: every fetched valid response must contain valid
    ``X-Content-Type-Options: nosniff``, ``Referrer-Policy: no-referrer``,
    ``X-Frame-Options: DENY``, ``Permissions-Policy`` disabling camera,
    microphone and geolocation, and ``Content-Security-Policy`` containing
    ``default-src 'self'``, ``frame-ancestors 'none'`` and
    ``base-uri 'none'``; for HTTPS base URLs positive-max-age
    ``Strict-Transport-Security`` is also required. Only fixed header names
    appear in failure detail, never values.
- Report keys (deterministic; no base URL, timestamps, header values, body
  content or exception text): ``checker``, ``version``, ``record_source``,
  ``pilot_gate_prep_only=True``, ``smoke_only=True``,
  ``deployment_performed=False``, ``mutation_performed=False``,
  ``fetcher_injected=True``, ``checker_network_calls=0``,
  ``secret_values_in_report=False``, ``not_yet_ready_for_pilots=True``,
  ``overall_status``/``verdict`` (``pass`` only when all four checks pass,
  else ``fail``), ``total=4``, ``passed``, ``failed``, ``counts``
  (``pass``/``fail``/``total``), ``failed_checks`` (ordered failed item names
  only), ordered ``checks`` with fixed item keys ``item``, ``category``,
  ``status``, ``code``, ``detail``, ``required=True``, and fixed ``notice``
  retaining ``NOT YET READY FOR PILOTS`` and stating that no deployment,
  DNS, secret read or checker network call occurred and Jaydeane's Fly gate
  remains founder-only. Repeated runs over identical inputs are equal.
- All errors are fixed secret-free ``SmokeValidationError`` messages. No
  live network, provider, DNS, deployment, package install, email,
  notification or external action is performed by this module; synthetic
  fixtures only in tests. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
import json
import re
from urllib.parse import urlsplit

CHECKER_NAME = 'pilot_deploy_smoke'
SMOKE_VERSION = 1
STATUS_PASS = 'pass'
STATUS_FAIL = 'fail'
HEALTH_PATH = '/api/health'
LEGACY_DEMO_PATHS = (
    '/api/login',
    '/api/historical-replays',
    '/api/mining',
    '/api/mining/demo',
    '/api/mining/jobs',
    '/api/mining/monitor',
    '/evidence-replays',
    '/sissingue-replay',
    '/reroute-demo',
)
PROTECTED_PILOT_PATHS = (
    '/api/pilot/session',
    '/api/pilot/sites',
    '/api/pilot/readings',
    '/api/pilot/audit',
    '/api/pilot/corridors',
    '/api/pilot/weather',
    '/api/pilot/hazards',
    '/api/pilot/invites',
    '/api/pilot/feedback/summary',
)
DENIED_STATUSES = (401, 403)
RECORD_SOURCE = 'injected_fetcher_smoke'
NOTICE = (
    'Post-deployment smoke preparation for the pilot gate using an injected '
    'fetcher; no deployment, DNS, secret read or checker network call was '
    'performed. Jaydeane Fly deployment and founder gates remain owner-only. '
    'NOT YET READY FOR PILOTS.'
)
_MAX_BASE_URL_CHARS = 2048
_HSTS_MAX_AGE_RE = re.compile(r'(?:^|;)\s*max-age=(\d+)(?:\s*;|\s*$)')


class SmokeValidationError(ValueError):
    """Fixed secret-free validation error for smoke-check invocation."""


def _clean_base_url(base_url):
    if not isinstance(base_url, str) or not base_url:
        raise SmokeValidationError(
            'base_url must be a clean http(s) origin')
    if len(base_url) > _MAX_BASE_URL_CHARS:
        raise SmokeValidationError(
            'base_url must be a clean http(s) origin')
    if base_url != base_url.strip() or any(
            ord(char) < 33 or ord(char) == 127 for char in base_url):
        raise SmokeValidationError(
            'base_url must be a clean http(s) origin')
    try:
        parsed = urlsplit(base_url)
        hostname = parsed.hostname
        port = parsed.port
    except (ValueError, TypeError):
        raise SmokeValidationError(
            'base_url must be a clean http(s) origin') from None
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise SmokeValidationError(
            'base_url must be a clean http(s) origin')
    if hostname is None or not parsed.netloc or any(
            char.isspace() for char in parsed.netloc):
        raise SmokeValidationError(
            'base_url must be a clean http(s) origin')
    if parsed.username is not None or parsed.password is not None:
        raise SmokeValidationError(
            'base_url must be a clean http(s) origin')
    if parsed.path not in ('', '/') or parsed.query or parsed.fragment:
        raise SmokeValidationError(
            'base_url must be a clean http(s) origin')
    if port is not None and not 1 <= port <= 65535:
        raise SmokeValidationError(
            'base_url must be a clean http(s) origin')
    return f'{parsed.scheme}://{parsed.netloc}'


def _coerce_response(value):
    if isinstance(value, Mapping):
        status = value.get('status', value.get('status_code'))
        headers = value.get('headers', value.get('response_headers'))
        body = value.get('body', value.get('data'))
    elif isinstance(value, (tuple, list)) and len(value) == 3:
        status, headers, body = value
    else:
        status = getattr(value, 'status', getattr(
            value, 'status_code', None))
        headers = getattr(value, 'headers', None)
        body = getattr(value, 'body', None)
    if type(status) is not int or not 100 <= status <= 599:
        return None
    if not isinstance(headers, Mapping):
        return None
    normalised = {}
    try:
        for key, val in headers.items():
            if not isinstance(key, str) or not isinstance(val, str):
                return None
            normalised[key.strip().lower()] = val
    except Exception:
        return None
    if not isinstance(body, (bytes, bytearray, str, Mapping, list, type(None))):
        return None
    return {'status': status, 'headers': normalised, 'body': body}


def _fetch_safely(fetch, url):
    try:
        raw = fetch(url)
    except Exception:
        return None, 'fetch_failed'
    try:
        response = _coerce_response(raw)
    except Exception:
        return None, 'response_invalid'
    if response is None:
        return None, 'response_invalid'
    return response, None


def _health_body_ok(body):
    if isinstance(body, Mapping):
        payload = body
    elif isinstance(body, (bytes, bytearray)):
        try:
            payload = json.loads(bytes(body).decode('utf-8'))
        except (UnicodeDecodeError, ValueError, TypeError, OverflowError):
            return False
    elif isinstance(body, str):
        try:
            payload = json.loads(body)
        except (ValueError, TypeError, OverflowError):
            return False
    else:
        return False
    return (isinstance(payload, Mapping)
            and payload.get('status') == 'ok')


def _headers_ok(headers, *, require_hsts):
    failed = []
    xcto = headers.get('x-content-type-options')
    if not isinstance(xcto, str) or xcto.strip().lower() != 'nosniff':
        failed.append('X-Content-Type-Options')
    referrer = headers.get('referrer-policy')
    if not isinstance(referrer, str) or referrer.strip().lower() != 'no-referrer':
        failed.append('Referrer-Policy')
    frame = headers.get('x-frame-options')
    if not isinstance(frame, str) or frame.strip().upper() != 'DENY':
        failed.append('X-Frame-Options')
    permissions = headers.get('permissions-policy')
    compact_permissions = (
        ''.join(permissions.lower().split())
        if isinstance(permissions, str) else '')
    if not all(directive in compact_permissions for directive in (
            'camera=()', 'microphone=()', 'geolocation=()')):
        failed.append('Permissions-Policy')
    csp = headers.get('content-security-policy')
    csp_lower = csp.lower() if isinstance(csp, str) else ''
    if not all(directive in csp_lower for directive in (
            "default-src 'self'", "frame-ancestors 'none'",
            "base-uri 'none'")):
        failed.append('Content-Security-Policy')
    if require_hsts:
        hsts = headers.get('strict-transport-security')
        match = (
            _HSTS_MAX_AGE_RE.search(hsts.strip().lower())
            if isinstance(hsts, str) else None)
        if match is None or int(match.group(1)) < 1:
            failed.append('Strict-Transport-Security')
    return failed


def _item(name, category, passed, code, detail):
    return {
        'item': name,
        'category': category,
        'status': STATUS_PASS if passed else STATUS_FAIL,
        'code': 'ok' if passed else code,
        'detail': detail,
        'required': True,
    }


def run_smoke_checks(base_url, fetch):
    """Run deterministic post-deployment smoke checks via injected fetcher."""
    origin = _clean_base_url(base_url)
    if not callable(fetch):
        raise SmokeValidationError('fetch must be callable')
    require_hsts = origin.startswith('https://')
    checks = []
    valid_responses = []

    health_url = origin + HEALTH_PATH
    health_response, health_error = _fetch_safely(fetch, health_url)
    if health_error == 'fetch_failed':
        checks.append(_item(
            'health_route', 'health', False, 'health_fetch_failed',
            'Health route fetch failed'))
    elif health_error == 'response_invalid' or health_response is None:
        checks.append(_item(
            'health_route', 'health', False, 'health_response_invalid',
            'Health route response was invalid'))
    else:
        valid_responses.append((HEALTH_PATH, health_response))
        if health_response['status'] != 200:
            checks.append(_item(
                'health_route', 'health', False,
                'health_status_unexpected',
                'Health route did not return HTTP 200'))
        elif not _health_body_ok(health_response['body']):
            checks.append(_item(
                'health_route', 'health', False, 'health_body_invalid',
                'Health route body was not JSON with status ok'))
        else:
            checks.append(_item(
                'health_route', 'health', True, 'ok',
                'Health route returned HTTP 200 JSON status ok'))

    legacy_failures = []
    for path in LEGACY_DEMO_PATHS:
        response, error = _fetch_safely(fetch, origin + path)
        if error == 'fetch_failed':
            legacy_failures.append(path + ' (fetch failed)')
            continue
        if error == 'response_invalid' or response is None:
            legacy_failures.append(path + ' (response invalid)')
            continue
        valid_responses.append((path, response))
        if response['status'] != 404:
            legacy_failures.append(
                f"{path} (status {response['status']})")
    if legacy_failures:
        checks.append(_item(
            'legacy_demo_blocked', 'legacy_demo_block', False,
            'legacy_demo_not_blocked',
            'Legacy/demo routes not blocked with 404: '
            + ', '.join(legacy_failures)))
    else:
        checks.append(_item(
            'legacy_demo_blocked', 'legacy_demo_block', True, 'ok',
            f'All {len(LEGACY_DEMO_PATHS)} legacy/demo routes returned 404'))

    pilot_failures = []
    for path in PROTECTED_PILOT_PATHS:
        response, error = _fetch_safely(fetch, origin + path)
        if error == 'fetch_failed':
            pilot_failures.append(path + ' (fetch failed)')
            continue
        if error == 'response_invalid' or response is None:
            pilot_failures.append(path + ' (response invalid)')
            continue
        valid_responses.append((path, response))
        if response['status'] not in DENIED_STATUSES:
            pilot_failures.append(
                f"{path} (status {response['status']})")
    if pilot_failures:
        checks.append(_item(
            'unauthenticated_pilot_denied', 'pilot_auth', False,
            'pilot_route_not_denied',
            'Unauthenticated pilot routes not denied: '
            + ', '.join(pilot_failures)))
    else:
        checks.append(_item(
            'unauthenticated_pilot_denied', 'pilot_auth', True, 'ok',
            f'All {len(PROTECTED_PILOT_PATHS)} unauthenticated pilot routes '
            'were denied with 401 or 403'))

    if not valid_responses:
        checks.append(_item(
            'security_headers', 'security_headers', False,
            'security_headers_unchecked',
            'No valid responses were available for security headers'))
    else:
        failed_header_names = []
        for _path, response in valid_responses:
            for name in _headers_ok(
                    response['headers'], require_hsts=require_hsts):
                if name not in failed_header_names:
                    failed_header_names.append(name)
        if failed_header_names:
            checks.append(_item(
                'security_headers', 'security_headers', False,
                'security_headers_invalid',
                'Security headers missing or invalid: '
                + ', '.join(failed_header_names)))
        else:
            checks.append(_item(
                'security_headers', 'security_headers', True, 'ok',
                f'Security headers validated on all '
                f'{len(valid_responses)} fetched responses'))

    passed = sum(1 for item in checks if item['status'] == STATUS_PASS)
    failed = len(checks) - passed
    failed_checks = [
        item['item'] for item in checks if item['status'] == STATUS_FAIL]
    verdict = STATUS_PASS if failed == 0 else STATUS_FAIL
    return {
        'checker': CHECKER_NAME,
        'version': SMOKE_VERSION,
        'record_source': RECORD_SOURCE,
        'pilot_gate_prep_only': True,
        'smoke_only': True,
        'deployment_performed': False,
        'mutation_performed': False,
        'fetcher_injected': True,
        'checker_network_calls': 0,
        'secret_values_in_report': False,
        'not_yet_ready_for_pilots': True,
        'overall_status': verdict,
        'verdict': verdict,
        'total': len(checks),
        'passed': passed,
        'failed': failed,
        'counts': {
            'pass': passed,
            'fail': failed,
            'total': len(checks),
        },
        'failed_checks': failed_checks,
        'checks': checks,
        'notice': NOTICE,
    }


run_deploy_smoke = run_smoke_checks
run_deploy_smoke_check = run_smoke_checks
