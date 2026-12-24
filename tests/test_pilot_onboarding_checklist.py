"""A441/A473/A633/A636 focused static evidence tests for the pilot onboarding checklist.

The checklist is documentation only. These tests pin its sections, honest
framing, route table, file/module references and named symbols to the real
repository tree without deleting, mutating or inventing capabilities. A633
adds static pins for the refreshed current operator runbook (tenant/user,
runway, closure ML CLI, workflow admin CLI, closure-to-workflow bridge, audit,
backup/restore pointer, support/rollback and founder-only gates). A636 adds
static pins for section 16.4's A634 CLI completeness commands/flags and removes
the stale no-CLI GAP wording. They are deterministic, local, synthetic-only and
perform no network, email, provider, deployment, secret, spend or signup action.
"""
import ast
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
DOC_REL = 'docs/agent-team/pilot-onboarding-backend-checklist.md'
DOC_PATH = ROOT / DOC_REL
README_LIKE_LINK = re.compile(r'\[[^\]]+\]\(([^)]+)\)')
PATH_REF = re.compile(
    r'(?<![A-Za-z0-9_])(?:corridor_lifeline|scripts|tests|docs|deploy)/'
    r'[A-Za-z0-9_./-]+')

# (method, route, source path, status kind)
ROUTES = (
    ('POST', '/api/pilot/login', 'corridor_lifeline/mining_server.py', 'wired'),
    ('POST', '/api/pilot/logout', 'corridor_lifeline/mining_server.py', 'wired'),
    ('GET', '/api/pilot/session', 'corridor_lifeline/mining_server.py', 'wired'),
    ('GET', '/api/pilot/csrf', 'corridor_lifeline/mining_server.py', 'wired'),
    ('GET', '/api/pilot/sites', 'corridor_lifeline/mining_server.py', 'wired'),
    ('GET', '/api/pilot/sites/{site_id}/runway',
     'corridor_lifeline/mining_server.py', 'wired'),
    ('POST', '/api/pilot/readings', 'corridor_lifeline/mining_server.py', 'wired'),
    ('GET', '/api/pilot/readings', 'corridor_lifeline/mining_server.py', 'wired'),
    ('GET', '/api/pilot/readings/{reading_id}',
     'corridor_lifeline/mining_server.py', 'wired'),
    ('POST', '/api/pilot/readings/import',
     'corridor_lifeline/mining_server.py', 'wired'),
    ('GET', '/api/pilot/export.csv', 'corridor_lifeline/mining_server.py', 'wired'),
    ('DELETE', '/api/pilot/sites/{site_id}/readings',
     'corridor_lifeline/mining_server.py', 'wired'),
    ('GET', '/api/pilot/audit', 'corridor_lifeline/mining_server.py', 'wired'),
    ('GET', '/api/health', 'corridor_lifeline/mining_server.py', 'wired'),
    ('GET', '/api/ready', 'corridor_lifeline/mining_server.py', 'wired'),
    ('POST', '/api/auth/register', 'corridor_lifeline/tenant_auth.py', 'gap_auth'),
    ('POST', '/api/auth/verify-email',
     'corridor_lifeline/tenant_auth.py', 'gap_auth'),
    ('POST', '/api/auth/resend-verification',
     'corridor_lifeline/tenant_auth.py', 'gap_auth'),
    ('POST', '/api/auth/password-reset/request',
     'corridor_lifeline/tenant_auth.py', 'gap_auth'),
    ('POST', '/api/auth/password-reset/confirm',
     'corridor_lifeline/tenant_auth.py', 'gap_auth'),
)

