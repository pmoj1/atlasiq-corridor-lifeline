#!/usr/bin/env python3
"""Read-only dependency vulnerability scan against the public OSV API (A46).

Queries ``https://api.osv.dev/v1/querybatch`` for every exact pin in the
canonical ``requirements-platform.lock`` (``PyPI`` ecosystem). It uses only the
Python standard library and needs no credentials, account, API key or installed
third-party packages, so the same command runs locally and in CI:

    python scripts/check_dependency_vulnerabilities.py --lock requirements-platform.lock

Exit codes:
  0  scan completed and no OSV advisories were returned for any locked version
  1  scan completed and at least one OSV advisory matched a locked version
  2  could not complete a trustworthy scan (bad lock, network/HTTP/JSON error);
     this is a failure, never a clean result.

Limits are documented in docs/agent-team/a46-dependency-vulnerability-scan.md:
this checks public Python/PyPI OSV advisories for the lock's exact pins only.
It does not hash-verify artifacts, scan container OS packages, base images,
npm/frontend dependencies, GitHub Actions, or prove that no vulnerability exists.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from urllib import error as urlerror
from urllib import request as urlrequest

DEFAULT_API_URL = 'https://api.osv.dev'
DEFAULT_LOCK_PATH = Path(__file__).resolve().parents[1] / 'requirements-platform.lock'
ECOSYSTEM = 'PyPI'
DEFAULT_BATCH_SIZE = 100
DEFAULT_TIMEOUT_SECONDS = 20.0
_LOCK_LINE_RE = re.compile(
    r'^([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)==([0-9]+(?:\.[0-9]+)*)$')


class ScanError(RuntimeError):
    """Raised when a trustworthy vulnerability scan cannot be completed."""


def normalize_name(name):
    """PEP 503-style normalisation for comparing package names."""
    return re.sub(r'[-_.]+', '-', name).strip().lower()


def parse_lock(path):
    """Return ordered ``[{'name', 'version'}, ...]`` from an exact-pin lock."""
    path = Path(path)
    if not path.is_file():
        raise ScanError(f'missing lock file: {path}')
    packages = []
    seen = {}
    for line_number, raw in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        line = raw.split('#', 1)[0].strip()
        if not line:
            continue
        match = _LOCK_LINE_RE.match(line)
        if not match:
            raise ScanError(
                f'{path}:{line_number}: lock entries must be exact name==version pins, '
                f'got {raw.strip()!r}')
        name, version = match.groups()
        key = normalize_name(name)
        if key in seen:
            raise ScanError(
                f'{path}:{line_number}: duplicate/conflicting pin for {key!r} '
                f'(first at line {seen[key]})')
        seen[key] = line_number
        packages.append({'name': name, 'version': version})
    if not packages:
        raise ScanError(f'{path} contains no pinned entries')
    return packages


def _batch_results(api_url, queries, timeout):
    url = api_url.rstrip('/') + '/v1/querybatch'
    body = json.dumps({'queries': queries}).encode('utf-8')
    request = urlrequest.Request(
        url,
        data=body,
        method='POST',
        headers={
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'User-Agent': 'atlasiq-dependency-vulnerability-scan/1.0',
        },
    )
    try:
        with urlrequest.urlopen(request, timeout=timeout) as response:
            payload = response.read()
    except urlerror.HTTPError as exc:
        raise ScanError(f'OSV API returned HTTP {exc.code} for {url}') from exc
    except (urlerror.URLError, OSError) as exc:
        reason = getattr(exc, 'reason', exc)
        raise ScanError(f'OSV API request failed for {url}: {reason}') from exc
    try:
        data = json.loads(payload.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ScanError(f'OSV API returned invalid JSON for {url}: {exc}') from exc
    if not isinstance(data, dict) or not isinstance(data.get('results'), list):
        raise ScanError(f'OSV API response for {url} is missing a results list')
    return data['results']


def _format_advisory(entry):
    if not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or not entry['id']:
        raise ScanError('OSV API returned an advisory without an id')
    raw_aliases = entry.get('aliases', [])
    if raw_aliases is None:
        raw_aliases = []
    if not isinstance(raw_aliases, list):
        raise ScanError(f'OSV API advisory {entry["id"]} has non-list aliases')
    aliases = [alias for alias in raw_aliases if isinstance(alias, str) and alias]
    return {'id': entry['id'], 'aliases': aliases}


def scan_packages(packages, api_url=DEFAULT_API_URL, batch_size=DEFAULT_BATCH_SIZE,
                  timeout=DEFAULT_TIMEOUT_SECONDS):
    """Query OSV for exact pins and return findings grouped per locked package."""
    if not packages:
        raise ScanError('no packages to scan')
    if not isinstance(batch_size, int) or batch_size < 1:
        raise ScanError(f'batch size must be a positive integer, got {batch_size!r}')
    if timeout <= 0:
        raise ScanError(f'timeout must be positive, got {timeout!r}')
    findings = []
    for start in range(0, len(packages), batch_size):
        chunk = packages[start:start + batch_size]
        queries = [
            {'package': {'name': package['name'], 'ecosystem': ECOSYSTEM},
             'version': package['version']}
            for package in chunk
        ]
        results = _batch_results(api_url, queries, timeout)
        if len(results) != len(chunk):
            raise ScanError(
                f'OSV API returned {len(results)} results for {len(chunk)} queries; '
                'refusing to treat a mismatched response as clean')
        for package, result in zip(chunk, results):
            if not isinstance(result, dict):
                raise ScanError(
                    f'OSV API returned a non-object result for '
                    f'{package["name"]}=={package["version"]}')
            raw_vulns = result.get('vulns', [])
            if raw_vulns is None:
                raw_vulns = []
            if not isinstance(raw_vulns, list):
                raise ScanError(
                    f'OSV API returned non-list vulns for '
                    f'{package["name"]}=={package["version"]}')
            if raw_vulns:
                findings.append({
                    'name': package['name'],
                    'version': package['version'],
                    'advisories': [_format_advisory(entry) for entry in raw_vulns],
                })
    return findings


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Scan requirements-platform.lock exact pins against the public OSV PyPI API '
                    '(stdlib-only, no credentials, no package installs).')
    parser.add_argument('--lock', type=Path, default=DEFAULT_LOCK_PATH,
                        help='path to exact-pin lock file (default: repo requirements-platform.lock)')
    parser.add_argument('--api-url', default=DEFAULT_API_URL,
                        help=f'OSV API base URL (default: {DEFAULT_API_URL})')
    parser.add_argument('--batch-size', type=int, default=DEFAULT_BATCH_SIZE,
                        help=f'queries per OSV querybatch request (default: {DEFAULT_BATCH_SIZE})')
    parser.add_argument('--timeout', type=float, default=DEFAULT_TIMEOUT_SECONDS,
                        help=f'per-request timeout in seconds (default: {DEFAULT_TIMEOUT_SECONDS})')
    args = parser.parse_args(argv)
    try:
        packages = parse_lock(args.lock)
        findings = scan_packages(
            packages, api_url=args.api_url, batch_size=args.batch_size, timeout=args.timeout)
    except ScanError as exc:
        print(f'ERROR: dependency vulnerability scan did not complete: {exc}', file=sys.stderr)
        print('No clean result is claimed; fix the error and re-run.', file=sys.stderr)
        return 2
    if findings:
        total = sum(len(finding['advisories']) for finding in findings)
        for finding in findings:
            advisories = ', '.join(
                advisory['id'] + (f' ({", ".join(advisory["aliases"])})' if advisory['aliases'] else '')
                for advisory in finding['advisories'])
            print(f'VULNERABLE {finding["name"]}=={finding["version"]}: {advisories}')
        print(f'FAIL: {total} OSV advisory match(es) across {len(findings)} locked package(s) '
              f'(scanned {len(packages)} package(s)).')
        return 1
    print(f'OK: no known OSV {ECOSYSTEM} advisories returned for {len(packages)} locked package(s) '
          f'at {args.api_url.rstrip("/")} (point-in-time check only; '
          'see docs/agent-team/a46-dependency-vulnerability-scan.md for limits).')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
