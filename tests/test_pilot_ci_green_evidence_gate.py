"""A584 controlled-demo-checks workflow contract gate.

Static, offline, stdlib-only proof of the exact ``atlas-demo-checks`` workflow
contract on the current tree: triggers, read-only permissions, main-preserving
concurrency, verify job timeout/env, ordered setup/run steps and commands,
referenced artifacts, no secret echo, no weakening/skip/continue-on-error, and
no empty-commit/workflow-dispatch rerun tricks. No workflow edits are required
when this gate passes; it does not itself run CI or claim CI green.
**NOT YET READY FOR PILOTS** retained.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / '.github' / 'workflows' / 'atlas-demo.yml'

EXPECTED_STEPS = [
    {'uses': 'actions/checkout@v4'},
    {'uses': 'actions/setup-python@v5',
     'with': {"python-version": "'3.12'"}},
    {'uses': 'actions/setup-node@v4',
     'with': {"node-version": "'24'"}},
    {'name': 'Install pinned platform environment',
     'run': 'python -m pip install -r requirements-platform.lock'},
    {'name': 'Dependency vulnerability scan (OSV, no credentials)',
     'run': 'python scripts/check_dependency_vulnerabilities.py --lock '
            'requirements-platform.lock'},
    {'name': 'Behavioral regression suite',
     'run': 'python -m unittest discover -s tests -v'},
    {'name': 'Python compilation',
     'run': 'python -m compileall -q corridor_lifeline'},
    {'name': 'Browser script syntax',
     'run': '\n'.join((
         'node --check corridor_lifeline/dashboard_assets/mining.js',
         'node --check corridor_lifeline/dashboard_assets/live-agents.js',
         'node --check corridor_lifeline/dashboard_assets/workspace.js',
         'node --check corridor_lifeline/dashboard_assets/planning.js',
         'node --check corridor_lifeline/dashboard_assets/formatters.js',
         'node --check corridor_lifeline/dashboard_assets/mining-map.mjs',
     ))},
    {'name': 'Frontend behavior regressions',
     'run': 'node --test tests/frontend-*.test.cjs'},
    {'name': 'Install pinned native office frontend',
     'working-directory': 'integrations/claude-office',
     'run': 'npm ci --ignore-scripts --no-audit --no-fund'},
    {'name': 'Native office behavior and build',
     'working-directory': 'integrations/claude-office',
     'run': 'npm test\nnpm run build'},
    {'name': 'Typed API contract drift',
     'run': 'PYTHONPATH=. python scripts/export_openapi.py --check'},
    {'name': 'Offline corridor regression',
     'run': 'python -m corridor_lifeline demo --out "$RUNNER_TEMP/corridor-demo"'},
]


def _workflow_text():
    return WORKFLOW.read_text(encoding='utf-8')


def _non_comment_lines(text):
    result = []
    for line in text.splitlines():
        if line.lstrip().startswith('#'):
            continue
        if line.strip():
            result.append(line)
    return result


def _parse_steps(text):
    lines = text.splitlines()
    start = next(
        index for index, line in enumerate(lines)
        if line.strip() == 'steps:')
    steps = []
    current = None
    index = start + 1
    while index < len(lines):
        line = lines[index]
        if not line.strip() or line.lstrip().startswith('#'):
            index += 1
            continue
        if line.startswith('      - '):
            current = {}
            steps.append(current)
            key, _sep, value = line[8:].strip().partition(':')
            current[key.strip()] = value.strip()
            index += 1
            continue
        if current is None:
            index += 1
            continue
        if line.startswith('        '):
            content = line[8:]
            if content.startswith('          '):
                index += 1
                continue
            key, sep, value = content.strip().partition(':')
            if not sep:
                index += 1
                continue
            key, value = key.strip(), value.strip()
            if key == 'run' and value in ('|', '|-', '>', '>-'):
                block = []
                index += 1
                while index < len(lines):
                    following = lines[index]
                    if not following.strip() or following.lstrip().startswith('#'):
                        index += 1
                        continue
                    if following.startswith('          '):
                        block.append(following.strip())
                        index += 1
                    else:
                        break
                current['run'] = '\n'.join(block)
                continue
            if key == 'with':
                nested = {}
                index += 1
                while index < len(lines):
                    following = lines[index]
                    if not following.strip() or following.lstrip().startswith('#'):
                        index += 1
                        continue
                    if following.startswith('          '):
                        inner_key, _inner_sep, inner_value = (
                            following.strip().partition(':'))
                        nested[inner_key.strip()] = inner_value.strip()
                        index += 1
                    else:
                        break
                current['with'] = nested
                continue
            current[key] = value
            index += 1
            continue
        break
    return steps


class PilotCIGreenEvidenceGateTests(unittest.TestCase):
    def test_workflow_triggers_permissions_concurrency_and_job_contract(self):
        text = _workflow_text()
        lines = _non_comment_lines(text)
        self.assertEqual(lines[0], 'name: AtlasIQ controlled demo checks')
        on_start = lines.index('on:')
        permissions_start = lines.index('permissions:')
        self.assertEqual(
            lines[on_start:permissions_start],
            ['on:', '  push:', '  pull_request:'])
        self.assertEqual(
            lines[permissions_start:permissions_start + 2],
            ['permissions:', '  contents: read'])
        self.assertIn(
            'concurrency:\n'
            '  group: atlas-demo-checks-${{ github.ref }}\n'
            '  cancel-in-progress: ${{ github.ref != \'refs/heads/main\' }}',
            '\n'.join(lines))
        self.assertIn('jobs:\n  verify:\n    runs-on: ubuntu-latest', '\n'.join(lines))
        self.assertIn('    timeout-minutes: 20', lines)
        self.assertIn('    env:', lines)
        self.assertIn("      OPENAI_API_KEY: ''", lines)
        self.assertIn("      OPENAI_MODEL: ''", lines)
        # Triggers have no path/branch filters that could skip verification;
        # no alternate or manual trigger can replace a real push/PR run.
        for forbidden in (
                'workflow_dispatch:', 'repository_dispatch:', 'schedule:',
                'pull_request_target:', '  paths:', '  paths-ignore:',
                '  branches:', '  branches-ignore:'):
            self.assertNotIn(forbidden, text)
        # Permissions are read-only only; no write scopes or write-all.
        self.assertNotIn('write-all', text)
        self.assertIsNone(re.search(r'permissions:.*write', text))

    def test_workflow_steps_are_exact_ordered_and_not_weakened(self):
        text = _workflow_text()
        steps = _parse_steps(text)
        self.assertEqual(len(steps), len(EXPECTED_STEPS), steps)
        self.assertEqual(steps, EXPECTED_STEPS)
        # Exact ordered step-name/uses list with no extra/duplicate step.
        names = [step.get('name', step.get('uses')) for step in steps]
        self.assertEqual(names, [
            'actions/checkout@v4',
            'actions/setup-python@v5',
            'actions/setup-node@v4',
            'Install pinned platform environment',
            'Dependency vulnerability scan (OSV, no credentials)',
            'Behavioral regression suite',
            'Python compilation',
            'Browser script syntax',
            'Frontend behavior regressions',
            'Install pinned native office frontend',
            'Native office behavior and build',
            'Typed API contract drift',
            'Offline corridor regression',
        ])
        # No weakening, skipping, error masking, secret exposure or rerun trick
        # anywhere in the workflow (comments included for safety).
        forbidden_patterns = (
            r'continue-on-error', r'\|\|\s*true', r';\s*true\b',
            r'\bset\s+\+e\b', r'\bexit\s+0\b', r'\bif:\s*(?:false|\$\{\{\s*false)',
            r'secrets\.', r'\$\{\{\s*secrets', r'\bprintenv\b',
            r'\becho\s+\$', r'\benv\s*\|', r'\bgit\s+commit\b',
            r'\bgit\s+push\b', r'\bgit\s+tag\b', r'--allow-empty',
            r'\bgh\s+workflow\b', r'\bgh\s+run\b', r'\bcurl\b', r'\bwget\b',
            r'\bnc\s', r'\bcurl\s', r'\bworkflow_dispatch\b',
            r'\brepository_dispatch\b', r'\bpull_request_target\b',
            r'\bschedule:\s*(?:cron|\*)', r'\bpaths-ignore\b',
            r'^\s*if:', r'^\s*shell:',
        )
        for pattern in forbidden_patterns:
            with self.subTest(forbidden=pattern):
                self.assertIsNone(
                    re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE),
                    f'workflow contains forbidden pattern {pattern}')
        # Job env values must stay empty (no hard-coded secret/provider value).
        self.assertNotRegex(text, r"OPENAI_API_KEY:\s*['\"]?[^\s'\"]")
        self.assertNotRegex(text, r"OPENAI_MODEL:\s*['\"]?[^\s'\"]")
        # No step run command echoes environment/secret-like values and every
        # expected command is present exactly once in order.
        positions = []
        for step in EXPECTED_STEPS:
            marker = (step.get('name') or step.get('uses'))
            if step.get('run'):
                snippet = step['run'].splitlines()[0]
                positions.append(text.index(snippet))
                self.assertEqual(text.count(snippet), 1, snippet)
            else:
                snippet = 'uses: ' + step['uses']
                positions.append(text.index(snippet))
                self.assertEqual(text.count(snippet), 1, snippet)
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(text.count('      - '), len(EXPECTED_STEPS))

    def test_referenced_artifacts_exist_and_no_runtime_secret_echo(self):
        text = _workflow_text()
        required_paths = [
            'requirements-platform.lock',
            'scripts/check_dependency_vulnerabilities.py',
            'scripts/export_openapi.py',
            'corridor_lifeline',
            'corridor_lifeline/__main__.py',
            'corridor_lifeline/dashboard_assets/mining.js',
            'corridor_lifeline/dashboard_assets/live-agents.js',
            'corridor_lifeline/dashboard_assets/workspace.js',
            'corridor_lifeline/dashboard_assets/planning.js',
            'corridor_lifeline/dashboard_assets/formatters.js',
            'corridor_lifeline/dashboard_assets/mining-map.mjs',
            'tests',
            'integrations/claude-office/package.json',
            'integrations/claude-office/package-lock.json',
        ]
        for relative in required_paths:
            with self.subTest(path=relative):
                self.assertTrue(
                    (ROOT / relative).exists(), f'missing {relative}')
        self.assertTrue(list((ROOT / 'tests').glob('frontend-*.test.cjs')))
        lock_text = (ROOT / 'requirements-platform.lock').read_text(
            encoding='utf-8')
        pins = [line.strip() for line in lock_text.splitlines()
                if line.strip() and not line.lstrip().startswith('#')]
        self.assertGreaterEqual(len(pins), 19)
        self.assertTrue(all('==' in pin for pin in pins))
        # Workflow has no runtime secret/credential echo or token-looking value.
        self.assertNotIn('secrets', text.lower().replace(
            'no credentials', ''))
        self.assertIsNone(re.search(
            r'(?i)(?:\b(?:password|passwd|secret|token|api[_-]?key|bearer)'
            r'\s*[:=]\s*\S+)', text))
        # No email/PII/customer-looking literals in workflow.
        self.assertIsNone(re.search(
            r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', text))


if __name__ == '__main__':
    unittest.main()
