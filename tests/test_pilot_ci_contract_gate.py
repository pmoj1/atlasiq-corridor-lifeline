"""A575 pilot controlled-demo-checks CI contract gate.

Diagnosed from read-only GitHub Actions run ``51161599178`` on head
``c1c4b977f396bd2d8a139873c6dfca25ebd04491`` (2026-12-23 04:26:48-04:39:52
AWST; reported 04:40 AWST): workflow step 7 ``Behavioral regression suite``
ran ``Ran 2622 tests in 753.391s`` and ``FAILED (errors=4, skipped=1)``. The
four exact local errors reproduce on the current tree in
``test_pilot_data_residency``, ``test_pilot_deletion_requests``,
``test_pilot_maintenance_jobs`` and ``test_pilot_notification_prefs``: each
expects its module-specific secret-free storage error for a directory placed
at the SQLite path, but A551's ``tenant_auth.prepare_private_sqlite`` change
raised a plain ``ValueError`` that those registries did not catch (they caught
``OSError``/``sqlite3.Error``). Older run ``51159269726`` on ``11866cc`` also
included the three pre-A554 contract-guard failures; those were stale-head
noise fixed by A554 ``eff0b36``, while the four A551 errors remained on
``c1c4b97`` and current origin. No workflow config bug is proven; the
controlled-demo-checks workflow steps/commands/order are gated unchanged below.

Fix in scope: ``tenant_auth.PrivateStoragePathError(ValueError, OSError)``
with the same fixed secret-free path messages, used by
``prepare_private_directory``/``prepare_private_sqlite`` so both the A551
``ValueError`` contract and existing ``OSError``-mapping storage registries
work. Synthetic local temp dirs/files only; no network, installs, secrets,
real customers or email/buyer contact. **NOT YET READY FOR PILOTS** retained.
"""
from pathlib import Path
import tempfile
import unittest

from corridor_lifeline import (
    pilot_data_residency as pdr,
    pilot_deletion_requests as pdel,
    pilot_maintenance_jobs as pmj,
    pilot_notification_prefs as pnp,
)
from corridor_lifeline.tenant_auth import (
    PrivateStoragePathError,
    prepare_private_directory,
    prepare_private_sqlite,
)

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / '.github' / 'workflows' / 'atlas-demo.yml'

EXPECTED_STEP_USES = (
    'actions/checkout@v4',
    'actions/setup-python@v5',
    'actions/setup-node@v4',
)
EXPECTED_STEPS = (
    ('Install pinned platform environment', None,
     ('python -m pip install -r requirements-platform.lock',)),
    ('Dependency vulnerability scan (OSV, no credentials)', None,
     ('python scripts/check_dependency_vulnerabilities.py --lock '
      'requirements-platform.lock',)),
    ('Behavioral regression suite', None,
     ('python -m unittest discover -s tests -v',)),
    ('Python compilation', None,
     ('python -m compileall -q corridor_lifeline',)),
    ('Browser script syntax', None, (
        'node --check corridor_lifeline/dashboard_assets/mining.js',
        'node --check corridor_lifeline/dashboard_assets/live-agents.js',
        'node --check corridor_lifeline/dashboard_assets/workspace.js',
        'node --check corridor_lifeline/dashboard_assets/planning.js',
        'node --check corridor_lifeline/dashboard_assets/formatters.js',
        'node --check corridor_lifeline/dashboard_assets/mining-map.mjs',
    )),
    ('Frontend behavior regressions', None,
     ('node --test tests/frontend-*.test.cjs',)),
    ('Install pinned native office frontend', 'integrations/claude-office',
     ('npm ci --ignore-scripts --no-audit --no-fund',)),
    ('Native office behavior and build', 'integrations/claude-office',
     ('npm test', 'npm run build')),
    ('Typed API contract drift', None,
     ('PYTHONPATH=. python scripts/export_openapi.py --check',)),
    ('Offline corridor regression', None,
     ('python -m corridor_lifeline demo --out "$RUNNER_TEMP/corridor-demo"',)),
)
EXPECTED_ARTIFACTS = (
    'requirements-platform.lock',
    'scripts/check_dependency_vulnerabilities.py',
    'scripts/export_openapi.py',
    'corridor_lifeline/dashboard_assets/mining.js',
    'corridor_lifeline/dashboard_assets/live-agents.js',
    'corridor_lifeline/dashboard_assets/workspace.js',
    'corridor_lifeline/dashboard_assets/planning.js',
    'corridor_lifeline/dashboard_assets/formatters.js',
    'corridor_lifeline/dashboard_assets/mining-map.mjs',
    'integrations/claude-office/package.json',
    'integrations/claude-office/package-lock.json',
)


