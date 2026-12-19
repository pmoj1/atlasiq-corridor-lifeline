"""Shared fail-closed runtime configuration validators (stdlib only).

The cloud entrypoint and the local HTTP entrypoint must agree on what counts as
an acceptable public HTTPS origin; a malformed or ambiguous value must raise
ValueError before any service, listener or worker is created.
"""
import ipaddress
import re
from urllib.parse import urlsplit


def validate_public_origin(value):
    """Return the canonical public HTTPS origin or raise ValueError.

    Accepts only a bare public HTTPS authority with an optional root slash or
    explicit :443 port. Credentials, paths, queries, fragments, loopback,
    private addresses and reserved/special-use names are rejected.
    """
    origin = value
    if not isinstance(origin, str) or not origin or origin != origin.strip() or any(ord(c) < 33 for c in origin):
        raise ValueError('Configure an exact HTTPS public origin')
    parsed = urlsplit(origin)
    try:
        port = parsed.port
    except ValueError:
        raise ValueError('Configure an exact HTTPS public origin') from None
    hostname = parsed.hostname or ''
    if (parsed.scheme != 'https' or not hostname or parsed.username is not None or parsed.password is not None
            or parsed.path not in ('', '/') or parsed.query or parsed.fragment or port not in (None, 443)
            or hostname == 'localhost' or hostname.endswith(('.local', '.localhost', '.internal', '.test', '.invalid', '.localdomain'))):
        raise ValueError('Configure an exact HTTPS public origin')
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        labels = hostname.split('.')
        if (len(labels) < 2 or len(hostname) > 253 or not hostname.isascii()
                or not any(c.isalpha() for c in labels[-1])
                or any(not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label) for label in labels)):
            raise ValueError('Use a public HTTPS hostname') from None
    else:
        if not address.is_global:
            raise ValueError('Use a public HTTPS hostname')
    canonical_host = '[' + hostname + ']' if ':' in hostname else hostname
    return 'https://' + canonical_host