PINNED_SYMBOLS = {
    'corridor_lifeline/mining_server.py': (
        'route_for_log',
        'MiningService.pilot_login',
        'MiningService.pilot_logout',
        'MiningService.pilot_principal',
        'MiningService.pilot_add_reading',
        'MiningService.pilot_import_csv',
        'MiningService.pilot_list_readings',
        'MiningService.pilot_get_reading',
        'MiningService.pilot_list_sites',
        'MiningService.pilot_runway',
        'MiningService.pilot_export',
        'MiningService.pilot_delete_site_readings',
        'MiningService.pilot_audit',
    ),
    'corridor_lifeline/tenant_auth.py': (
        'MailSender.send_code',
        'TenantAuthStore.create_tenant',
        'TenantAuthStore.create_user',
        'TenantAuthStore.reset_password',
        'TenantAuthStore.disable_user',
        'TenantAuthStore.enable_user',
        'TenantAuthStore.register_tenant',
        'TenantAuthStore.verify_email_code',
        'TenantAuthStore.resend_email_confirmation',
        'TenantAuthStore.request_password_reset_code',
        'TenantAuthStore.confirm_password_reset_code',
        'TenantAuthStore.authenticate',
        'dispatch_auth_route',
        'AUTH_ROUTES',
        'prepare_private_sqlite',
    ),
    'corridor_lifeline/pilot_admin.py': ('main',),
    'corridor_lifeline/pilot_tenant_provisioning.py': (
        'TenantProvisioner.provision',
        'TenantProvisioner.disable_tenant',
        'TenantProvisioner.enable_tenant',
        'main',
    ),
    'corridor_lifeline/pilot_invitations.py': (
        'TenantInvitationStore.issue_invitation',
        'TenantInvitationStore.verify_invitation',
        'TenantInvitationStore.accept_invitation',
        'TenantInvitationStore.revoke_invitation',
        'TenantInvitationStore.get_invitation',
        'TenantInvitationStore.list_invitations',
    ),
    'corridor_lifeline/pilot_onboarding_progress.py': (
        'PilotOnboardingProgressStore.create_checklist',
        'PilotOnboardingProgressStore.update_step',
        'PilotOnboardingProgressStore.get_checklist',
    ),
    'corridor_lifeline/pilot_data.py': (
        'PilotStore.insert_readings',
        'PilotStore.insert_csv_readings',
        'PilotStore.list_readings',
        'PilotStore.list_sites',
        'PilotStore.list_audit',
        'PilotStore.delete_site_readings',
        'PilotStore.export_readings',
    ),
    'corridor_lifeline/fuel_ingestion.py': (
        'validate_reading', 'parse_csv', 'runway', 'audit_record',
    ),
    'corridor_lifeline/pilot_backup.py': (
        'backup_pilot_data', 'restore_pilot_data', 'main',
    ),
    'corridor_lifeline/sqlite_backup.py': (
        'backup_database', 'restore_database', 'verify_database',
    ),
    'corridor_lifeline/pilot_backup_drill.py': (
        'run_backup_restore_drill', 'main',
    ),
    'corridor_lifeline/pilot_backup_verification.py': (
        'PilotBackupVerificationStore.register_backup',
        'PilotBackupVerificationStore.record_restore_test',
        'PilotBackupVerificationStore.check_freshness',
    ),
    'corridor_lifeline/pilot_diagnostics.py': (
        'build_diagnostics_snapshot', 'redact_diagnostics',
    ),
    'corridor_lifeline/pilot_support_access.py': (
        'SupportAccessStore.request_grant',
        'SupportAccessStore.approve_grant',
        'SupportAccessStore.revoke_grant',
        'SupportAccessStore.get_grant',
        'SupportAccessStore.list_grants',
        'SupportAccessStore.require_active_grant',
    ),
    'corridor_lifeline/alerts.py': ('draft',),
    'scripts/atlasiq': (
        'build_parser', 'cmd_health', 'cmd_doctor', 'cmd_login', 'cmd_logout',
        'cmd_sites', 'cmd_runway', 'cmd_readings_list', 'cmd_readings_add',
        'cmd_import', 'cmd_export', 'cmd_audit',
    ),
    'scripts/seed_demo_tenant.py': (
        'synthetic_demo_readings', 'seed_demo_tenant', 'reset_demo_tenant', 'main',
    ),
    'scripts/ops_check.py': ('build_report', 'main'),
    'scripts/load_check.py': ('run_load_check', 'main'),
}

CLI_PINS = {
    'corridor_lifeline/pilot_admin.py': (
        'create-tenant', 'create-user', 'reset-password', 'change-password',
        'disable-user', 'enable-user',
    ),
    'corridor_lifeline/pilot_tenant_provisioning.py': (
        'provision-tenant', 'disable-tenant', 'enable-tenant', '--dry-run',
    ),
    'corridor_lifeline/pilot_backup.py': (
        'backup', 'restore', '--data-dir', '--backup-dir', '--target-dir',
    ),
    'scripts/seed_demo_tenant.py': (
        'seed', 'reset', '--password-stdin',
        'SYNTHETIC DEMO ONLY - not real customer/operational data',
    ),
    'scripts/atlasiq': (
        'doctor', 'health', 'login', 'logout', 'sites', 'runway', 'readings',
        'import', 'export', 'audit', '--json', '--dry-run', '--password-stdin',
    ),
    'scripts/load_check.py': ('--concurrency', '--rounds', '--timeout'),
    'scripts/ops_check.py': ('--data-dir', '--limit'),
}

