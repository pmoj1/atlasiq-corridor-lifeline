"""Read-only compatibility check for the current SQLite demonstration ledger.

This is not a migration framework, data-integrity proof or write-health probe.
Lazy optional provider/AI tables are deliberately outside this core schema gate.
"""
from pathlib import Path
from contextlib import closing
import sqlite3

# Exact column order matters: existing repositories use positional INSERT VALUES.
# Tuple fields: declared type, primary-key ordinal, required NOT NULL flag.
CORE_TABLES = {
    'assessments': {'id': ('TEXT', 1, False), 'payload': ('TEXT', 0, True)},
    'approvals': {'id': ('TEXT', 1, False), 'assessment_id': ('TEXT', 0, True), 'payload': ('TEXT', 0, True)},
    'investigations': {'id': ('TEXT', 1, False), 'assessment_id': ('TEXT', 0, True), 'payload': ('TEXT', 0, True)},
    'domain_records': {'kind': ('TEXT', 1, False), 'id': ('TEXT', 2, False),
                       'tenant_id': ('TEXT', 0, False), 'payload': ('TEXT', 0, False)},
    'domain_audit': {'id': ('TEXT', 1, False), 'tenant_id': ('TEXT', 0, False), 'payload': ('TEXT', 0, False)},
    'mining_jobs': {'id': ('TEXT', 1, False), 'payload': ('TEXT', 0, True)},
    'mining_job_events': {'job_id': ('TEXT', 1, True), 'seq': ('INTEGER', 2, True), 'payload': ('TEXT', 0, True)},
}


def ledger_schema_status(path):
    """Inspect only supported mandatory table metadata; never create or repair."""
    issues = []
    checked = []
    try:
        uri = Path(path).resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            db.execute('PRAGMA query_only=ON')
            for table, expected in CORE_TABLES.items():
                kind = db.execute('SELECT type FROM sqlite_master WHERE name=?', (table,)).fetchone()
                if not kind or kind[0] != 'table':
                    issues.append({'table': table, 'code': 'required_table_missing'})
                    continue
                rows = db.execute('PRAGMA table_info(' + table + ')').fetchall()
                checked.append(table)
                if [row[1] for row in rows] != list(expected):
                    issues.append({'table': table, 'code': 'unsupported_column_layout'})
                observed = {row[1]: row for row in rows}
                for column, (kind, primary, required) in expected.items():
                    row = observed.get(column)
                    if row is None:
                        issues.append({'table': table, 'column': column, 'code': 'required_column_missing'})
                    elif row[2].upper() != kind or row[5] != primary or (required and row[3] != 1):
                        issues.append({'table': table, 'column': column, 'code': 'incompatible_column_contract'})
    except (OSError, ValueError, TypeError, sqlite3.Error):
        return {'ready': False, 'status': 'storage_unavailable', 'checked_tables': checked,
                'issues': [{'code': 'ledger_cannot_be_inspected'}],
                'notice': 'Persistent ledger could not be inspected read-only; no schema or data was changed.'}
    return {'ready': not issues, 'status': 'compatible' if not issues else 'incompatible_schema',
            'checked_tables': checked, 'issues': issues,
            'notice': 'Required current SQLite table contracts checked read-only. No migration, provider, write-health or full record-integrity verification performed.'}
