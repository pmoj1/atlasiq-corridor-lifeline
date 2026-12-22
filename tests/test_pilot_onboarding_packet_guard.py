"""A473 deterministic guard for the refreshed onboarding checklist and buyer packet.

Static, read-only, synthetic/local documentation checks only. Verifies that every
capability claimed by the refreshed docs maps to an existing file, symbol, CLI
token, test and (for wired HTTP capabilities) a real route in both
``corridor_lifeline/mining_server.py`` and ``docs/api/pilot-openapi.json``.
Honest ``NOT YET READY FOR PILOTS``, synthetic-data and paused-outreach wording
is retained, and the Jaydeane-only blocker list remains in one place.

No network, browser, email, provider, deployment, DNS, secret, spending,
signup, package install or production edit is performed.
"""
import ast
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECKLIST = ROOT / 'docs/agent-team/pilot-onboarding-backend-checklist.md'
BUYER_READINESS = ROOT / 'docs/agent-team/buyer-packet-readiness.md'
BUYER_PACKET = ROOT / 'docs/agent-team/buyer-top20-approval-packet.md'
OPENAPI = ROOT / 'docs/api/pilot-openapi.json'
SERVER = ROOT / 'corridor_lifeline/mining_server.py'
REGISTER_RE = re.compile(
    r'<!-- A473-CAPABILITY-EVIDENCE\s*(\{.*?\})\s*-->', re.S)
CHECKLIST_ROW_RE = re.compile(
    r'^\| `(CAP-\d+)` \| .*? \| `(WIRED_HTTP|WIRED_CLI|STANDALONE|GAP|'
    r'EVIDENCE|PREPARATION_ONLY)` \| .* \|$', re.M)
EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
SECRET_ASSIGNMENT_RE = re.compile(
    r'(?i)\b(?:FLY_API_TOKEN|SMTP_PASSWORD|OPENAI_API_KEY|ATLASIQ_ACCESS_TOKEN|'
    r'API_KEY|SECRET_KEY)\s*[=:]\s*\S')
SECRET_TOKEN_RE = re.compile(
    r'\b(?:sk-[A-Za-z0-9]{10,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,})')
ALLOWED_STATUSES = {
    'WIRED_HTTP', 'WIRED_CLI', 'STANDALONE', 'GAP', 'EVIDENCE',
    'PREPARATION_ONLY',
}
TEMPLATE_SOURCE_MARKERS = {
    '/api/pilot/readings/{reading_id}':
        "path.startswith('/api/pilot/readings/')",
    '/api/pilot/sites/{site_id}/runway':
        "parts[1] in ('runway', 'export.csv')",
    '/api/pilot/sites/{site_id}/export.csv':
        "parts[1] in ('runway', 'export.csv')",
    '/api/pilot/invites/{invite_id}/resend':
        "rest[1] not in ('resend', 'revoke')",
    '/api/pilot/invites/{invite_id}/revoke':
        "rest[1] not in ('resend', 'revoke')",
    '/api/pilot/sites/{site_id}/readings':
        "parts[1] != 'readings'",
}
ADMIN_ONLY_ROUTES = {
    ('GET', '/api/pilot/invites'),
    ('POST', '/api/pilot/invites'),
    ('POST', '/api/pilot/invites/{invite_id}/resend'),
    ('POST', '/api/pilot/invites/{invite_id}/revoke'),
    ('POST', '/api/pilot/password-resets'),
    ('POST', '/api/pilot/password-resets/consume'),
}
GAP_AUTH_ROUTES = {
    ('POST', '/api/auth/register'),
    ('POST', '/api/auth/verify-email'),
    ('POST', '/api/auth/resend-verification'),
    ('POST', '/api/auth/password-reset/request'),
    ('POST', '/api/auth/password-reset/confirm'),
}
AUTH_GAP_FILE_TOKENS = (
    'AUTH_ROUTES', 'dispatch_auth_route', 'def send_code',
    'def register_tenant', 'def verify_email_code',
    'def resend_email_confirmation', 'def request_password_reset_code',
    'def confirm_password_reset_code',
)
AUTH_GAP_DOC_TOKENS = (
    'AUTH_ROUTES', 'dispatch_auth_route', 'MailSender.send_code',
    'TenantAuthStore.register_tenant', 'TenantAuthStore.verify_email_code',
    'TenantAuthStore.resend_email_confirmation',
    'TenantAuthStore.request_password_reset_code',
    'TenantAuthStore.confirm_password_reset_code',
)