REQUIRED_HEADING_PHRASES = (
    'Create tenant',
    'Register / verify',
    'Invite',
    'Load data / upload',
    'Verify runway',
    'Demo tenant seed / reset',
    'Backup / restore',
    'Support / rollback',
    'Founder gates',
    'Gaps that are not capabilities',
    'Route evidence table',
    'Module, CLI, and symbol evidence',
    'A633 refreshed current operator runbook',
)

A633_SECTION_HEADING = '## 16. A633 refreshed current operator runbook'

# A633 current backend modules that must exist, contain the named symbols and
# be named in the refreshed runbook. Missing module/function fails the test.
A633_MODULES = {
    'corridor_lifeline/pilot_closure_admin.py': (
        'main', 'cmd_ingest', 'cmd_list_open', 'cmd_predict',
        'cmd_record_prediction', 'cmd_calibration',
    ),
    'corridor_lifeline/closure_ml.py': (
        'ClosureDurationPredictor', 'ClosureLogger', 'EARLY_ESTIMATE_LABEL',
        'GROUPS',
    ),
    'corridor_lifeline/pilot_workflow_admin.py': (
        'main', '_build_parser',
    ),
    'corridor_lifeline/pilot_workflow.py': (
        'PilotWorkflowStore', 'PilotWorkflowStore.open_case',
        'PilotWorkflowStore.record_brief',
        'PilotWorkflowStore.request_approval',
        'PilotWorkflowStore.grant_approver',
        'PilotWorkflowStore.approve',
        'PilotWorkflowStore.reject',
        'PilotWorkflowStore.snooze_approval',
        'PilotWorkflowStore.list_cases',
        'PilotWorkflowStore.list_approvals',
        'PilotWorkflowStore.list_timeline',
    ),
    'corridor_lifeline/pilot_closure_workflow_bridge.py': (
        'BridgeError', 'ClosureWorkflowBridge',
        'ClosureWorkflowBridge.sync_case', 'PilotClosureWorkflowBridge',
        'sync_closure_case', 'REOPENED_CLOSURE_POLICY',
    ),
}

A633_MODULE_TESTS = (
    'tests/test_pilot_closure_admin.py',
    'tests/test_pilot_workflow_admin.py',
    'tests/test_pilot_closure_workflow_bridge.py',
)

# Only real subcommands/options/JSON keys verified in the named source files.
A633_CLI_PINS = {
    'corridor_lifeline/pilot_closure_admin.py': (
        'ingest', 'list-open', 'predict', 'record-prediction',
        'calibration', '--db', '--source', '--observed-at', '--snapshot',
        '--cause', '--elapsed-days', '--runway-hours', '--event-id',
        '--issued-at',
    ),
    'corridor_lifeline/pilot_workflow_admin.py': (
        'list-cases', 'show-timeline', 'list-pending-approvals',
        'list-packs', 'approve', 'reject', 'snooze', 'list-outbox',
        '--db', '--tenant', '--approval-id', '--case-id', '--gate',
        '--limit', '--offset', '--kind', '--status', '--site-id',
        '--approver', '--reason', '--stale-override-reason', '--actor',
        'network_used', 'sending_performed', 'external_calls', 'dry_run',
        'synthetic_only', 'not_yet_ready_for_pilots',
    ),
}

A634_SECTION_HEADING = '### 16.4 Workflow operator CLI'
A634_CLI_PINS = {
    'corridor_lifeline/pilot_workflow_admin.py': (
        'open-case', 'request-approval', 'grant-approver',
        '--site-id', '--site-label', '--corridor-label', '--actor',
        '--signal-ref', '--signal-fingerprint', '--severity',
        '--signal-observed-at', '--reading-at', '--case-id', '--at',
        '--requested-by', '--amount-cents', '--currency', '--payload',
        '--payload-json', '--approver-user-id', '--expires-in-minutes',
        '--approval-id', '--user-id', '--limit-cents',
        '--escalation-order', '--active', '--revoke',
    ),
}
A634_STALE_GAP_PHRASES = (
    'Case creation / approval request are module APIs, not CLI commands',
    'there is no CLI `open-case`',
    '`open-case`, `request-approval`, `grant-approver` or `create-pack` subcommand',
)