def _parse_steps(text):
    """Minimal stdlib parser for the workflow ``steps:`` list."""
    steps_block = text.split('    steps:\n', 1)[1]
    steps = []
    current = None
    in_run_block = False
    for line in steps_block.splitlines():
        if line.startswith('      - '):
            if current is not None:
                steps.append(current)
            current = {'name': None, 'uses': None, 'run': [],
                       'working_directory': None}
            item = line[len('      - '):]
            if item.startswith('uses:'):
                current['uses'] = item.split(':', 1)[1].strip()
            elif item.startswith('name:'):
                current['name'] = item.split(':', 1)[1].strip()
            in_run_block = False
            continue
        if current is None:
            continue
        stripped = line.lstrip()
        if line.startswith('        run:'):
            value = stripped.split(':', 1)[1].strip()
            if value == '|':
                in_run_block = True
            else:
                in_run_block = False
                if value:
                    current['run'].append(value)
        elif line.startswith('        working-directory:'):
            in_run_block = False
            current['working_directory'] = stripped.split(':', 1)[1].strip()
        elif in_run_block and line.startswith('          ') and stripped:
            current['run'].append(stripped)
        elif line.strip() and not line.startswith('        '):
            in_run_block = False
    if current is not None:
        steps.append(current)
    return steps


