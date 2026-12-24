"""A637 pilot unified operator status CLI (read-only; stdlib only).

Local operator-facing status view over operator-supplied private SQLite
stores. It never approves, rejects, dispatches, grants, sends, polls, syncs,
or mutates either store, and it makes no network, provider or LLM call. Both
stores are opened with SQLite ``mode=ro`` plus ``PRAGMA query_only=ON``; the
workflow store is never opened through a creating/initialising store class.

Usage (module entry point; one JSON object on stdout, fixed secret-free JSON
error on stderr and non-zero exit status)::

    python -m corridor_lifeline.pilot_operator_status_admin status \
        --tenant TENANT_ID --workflow-db WORKFLOW.sqlite3 \
        [--closure-db CLOSURE.sqlite3]

The ``status`` subcommand also accepts aliases ``show``, ``report`` and
``summary``; when the first argument is an option, ``status`` is assumed.

The ``status`` command reports, read-only:

* workflow case counts by status for the requested tenant only;
* pending approvals count for the requested tenant only, plus the oldest
  pending approval age when all pending ``created_at`` timestamps are valid
  timezone-aware ISO instants (otherwise the age is honestly ``null`` with
  ``age_available: false``);
* bridge sync state derived read-only from tenant workflow cases whose
  ``signal_fingerprint`` starts with ``closure:`` (phase suffix ``:open`` or
  ``:reopened``); no live sync, polling or bridge call is performed;
* closure observation (snapshot), event and prediction counts plus the
  uncalibrated calibration summary from the supplied local closure audit DB,
  when a closure path is supplied. The closure audit schema has no tenant
  column, so those counts are explicitly labelled local/global and
  non-tenant-scoped, while workflow/approval/bridge sections are strictly
  tenant-filtered.

Failure contract: missing, empty, malformed or wrong-schema databases, an
unknown tenant (no tenant-scoped rows in the workflow store), malformed
arguments and secret-like inputs return one fixed secret-free JSON error
object. Raw paths, raw argument text, secrets, SQLite errors, stack traces and
argparse usage are never printed. Input validation happens before opening any
store, and DB opens never create a missing file.

Honesty labels: synthetic/local operator tool only; predictions remain
``early_estimate_not_calibrated`` with ``calibrated: false``; **NOT YET READY
FOR PILOTS** is retained and founder gates remain open. No invented customers,
licences, prices or accuracy claims. No frontend, server, existing CLI or
existing module is edited by this feature.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import statistics
import sys
import urllib.parse

from . import closure_ml
from . import pilot_workflow as workflow
from . import pilot_workflow_chaser as chaser

__all__ = ['build_parser', 'main']

_TENANT_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$')
_SECRET_RE = re.compile(
    r'(?i)(?:\b(?:password|passwd|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)\s*[:=]|^\s*bearer\s+\S+'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)')

_WORKFLOW_SCHEMA = {
    workflow.CASES_TABLE: (
        'tenant_id', 'case_id', 'status', 'signal_fingerprint',
        'opened_at', 'updated_at'),
    workflow.APPROVALS_TABLE: (
        'tenant_id', 'approval_id', 'case_id', 'status', 'created_at',
        'gate'),
}
_CLOSURE_SCHEMA = {
    'closure_snapshots': ('id',),
    'closure_events': ('id', 'status'),
    'closure_predictions': (
        'id', 'scored_at', 'abs_pct_error', 'within_p80', 'label'),
}
_TENANT_TABLES = (
    workflow.CASES_TABLE,
    workflow.APPROVALS_TABLE,
    workflow.GRANTS_TABLE,
    workflow.SETTINGS_TABLE,
    workflow.TIMELINE_TABLE,
    chaser.SETTINGS_TABLE,
    chaser.CAPABILITIES_TABLE,
    chaser.THREADS_TABLE,
    chaser.DRAFTS_TABLE,
    chaser.OUTBOX_TABLE,
    chaser.REPLIES_TABLE,
    chaser.EVENTS_TABLE,
)
_BRIDGE_FINGERPRINT_PREFIX = 'closure:'


class CliError(Exception):
    """Fixed operator-facing error; messages never interpolate raw input."""

    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


class _Parser(argparse.ArgumentParser):
    """ArgumentParser that never prints usage or raw parse errors."""

    def error(self, message):
        raise CliError('invalid_arguments', 'Invalid arguments.')


def _fail(code, message):
    raise CliError(code, message)


def _write_json(stream, payload):
    rendered = json.dumps(
        payload, sort_keys=True, allow_nan=False, ensure_ascii=True)
    stream.write(rendered + '\n')


def _error_payload(command, code, message):
    return {
        'ok': False,
        'status': 'error',
        'command': command,
        'error': {'code': code, 'message': message},
        'read_only': True,
        'mutation_performed': False,
        'write_attempted': False,
        'network_used': False,
        'sending_performed': False,
        'external_calls': 0,
        'llm_calls': 0,
        'not_yet_ready_for_pilots': True,
        'synthetic_only': True,
        'founder_gates_open': True,
    }


def _validate_tenant(value):
    if not isinstance(value, str) or _SECRET_RE.search(value):
        _fail('secret_rejected', 'Secret-like input was rejected.')
    if not _TENANT_RE.match(value):
        _fail('invalid_tenant', 'Tenant id is invalid.')
    return value


def _validate_path(value, kind):
    label = 'Workflow' if kind == 'workflow' else 'Closure'
    if not isinstance(value, str) or not value.strip():
        _fail('invalid_path', f'{label} database path is invalid.')
    if _SECRET_RE.search(value):
        _fail('secret_rejected', 'Secret-like input was rejected.')
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        _fail('invalid_path', f'{label} database path is invalid.')
    return value


def _parse_aware(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return None
    try:
        return parsed.astimezone(timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _open_ro(path, kind):
    """Open an existing regular SQLite file strictly read-only (mode=ro)."""
    label = 'Workflow' if kind == 'workflow' else 'Closure'
    absolute = os.path.abspath(path)
    try:
        info = os.lstat(absolute)
    except FileNotFoundError:
        _fail(f'{kind}_db_unavailable',
              f'{label} database is unavailable.')
    except OSError:
        _fail(f'{kind}_db_unavailable',
              f'{label} database is unavailable.')
    if not stat.S_ISREG(info.st_mode):
        _fail(f'{kind}_db_unavailable',
              f'{label} database is unavailable.')
    if info.st_size == 0:
        _fail(f'{kind}_db_empty',
              f'{label} database is empty or not a SQLite database.')
    quoted = urllib.parse.quote(absolute, safe='/')
    uri = f'file:{quoted}?mode=ro'
    conn = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=3.0)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only = ON')
        conn.execute('SELECT name FROM sqlite_master LIMIT 1').fetchone()
    except sqlite3.Error as exc:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        text = str(exc).lower()
        if 'unable to open' in text:
            _fail(f'{kind}_db_unavailable',
                  f'{label} database is unavailable.')
        _fail(f'{kind}_db_malformed',
              f'{label} database is malformed or not a SQLite database.')
    except Exception:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        _fail(f'{kind}_db_unavailable',
              f'{label} database is unavailable.')
    return conn


def _close(conn):
    try:
        conn.close()
    except sqlite3.Error:
        pass


def _table_names(conn):
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {row['name'] for row in rows}


def _table_columns(conn, table):
    rows = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    return {row['name'] for row in rows}


def _require_schema(conn, kind, schema):
    label = 'Workflow' if kind == 'workflow' else 'Closure'
    names = _table_names(conn)
    for table, columns in schema.items():
        if table not in names:
            _fail(f'{kind}_schema_invalid',
                  f'{label} database schema is invalid.')
        existing = _table_columns(conn, table)
        if not set(columns) <= existing:
            _fail(f'{kind}_schema_invalid',
                  f'{label} database schema is invalid.')
    return names


def _tenant_known(conn, names, tenant):
    for table in _TENANT_TABLES:
        if table not in names:
            continue
        if 'tenant_id' not in _table_columns(conn, table):
            continue
        row = conn.execute(
            f'SELECT 1 FROM "{table}" WHERE tenant_id = ? LIMIT 1',
            (tenant,)).fetchone()
        if row is not None:
            return True
    return False


def _workflow_counts(conn, tenant):
    counts = {status: 0 for status in workflow.CASE_STATUSES}
    unknown = 0
    rows = conn.execute(
        f'SELECT status, COUNT(*) AS n FROM {workflow.CASES_TABLE}'
        ' WHERE tenant_id = ? GROUP BY status', (tenant,)).fetchall()
    for row in rows:
        count = int(row['n'])
        status = row['status']
        if status in counts:
            counts[status] = count
        else:
            unknown += count
    total = sum(counts.values()) + unknown
    return {
        'tenant_id': tenant,
        'tenant_scoped': True,
        'case_counts': counts,
        'total_cases': total,
        'unknown_status_cases': unknown,
    }


def _pending_summary(conn, tenant, now):
    rows = conn.execute(
        f'SELECT case_id, created_at FROM {workflow.APPROVALS_TABLE}'
        " WHERE tenant_id = ? AND status = 'pending'", (tenant,)).fetchall()
    count = len(rows)
    parsed = []
    timestamps_valid = True
    for row in rows:
        created = _parse_aware(row['created_at'])
        if created is None:
            timestamps_valid = False
            break
        parsed.append(created)
    if count == 0:
        oldest = {
            'age_available': False,
            'oldest_created_at': None,
            'age_seconds': None,
            'age_hours': None,
            'note': 'No pending approvals for this tenant.',
        }
    elif not timestamps_valid:
        oldest = {
            'age_available': False,
            'oldest_created_at': None,
            'age_seconds': None,
            'age_hours': None,
            'note': ('Pending approval timestamps are unavailable or '
                     'malformed; age not reported.'),
        }
    else:
        earliest = min(parsed)
        age_seconds = max((now - earliest).total_seconds(), 0.0)
        oldest = {
            'age_available': True,
            'oldest_created_at': earliest.isoformat(),
            'age_seconds': round(age_seconds, 3),
            'age_hours': round(age_seconds / 3600.0, 3),
            'note': 'Age computed read-only from current UTC time.',
        }
    return {
        'tenant_id': tenant,
        'tenant_scoped': True,
        'count': count,
        'oldest': oldest,
        'note': ('Status only; no approval is decided, expired or swept '
                 'by this read-only command.'),
    }


def _bridge_summary(conn, tenant, pending_rows):
    rows = conn.execute(
        f'SELECT case_id, status, signal_fingerprint FROM '
        f'{workflow.CASES_TABLE} WHERE tenant_id = ?'
        ' AND signal_fingerprint IS NOT NULL', (tenant,)).fetchall()
    by_phase = {'open': 0, 'reopened': 0, 'other': 0}
    by_status = {status: 0 for status in workflow.CASE_STATUSES}
    synced_ids = set()
    synced_count = 0
    for row in rows:
        fingerprint = row['signal_fingerprint']
        if not isinstance(fingerprint, str) \
                or not fingerprint.startswith(_BRIDGE_FINGERPRINT_PREFIX):
            continue
        synced_count += 1
        synced_ids.add(row['case_id'])
        if fingerprint.endswith(':reopened'):
            by_phase['reopened'] += 1
        elif fingerprint.endswith(':open'):
            by_phase['open'] += 1
        else:
            by_phase['other'] += 1
        status = row['status']
        if status in by_status:
            by_status[status] += 1
    pending_on_synced = sum(
        1 for row in pending_rows if row['case_id'] in synced_ids)
    return {
        'readable': True,
        'tenant_scoped': True,
        'derived_from': 'workflow cases with closure:<id>:<phase> fingerprint',
        'synced_case_count': synced_count,
        'by_phase': by_phase,
        'by_case_status': by_status,
        'pending_approvals_on_synced_cases': pending_on_synced,
        'human_approval_required': True,
        'auto_approval': False,
        'note': ('Read-only derivation from tenant workflow rows; no sync, '
                 'polling, dispatch, send or mutation performed.'),
    }


def _closure_summary(conn):
    _require_schema(conn, 'closure', _CLOSURE_SCHEMA)
    snapshot_count = int(conn.execute(
        'SELECT COUNT(*) AS n FROM closure_snapshots').fetchone()['n'])
    event_counts = {'open': 0, 'reopened': 0}
    unknown_events = 0
    event_total = 0
    for row in conn.execute(
            'SELECT status, COUNT(*) AS n FROM closure_events'
            ' GROUP BY status').fetchall():
        count = int(row['n'])
        event_total += count
        if row['status'] in event_counts:
            event_counts[row['status']] = count
        else:
            unknown_events += count
    prediction_row = conn.execute(
        'SELECT COUNT(*) AS total,'
        ' COALESCE(SUM(CASE WHEN scored_at IS NOT NULL THEN 1 ELSE 0 END), 0)'
        ' AS scored,'
        ' COALESCE(SUM(CASE WHEN label = ? THEN 1 ELSE 0 END), 0)'
        ' AS early_labeled FROM closure_predictions',
        (closure_ml.EARLY_ESTIMATE_LABEL,)).fetchone()
    total_predictions = int(prediction_row['total'])
    scored = int(prediction_row['scored'])
    early_labeled = int(prediction_row['early_labeled'])
    scored_rows = conn.execute(
        'SELECT abs_pct_error, within_p80 FROM closure_predictions'
        ' WHERE scored_at IS NOT NULL').fetchall()
    if scored_rows:
        apes = []
        covered = 0
        for row in scored_rows:
            try:
                ape = float(row['abs_pct_error'])
                within = int(row['within_p80'])
            except (TypeError, ValueError, OverflowError):
                _fail('closure_db_malformed',
                      'Closure database is malformed or not a SQLite '
                      'database.')
            if not math.isfinite(ape) or within not in (0, 1):
                _fail('closure_db_malformed',
                      'Closure database is malformed or not a SQLite '
                      'database.')
            apes.append(ape)
            covered += within
        calibration = {
            'scored_count': len(scored_rows),
            'median_abs_pct_error': round(statistics.median(apes), 4),
            'p80_coverage': round(covered / len(scored_rows), 4),
            'label': closure_ml.EARLY_ESTIMATE_LABEL,
            'calibrated': False,
        }
    else:
        calibration = {
            'scored_count': 0,
            'median_abs_pct_error': None,
            'p80_coverage': None,
            'label': closure_ml.EARLY_ESTIMATE_LABEL,
            'calibrated': False,
        }
    return {
        'provided': True,
        'readable': True,
        'tenant_scoped': False,
        'scope': 'local_operator_audit_store_global_not_tenant_attributed',
        'observation_count': snapshot_count,
        'event_counts': event_counts,
        'total_events': event_total,
        'unknown_status_events': unknown_events,
        'prediction_counts': {
            'total': total_predictions,
            'scored': scored,
            'unscored': total_predictions - scored,
        },
        'predictions_with_early_estimate_label': early_labeled,
        'predictions_with_other_label': total_predictions - early_labeled,
        'calibration': calibration,
        'label': closure_ml.EARLY_ESTIMATE_LABEL,
        'calibrated': False,
        'note': ('Local closure audit DB has no tenant column; counts are '
                 'not tenant-attributed. Status is read-only and does not '
                 'ingest, predict, retrain or calibrate.'),
    }


def _empty_closure_summary():
    return {
        'provided': False,
        'readable': False,
        'tenant_scoped': False,
        'scope': 'not_supplied',
        'observation_count': None,
        'event_counts': None,
        'total_events': None,
        'unknown_status_events': None,
        'prediction_counts': None,
        'predictions_with_early_estimate_label': None,
        'predictions_with_other_label': None,
        'calibration': {
            'scored_count': None,
            'median_abs_pct_error': None,
            'p80_coverage': None,
            'label': closure_ml.EARLY_ESTIMATE_LABEL,
            'calibrated': False,
        },
        'label': closure_ml.EARLY_ESTIMATE_LABEL,
        'calibrated': False,
        'note': 'No closure database path was supplied; closure counts omitted.',
    }


def _cmd_status(args):
    tenant = _validate_tenant(args.tenant)
    workflow_db = _validate_path(args.workflow_db, 'workflow')
    closure_db = None
    if args.closure_db is not None:
        closure_db = _validate_path(args.closure_db, 'closure')

    wf_conn = _open_ro(workflow_db, 'workflow')
    try:
        try:
            names = _require_schema(wf_conn, 'workflow', _WORKFLOW_SCHEMA)
            if not _tenant_known(wf_conn, names, tenant):
                _fail('tenant_not_found',
                      'Tenant has no workflow records in this store.')
            workflow_summary = _workflow_counts(wf_conn, tenant)
            now = datetime.now(timezone.utc)
            pending_summary = _pending_summary(wf_conn, tenant, now)
            pending_rows = wf_conn.execute(
                f'SELECT case_id FROM {workflow.APPROVALS_TABLE}'
                " WHERE tenant_id = ? AND status = 'pending'",
                (tenant,)).fetchall()
            bridge_summary = _bridge_summary(
                wf_conn, tenant, pending_rows)
        except CliError:
            raise
        except sqlite3.Error:
            _fail('workflow_db_malformed',
                  'Workflow database is malformed or not a SQLite database.')
    finally:
        _close(wf_conn)

    if closure_db is not None:
        closure_conn = _open_ro(closure_db, 'closure')
        try:
            try:
                closure_summary = _closure_summary(closure_conn)
            except CliError:
                raise
            except sqlite3.Error:
                _fail('closure_db_malformed',
                      'Closure database is malformed or not a SQLite '
                      'database.')
        finally:
            _close(closure_conn)
    else:
        closure_summary = _empty_closure_summary()

    return {
        'ok': True,
        'status': 'ok',
        'command': 'status',
        'read_only': True,
        'read_only_enforced': True,
        'sqlite_open_mode': 'ro',
        'mutation_performed': False,
        'write_attempted': False,
        'network_used': False,
        'sending_performed': False,
        'external_calls': 0,
        'llm_calls': 0,
        'not_yet_ready_for_pilots': True,
        'synthetic_only': True,
        'founder_gates_open': True,
        'tenant_id': tenant,
        'workflow': workflow_summary,
        'pending_approvals': pending_summary,
        'bridge_sync': bridge_summary,
        'closure': closure_summary,
        'honesty': {
            'synthetic_local_operator_tool': True,
            'not_yet_ready_for_pilots': True,
            'founder_gates_open': True,
            'early_estimate_label': closure_ml.EARLY_ESTIMATE_LABEL,
            'calibrated_accuracy_claimed': False,
            'workflow_counts_tenant_scoped': True,
            'closure_counts_tenant_scoped': False,
            'no_approval_dispatch_grant_send_or_mutation': True,
            'note': ('Read-only local operator status from operator-supplied '
                     'SQLite stores; no approval, dispatch, grant, send, '
                     'mutation, network or LLM call. Closure audit counts '
                     'are local/global and not tenant-attributed. '
                     '**NOT YET READY FOR PILOTS**; founder gates open.'),
        },
    }


def build_parser():
    parser = _Parser(
        prog='pilot_operator_status_admin',
        description='AtlasIQ pilot unified operator status CLI (read-only; '
                    'synthetic/local SQLite only; **NOT YET READY FOR '
                    'PILOTS**).')
    subparsers = parser.add_subparsers(
        dest='command', required=True, parser_class=_Parser)
    status = subparsers.add_parser(
        'status', aliases=['show', 'report', 'summary'],
        help='Read-only tenant status summary across supplied private stores.')
    status.add_argument(
        '--tenant', '--tenant-id', '--tenant_id', dest='tenant',
        required=True, help='Tenant id scoping workflow/approval/bridge reads.')
    status.add_argument(
        '--workflow-db', '--workflow-store', dest='workflow_db',
        required=True, help='Private workflow SQLite path (read-only).')
    status.add_argument(
        '--closure-db', '--closure-store', dest='closure_db', default=None,
        help='Optional local closure audit SQLite path (read-only).')
    return parser


def main(argv=None, *, stdout=None, stderr=None):
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    command = None
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args and raw_args[0].startswith('-') \
            and raw_args[0] not in ('-h', '--help'):
        raw_args.insert(0, 'status')
    try:
        args = build_parser().parse_args(raw_args)
        command = 'status'
        payload = _cmd_status(args)
        _write_json(out, payload)
        return 0
    except CliError as exc:
        try:
            _write_json(err, _error_payload(command, exc.code, exc.message))
        except Exception:
            pass
        return 2
    except (OSError, ValueError, TypeError, OverflowError,
            sqlite3.Error, UnicodeError):
        try:
            _write_json(err, _error_payload(
                command, 'operation_failed', 'Operation failed.'))
        except Exception:
            pass
        return 1
    except Exception:
        try:
            _write_json(err, _error_payload(
                command, 'operation_failed', 'Operation failed.'))
        except Exception:
            pass
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
