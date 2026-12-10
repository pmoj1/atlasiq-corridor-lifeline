"""Fixed, bounded health check for the preserved local Australia desk.

No arbitrary URL, credential forwarding or proxying. A local legacy service is
not an integrated shared-shell route and is never offered from a cloud origin.
"""
import json
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler

DESK_URL = 'http://127.0.0.1:8770'


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, 'Legacy health redirects are not allowed', headers, fp)


def _open_health(url, timeout):
    # Loopback remains loopback even in a proxy-configured environment or if a
    # different local listener tries to redirect the fixed health request.
    return build_opener(ProxyHandler({}), _NoRedirect()).open(url, timeout=timeout)


def legacy_status(public_origin='', fetch=None):
    result = {'status': 'unavailable', 'url': None, 'shared_shell': False,
              'notice': 'Separate original Australia desk is not running. See the local launcher instructions; it is not integrated into this shell.'}
    if public_origin:
        result['notice'] = 'The original local Australia desk is unavailable from this hosted workspace; shared-shell migration is incomplete.'
        return result
    try:
        with (fetch or _open_health)(DESK_URL + '/api/health', timeout=0.75) as response:
            raw = response.read(2049)
        if len(raw) > 2048:
            return result
        data = json.loads(raw)
        if isinstance(data, dict) and data.get('service') == 'AtlasIQ' and data.get('version') == 'desktop-4' and data.get('ui_ready') is True:
            result.update(status='available', url=DESK_URL,
                          notice='Original Australia desk is running as a separate local interface. Its design and context are not integrated into this shell.')
    except (OSError, ValueError, TypeError):
        pass
    return result