class ControlledDemoChecksContractGateTests(unittest.TestCase):
    def test_workflow_trigger_permissions_concurrency_job_and_env_are_pinned(self):
        text = WORKFLOW.read_text(encoding='utf-8')
        self.assertTrue(text.startswith('name: AtlasIQ controlled demo checks\n'))
        self.assertIn('on:\n  push:\n  pull_request:\n', text)
        self.assertIn('permissions:\n  contents: read\n', text)
        self.assertIn('concurrency:\n', text)
        self.assertIn('  group: atlas-demo-checks-${{ github.ref }}\n', text)
        self.assertIn(
            "  cancel-in-progress: ${{ github.ref != 'refs/heads/main' }}\n",
            text)
        self.assertNotIn('  cancel-in-progress: true\n', text)
        self.assertIn('jobs:\n  verify:\n    runs-on: ubuntu-latest\n', text)
        self.assertIn('    timeout-minutes: 20\n', text)
        self.assertIn(
            "      OPENAI_API_KEY: ''\n      OPENAI_MODEL: ''\n", text)
        self.assertIn("python-version: '3.12'", text)
        self.assertIn("node-version: '24'", text)
        lowered = text.lower()
        for forbidden in ('continue-on-error', '|| true', '|| exit 0',
                          'secrets.', 'pull_request_target'):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, lowered)

    def test_workflow_steps_and_actions_are_exact_ordered_and_unweakened(self):
        text = WORKFLOW.read_text(encoding='utf-8')
        steps = _parse_steps(text)
        self.assertEqual(
            [step['uses'] for step in steps[:3]],
            list(EXPECTED_STEP_USES))
        parsed = [
            (step['name'], step['working_directory'], tuple(step['run']))
            for step in steps[3:]
        ]
        self.assertEqual(parsed, list(EXPECTED_STEPS))
        # Every workflow run command is a fixed command, not a skip/continue.
        for name, _wd, commands in parsed:
            for command in commands:
                with self.subTest(step=name, command=command):
                    self.assertNotIn('||', command)
                    self.assertNotIn(';', command)
                    self.assertNotIn('continue', command.lower())
                    self.assertNotIn('skip', command.lower())

    def test_workflow_referenced_artifacts_exist_for_each_run_command(self):
        text = WORKFLOW.read_text(encoding='utf-8')
        steps = _parse_steps(text)
        self.assertEqual(len(steps), len(EXPECTED_STEPS) + 3)
        for relative in EXPECTED_ARTIFACTS:
            with self.subTest(artifact=relative):
                self.assertTrue((ROOT / relative).is_file(), relative)
        self.assertIn('working-directory: integrations/claude-office', text)
        self.assertTrue(list((ROOT / 'tests').glob('frontend-*.test.cjs')))
        self.assertIn('python -m unittest discover -s tests -v', text)

    def test_private_storage_path_errors_satisfy_valueerror_and_oserror_handlers(self):
        with tempfile.TemporaryDirectory(prefix='a575-ci-contract-') as root:
            root = Path(root)
            dir_at_db = root / 'directory-at-db-path'
            dir_at_db.mkdir()
            with self.assertRaises(PrivateStoragePathError) as caught:
                prepare_private_sqlite(dir_at_db)
            self.assertIsInstance(caught.exception, ValueError)
            self.assertIsInstance(caught.exception, OSError)
            self.assertEqual(
                str(caught.exception),
                'Private database path must be a regular file')
            self.assertNotIn(str(root), str(caught.exception))

            file_at_dir = root / 'file-at-directory-path'
            file_at_dir.write_text('synthetic blocker', encoding='utf-8')
            with self.assertRaises(PrivateStoragePathError) as caught:
                prepare_private_directory(file_at_dir)
            self.assertIsInstance(caught.exception, ValueError)
            self.assertIsInstance(caught.exception, OSError)
            self.assertEqual(
                str(caught.exception),
                'Private data path must be a directory')
            self.assertNotIn(str(root), str(caught.exception))

            target = root / 'synthetic-target'
            target.mkdir()
            link = root / 'synthetic-link'
            link.symlink_to(target, target_is_directory=True)
            for helper, argument in (
                    (prepare_private_directory, link),
                    (prepare_private_sqlite, link / 'pilot.sqlite3')):
                with self.subTest(helper=helper.__name__):
                    with self.assertRaises(PrivateStoragePathError) as caught:
                        helper(argument)
                    self.assertIsInstance(caught.exception, ValueError)
                    self.assertIsInstance(caught.exception, OSError)
                    self.assertNotIn(str(root), str(caught.exception))

            good_db = root / 'good.sqlite3'
            self.assertEqual(prepare_private_sqlite(good_db), good_db)
            self.assertTrue(good_db.is_file())
            self.assertEqual(
                prepare_private_sqlite(':memory:'), Path(':memory:'))

    def test_affected_registries_map_directory_path_to_fixed_storage_error(self):
        cases = (
            (pdr.PilotDataResidencyRegistry, pdr.ResidencyStorageError,
             'Data residency storage unavailable'),
            (pdel.PilotDeletionRequestStore, pdel.DeletionRequestStorageError,
             'Deletion request storage unavailable'),
            (pmj.PilotMaintenanceJobRegistry, pmj.MaintenanceStorageError,
             'Maintenance job storage unavailable'),
            (pnp.PilotNotificationPreferenceStore,
             pnp.NotificationPreferenceStorageError,
             'Notification preference storage unavailable'),
        )
        with tempfile.TemporaryDirectory(prefix='a575-registry-path-') as root:
            root = Path(root)
            bad_path = root / 'not-a-db-file'
            bad_path.mkdir()
            for constructor, error_type, message in cases:
                with self.subTest(registry=constructor.__name__):
                    with self.assertRaises(error_type) as caught:
                        constructor(bad_path).close()
                    self.assertEqual(str(caught.exception), message)
                    self.assertNotIn(str(root), str(caught.exception))


if __name__ == '__main__':
    unittest.main()