def read(path):
    return path.read_text(encoding='utf-8')


def load_register():
    text = read(BUYER_READINESS)
    matches = REGISTER_RE.findall(text)
    if len(matches) != 1:
        raise AssertionError(
            f'expected one A473 capability register, found {len(matches)}')
    return json.loads(matches[0])


def symbol_exists(rel, dotted):
    """Resolve top-level functions/constants/classes and Class.method/constant."""
    tree = ast.parse(read(ROOT / rel), filename=rel)
    parts = dotted.split('.')
    if len(parts) == 1:
        name = parts[0]
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == name:
                return True
            if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == name):
                return True
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == name:
                        return True
            if (isinstance(node, ast.AnnAssign)
                    and isinstance(node.target, ast.Name)
                    and node.target.id == name):
                return True
        return False
    if len(parts) == 2:
        cls_name, member = parts
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == cls_name:
                for child in node.body:
                    if (isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                            and child.name == member):
                        return True
                    if isinstance(child, ast.Assign):
                        for target in child.targets:
                            if (isinstance(target, ast.Name)
                                    and target.id == member):
                                return True
                    if (isinstance(child, ast.AnnAssign)
                            and isinstance(child.target, ast.Name)
                            and child.target.id == member):
                        return True
        return False
    raise AssertionError('unsupported dotted symbol: ' + dotted)


def openapi_operations():
    spec = json.loads(read(OPENAPI))
    operations = set()
    for path, item in spec.get('paths', {}).items():
        if not isinstance(item, dict):
            continue
        for method, operation in item.items():
            if (method.lower() in ('get', 'post', 'put', 'patch', 'delete',
                                   'head', 'options')
                    and isinstance(operation, dict)):
                operations.add((method.upper(), path))
    return spec, operations


class PilotOnboardingPacketGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.register = load_register()
        cls.checklist = read(CHECKLIST)
        cls.readiness = read(BUYER_READINESS)
        cls.packet = read(BUYER_PACKET)
        cls.server = read(SERVER)
        cls.capabilities = cls.register['capabilities']
        cls.by_id = {item['id']: item for item in cls.capabilities}

    def test_register_metadata_and_checklist_table_agree(self):
        self.assertEqual(self.register['source'], 'A473')
        self.assertRegex(self.register['claim'], r'^[0-9a-f]{40}$')
        self.assertIn('2266 tests OK, skipped=1 at d2420f5',
                      self.register['baseline'])
        self.assertIn('not rerun', self.register['baseline'].lower())
        self.assertEqual(len(self.capabilities),
                         len(self.by_id))
        for item in self.capabilities:
            with self.subTest(capability=item['id']):
                self.assertIn(item['status'], ALLOWED_STATUSES)
                self.assertTrue(item['summary'].strip())
                self.assertTrue(item['files'])
        section = self.checklist.split(
            '## 14. A473 refreshed merged backend reality', 1)[1].split(
            '## 15. A473 refreshed limits and handoff', 1)[0]
        rows = CHECKLIST_ROW_RE.findall(section)
        self.assertEqual(len(rows), len(self.capabilities))
        self.assertEqual({cid for cid, _status in rows}, set(self.by_id))
        for cid, status in rows:
            with self.subTest(checklist_row=cid):
                self.assertEqual(status, self.by_id[cid]['status'])
        self.assertNotIn('/api/', section,
                         'A473 section would break the frozen A441 guard')
        self.assertIn(self.register['claim'], self.checklist)
        self.assertIn(self.register['claim'], self.packet)
        self.assertIn('2266 tests OK, skipped=1 at `d2420f5`',
                      self.checklist)
        self.assertIn('2266 tests OK, skipped=1 at `d2420f5`',
                      self.readiness)
        self.assertIn('2266 tests OK, skipped=1 at `d2420f5`',
                      self.packet)

    def test_every_registered_file_symbol_cli_token_and_test_exists(self):
        checked_symbols = checked_tokens = checked_tests = 0
        for item in self.capabilities:
            with self.subTest(capability=item['id']):
                for rel in item['files']:
                    self.assertTrue((ROOT / rel).is_file(), rel)
                for rel, symbol in item['symbols']:
                    self.assertTrue((ROOT / rel).is_file(), rel)
                    self.assertTrue(symbol_exists(rel, symbol),
                                    f'{rel} -> {symbol}')
                    checked_symbols += 1
                for rel, tokens in item['cli']:
                    self.assertTrue((ROOT / rel).is_file(), rel)
                    source = read(ROOT / rel)
                    for token in tokens:
                        self.assertIn(token, source, f'{rel} -> {token}')
                        checked_tokens += 1
                for rel in item['tests']:
                    self.assertTrue(rel.startswith('tests/test_'), rel)
                    self.assertTrue((ROOT / rel).is_file(), rel)
                    checked_tests += 1
        self.assertGreaterEqual(checked_symbols, 70)
        self.assertGreaterEqual(checked_tokens, 35)
        self.assertGreaterEqual(checked_tests, 25)

    def test_wired_http_routes_match_openapi_and_server_exactly(self):
        _spec, documented = openapi_operations()
        self.assertEqual(len(documented), 29)
        self.assertEqual(len({path for _method, path in documented}), 26)
        wired = set()
        for item in self.capabilities:
            for route in item['routes']:
                key = (route['method'].upper(), route['path'])
                if item['status'] == 'WIRED_HTTP':
                    self.assertNotEqual(route.get('state'), 'GAP')
                    wired.add(key)
                else:
                    self.assertFalse(
                        item['status'] == 'GAP' and
                        route.get('state') != 'GAP',
                        'only GAP capabilities may register gap routes')
        self.assertEqual(wired, documented)
        for method, path in sorted(wired):
            with self.subTest(method=method, path=path):
                service = next(
                    route['service'] for item in self.capabilities
                    for route in item['routes']
                    if (route['method'].upper(), route['path']) ==
                    (method, path))
                self.assertTrue(
                    symbol_exists('corridor_lifeline/mining_server.py', service),
                    service)
                if path in TEMPLATE_SOURCE_MARKERS:
                    self.assertIn(TEMPLATE_SOURCE_MARKERS[path], self.server)
                else:
                    self.assertIn("'" + path + "'", self.server)
                self.assertIn("'" + path + "'" if '{' not in path
                              else path.split('{', 1)[0], self.server)
        registered_admin = {
            (route['method'].upper(), route['path'])
            for item in self.capabilities for route in item['routes']
            if route.get('admin_only')
        }
        self.assertEqual(registered_admin, ADMIN_ONLY_ROUTES)
        self.assertTrue((ROOT / 'tests/test_pilot_invite_reset_routes.py').is_file())
        for method, path in ADMIN_ONLY_ROUTES:
            self.assertIn((method, path), documented)
        # Non-HTTP capabilities must not smuggle live HTTP claims.
        for item in self.capabilities:
            if item['status'] == 'WIRED_HTTP':
                continue
            if item['status'] == 'GAP':
                for route in item['routes']:
                    self.assertEqual(route.get('state'), 'GAP')
            else:
                self.assertEqual(item['routes'], [])

    def test_gap_auth_routes_are_module_only_and_no_smtp_sender_exists(self):
        gap_routes = set()
        for item in self.capabilities:
            if item['status'] == 'GAP':
                for route in item['routes']:
                    self.assertEqual(route.get('state'), 'GAP')
                    gap_routes.add((route['method'].upper(), route['path']))
        self.assertEqual(gap_routes, GAP_AUTH_ROUTES)
        spec, documented = openapi_operations()
        auth_source = read(ROOT / 'corridor_lifeline/tenant_auth.py')
        for method, path in sorted(GAP_AUTH_ROUTES):
            with self.subTest(path=path):
                self.assertNotIn((method, path), documented)
                self.assertNotIn(path, spec.get('paths', {}))
                self.assertIn(f'("{method}", "{path}")', auth_source)
                self.assertNotIn(path, self.server)
                self.assertNotIn("'" + path + "'", self.server)
        for token in AUTH_GAP_FILE_TOKENS:
            self.assertIn(token, auth_source)
        for token in AUTH_GAP_DOC_TOKENS:
            self.assertIn(token, self.checklist)
        for rel in ('corridor_lifeline/tenant_auth.py',
                    'corridor_lifeline/alerts.py',
                    'corridor_lifeline/mining_server.py'):
            source = read(ROOT / rel)
            for forbidden in ('import smtplib', 'from smtplib', 'smtplib.'):
                self.assertNotIn(forbidden, source, rel)
        self.assertIn('raise NotImplementedError', auth_source)

    def test_honest_wording_synthetic_data_and_no_unsafe_claims_retained(self):
        for name, text in (('checklist', self.checklist),
                           ('readiness', self.readiness),
                           ('packet', self.packet)):
            with self.subTest(doc=name):
                self.assertIn('NOT YET READY FOR PILOTS', text)
                self.assertIn('2026-12-21 02:08 AWST', text)
                self.assertIn('synthetic', text.lower())
                self.assertNotRegex(text, SECRET_ASSIGNMENT_RE)
                self.assertNotRegex(text, SECRET_TOKEN_RE)
                for address in EMAIL_RE.findall(text):
                    self.assertTrue(
                        address.endswith('.invalid'),
                        f'non-synthetic email in {name}: {address}')
        self.assertIn('PREPARATION ONLY — NOT APPROVED — NOT SENT',
                      self.readiness)
        self.assertIn('PREPARATION ONLY — NOT APPROVED — NOT SENT', self.packet)
        self.assertIn('HARD PAUSED', self.readiness)
        self.assertIn('HARD PAUSED', self.packet)
        self.assertIn('Rows populated from repo evidence: 0 of 20',
                      self.packet)
        self.assertIn('0 candidate rows', self.readiness)
        # No stronger product/savings/customer claims in the A473 additions.
        a473_text = '\n'.join((
            self.checklist.split(
                '## 14. A473 refreshed merged backend reality', 1)[1],
            self.readiness.split(
                '## 6. A473 backend evidence refresh', 1)[1],
            self.packet.split('**A473 backend evidence refresh', 1)[1],
        ))
        for forbidden in (
                'production-ready', 'gdpr compliant', 'guaranteed savings',
                'certified compliant', 'trusted by', 'used by over',
                'live customers', 'paying customers', 'no downtime'):
            self.assertNotIn(forbidden, a473_text.lower())
        self.assertIn('not modelled', a473_text.lower())
        self.assertIn('no customers/pilots/revenue', a473_text.lower())

    def test_jaydeane_only_blockers_listed_in_one_place(self):
        readiness_section = self.readiness.split(
            '### 6.3 Jaydeane-only blockers — one list', 1)[1].split(
            '### 6.4 Buyer-packet honesty check', 1)[0]
        for phrase in (
                'Fly token secure-entry', 'production deployment', 'DNS/TLS',
                'SMTP secrets', 'Pricing and commercial terms',
                'Codex frontend', 'Buyer sending approval (G01)',
                'HARD PAUSED since Jaydeane 2026-12-21 02:08 AWST',
                'NOT APPROVED — NOT SENT', 'All G01–G16 remain open'):
            self.assertIn(phrase, readiness_section)
        self.assertEqual(len(re.findall(r'^\d+\. \*\*', readiness_section,
                                        re.M)), 5)
        gates_section = self.checklist.split(
            '## 9. Founder gates', 1)[1].split(
            '## 10. Gaps that are not capabilities', 1)[0]
        for phrase in (
                'single Jaydeane-only blocker list', 'Fly token secure-entry',
                'Fly.io deployment', 'DNS / TLS', 'SMTP / email sending',
                'Pricing / commercial terms', 'Codex frontend',
                'Buyer outreach approval (G01)',
                'HARD PAUSED — NOT APPROVED — NOT SENT',
                '2026-12-21 02:08 AWST'):
            self.assertIn(phrase, gates_section)
        self.assertIn('Jaydeane-only', gates_section)
        # A473 packet refresh note points at the same list and retains pause.
        note = self.packet.split('**A473 backend evidence refresh', 1)[1].split('\n\n', 1)[0]
        for phrase in ('NOT YET READY FOR PILOTS', 'HARD PAUSED',
                       'Fly token secure-entry', 'Pricing', 'Codex frontend',
                       'buyer-packet-readiness.md', '6.3'):
            self.assertIn(phrase, note)


if __name__ == '__main__':
    unittest.main()
