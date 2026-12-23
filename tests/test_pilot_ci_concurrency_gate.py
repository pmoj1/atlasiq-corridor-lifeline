"""A622 controlled-demo-checks concurrency and queueing contract gate.

Read-only GitHub Actions audit (observed 2026-12-23, AWST):

* A478 (``8702fe13``) first added ``cancel-in-progress: true``. Active main
  runs were then cancelled mid-suite by newer main pushes (for example runs
  ``51107029592``, ``51107154205`` and ``51110942644`` had their verify job
  started and then the ``Behavioral regression suite`` step cancelled).
* A488 (``bedb6508`` / ``26e4b37``) made main non-cancelling with
  ``cancel-in-progress: ${{ github.ref != 'refs/heads/main' }}`` and raised the
  verify ceiling to 20 minutes.
* With that contract, main pushes share one ref queue: a newer main push
  replaces only a pending run (those superseded runs show ``cancelled`` with
  no jobs ever started) while the active main run finishes. Run
  ``51187742906`` (#1778) started 22:38:46Z and completed 22:49:08Z while
  intervening pending runs were superseded. Run ``51239115052`` (#1779 on
  ``60f601d3``) completed ``success`` from 03:35:55Z to 03:46:29Z with
  ``Ran 2802 tests`` / ``OK (skipped=1)`` (recorded by A625). At the audit
  snapshot ``51353833334`` (#1780 on ``e4bd588e``) was in progress and
  ``51354841536`` (#1785 on ``61f6c2fa``) was pending for the latest head.
* Therefore the current config already lets the latest main head complete;
  no workflow config edit is needed. This offline gate pins that contract.
  It makes no CI-green claim for any commit after the observed snapshot.

Synthetic/static only; no network, secrets, email/buyer contact, production
or frontend edits. **NOT YET READY FOR PILOTS** retained.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / '.github' / 'workflows' / 'atlas-demo.yml'

MAIN_REF = 'refs/heads/main'
MAIN_GROUP = 'atlas-demo-checks-refs/heads/main'
CONCURRENCY_GROUP = 'atlas-demo-checks-${{ github.ref }}'
CANCEL_EXPRESSION = "${{ github.ref != 'refs/heads/main' }}"
FULL_SUITE_COMMAND = 'python -m unittest discover -s tests -v'


def _workflow_text():
    return WORKFLOW.read_text(encoding='utf-8')


def _concurrency_block(text):
    lines = text.splitlines()
    starts = [
        index for index, line in enumerate(lines)
        if line.strip() == 'concurrency:'
    ]
    if len(starts) != 1:
        raise AssertionError(
            f'expected exactly one concurrency block, found {len(starts)}')
    block = {}
    for line in lines[starts[0] + 1:]:
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        if not line.startswith('  ') or line.startswith('   '):
            break
        key, separator, value = line.strip().partition(':')
        if not separator:
            raise AssertionError(f'malformed concurrency line: {line!r}')
        block[key.strip()] = value.strip()
    return block


def _evaluate_cancel_in_progress(expression, ref):
    match = re.fullmatch(
        r"\$\{\{\s*github\.ref\s*(==|!=)\s*'([^']+)'\s*\}\}", expression)
    if match is None:
        raise AssertionError(
            f'unsupported cancel-in-progress expression: {expression!r}')
    operator, operand = match.groups()
    if operator == '!=':
        return ref != operand
    return ref == operand


class PilotCIConcurrencyGateTests(unittest.TestCase):
    def test_concurrency_block_queues_main_and_cancels_only_non_main_refs(self):
        text = _workflow_text()
        block = _concurrency_block(text)
        self.assertEqual(list(block), ['group', 'cancel-in-progress'])
        self.assertEqual(block['group'], CONCURRENCY_GROUP)
        self.assertEqual(block['cancel-in-progress'], CANCEL_EXPRESSION)
        # Only workflow-level concurrency; no job/step override or literal
        # true/false that could silently change main cancellation.
        self.assertEqual(
            len(re.findall(r'(?m)^\s+cancel-in-progress:', text)), 1)
        self.assertNotIn('cancel-in-progress: true', text)
        self.assertNotIn('cancel-in-progress: false', text)
        # Same-ref queue (not a per-run group); refs stay isolated.
        for per_run in ('run_id', 'run_number', 'run_attempt', 'github.sha',
                        'strategy.job-index'):
            self.assertNotIn(per_run, block['group'])
        groups = {
            ref: block['group'].replace('${{ github.ref }}', ref)
            for ref in (MAIN_REF, 'refs/pull/42/merge',
                        'refs/heads/feature-a622')
        }
        self.assertEqual(groups[MAIN_REF], MAIN_GROUP)
        self.assertEqual(len(set(groups.values())), len(groups))
        # Main must not cancel the active run; non-main refs still cancel
        # superseded branch/PR runs.
        self.assertFalse(
            _evaluate_cancel_in_progress(block['cancel-in-progress'], MAIN_REF))
        for non_main in ('refs/pull/42/merge', 'refs/heads/feature-a622',
                         'refs/tags/a622'):
            with self.subTest(ref=non_main):
                self.assertTrue(_evaluate_cancel_in_progress(
                    block['cancel-in-progress'], non_main))

    def test_main_push_triggers_remain_unfiltered_and_permissions_read_only(self):
        text = _workflow_text()
        self.assertIn(
            'on:\n  push:\n  pull_request:\n'
            'permissions:\n  contents: read\n', text)
        self.assertEqual(
            len(re.findall(r'(?m)^permissions:$', text)), 1)
        for filtered_or_alternate in (
                'branches:', 'branches-ignore:', 'paths:', 'paths-ignore:',
                'workflow_dispatch:', 'repository_dispatch:', 'schedule:',
                'pull_request_target:'):
            with self.subTest(token=filtered_or_alternate):
                self.assertNotIn(filtered_or_alternate, text)
        lowered = text.lower()
        self.assertNotIn('write-all', lowered)
        self.assertIsNone(re.search(
            r'(?im)^\s*[a-z_-]+:\s*write\s*$', text))
        self.assertIsNone(re.search(
            r'(?im)^permissions:\s*write', text))

    def test_verify_job_ceiling_env_and_full_suite_command_are_unweakened(self):
        text = _workflow_text()
        self.assertIn(
            'jobs:\n  verify:\n    runs-on: ubuntu-latest\n', text)
        self.assertEqual(
            re.findall(r'(?m)^\s+timeout-minutes:\s*(\d+)\s*$', text),
            ['20'])
        self.assertEqual(
            text.count("      OPENAI_API_KEY: ''\n      OPENAI_MODEL: ''\n"),
            1)
        self.assertEqual(text.count(FULL_SUITE_COMMAND), 1)
        for pattern in (
                r'continue-on-error',
                r'\|\|\s*(?:true|exit\s+0|:)',
                r';\s*true\b',
                r'\bset\s+\+e\b',
                r'\bexit\s+0\b',
                r'--failfast',
                r'\bunittest[^\n]*\s-k\s',
                r'(?m)^\s*if:'):
            with self.subTest(forbidden=pattern):
                self.assertIsNone(
                    re.search(pattern, text, flags=re.IGNORECASE))

    def test_no_alternate_cancel_rerun_or_secret_echo_surface(self):
        text = _workflow_text()
        for pattern in (
                r'cancel-workflow-action',
                r'\bgh\s+run\s+(?:cancel|rerun)\b',
                r'\bgh\s+workflow\b',
                r'\bworkflow_dispatch\b',
                r'\brepository_dispatch\b',
                r'\bpull_request_target\b',
                r'--allow-empty',
                r'\bsecrets\.',
                r'\$\{\{\s*secrets',
                r'\bprintenv\b',
                r'\becho\s+\$',
                r'\benv\s*\|',
                r'\bcurl\b',
                r'\bwget\b'):
            with self.subTest(forbidden=pattern):
                self.assertIsNone(
                    re.search(pattern, text, flags=re.IGNORECASE))
        self.assertIsNone(re.search(
            r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', text))


if __name__ == '__main__':
    unittest.main()
