"""A629 pilot closure ML operator CLI tests.

Synthetic temp private SQLite/JSON data under SSD TMPDIR only; no real
accounts, customers, secrets, provider/LLM calls, deployment, network, live
polling or scheduler. **NOT YET READY FOR PILOTS** retained.
"""
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from corridor_lifeline.closure_ml import (
    EARLY_ESTIMATE_LABEL,
    GROUPS,
    SEED_DURATIONS_DAYS,
)
from corridor_lifeline.pilot_closure_admin import main

REC_A = {
    'road': 'Synthetic A629 Highway',
    'segment': 'Synthetic Alpha Segment',
    'cause': 'Cyclone flooding',
    'restriction_type': 'Closed',
    'source_url': 'https://synthetic.invalid/a629/alpha',
}
REC_B = {
    'road': 'Synthetic A629 Highway',
    'segment': 'Synthetic Bravo Segment',
    'cause': 'Bushfire',
    'restriction_type': 'Closed',
    'source_url': 'https://synthetic.invalid/a629/bravo',
}


class PilotClosureAdminTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a629-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = str(self.root / 'closure.sqlite3')

    def write_snapshot(self, name, payload):
        path = self.root / name
        path.write_text(json.dumps(payload), encoding='utf-8')
        return str(path)

    def run_cli(self, *args):
        out = io.StringIO()
        err = io.StringIO()
        code = main(list(args), stdout=out, stderr=err)
        return code, out.getvalue(), err.getvalue()

    def assert_ok(self, *args):
        code, out, err = self.run_cli(*args)
        self.assertEqual(code, 0, (out, err))
        self.assertEqual(err, '')
        self.assertTrue(out.endswith('\n'))
        self.assertEqual(out.count('\n'), 1)
        payload = json.loads(out)
        self.assertIsInstance(payload, dict)
        return payload

    def assert_cli_error(self, args, message, secret=None):
        code, out, err = self.run_cli(*args)
        self.assertEqual(code, 2, (out, err))
        self.assertEqual(out, '')
        self.assertTrue(err.endswith('\n'))
        self.assertEqual(err.count('\n'), 1)
        payload = json.loads(err)
        self.assertEqual(payload, {'error': message})
        if secret is not None:
            for text in (out, err):
                self.assertNotIn(secret, text)
                self.assertNotIn('Traceback', text)
                self.assertNotIn('File "', text)
                self.assertNotIn('sqlite3', text)
                self.assertNotIn('usage:', text)
        return payload

    def test_ingest_diff_reopen_archiving_and_list_open(self):
        snap1 = self.write_snapshot('snap1.json', [REC_A, REC_B])
        opened = self.assert_ok(
            'ingest', '--db', self.db, '--source', 'synthetic-a629-feed',
            '--observed-at', '2026-12-20T00:00:00+00:00',
            '--snapshot', snap1)
        self.assertEqual(opened['status'], 'ok')
        self.assertEqual(opened['source'], 'synthetic-a629-feed')
        self.assertEqual(opened['observed_at'], '2026-12-20T00:00:00+00:00')
        self.assertEqual(opened['record_count'], 2)
        self.assertFalse(opened['duplicate_snapshot'])
        self.assertEqual(len(opened['opened']), 2)
        self.assertEqual(opened['updated'], [])
        self.assertEqual(opened['reopened'], [])

        listed = self.assert_ok('list-open', '--db', self.db)
        self.assertEqual(listed['status'], 'ok')
        self.assertEqual(listed['count'], 2)
        by_segment = {item['segment']: item for item in listed['items']}
        self.assertEqual(set(by_segment), {
            'Synthetic Alpha Segment', 'Synthetic Bravo Segment'})
        id_a = by_segment['Synthetic Alpha Segment']['id']
        self.assertEqual(by_segment['Synthetic Alpha Segment']['status'], 'open')
        self.assertEqual(
            by_segment['Synthetic Alpha Segment']['cause_group'],
            'flood_cyclone')
        self.assertEqual(by_segment['Synthetic Bravo Segment']['cause_group'],
                         'bushfire')
        self.assertEqual(
            by_segment['Synthetic Alpha Segment']['first_seen_closed_at'],
            '2026-12-20T00:00:00+00:00')

        changed = {**REC_A, 'restriction_type': 'Closed, no heavy vehicles'}
        snap2 = self.write_snapshot('snap2.json', [changed, REC_B])
        updated = self.assert_ok(
            'ingest', '--db', self.db, '--source', 'synthetic-a629-feed',
            '--observed-at', '2026-12-22T00:00:00+00:00',
            '--snapshot', snap2)
        self.assertEqual(updated['opened'], [])
        self.assertEqual(updated['updated'], [id_a])
        self.assertEqual(updated['reopened'], [])
        listed = self.assert_ok(
            'list-open', '--db', self.db, '--source', 'synthetic-a629-feed')
        alpha = next(item for item in listed['items'] if item['id'] == id_a)
        self.assertEqual(alpha['restriction_type'],
                         'Closed, no heavy vehicles')

        duplicate = self.assert_ok(
            'ingest', '--db', self.db, '--source', 'synthetic-a629-feed',
            '--observed-at', '2026-12-22T00:00:00+00:00',
            '--snapshot', snap2)
        self.assertTrue(duplicate['duplicate_snapshot'])
        self.assertEqual(duplicate['opened'], [])
        self.assertEqual(duplicate['updated'], [])
        self.assertEqual(duplicate['reopened'], [])

        # A previously open event absent from the next snapshot of the same
        # source is archived as reopened; object-with-records input accepted.
        snap3 = self.write_snapshot('snap3.json', {'records': [REC_B]})
        reopened = self.assert_ok(
            'ingest', '--db', self.db, '--source', 'synthetic-a629-feed',
            '--observed-at', '2026-12-27T00:00:00+00:00',
            '--snapshot', snap3)
        self.assertEqual(reopened['opened'], [])
        self.assertEqual(reopened['updated'], [])
        self.assertEqual(reopened['reopened'], [id_a])
        listed = self.assert_ok('list-open', '--db', self.db)
        self.assertEqual(listed['count'], 1)
        self.assertEqual([item['segment'] for item in listed['items']],
                         ['Synthetic Bravo Segment'])
        self.assertEqual(
            self.assert_ok('list-open', '--db', self.db,
                           '--source', 'other-source')['count'], 0)

        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        try:
            archived = conn.execute(
                'SELECT * FROM closure_events WHERE id=?', (id_a,)).fetchone()
            self.assertEqual(archived['status'], 'reopened')
            self.assertEqual(archived['duration_days'], 7.0)
            self.assertEqual(archived['first_seen_closed_at'],
                             '2026-12-20T00:00:00+00:00')
            self.assertEqual(archived['last_seen_closed_at'],
                             '2026-12-22T00:00:00+00:00')
            self.assertEqual(archived['first_seen_open_at'],
                             '2026-12-27T00:00:00+00:00')
        finally:
            conn.close()

        snap4 = self.write_snapshot('snap4.json', [REC_A, REC_B])
        reopened_again = self.assert_ok(
            'ingest', '--db', self.db, '--source', 'synthetic-a629-feed',
            '--observed-at', '2026-12-28T00:00:00+00:00',
            '--snapshot', snap4)
        self.assertEqual(len(reopened_again['opened']), 1)
        self.assertNotEqual(reopened_again['opened'][0], id_a)
        self.assertEqual(reopened_again['reopened'], [])
        self.assertEqual(self.assert_ok('list-open', '--db', self.db)['count'],
                         2)

    def test_predict_duration_label_sample_size_and_bounds(self):
        flood = self.assert_ok('predict', '--cause', 'Cyclone flooding')
        self.assertEqual(flood['status'], 'ok')
        self.assertEqual(flood['input_cause'], 'Cyclone flooding')
        self.assertEqual(flood['cause_group'], 'flood_cyclone')
        self.assertEqual(flood['sample_size'],
                         len(SEED_DURATIONS_DAYS['flood_cyclone']))
        self.assertGreater(flood['sample_size'], 0)
        self.assertEqual(flood['label'], EARLY_ESTIMATE_LABEL)
        self.assertEqual(flood['label'], 'early_estimate_not_calibrated')
        self.assertFalse(flood['calibrated'])
        self.assertGreater(flood['p50_total_days'], 0)
        self.assertGreaterEqual(flood['p80_total_days'],
                                flood['p50_total_days'])
        self.assertNotIn('breach_probability', flood)

        fire = self.assert_ok(
            'predict', '--cause', 'bushfire', '--elapsed-days', '0.5',
            '--runway-hours', '24')
        self.assertEqual(fire['cause_group'], 'bushfire')
        self.assertEqual(fire['sample_size'],
                         len(SEED_DURATIONS_DAYS['bushfire']))
        self.assertGreater(fire['sample_size'], 0)
        self.assertEqual(fire['label'], EARLY_ESTIMATE_LABEL)
        self.assertFalse(fire['calibrated'])
        self.assertEqual(fire['elapsed_days'], 0.5)
        self.assertEqual(fire['runway_hours'], 24.0)
        self.assertGreaterEqual(fire['breach_probability'], 0.0)
        self.assertLessEqual(fire['breach_probability'], 1.0)

        direct_group = self.assert_ok('predict', '--cause', 'flood_cyclone')
        self.assertEqual(direct_group['cause_group'], 'flood_cyclone')
        self.assertEqual(direct_group['sample_size'], flood['sample_size'])
        self.assertEqual(direct_group['label'], EARLY_ESTIMATE_LABEL)
        self.assertFalse(direct_group['calibrated'])

        other = self.assert_ok('predict', '--cause', 'Unrelated synthetic debris')
        self.assertEqual(other['cause_group'], 'other')
        self.assertEqual(other['sample_size'],
                         len(SEED_DURATIONS_DAYS['other']))
        self.assertEqual(other['label'], EARLY_ESTIMATE_LABEL)
        self.assertFalse(other['calibrated'])

    def test_audit_scoring_and_calibration_summary(self):
        snap1 = self.write_snapshot('audit1.json', [REC_A])
        ingested = self.assert_ok(
            'ingest', '--db', self.db, '--source', 'synthetic-a629-audit',
            '--observed-at', '2026-12-20T00:00:00+00:00',
            '--snapshot', snap1)
        event_id = ingested['opened'][0]

        recorded = self.assert_ok(
            'record-prediction', '--db', self.db,
            '--event-id', str(event_id),
            '--issued-at', '2026-12-20T00:00:00+00:00',
            '--runway-hours', '72')
        self.assertEqual(recorded['status'], 'ok')
        self.assertEqual(recorded['event_id'], event_id)
        self.assertGreater(recorded['prediction_id'], 0)
        self.assertEqual(recorded['cause_group'], 'flood_cyclone')
        self.assertEqual(recorded['sample_size'],
                         len(SEED_DURATIONS_DAYS['flood_cyclone']))
        self.assertEqual(recorded['label'], EARLY_ESTIMATE_LABEL)
        self.assertFalse(recorded['calibrated'])
        self.assertIn('breach_probability', recorded)

        before = self.assert_ok('calibration', '--db', self.db)
        self.assertEqual(before['status'], 'ok')
        self.assertEqual(before['scored_count'], 0)
        self.assertIsNone(before['median_abs_pct_error'])
        self.assertIsNone(before['p80_coverage'])
        self.assertEqual(before['label'], EARLY_ESTIMATE_LABEL)
        self.assertFalse(before['calibrated'])
        self.assertEqual(before['event_counts'], {'open': 1, 'reopened': 0})
        self.assertEqual(before['prediction_counts'], {
            'total': 1, 'scored': 0, 'unscored': 1})
        self.assertEqual(before['predictor_sample_sizes'], {
            group: len(SEED_DURATIONS_DAYS[group]) for group in GROUPS})

        empty = self.write_snapshot('audit2.json', [])
        reopened = self.assert_ok(
            'ingest', '--db', self.db, '--source', 'synthetic-a629-audit',
            '--observed-at', '2026-12-27T00:00:00+00:00',
            '--snapshot', empty)
        self.assertEqual(reopened['reopened'], [event_id])

        after = self.assert_ok('calibration', '--db', self.db)
        self.assertEqual(after['status'], 'ok')
        self.assertEqual(after['scored_count'], 1)
        self.assertIsNotNone(after['median_abs_pct_error'])
        self.assertIn(after['p80_coverage'], (0.0, 1.0))
        self.assertEqual(after['label'], EARLY_ESTIMATE_LABEL)
        self.assertFalse(after['calibrated'])
        self.assertEqual(after['event_counts'], {'open': 0, 'reopened': 1})
        self.assertEqual(after['prediction_counts'], {
            'total': 1, 'scored': 1, 'unscored': 0})
        self.assertEqual(after['predictor_sample_sizes'], {
            group: len(SEED_DURATIONS_DAYS[group]) for group in GROUPS})

        expected_ape = round(
            abs(7.0 - recorded['p50_total_days']) / 7.0, 4)
        expected_within = 1 if 7.0 <= recorded['p80_total_days'] else 0
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                'SELECT * FROM closure_predictions WHERE id=?',
                (recorded['prediction_id'],)).fetchone()
            self.assertEqual(row['event_id'], event_id)
            self.assertEqual(row['actual_duration_days'], 7.0)
            self.assertEqual(row['abs_pct_error'], expected_ape)
            self.assertEqual(row['within_p80'], expected_within)
            self.assertIsNotNone(row['scored_at'])
        finally:
            conn.close()
        self.assertEqual(after['median_abs_pct_error'], expected_ape)
        self.assertEqual(after['p80_coverage'], round(float(expected_within), 4))

    def test_fixed_secret_free_errors_and_invalid_arguments(self):
        secret = 'SYNTHETIC-A629-ERROR-SECRET-9f3a'
        valid_empty = self.write_snapshot('empty.json', [])

        self.assert_cli_error([], 'Invalid arguments', secret)
        self.assert_cli_error(
            ['bogus-command', '--secret', secret], 'Invalid arguments', secret)
        self.assert_cli_error(
            ['predict', '--secret', secret], 'Invalid arguments', secret)
        self.assert_cli_error(
            ['ingest', '--db', self.db, '--source', 'synthetic',
             '--observed-at', '2026-12-20T00:00:00+00:00',
             '--secret', secret],
            'Invalid arguments', secret)

        missing = str(self.root / (secret + '.json'))
        self.assert_cli_error(
            ['ingest', '--db', self.db, '--source', 'synthetic',
             '--observed-at', '2026-12-20T00:00:00+00:00',
             '--snapshot', missing],
            'Snapshot file is unavailable.', secret)

        bad_json = self.root / 'bad.json'
        bad_json.write_text('{"records": [' + secret, encoding='utf-8')
        self.assert_cli_error(
            ['ingest', '--db', self.db, '--source', 'synthetic',
             '--observed-at', '2026-12-20T00:00:00+00:00',
             '--snapshot', str(bad_json)],
            'Snapshot file is not valid JSON.', secret)

        bad_utf8 = self.root / 'bad-utf8.json'
        bad_utf8.write_bytes(b'\xff' + secret.encode('utf-8'))
        self.assert_cli_error(
            ['ingest', '--db', self.db, '--source', 'synthetic',
             '--observed-at', '2026-12-20T00:00:00+00:00',
             '--snapshot', str(bad_utf8)],
            'Snapshot file is not valid UTF-8 JSON.', secret)

        wrong_shape = self.write_snapshot('wrong-shape.json',
                                           {'records': secret})
        self.assert_cli_error(
            ['ingest', '--db', self.db, '--source', 'synthetic',
             '--observed-at', '2026-12-20T00:00:00+00:00',
             '--snapshot', wrong_shape],
            'Snapshot must be a JSON list of record objects or an object '
            'with a records list.', secret)

        wrong_record = self.write_snapshot('wrong-record.json',
                                            [1, secret])
        self.assert_cli_error(
            ['ingest', '--db', self.db, '--source', 'synthetic',
             '--observed-at', '2026-12-20T00:00:00+00:00',
             '--snapshot', wrong_record],
            'Snapshot must be a JSON list of record objects or an object '
            'with a records list.', secret)

        self.assert_cli_error(
            ['ingest', '--db', self.db, '--source', 'synthetic',
             '--observed-at', 'not-a-time-' + secret,
             '--snapshot', valid_empty],
            'Observed time must be an ISO-8601 timestamp.', secret)
        self.assert_cli_error(
            ['ingest', '--db', self.db, '--source', 'synthetic',
             '--observed-at', '2026-12-20T00:00:00',
             '--snapshot', valid_empty],
            'Observed time must include a timezone offset.', secret)
        self.assert_cli_error(
            ['ingest', '--db', self.db, '--source', '   ',
             '--observed-at', '2026-12-20T00:00:00+00:00',
             '--snapshot', valid_empty],
            'Source is required.', secret)

        bad_db = str(self.root / secret / 'closure.sqlite3')
        self.assert_cli_error(
            ['ingest', '--db', bad_db, '--source', 'synthetic',
             '--observed-at', '2026-12-20T00:00:00+00:00',
             '--snapshot', valid_empty],
            'Closure database is unavailable.', secret)

        self.assert_cli_error(
            ['record-prediction', '--db', self.db,
             '--event-id', '999999'],
            'Event was not found.', secret)
        self.assert_cli_error(
            ['record-prediction', '--db', self.db, '--event-id', '0'],
            'Event id must be a positive integer.', secret)
        self.assert_cli_error(
            ['record-prediction', '--db', self.db, '--event-id', '999999',
             '--issued-at', 'bad-' + secret],
            'Issued time must be an ISO-8601 timestamp.', secret)
        self.assert_cli_error(
            ['record-prediction', '--db', self.db, '--event-id', '999999',
             '--issued-at', '2026-12-20T00:00:00'],
            'Issued time must include a timezone offset.', secret)

        self.assert_cli_error(
            ['predict', '--cause', 'flooding', '--elapsed-days', 'nan'],
            'Elapsed days must be a non-negative finite number.', secret)
        self.assert_cli_error(
            ['predict', '--cause', 'flooding', '--elapsed-days', '-1'],
            'Elapsed days must be a non-negative finite number.', secret)
        self.assert_cli_error(
            ['predict', '--cause', 'flooding', '--runway-hours', 'inf'],
            'Runway hours must be a non-negative finite number.', secret)
        self.assert_cli_error(
            ['predict', '--cause', 'flooding', '--runway-hours', '-2'],
            'Runway hours must be a non-negative finite number.', secret)
        self.assert_cli_error(
            ['list-open', '--db', self.db, '--source', '   '],
            'Source must not be empty when provided.', secret)

    def test_module_entrypoint_emits_json_stdout_and_fixed_errors(self):
        repo_root = Path(__file__).resolve().parent.parent
        env = os.environ.copy()
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        env['TMPDIR'] = str(self.root)
        proc = subprocess.run(
            [sys.executable, '-m', 'corridor_lifeline.pilot_closure_admin',
             'predict', '--cause', 'bushfire'],
            cwd=str(repo_root), capture_output=True, text=True, env=env,
            timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, '')
        payload = json.loads(proc.stdout)
        self.assertEqual(payload['cause_group'], 'bushfire')
        self.assertEqual(payload['label'], EARLY_ESTIMATE_LABEL)
        self.assertFalse(payload['calibrated'])
        self.assertGreater(payload['sample_size'], 0)

        bad = subprocess.run(
            [sys.executable, '-m', 'corridor_lifeline.pilot_closure_admin',
             'not-a-command'],
            cwd=str(repo_root), capture_output=True, text=True, env=env,
            timeout=30)
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(bad.stdout, '')
        self.assertEqual(json.loads(bad.stderr),
                         {'error': 'Invalid arguments'})
        self.assertNotIn('Traceback', bad.stderr)
        self.assertNotIn('usage:', bad.stderr)


if __name__ == '__main__':
    unittest.main()
