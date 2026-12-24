"""AtlasIQ pilot closure ML operator CLI (stdlib only).

Operator-facing wrapper over the existing read-only public API in
``corridor_lifeline.closure_ml`` (that module and the server are not modified).
No live polling, no scheduler and no network access: the operator supplies a
local snapshot JSON file captured elsewhere.

Commands (all emit one JSON object on stdout; errors emit one fixed
secret-free JSON object on stderr and a non-zero exit code):

- ``ingest --db DB --source SOURCE --observed-at ISO --snapshot FILE``
  Diff a local snapshot list (or ``{"records": [...]}``) into the SQLite
  closure logger and report opened/updated/reopened event ids. Missing rows on
  the next snapshot of the same source are archived as reopened.
- ``list-open --db DB [--source SOURCE]``
  List currently open closure events.
- ``predict --cause CAUSE [--elapsed-days N] [--runway-hours N]``
  Predict duration from the embedded synthetic/seed sample. Output carries
  ``sample_size`` and the honest ``early_estimate_not_calibrated`` label with
  ``calibrated: false``; it is never presented as a calibrated prediction.
- ``record-prediction --db DB --event-id ID [--issued-at ISO]
  [--runway-hours N]``
  Store one prediction for an event so the audit loop can score it on reopen.
- ``calibration --db DB``
  Audit/calibration summary from scored predictions plus event/prediction counts
  and predictor sample sizes; remains ``calibrated: false``.

Honesty boundary: predictions are early estimates from a small skew sample, not
calibrated reopening promises. **NOT YET READY FOR PILOTS.**
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
import sqlite3
import sys

from .closure_ml import (
    ClosureDurationPredictor,
    ClosureLogger,
    GROUPS,
)


class CliError(Exception):
    """Fixed operator-facing error; its message is safe to print as JSON."""


class _Parser(argparse.ArgumentParser):
    """ArgumentParser that never prints usage or raw parse errors."""

    def error(self, message):
        raise CliError('Invalid arguments')


def _write_json(stream, payload):
    rendered = json.dumps(
        payload, sort_keys=True, allow_nan=False, ensure_ascii=True)
    stream.write(rendered + '\n')


def _load_snapshot(path):
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            data = json.load(handle)
    except FileNotFoundError:
        raise CliError('Snapshot file is unavailable.') from None
    except IsADirectoryError:
        raise CliError('Snapshot file is unavailable.') from None
    except OSError:
        raise CliError('Snapshot file is unavailable.') from None
    except UnicodeDecodeError:
        raise CliError('Snapshot file is not valid UTF-8 JSON.') from None
    except json.JSONDecodeError:
        raise CliError('Snapshot file is not valid JSON.') from None
    if isinstance(data, dict):
        data = data.get('records')
    if not isinstance(data, list) or any(
            not isinstance(record, dict) for record in data):
        raise CliError(
            'Snapshot must be a JSON list of record objects or an object '
            'with a records list.')
    return data


def _validate_timestamp(value, label):
    if not isinstance(value, str) or not value.strip():
        raise CliError(f'{label} must be an ISO-8601 timestamp.')
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise CliError(f'{label} must be an ISO-8601 timestamp.') from None
    if parsed.tzinfo is None:
        raise CliError(f'{label} must include a timezone offset.')
    return value


def _finite_number(value, label):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise CliError(f'{label} must be a non-negative finite number.') from None
    if not math.isfinite(number) or number < 0:
        raise CliError(f'{label} must be a non-negative finite number.')
    return number


def _open_logger(path):
    if not isinstance(path, str) or not path.strip():
        raise CliError('Closure database path is required.')
    try:
        return ClosureLogger(path)
    except (OSError, sqlite3.Error, ValueError):
        raise CliError('Closure database is unavailable.') from None


def _close_logger(logger):
    try:
        logger.db.close()
    except sqlite3.Error:
        pass


def cmd_ingest(args):
    source = (args.source or '').strip()
    if not source:
        raise CliError('Source is required.')
    observed_at = _validate_timestamp(args.observed_at, 'Observed time')
    records = _load_snapshot(args.snapshot)
    logger = _open_logger(args.db)
    try:
        try:
            result = logger.ingest_snapshot(source, observed_at, records)
        except (ValueError, TypeError, sqlite3.Error):
            raise CliError('Snapshot could not be ingested.') from None
        return {
            'status': 'ok',
            'source': source,
            'observed_at': observed_at,
            'record_count': len(records),
            **result,
        }
    finally:
        _close_logger(logger)


def cmd_list_open(args):
    source = None
    if args.source is not None:
        source = args.source.strip()
        if not source:
            raise CliError('Source must not be empty when provided.')
    logger = _open_logger(args.db)
    try:
        if source is None:
            rows = logger.db.execute(
                "SELECT id, source, external_id, road, segment, cause, "
                "cause_group, restriction_type, source_url, status, "
                "first_seen_closed_at, last_seen_closed_at, "
                "first_seen_open_at, duration_days "
                "FROM closure_events WHERE status='open' ORDER BY id"
            ).fetchall()
        else:
            rows = logger.db.execute(
                "SELECT id, source, external_id, road, segment, cause, "
                "cause_group, restriction_type, source_url, status, "
                "first_seen_closed_at, last_seen_closed_at, "
                "first_seen_open_at, duration_days "
                "FROM closure_events WHERE status='open' AND source=? "
                "ORDER BY id", (source,)
            ).fetchall()
        items = [dict(row) for row in rows]
        return {'status': 'ok', 'count': len(items), 'items': items}
    except sqlite3.Error:
        raise CliError('Closure database is unavailable.') from None
    finally:
        _close_logger(logger)


def cmd_predict(args):
    cause = (args.cause or '').strip()
    if not cause:
        raise CliError('Cause is required.')
    elapsed_days = _finite_number(args.elapsed_days, 'Elapsed days')
    runway_hours = None
    if args.runway_hours is not None:
        runway_hours = _finite_number(args.runway_hours, 'Runway hours')
    try:
        prediction = ClosureDurationPredictor().predict(
            cause, elapsed_days=elapsed_days, runway_hours=runway_hours)
    except (ValueError, TypeError, OverflowError):
        raise CliError('Prediction could not be computed.') from None
    return {'status': 'ok', 'input_cause': cause, **prediction}


def cmd_record_prediction(args):
    if args.event_id <= 0:
        raise CliError('Event id must be a positive integer.')
    issued_at = None
    if args.issued_at is not None:
        issued_at = _validate_timestamp(args.issued_at, 'Issued time')
    runway_hours = None
    if args.runway_hours is not None:
        runway_hours = _finite_number(args.runway_hours, 'Runway hours')
    logger = _open_logger(args.db)
    try:
        try:
            result = logger.record_prediction(
                args.event_id, issued_at=issued_at, runway_hours=runway_hours)
        except ValueError:
            raise CliError('Event was not found.') from None
        except (TypeError, OverflowError, sqlite3.Error):
            raise CliError('Prediction could not be recorded.') from None
        return {'status': 'ok', 'event_id': args.event_id, **result}
    finally:
        _close_logger(logger)


def cmd_calibration(args):
    logger = _open_logger(args.db)
    try:
        try:
            summary = logger.calibration()
            status_rows = logger.db.execute(
                "SELECT status, COUNT(*) AS count FROM closure_events "
                "GROUP BY status").fetchall()
            prediction_row = logger.db.execute(
                "SELECT COUNT(*) AS total, "
                "COALESCE(SUM(CASE WHEN scored_at IS NOT NULL THEN 1 ELSE 0 END), 0) "
                "AS scored FROM closure_predictions").fetchone()
        except sqlite3.Error:
            raise CliError('Closure database is unavailable.') from None
        event_counts = {'open': 0, 'reopened': 0}
        for row in status_rows:
            event_counts[row['status']] = int(row['count'])
        total_predictions = int(prediction_row['total'])
        scored_predictions = int(prediction_row['scored'])
        predictor_sample_sizes = {
            group: len(logger.predictor.durations.get(group, []))
            for group in GROUPS
        }
        return {
            'status': 'ok',
            **summary,
            'event_counts': event_counts,
            'prediction_counts': {
                'total': total_predictions,
                'scored': scored_predictions,
                'unscored': total_predictions - scored_predictions,
            },
            'predictor_sample_sizes': predictor_sample_sizes,
        }
    finally:
        _close_logger(logger)


def build_parser():
    parser = _Parser(
        prog='pilot_closure_admin',
        description='AtlasIQ pilot closure ML operator CLI (local JSON/SQLite; '
                    'no network, polling or scheduler).')
    subparsers = parser.add_subparsers(dest='command', required=True)

    ingest = subparsers.add_parser(
        'ingest', help='Ingest one local snapshot JSON file.')
    ingest.add_argument('--db', required=True, help='Local SQLite DB path.')
    ingest.add_argument('--source', required=True, help='Feed source name.')
    ingest.add_argument(
        '--observed-at', required=True, help='Snapshot ISO time with timezone.')
    ingest.add_argument(
        '--snapshot', required=True, help='Local snapshot JSON file path.')
    ingest.set_defaults(handler=cmd_ingest)

    list_open = subparsers.add_parser(
        'list-open', help='List currently open closure events.')
    list_open.add_argument('--db', required=True, help='Local SQLite DB path.')
    list_open.add_argument('--source', default=None, help='Optional source filter.')
    list_open.set_defaults(handler=cmd_list_open)

    predict = subparsers.add_parser(
        'predict', help='Predict closure duration for a cause group.')
    predict.add_argument('--cause', required=True, help='Cause text or cause group.')
    predict.add_argument(
        '--elapsed-days', type=float, default=0.0, help='Elapsed days (>= 0).')
    predict.add_argument(
        '--runway-hours', type=float, default=None,
        help='Optional runway hours (>= 0).')
    predict.set_defaults(handler=cmd_predict)

    record = subparsers.add_parser(
        'record-prediction', help='Record a prediction for an event in the audit loop.')
    record.add_argument('--db', required=True, help='Local SQLite DB path.')
    record.add_argument('--event-id', type=int, required=True, help='Closure event id.')
    record.add_argument(
        '--issued-at', default=None, help='Optional issued ISO time with timezone.')
    record.add_argument(
        '--runway-hours', type=float, default=None,
        help='Optional runway hours (>= 0).')
    record.set_defaults(handler=cmd_record_prediction)

    calibration = subparsers.add_parser(
        'calibration', help='Show audit/calibration summary.')
    calibration.add_argument('--db', required=True, help='Local SQLite DB path.')
    calibration.set_defaults(handler=cmd_calibration)
    return parser


def main(argv=None, *, stdout=None, stderr=None):
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    try:
        args = build_parser().parse_args(argv)
        payload = args.handler(args)
        _write_json(out, payload)
        return 0
    except CliError as exc:
        try:
            _write_json(err, {'error': str(exc)})
        except Exception:
            pass
        return 2
    except (OSError, ValueError, TypeError, OverflowError,
            sqlite3.Error, UnicodeError):
        try:
            _write_json(err, {'error': 'Operation failed.'})
        except Exception:
            pass
        return 1
    except Exception:
        try:
            _write_json(err, {'error': 'Operation failed.'})
        except Exception:
            pass
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
