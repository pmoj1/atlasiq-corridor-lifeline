#!/usr/bin/env python3
"""Read-only detection of pre-existing exact duplicate pilot readings (A53).

Stdlib-only operator script (no network, no writes, no deletion or correction):
opens ``pilot.sqlite3`` with SQLite ``mode=ro`` and ``PRAGMA query_only=ON``,
never creates/migrates/chmods databases, and groups stored readings using the
A49 ``reading_duplicate_identity`` (tenant + site + UTC instant + values +
normalized optional delivery fields). Only duplicate groups with two or more
copies are reported, with counts and reading IDs (plus tenant/site/UTC labels);
no reading values, actor emails, audit payloads, secrets or tokens are printed.

Usage:
    python scripts/check_duplicate_readings.py --data-dir output/mining

The report is JSON: top-level totals, a flat ``groups`` list with each duplicate
group's tenant_id/site_id/measured_at_utc/count/reading_ids, and a per-tenant
``tenants`` summary. Empty or missing pilot.sqlite3 is reported clean without
creating a file. Exit code is 0 when the scan completes (whether or not
duplicates are found; remediation remains an operator/founder decision), and 1
with a generic JSON error on stderr when the database cannot be read.
"""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corridor_lifeline.pilot_data import reading_duplicate_identity

CHECK_NAME = 'atlasiq-duplicate-pilot-readings'
MODE = 'read-only (no network, no writes, no deletion)'
ERROR_MESSAGE = 'Could not read duplicate readings data (read-only check failed)'


class DetectionError(RuntimeError):
    """A read-only detection scan could not complete safely."""


def _connect_readonly(path):
    # Path.as_uri() percent-encodes spaces/special characters; mode=ro opens
    # without creating a missing file and prevents writes at the SQLite layer.
    connection = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)
    try:
        connection.execute('PRAGMA query_only = ON')
    except Exception:
        connection.close()
        raise
    return connection


def build_report(data_dir):
    """Return the read-only duplicate-group report for ``data_dir``.

    Raises DetectionError with a generic message when pilot.sqlite3 exists but
    cannot be read/queried; database bytes are never modified.
    """
    directory = Path(data_dir)
    database = directory / 'pilot.sqlite3'
    report = {
        'check': CHECK_NAME,
        'mode': MODE,
        'data_dir': str(directory),
        'database_exists': False,
        'status': 'clean',
        'readings_scanned': 0,
        'malformed_readings_skipped': 0,
        'duplicate_group_count': 0,
        'duplicate_reading_count': 0,
        'duplicate_excess_count': 0,
        'groups': [],
        'tenants': [],
    }
    if not database.exists():
        return report
    if not database.is_file():
        raise DetectionError(ERROR_MESSAGE)
    try:
        connection = _connect_readonly(database)
        try:
            rows = connection.execute(
                'SELECT id, tenant_id, payload FROM pilot_readings ORDER BY rowid ASC'
            ).fetchall()
        finally:
            connection.close()
    except (sqlite3.Error, OSError, ValueError) as exc:
        raise DetectionError(ERROR_MESSAGE) from None
    report['database_exists'] = True
    tenant_counts = {}
    groups_by_key = {}
    for row in rows:
        row_id, tenant_id, payload = row
        tenant_key = tenant_id if isinstance(tenant_id, str) else ''
        if tenant_key not in tenant_counts:
            tenant_counts[tenant_key] = {
                'readings_scanned': 0,
                'malformed_readings_skipped': 0,
                'duplicate_group_count': 0,
                'duplicate_reading_count': 0,
                'duplicate_excess_count': 0,
            }
        counts = tenant_counts[tenant_key]
        counts['readings_scanned'] += 1
        identity = None
        if (isinstance(row_id, str) and row_id
                and isinstance(tenant_id, str) and tenant_id
                and isinstance(payload, (str, bytes))):
            try:
                parsed = json.loads(payload)
            except (TypeError, ValueError, UnicodeDecodeError):
                parsed = None
            identity = reading_duplicate_identity(parsed)
        if identity is None:
            counts['malformed_readings_skipped'] += 1
            continue
        key = (tenant_id, identity)
        if key not in groups_by_key:
            groups_by_key[key] = []
        groups_by_key[key].append(row_id)
    groups = []
    for (tenant_id, identity), reading_ids in groups_by_key.items():
        if len(reading_ids) < 2:
            continue
        sorted_ids = sorted(reading_ids)
        group = {
            'tenant_id': tenant_id,
            'site_id': identity[0],
            'measured_at_utc': identity[1],
            'count': len(sorted_ids),
            'reading_ids': sorted_ids,
        }
        groups.append(group)
        counts = tenant_counts[tenant_id]
        counts['duplicate_group_count'] += 1
        counts['duplicate_reading_count'] += len(sorted_ids)
        counts['duplicate_excess_count'] += len(sorted_ids) - 1
    groups.sort(key=lambda group: (
        group['tenant_id'], group['site_id'], group['measured_at_utc'],
        group['reading_ids']))
    tenants = []
    for tenant_id in sorted(tenant_counts):
        counts = tenant_counts[tenant_id]
        tenants.append({'tenant_id': tenant_id, **counts})
    report['readings_scanned'] = sum(item['readings_scanned'] for item in tenants)
    report['malformed_readings_skipped'] = sum(
        item['malformed_readings_skipped'] for item in tenants)
    report['duplicate_group_count'] = len(groups)
    report['duplicate_reading_count'] = sum(group['count'] for group in groups)
    report['duplicate_excess_count'] = sum(group['count'] - 1 for group in groups)
    report['groups'] = groups
    report['tenants'] = tenants
    report['status'] = 'duplicates_found' if groups else 'clean'
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Read-only detection of exact duplicate pilot readings '
                    '(A49 identity; no network, no writes, no deletion)')
    parser.add_argument(
        '--data-dir', default=os.environ.get('ATLASIQ_DATA_DIR', 'output/mining'),
        help='AtlasIQ data directory containing pilot.sqlite3 (default: ATLASIQ_DATA_DIR or output/mining)')
    args = parser.parse_args(argv)
    try:
        report = build_report(args.data_dir)
    except DetectionError:
        print(json.dumps({'error': ERROR_MESSAGE}), file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
