"""A72 synthetic proof: successful pilot readings deletion audit is secret-safe.

Existing tests already prove confirmation/401/403/400/422 gating, exact counts,
own-tenant cascade/export effects, foreign-vs-missing indistinguishable 404s
with zero other-tenant changes, and rollback on audit failure. This focused
test closes the remaining audit-secret gap: a successful HTTP deletion writes
one ``data_deletion`` audit entry containing only the documented safe fields
(no session token, CSRF token, password, PBKDF2 material or raw credentials in
audit output, response or persisted SQLite bytes). Synthetic local data only.
"""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest

from corridor_lifeline.mining_server import MiningService

PASSWORD = 'synthetic-A72-password-DO-NOT-LEAK-9f3a'
EMAIL = 'operator-a72@example.invalid'
SITE = 'synthetic-a72-site'


class PilotReadingsDeletionAuditSecretTests(unittest.TestCase):
    def test_successful_deletion_audit_entry_has_no_secret_token_or_credential(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data_dir = Path(tmp.name) / 'data'
        service = MiningService(str(data_dir), '', auth_iterations=1000)
        self.addCleanup(service.close)
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.addCleanup(stop)
        base = f'http://127.0.0.1:{server.server_port}'
        tenant = service.auth.create_tenant('Synthetic A72 Operator')
        service.auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
        token, principal = service.pilot_login(EMAIL, PASSWORD)
        csrf = service.csrf
        self.assertTrue(token)
        self.assertEqual(principal['tenant_id'], tenant)
        for measured_at, level in (
            ('2024-01-01T06:00:00+00:00', 185000),
            ('2024-01-02T06:00:00+00:00', 165000),
        ):
            result, status = service.pilot_add_reading(principal, {
                'site_id': SITE, 'measured_at': measured_at,
                'tank_capacity_l': 500000, 'fuel_level_l': level,
                'burn_lph': 4200, 'reserve_l': 50000,
            })
            self.assertEqual(status, 201, result)
        self.assertEqual(len(service.pilot_store.list_readings(tenant, SITE)), 2)

        headers = {
            'Origin': base,
            'X-AtlasIQ-Token': csrf,
            'Cookie': 'atlasiq_pilot_session=' + token,
            'Content-Type': 'application/json',
        }
        connection = HTTPConnection('127.0.0.1', server.server_port, timeout=10)
        try:
            connection.request(
                'DELETE', f'/api/pilot/sites/{SITE}/readings',
                body=json.dumps({'confirm': SITE}), headers=headers)
            response = connection.getresponse()
            delete_status = response.status
            raw_response = response.read().decode('utf-8')
        finally:
            connection.close()

        self.assertEqual(delete_status, 200, raw_response)
        self.assertEqual(json.loads(raw_response), {
            'status': 'deleted', 'site_id': SITE, 'deleted_count': 2})
        self.assertEqual(service.pilot_store.list_readings(tenant, SITE), [])

        audit = service.pilot_store.list_audit(tenant, limit=500)
        deletions = [item for item in audit if item['action'] == 'data_deletion']
        self.assertEqual(len(deletions), 1)
        entry = deletions[0]
        self.assertEqual(set(entry), {
            'id', 'at', 'tenant_id', 'actor', 'action', 'entity_id', 'detail'})
        self.assertEqual(entry['tenant_id'], tenant)
        self.assertEqual(entry['actor'], EMAIL)
        self.assertEqual(entry['entity_id'], SITE)
        self.assertEqual(entry['detail']['site_id'], SITE)
        self.assertEqual(entry['detail']['deleted_count'], 2)
        self.assertEqual(set(entry['detail']),
                         {'site_id', 'deleted_count', 'deleted_at'})
        self.assertEqual(entry['detail']['deleted_at'], entry['at'])
        self.assertTrue(service.pilot_store.verify_audit_chain()['ok'])

        # Audit API response, deletion response and persisted pilot/auth DB
        # bytes must never contain the session token, CSRF token, plaintext
        # password or PBKDF2 material. (Synthetic values only.)
        audit_blob = json.dumps({'items': audit,
                                 'auth_entries': service.auth.audit_for_tenant(tenant, 100)},
                                sort_keys=True)
        for blob in (raw_response, audit_blob):
            for secret in (token, csrf, PASSWORD, 'pbkdf2'):
                self.assertNotIn(secret, blob)
        service.close()
        pilot_bytes = (data_dir / 'pilot.sqlite3').read_bytes()
        auth_bytes = (data_dir / 'auth.sqlite3').read_bytes()
        for blob in (pilot_bytes, auth_bytes):
            for secret in (token, csrf, PASSWORD):
                self.assertNotIn(secret.encode('utf-8'), blob)
        self.assertNotIn(b'pbkdf2', pilot_bytes)


if __name__ == '__main__':
    unittest.main()
