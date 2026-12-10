import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from corridor_lifeline.api_v1 import create_app, dispatch
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.mining_schema import ledger_schema_status


class ReadinessTests(unittest.TestCase):
    def ready(self, service):
        return dispatch(create_app(service), 'GET', '/api/v1/health/ready', {})

    def test_fresh_and_existing_ledger_without_optional_providers_or_ai_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict('os.environ', {'OPENAI_API_KEY': '', 'OPENAI_MODEL': ''}):
                service = MiningService(tmp)
                try:
                    value, status = self.ready(service)
                    self.assertEqual(status, 200)
                    self.assertTrue(value['ledger_schema']['ready'])
                    self.assertIsNone(service._live_agents)
                    self.assertIsNone(service._monitor)
                    with service.store.connect() as db:
                        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    self.assertNotIn('live_agent_runs', tables)
                finally:
                    service.close()
                restarted = MiningService(tmp)
                try:
                    self.assertEqual(self.ready(restarted)[1], 200)
                finally:
                    restarted.close()

    def test_exact_legacy_integer_pk_repro_is_not_ready_and_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'mining.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE assessments (id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE, payload TEXT NOT NULL)')
                db.execute('INSERT INTO assessments VALUES (?,?,?)', (1, 'preserved', '{"historical":true}'))
            service = MiningService(tmp)
            try:
                before = hashlib.sha256(path.read_bytes()).hexdigest()
                value, status = self.ready(service)
                self.assertEqual(status, 503)
                self.assertEqual(value['status'], 'not_ready')
                self.assertEqual(value['ledger_schema']['status'], 'incompatible_schema')
                self.assertTrue(any(issue.get('table') == 'assessments' for issue in value['ledger_schema']['issues']))
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)
                with sqlite3.connect(path) as db:
                    self.assertEqual(db.execute('SELECT * FROM assessments').fetchall(), [(1, 'preserved', '{"historical":true}')])
                self.assertNotIn(str(path), json.dumps(value))
            finally:
                service.close()

    def test_readiness_no_data_or_schema_mutation_or_provider_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = MiningService(tmp)
            try:
                path = service.store.path
                before = path.read_bytes()
                with patch.object(service.store, 'connect', side_effect=AssertionError('Must use explicit read-only connection')), \
                     patch('corridor_lifeline.mining_monitor.fetch_weather', side_effect=AssertionError('No fetch')), \
                     patch('corridor_lifeline.mining_ai._request', side_effect=AssertionError('No model request')):
                    for _ in range(3):
                        self.assertEqual(self.ready(service)[1], 200)
                self.assertEqual(path.read_bytes(), before)
                self.assertIsNone(service._live_agents)
            finally:
                service.close()

    def test_missing_file_is_not_created_and_invalid_database_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / 'missing-parent' / 'missing.db'
            self.assertFalse(ledger_schema_status(missing)['ready'])
            self.assertFalse(missing.parent.exists())
            bad = Path(tmp) / 'invalid.db'
            bad.write_bytes(b'not sqlite')
            self.assertEqual(ledger_schema_status(bad)['status'], 'storage_unavailable')
            self.assertEqual(bad.read_bytes(), b'not sqlite')

    def test_missing_mandatory_table_and_extra_positional_column_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = MiningService(tmp)
            try:
                with service.store.connect() as db:
                    db.execute('ALTER TABLE approvals ADD COLUMN unexpected TEXT')
                self.assertEqual(self.ready(service)[1], 503)
                with service.store.connect() as db:
                    db.execute('DROP TABLE investigations')
                value, status = self.ready(service)
                self.assertEqual(status, 503)
                self.assertTrue(any(item['code'] == 'required_table_missing' for item in value['ledger_schema']['issues']))
            finally:
                service.close()
