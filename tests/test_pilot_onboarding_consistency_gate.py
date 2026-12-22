"""A564: pilot onboarding packet consistency gate refresh.

Read-only assertions on actual repository docs: the merged onboarding backend
checklist, buyer packet readiness, operator/agent summary contract docs and
founder-gate authority. Proves agreement on synthetic/modelled labels,
NOT YET READY FOR PILOTS status, founder gates (deployment/DNS/secrets/Fly
token, pricing, Codex frontend), outreach PAUSED since 2026-12-21 02:08 AWST,
and no invented customers/prices/licences. Known stale/historical mismatches
are pinned honestly for DONE reporting; this lane edits no docs except its own
claim/DONE comms and board row. **NOT YET READY FOR PILOTS** retained.
"""
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECKLIST = ROOT / 'docs/agent-team/pilot-onboarding-backend-checklist.md'
BUYER = ROOT / 'docs/agent-team/buyer-packet-readiness.md'
P0_GAPS = ROOT / 'docs/agent-team/pilot-contract-p0-gaps.md'
OPENAPI = ROOT / 'docs/api/pilot-openapi.json'
FOUNDER = ROOT / 'docs/agent-team/founder-gates.md'
API_MAP = ROOT / 'docs/agent-team/api-contract-evidence.md'
WIRING = ROOT / 'docs/pilot-api-wiring.md'
OLDER_CHECKLIST = ROOT / 'docs/pilot-onboarding-backend-checklist.md'
PAUSE_DATE = '2026-12-21 02:08 AWST'

# Known mismatches found by the read-only audit; docs are intentionally not
# edited by A564 (report them in AGENT-COMMS DONE instead).
EXPECTED_DOC_MISMATCHES = (
    'checklist:stale_29_registered_routes_equal_29_openapi_operations',
    'api_contract_evidence:historical_15_paths_16_operations',
    'pilot_api_wiring:historical_15_paths_16_operations',
    'older_checklist:pre_a473_snapshot_missing_pause_and_summary_routes',
)


def read(path):
    return path.read_text(encoding='utf-8')


def normalized(path):
    return re.sub(r'\s+', ' ', read(path)).lower()


def has_any(text, options):
    return any(option in text for option in options)


class PilotOnboardingConsistencyGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = json.loads(read(OPENAPI))
        cls.checklist = normalized(CHECKLIST)
        cls.buyer = normalized(BUYER)
        cls.p0 = normalized(P0_GAPS)
        cls.founder = normalized(FOUNDER)
        cls.buyer_raw = read(BUYER)
        cls.checklist_raw = read(CHECKLIST)
        cls.openapi_operations = sum(
            1 for item in cls.spec['paths'].values()
            for method in item
            if method.lower() in ('get', 'post', 'put', 'patch', 'delete',
                                  'head', 'options'))

    def test_core_packet_docs_share_synthetic_modelled_status_and_honest_baseline(self):
        for name, text in (
                ('checklist', self.checklist),
                ('buyer-packet-readiness', self.buyer)):
            with self.subTest(doc=name):
                self.assertIn('not yet ready for pilots', text)
                self.assertIn('synthetic/local demo data', text)
                self.assertIn('synthetic', text)
                self.assertTrue(has_any(text, (
                    'not modelled', 'modelled labels', 'modelled_and_measured',
                    'modelled_labels')))
                self.assertTrue(has_any(text, ('no customers', 'no buyers',
                                               'no customer')))
                self.assertTrue(has_any(text, ('no pilots', 'no pilot',
                                               'no revenue')))
                self.assertIn('licen', text)
                self.assertIn('pric', text)
                self.assertIn('invent', text)
                self.assertIn('outreach', text)
                self.assertIn('paused', text)
                self.assertIn(PAUSE_DATE.lower(), text)
                self.assertIn('dns', text)
                self.assertIn('secret', text)
                self.assertIn('pric', text)
                self.assertIn('codex', text)

        # Both packet documents explicitly reject invented customers,
        # licences and prices rather than merely omitting the categories.
        self.assertIn('no invented customers/licences/prices', self.buyer)
        self.assertIn('no invented', self.checklist)
        self.assertIn('no customers, no', self.checklist)
        self.assertIn('no customers, pilots or revenue', self.buyer)

        # Founder-gate authority agrees on open status, pause and gate areas.
        self.assertIn('not yet ready for pilots', self.founder)
        self.assertIn(PAUSE_DATE.lower(), self.founder)
        self.assertIn('paused', self.founder)
        self.assertIn('synthetic', self.founder)
        self.assertIn('pricing', self.founder)
        self.assertIn('codex', self.founder)
        self.assertIn('deployment', self.founder)
        self.assertIn('dns', self.founder)
        self.assertIn('secret', self.founder)
        self.assertTrue(has_any(self.founder, (
            'fly token', 'fly api token', 'fly.io')))
        self.assertTrue(has_any(self.founder, ('no customers', 'zero customers')))
        self.assertIn('licen', self.founder)
        self.assertIn('invent', self.founder)

        # Contract audit retains synthetic/status/pause/no-invention wording.
        self.assertIn('not yet ready for pilots', self.p0)
        self.assertIn('synthetic', self.p0)
        self.assertIn(PAUSE_DATE.lower(), self.p0)
        self.assertIn('no invented customers/', self.p0)
        self.assertIn('licences/prices', self.p0)
        self.assertEqual(self.openapi_operations, 31)

    def test_summary_routes_and_labels_agree_across_checklist_buyer_p0_openapi(self):
        self.assertIn('cap-10', self.checklist)
        self.assertIn('pilot_agent_summary', self.checklist)
        self.assertIn('pilot_operator_summary', self.checklist)
        self.assertIn('agent-summary', self.checklist)
        self.assertIn('operator-summary', self.checklist)
        self.assertIn('31 implemented/documented operations', self.checklist)

        self.assertIn('cap-10', self.buyer)
        self.assertIn('all 31 operations', self.buyer)
        self.assertIn('pilot_agent_summary', self.buyer)
        self.assertIn('pilot_operator_summary', self.buyer)
        self.assertIn('/api/pilot/agents', self.buyer_raw)
        self.assertIn('/api/pilot/operator-summary', self.buyer_raw)
        self.assertIn('31 implemented/documented operations', self.buyer)

        self.assertIn('31 operations / 28 paths', self.p0)
        self.assertIn('get /api/pilot/agents', self.p0)
        self.assertIn('get /api/pilot/operator-summary', self.p0)
        self.assertIn('129 documented error responses across all 31 operations',
                      self.p0)

        expected_response_codes = {'200', '400', '401', '403', '404', '429', '503'}
        schema_names = {
            '/api/pilot/agents': 'AgentSummaryResponse',
            '/api/pilot/operator-summary': 'OperatorSummaryResponse',
        }
        for path, schema_name in schema_names.items():
            with self.subTest(path=path):
                item = self.spec['paths'][path]
                self.assertEqual(set(item), {'get'})
                operation = item['get']
                self.assertEqual(operation.get('security'),
                                 [{'cookieAuth': []}])
                self.assertEqual(set(operation['responses']),
                                 expected_response_codes)
                self.assertEqual(
                    operation['responses']['200']['content']
                    ['application/json']['schema'],
                    {'$ref': f'#/components/schemas/{schema_name}'})
                description = operation.get('description', '').lower()
                self.assertIn('authenticated tenant', description)
                self.assertTrue(has_any(description, (
                    'read-only', 'counts/status/labels', 'fixed section')))
                self.assertIn('no mutation', description)
                self.assertIn('network', description)
                self.assertIn('llm', description)
                self.assertIn('sending', description)
                self.assertIn('ignored', description)

                schema = self.spec['components']['schemas'][schema_name]
                properties = schema['properties']
                required = set(schema['required'])
                self.assertEqual(required, set(properties))
                for field in (
                        'synthetic_only', 'not_yet_ready_for_pilots',
                        'read_only', 'mutation_performed', 'network_used',
                        'llm_used', 'labels'):
                    self.assertIn(field, properties)
                    self.assertIn(field, required)
                    self.assertIsInstance(properties[field], dict)
                self.assertTrue(has_any(
                    ' '.join(properties),
                    ('modelled_and_measured_labels_preserved',
                     'modelled_labels_preserved')))
                if path == '/api/pilot/agents':
                    self.assertIn('modelled_and_measured_labels_preserved',
                                  properties)
                else:
                    self.assertIn('modelled_labels_preserved', properties)
                    self.assertIn('pilot_ready', properties)

    def test_founder_gates_and_outreach_pause_are_consistent_across_docs(self):
        for name, text in (
                ('checklist', self.checklist),
                ('buyer', self.buyer),
                ('founder-gates', self.founder)):
            with self.subTest(doc=name):
                self.assertIn(PAUSE_DATE.lower(), text)
                self.assertRegex(
                    text, r'outreach[^.]{0,120}(?:paused|pause)'
                          r'|(?:paused|pause)[^.]{0,120}outreach')
                self.assertIn('pricing', text)
                self.assertIn('codex', text)
                self.assertTrue(has_any(text, (
                    'fly token', 'fly api token', 'fly.io')))
                self.assertIn('deployment', text)
                self.assertIn('dns', text)
                self.assertIn('secret', text)
                self.assertIn('not yet ready for pilots', text)
                self.assertIn('g01', text)
                self.assertIn('g16', text)
                self.assertIn('remain open', text)

        # Buyer readiness explicitly carries the 4-item Jaydeane-only blocker
        # summary and the 0-candidate-row preparation-only boundary.
        self.assertIn('jaydeane-only blockers', self.buyer)
        self.assertIn('fly token secure-entry', self.buyer)
        self.assertIn('pricing and commercial terms', self.buyer)
        self.assertIn('codex frontend ui', self.buyer)
        self.assertIn('outreach hard paused', self.buyer)
        self.assertIn('0 candidate rows populated', self.buyer)
        self.assertIn('not approved — not sent', self.buyer)
        self.assertIn('licences or prices', self.checklist)
        self.assertIn('no invented customers, licences or prices', self.checklist)

    def test_known_stale_doc_mismatches_are_pinned_honestly(self):
        mismatches = []
        if ('29 registered wired routes equal the 29 openapi operations'
                in self.checklist):
            mismatches.append(
                'checklist:stale_29_registered_routes_equal_29_openapi_operations')
        api_map = normalized(API_MAP)
        if '15 paths / 16 operations' in api_map:
            mismatches.append(
                'api_contract_evidence:historical_15_paths_16_operations')
        wiring = normalized(WIRING)
        if '15 paths / 16 operations' in wiring:
            mismatches.append(
                'pilot_api_wiring:historical_15_paths_16_operations')
        older = normalized(OLDER_CHECKLIST)
        if (PAUSE_DATE.lower() not in older
                and 'operator-summary' not in older
                and 'agent-summary' not in older):
            mismatches.append(
                'older_checklist:pre_a473_snapshot_missing_pause_and_summary_routes')
        self.assertEqual(tuple(mismatches), EXPECTED_DOC_MISMATCHES)

        # Current OpenAPI truth that makes the stale references mismatches:
        self.assertEqual(self.openapi_operations, 31)
        self.assertEqual(len(self.spec['paths']), 28)
        self.assertIn('all 31 operations', self.buyer)
        self.assertIn('31 operations / 28 paths', self.p0)
        # Summary docs are present and honest; only stale historical counts /
        # older snapshot omissions are mismatches (reported in DONE).
        self.assertIn('/api/pilot/agents', self.buyer_raw)
        self.assertIn('/api/pilot/operator-summary', self.buyer_raw)


if __name__ == '__main__':
    unittest.main()