def read(path):
    return (ROOT / path).read_text(encoding='utf-8')


def flat(text):
    text = re.sub(r'(?m)^\s*>\s?', '', text)
    return re.sub(r'\s+', ' ', text).strip()


def symbol_exists(path, dotted):
    """True when dotted class/method/function/constant exists in module AST."""
    source = read(path)
    tree = ast.parse(source, filename=path)
    parts = dotted.split('.')
    body = tree.body
    if len(parts) == 1:
        name = parts[0]
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)) and node.name == name:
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
    cls_name, method_name = parts[0], parts[1]
    classes = [n for n in body
               if isinstance(n, ast.ClassDef) and n.name == cls_name]
    if len(classes) != 1:
        return False
    return any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
               and n.name == method_name for n in classes[0].body)


class PilotOnboardingChecklistTests(unittest.TestCase):
    def setUp(self):
        self.doc = read(DOC_REL)
        self.flat_doc = flat(self.doc)

    def test_document_exists_with_required_sections_and_honest_framing(self):
        self.assertTrue(DOC_PATH.is_file())
        self.assertGreater(len(self.doc.splitlines()), 150)
        headings = re.findall(r'^## .+$', self.doc, re.M)
        self.assertGreaterEqual(len(headings), len(REQUIRED_HEADING_PHRASES))
        for phrase in REQUIRED_HEADING_PHRASES:
            self.assertTrue(
                any(phrase.lower() in heading.lower() for heading in headings),
                'missing checklist heading: ' + phrase)
        self.assertIn('A441', self.doc)
        # Honest prototype/synthetic baseline and explicit non-readiness verdict.
        for phrase in (
                'NOT YET READY FOR PILOTS',
                'solo, working **prototype**',
                'synthetic/local demo data',
                'no customers, no pilots, no revenue',
                'PAUSED since 2026-12-21',
                '02:08 AWST',
                'nothing here is a deployment, compliance, security or legal sign-off',
                'Do not invent prices, customers, licences or endorsements',
        ):
            self.assertIn(flat(phrase), self.flat_doc)
        # No unsupported release/compliance/customer claims in the document.
        for forbidden in (
                'production-ready',
                'gdpr compliant',
                'guaranteed savings',
                'certified compliant',
                'real customers',
        ):
            self.assertNotIn(forbidden, self.doc.lower())

    def test_every_referenced_repo_file_exists_and_links_resolve(self):
        paths = set()
        for match in PATH_REF.finditer(self.doc):
            token = match.group(0).rstrip('.,;:)')
            paths.add(token)
        self.assertGreaterEqual(len(paths), 25, sorted(paths))
        for rel in sorted(paths):
            with self.subTest(reference=rel):
                self.assertTrue((ROOT / rel).is_file(), 'missing referenced file: ' + rel)
        for required in (
                'corridor_lifeline/mining_server.py',
                'corridor_lifeline/tenant_auth.py',
                'corridor_lifeline/pilot_admin.py',
                'corridor_lifeline/pilot_invitations.py',
                'corridor_lifeline/pilot_backup.py',
                'corridor_lifeline/pilot_backup_drill.py',
                'corridor_lifeline/pilot_diagnostics.py',
                'corridor_lifeline/pilot_support_access.py',
                'scripts/atlasiq',
                'scripts/seed_demo_tenant.py',
                'scripts/ops_check.py',
                'scripts/load_check.py',
                'docs/agent-team/founder-gates.md',
                'docs/agent-team/fly-pilot-runbook.md',
                'docs/agent-team/pilot-incident-rollback-drill.md',
                'deploy/fly/fly.toml',
                'deploy/fly/Dockerfile',
        ):
            self.assertIn(required, paths)
        links = README_LIKE_LINK.findall(self.doc)
        self.assertGreaterEqual(len(links), 5)
        for target in links:
            with self.subTest(link=target):
                self.assertFalse(target.startswith(('http://', 'https://')))
                clean = target.split('#', 1)[0]
                self.assertTrue(clean)
                self.assertTrue((DOC_PATH.parent / clean).resolve().is_file(),
                                'unresolved relative link: ' + target)
        # The older checklist is mentioned as unchanged reference, never edited here.
        self.assertIn('docs/pilot-onboarding-backend-checklist.md', self.doc)
        self.assertIn('is left unchanged', self.flat_doc)

    def test_pinned_symbols_exist_in_real_sources_and_are_in_document(self):
        checked = 0
        for rel, symbols in PINNED_SYMBOLS.items():
            with self.subTest(path=rel):
                self.assertTrue((ROOT / rel).is_file(), rel)
            for symbol in symbols:
                with self.subTest(path=rel, symbol=symbol):
                    self.assertTrue(symbol_exists(rel, symbol),
                                    'symbol missing from source: %s -> %s' % (rel, symbol))
                    self.assertIn(symbol, self.doc,
                                  'symbol missing from checklist: ' + symbol)
                    checked += 1
        self.assertGreaterEqual(checked, 70)

    def test_route_table_matches_real_routes_and_marks_auth_routes_as_gaps(self):
        mining = read('corridor_lifeline/mining_server.py')
        auth = read('corridor_lifeline/tenant_auth.py')
        expected = {(method, route): (source, kind)
                    for method, route, source, kind in ROUTES}
        expected_routes = {route for _method, route, _source, _kind in ROUTES}
        # Parse the Markdown route table rows keyed by method + route.
        rows = {}
        row_re = re.compile(
            r'^\| (GET|POST|DELETE|PUT) \| `(/api/[^`]+)` \| (.*?) \| (.*?) \|$')
        for line in self.doc.splitlines():
            match = row_re.match(line)
            if match:
                method, route, source_cell, status_cell = match.groups()
                key = (method, route)
                self.assertNotIn(key, rows, 'duplicate route row: %s %s' % key)
                rows[key] = (source_cell, status_cell)
        self.assertEqual(set(rows), set(expected), sorted(rows))
        # Every route-like token in prose also belongs to the pinned inventory.
        tokens = set()
        for match in re.finditer(r'/api/[A-Za-z0-9_./{}-]+', self.doc):
            tokens.add(match.group(0).rstrip('.,;:)'))
        self.assertEqual(tokens, expected_routes, sorted(tokens - expected_routes))
        for (method, route), (source, kind) in expected.items():
            with self.subTest(method=method, route=route):
                table_source, table_status = rows[(method, route)]
                self.assertIn(source, table_source)
                if kind == 'wired':
                    self.assertIn(route, mining, 'wired route missing in mining_server: ' + route)
                    self.assertIn('WIRED', table_status)
                else:
                    self.assertEqual(source, 'corridor_lifeline/tenant_auth.py')
                    self.assertIn(route, auth, 'auth route missing in tenant_auth: ' + route)
                    self.assertNotIn(route, mining,
                                     'gap auth route unexpectedly present in mining_server: ' + route)
                    self.assertIn('GAP', table_status)
                    self.assertIn('not served by mining_server', table_status)
                    self.assertIn('AUTH_ROUTES', table_source)

    def test_cli_and_script_commands_are_real_and_no_smtp_sender_exists(self):
        for rel, tokens in CLI_PINS.items():
            source = read(rel)
            with self.subTest(path=rel):
                for token in tokens:
                    self.assertIn(token, source,
                                  'command/option missing from source %s: %s' % (rel, token))
                    self.assertIn(token, self.doc,
                                  'command/option missing from checklist: ' + token)
        # Runtime code/scripts contain no SMTP client or outbound sender.
        scanned = []
        for folder in ('corridor_lifeline', 'scripts'):
            for path in sorted((ROOT / folder).iterdir()):
                if path.is_file() and (path.suffix == '.py' or path.name == 'atlasiq'):
                    text = path.read_text(encoding='utf-8')
                    scanned.append(str(path.relative_to(ROOT)))
                    for forbidden in ('import smtplib', 'from smtplib', 'smtplib.'):
                        self.assertNotIn(forbidden, text,
                                         'unexpected SMTP sender in ' + path.name)
        self.assertIn('corridor_lifeline/tenant_auth.py', scanned)
        self.assertIn('corridor_lifeline/alerts.py', scanned)
        self.assertIn('scripts/seed_demo_tenant.py', scanned)
        self.assertIn('raise NotImplementedError', read('corridor_lifeline/tenant_auth.py'))
        # The Fly runbook records the SMTP honesty boundary and founder evidence.
        fly = read('docs/agent-team/fly-pilot-runbook.md')
        self.assertIn('no SMTP client or outbound email sender', fly)
        self.assertIn('SMTP_*', self.doc)
        gates = read('docs/agent-team/founder-gates.md')
        for gate_phrase in ('Fly.io', 'DNS/TLS', 'Pricing', 'PAUSED since 2026-12-21 02:08 AWST'):
            self.assertIn(gate_phrase, gates)
        start = self.doc.index('## 9. Founder gates')
        end = self.doc.index('## 10. Gaps that are not capabilities')
        section = self.doc[start:end]
        for gate_phrase in ('Fly.io', 'DNS', 'SMTP', 'Pricing', 'Jaydeane-only'):
            self.assertIn(gate_phrase, section)
        for row in ('Fly.io deployment', 'DNS / TLS', 'SMTP / email sending',
                    'Pricing / commercial terms'):
            self.assertIn(row, section)

    def test_gaps_are_marked_and_synthetic_addresses_only(self):
        for gap_id in ('GAP-1', 'GAP-2', 'GAP-3', 'GAP-4', 'GAP-5',
                       'GAP-6', 'GAP-7', 'GAP-8'):
            self.assertIn(gap_id, self.doc)
        self.assertIn('STANDALONE', self.doc)
        self.assertIn('not wired', self.doc)
        self.assertIn('no smtp client or outbound email sender', self.flat_doc.lower())
        emails = re.findall(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', self.doc)
        self.assertGreaterEqual(len(emails), 1)
        for address in emails:
            self.assertTrue(address.endswith('.invalid'),
                            'non-synthetic email-like address in checklist: ' + address)
        self.assertIn('synthetic-pilot@example.invalid', emails)
        # Fences must be balanced/present for the example commands.
        self.assertEqual(self.doc.count('```') % 2, 0)
        self.assertGreaterEqual(self.doc.count('```'), 8)

    def test_a633_refreshed_runbook_pins_real_modules_symbols_and_commands(self):
        self.assertIn(A633_SECTION_HEADING, self.doc)
        section = self.doc.split(A633_SECTION_HEADING, 1)[1]
        self.assertNotIn('/api/', section,
                         'A633 section must not add frozen route tokens')
        checked = 0
        for rel, symbols in A633_MODULES.items():
            with self.subTest(module=rel):
                self.assertTrue((ROOT / rel).is_file(),
                                'missing A633 module: ' + rel)
                self.assertIn(rel, section)
            for symbol in symbols:
                with self.subTest(module=rel, symbol=symbol):
                    self.assertTrue(symbol_exists(rel, symbol),
                                    'missing A633 symbol: %s -> %s' % (rel, symbol))
                    self.assertIn(symbol, section)
                    checked += 1
        self.assertGreaterEqual(checked, 20)
        for rel in A633_MODULE_TESTS:
            with self.subTest(test=rel):
                self.assertTrue((ROOT / rel).is_file(), rel)
                self.assertIn(rel, section)
        for rel, tokens in A633_CLI_PINS.items():
            source = read(rel)
            for token in tokens:
                with self.subTest(path=rel, token=token):
                    self.assertIn(token, source,
                                  'missing CLI token in source %s: %s' % (rel, token))
                    self.assertIn(token, section,
                                  'missing CLI token in A633 runbook: ' + token)
        # The A628 workflow CLI defines --db/--tenant on its subcommands (not
        # the root parser), so the runbook must put the subcommand first.
        self.assertNotRegex(section, r'pilot_workflow_admin\s+--')
        for command in ('list-cases', 'show-timeline', 'list-pending-approvals',
                        'list-packs', 'approve', 'reject', 'snooze',
                        'list-outbox'):
            self.assertRegex(
                section,
                r'pilot_workflow_admin\s+' + re.escape(command) + r'\s+\\\s*\n\s*--db')
        for rel in A633_MODULES:
            source = read(rel)
            for forbidden in ('import smtplib', 'from smtplib', 'smtplib.'):
                self.assertNotIn(forbidden, source,
                                 'unexpected SMTP sender in ' + rel)

    def test_a633_runbook_covers_workflow_gates_labels_and_safety(self):
        self.assertIn(A633_SECTION_HEADING, self.doc)
        section = self.doc.split(A633_SECTION_HEADING, 1)[1]
        text = flat(section)
        lower = text.lower()
        for phrase in (
                'A633',
                'NOT YET READY FOR PILOTS',
                'synthetic',
                'create-tenant', 'create-user',
                'readings add', 'runway synthetic-site-a --json',
                'pilot_closure_admin', 'ingest', 'list-open', 'predict',
                'record-prediction', 'calibration',
                'early_estimate_not_calibrated', 'calibrated: false',
                'pilot_workflow_admin', 'list-pending-approvals',
                'approve', 'reject', 'snooze', 'list-outbox',
                'pilot_closure_workflow_bridge', 'ClosureWorkflowBridge',
                'sync_case', 'awaiting_approval', 'pending',
                'auto_approval: false', 'human_approval_required: true',
                'never auto-approves', 'no live polling', 'no network',
                'no scheduler', 'local snapshot JSON',
                'ops_check.py', 'scripts/atlasiq audit',
                'scripts/atlasiq doctor', 'scripts/atlasiq health',
                'show-timeline', 'calibration',
                'section 7', 'pilot_backup.py', 'encrypted: false',
                'disable-user', 'pilot-incident-rollback-drill.md',
                'pilot-data-lifecycle-offboarding.md',
                'founder-gates.md',
                'Fly token', 'DNS', 'TLS', 'secrets',
                'Pricing', 'Codex', 'live polling', 'Jaydeane',
                'PAUSED since Jaydeane 2026-12-21 02:08 AWST',
                'HARD PAUSED — NOT APPROVED — NOT SENT',
                'Do not invent prices, customers, licences or endorsements',
        ):
            self.assertIn(phrase.lower(), lower, 'missing A633 phrase: ' + phrase)
        # The refreshed section is local/synthetic only and makes no live
        # hosted, sending, compliance or accuracy claim.
        for forbidden in (
                'production-ready', 'gdpr compliant', 'guaranteed savings',
                'certified compliant', 'real customers', 'live customers',
                'paying customers', 'trusted by', 'used by over',
                'no downtime',
        ):
            self.assertNotIn(forbidden, lower, 'unsafe A633 claim: ' + forbidden)

    def test_a636_section_16_4_pins_a634_cli_and_removes_stale_gap(self):
        start = self.doc.index(A634_SECTION_HEADING)
        end = self.doc.index('### 16.5 ', start)
        section = self.doc[start:end]
        self.assertIn('A634 CLI completeness', section)
        for rel, tokens in A634_CLI_PINS.items():
            source = read(rel)
            for token in tokens:
                with self.subTest(path=rel, token=token):
                    self.assertIn(token, source,
                                  'A634 CLI token missing from source: ' + token)
                    self.assertIn(token, section,
                                  'A634 CLI token missing from section 16.4: ' + token)
        for command in ('open-case', 'request-approval', 'grant-approver'):
            self.assertIn("'" + command + "'", read(
                'corridor_lifeline/pilot_workflow_admin.py'))
            self.assertRegex(
                section,
                r'pilot_workflow_admin\s+' + re.escape(command) +
                r'\s+\\\s*\n\s*--db')
        self.assertNotRegex(section, r'pilot_workflow_admin\s+--')
        for stale in A634_STALE_GAP_PHRASES:
            with self.subTest(stale=stale):
                self.assertNotIn(stale, self.doc)
        self.assertNotIn('module APIs, not CLI commands', section.lower())
        text = flat(section).lower()
        for phrase in (
                'a634',
                'local operator cli over that private sqlite database only',
                'operator-supplied private workflow sqlite path',
                'fixed secret-free json errors',
                'no auth layer, http server/route, scheduler or live polling',
                'no network, email/sms sending',
                'without db mutation on rejected input',
                'tenant-scoped',
                'foreign tenant cannot list or show another tenant',
                'grant-approver',
                'human operator',
                'never auto-approves',
                'even when a grant exists',
                'only an explicit human `approve` records an approval',
                'pending request is not an approval',
                'permit-pack creation (`create-pack`) remains a module api',
                'not yet ready for pilots',
        ):
            self.assertIn(phrase, text, 'missing A636 phrase: ' + phrase)
        # Stale no-CLI claims must be absent and founder gates untouched.
        self.assertIn('PAUSED since Jaydeane 2026-12-21 02:08 AWST', self.doc)
        self.assertIn('HARD PAUSED — NOT APPROVED — NOT SENT', self.doc)
        self.assertIn('NOT YET READY FOR PILOTS', self.doc)


if __name__ == '__main__':
    unittest.main()
