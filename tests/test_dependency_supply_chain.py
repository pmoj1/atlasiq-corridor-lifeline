"""Supply-chain guards for A46: OSV lock scan, CI step and base-image digest pin.

Offline tests only: the scanner is exercised against a local loopback mock OSV
server; no external network calls, package installs or credentials are used.
"""
import ast
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import io
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCANNER = ROOT / 'scripts' / 'check_dependency_vulnerabilities.py'
LOCK = ROOT / 'requirements-platform.lock'
WORKFLOW = ROOT / '.github' / 'workflows' / 'atlas-demo.yml'
DOC = ROOT / 'docs' / 'agent-team' / 'a46-dependency-vulnerability-scan.md'
DOCKERFILES = (
    ROOT / 'deploy/render/Dockerfile',
    ROOT / 'deploy/mining-demo/Dockerfile',
    ROOT / 'deploy/workflows/Dockerfile',
    ROOT / 'deploy/fly/Dockerfile',
)
BASE_IMAGE = 'python:3.12-slim'
VERIFIED_INDEX_DIGEST = 'sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14'
_FROM_RE = re.compile(r'^FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+\S+)?$', re.IGNORECASE)


class BaseImagePinError(AssertionError):
    """A Dockerfile base image is not pinned to the verified digest."""


def load_scanner():
    spec = importlib.util.spec_from_file_location('check_dependency_vulnerabilities', SCANNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def dockerfile_from_images(path):
    path = Path(path)
    if not path.is_file():
        raise BaseImagePinError(f'missing Dockerfile: {path}')
    images = []
    pending = ''
    for raw in path.read_text(encoding='utf-8').splitlines():
        stripped = raw.strip()
        if not pending and (not stripped or stripped.startswith('#')):
            continue
        if stripped.endswith('\\'):
            pending += stripped[:-1] + ' '
            continue
        logical = (pending + stripped).strip()
        pending = ''
        if not logical:
            continue
        match = _FROM_RE.match(logical)
        if logical.upper().startswith('FROM'):
            if not match:
                raise BaseImagePinError(f'{path.name}: malformed FROM instruction: {logical!r}')
            images.append(match.group(1))
    if pending.strip() and pending.strip().upper().startswith('FROM'):
        raise BaseImagePinError(f'{path.name}: malformed FROM instruction: {pending.strip()!r}')
    if not images:
        raise BaseImagePinError(f'{path.name}: no FROM instruction found')
    return images


def validate_dockerfile_base_images(path, expected=f'{BASE_IMAGE}@{VERIFIED_INDEX_DIGEST}'):
    images = dockerfile_from_images(path)
    for image in images:
        if image != expected:
            raise BaseImagePinError(
                f'{Path(path).name}: base image {image!r} is not the verified pinned image {expected!r}')
    return images


@contextmanager
def mock_osv(response_factory):
    """Run a loopback OSV querybatch mock server; no external network is used."""
    state = {'requests': []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            length = int(self.headers.get('Content-Length', '0'))
            raw_body = self.rfile.read(length)
            try:
                parsed = json.loads(raw_body.decode('utf-8'))
            except (UnicodeDecodeError, json.JSONDecodeError):
                parsed = None
            request_record = {
                'method': self.command,
                'path': self.path,
                'headers': {key.lower(): value for key, value in self.headers.items()},
                'raw_body': raw_body,
                'json': parsed,
            }
            state['requests'].append(request_record)
            status, payload = response_factory(request_record)
            if isinstance(payload, bytes):
                raw_payload = payload
            else:
                raw_payload = json.dumps(payload).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw_payload)))
            self.end_headers()
            self.wfile.write(raw_payload)

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_address[1]}', state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def run_scanner(arguments):
    scanner = load_scanner()
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = scanner.main(arguments)
    return code, stdout.getvalue(), stderr.getvalue()


def clean_results_for(request_record):
    queries = request_record['json']['queries']
    return 200, {'results': [{'vulns': []} for _ in queries]}


class BaseImageDigestTests(unittest.TestCase):
    """A46: every deploy Dockerfile must pin the verified python:3.12-slim digest."""

    def test_all_deploy_dockerfiles_pin_same_verified_index_digest(self):
        for path in DOCKERFILES:
            with self.subTest(dockerfile=str(path.relative_to(ROOT))):
                images = validate_dockerfile_base_images(path)
                self.assertEqual(images, [f'{BASE_IMAGE}@{VERIFIED_INDEX_DIGEST}'])
                self.assertEqual(len(images), 1)
        self.assertRegex(VERIFIED_INDEX_DIGEST, r'^sha256:[0-9a-f]{64}$')

    def test_unpinned_or_mismatched_base_image_examples_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            good = directory / 'good.Dockerfile'
            good.write_text(f'FROM {BASE_IMAGE}@{VERIFIED_INDEX_DIGEST}\n', encoding='utf-8')
            self.assertEqual(
                validate_dockerfile_base_images(good),
                [f'{BASE_IMAGE}@{VERIFIED_INDEX_DIGEST}'])

            bad_cases = {
                'version_tag_only.Dockerfile': 'FROM python:3.12-slim\n',
                'other_tag.Dockerfile': f'FROM python:3.11-slim@{VERIFIED_INDEX_DIGEST}\n',
                'short_digest.Dockerfile': 'FROM python:3.12-slim@sha256:abcd1234\n',
                'different_digest.Dockerfile': 'FROM python:3.12-slim@sha256:' + '0' * 64 + '\n',
                'unresolved_arg.Dockerfile': 'ARG BASE=python:3.12-slim\nFROM $BASE\n',
                'second_stage_unpinned.Dockerfile': (
                    f'FROM {BASE_IMAGE}@{VERIFIED_INDEX_DIGEST} AS build\n'
                    'FROM python:3.12-slim AS runtime\n'),
                'missing_from.Dockerfile': 'COPY x /x\n',
            }
            for filename, content in bad_cases.items():
                path = directory / filename
                path.write_text(content, encoding='utf-8')
                with self.subTest(filename=filename), self.assertRaises(BaseImagePinError):
                    validate_dockerfile_base_images(path)


class CiWorkflowGuardTests(unittest.TestCase):
    """A46: CI must run the no-credential OSV scan against the canonical lock."""

    def test_workflow_runs_osv_scan_step_without_secrets(self):
        workflow = WORKFLOW.read_text(encoding='utf-8')
        self.assertIn('permissions:\n  contents: read', workflow)
        self.assertNotIn('secrets.', workflow.lower())
        marker = '      - name: Dependency vulnerability scan (OSV, no credentials)\n'
        self.assertIn(marker, workflow)
        step_section = workflow.split(marker, 1)[1]
        step = step_section.split('\n      - name:', 1)[0]
        self.assertIn(
            '        run: python scripts/check_dependency_vulnerabilities.py '
            '--lock requirements-platform.lock',
            step)
        self.assertNotIn('continue-on-error', step)
        self.assertNotIn('|| true', step)

    def test_workflow_does_not_starve_main_by_cancelling_in_progress(self):
        # A478/A488: cancel-in-progress must not cancel main pushes, otherwise
        # frequent commits cancel every ~8-minute main verify run before green.
        workflow = WORKFLOW.read_text(encoding='utf-8')
        self.assertIn('concurrency:\n', workflow)
        self.assertIn('  group: atlas-demo-checks-${{ github.ref }}\n', workflow)
        self.assertIn(
            "  cancel-in-progress: ${{ github.ref != 'refs/heads/main' }}\n",
            workflow)
        self.assertNotIn('  cancel-in-progress: true\n', workflow)
        # A488: 10 minutes timed out with 2055/2378 behavioral tests passed on
        # a loaded runner; keep a bounded 20-minute job ceiling.
        self.assertIn('    timeout-minutes: 20\n', workflow)
        self.assertNotIn('    timeout-minutes: 10\n', workflow)


class ScannerTests(unittest.TestCase):
    """A46: stdlib OSV scanner behavior, offline against a loopback mock."""

    def test_scanner_is_stdlib_only_and_does_not_read_environment(self):
        source = SCANNER.read_text(encoding='utf-8')
        tree = ast.parse(source)
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split('.')[0])
        allowed = {'__future__', 'argparse', 'json', 'pathlib', 're', 'sys', 'urllib'}
        self.assertTrue(roots <= allowed, f'unexpected imports: {sorted(roots - allowed)}')
        self.assertFalse(roots & {'os', 'secrets', 'subprocess', 'socket', 'http', 'ssl'})
        self.assertIn("DEFAULT_API_URL = 'https://api.osv.dev'", source)
        self.assertNotIn('os.environ', source)
        self.assertNotIn('getenv', source)

    def test_scanner_parses_real_lock_and_rejects_bad_pins(self):
        scanner = load_scanner()
        packages = scanner.parse_lock(LOCK)
        self.assertEqual(len(packages), 19)
        by_name = {package['name']: package['version'] for package in packages}
        self.assertEqual(by_name['fastapi'], '0.166.0')
        self.assertEqual(by_name['pydantic'], '2.14.4')
        self.assertEqual(by_name['httpx'], '0.29.0')

        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            bad_lock_cases = {
                'floor.txt': 'fastapi>=0.100.0\n',
                'extras.txt': 'fastapi[standard]==0.166.0\n',
                'duplicate.txt': 'fastapi==0.166.0\nfastapi==0.168.3\n',
                'normalized_duplicate.txt': (
                    'typing_extensions==4.16.0\ntyping-extensions==4.16.0\n'),
                'empty.txt': '# only comments\n',
            }
            for filename, content in bad_lock_cases.items():
                path = directory / filename
                path.write_text(content, encoding='utf-8')
                with self.subTest(filename=filename), self.assertRaises(scanner.ScanError):
                    scanner.parse_lock(path)
            with self.assertRaises(scanner.ScanError):
                scanner.parse_lock(directory / 'missing.lock')

    def test_clean_scan_posts_all_pins_to_osv_querybatch_without_credentials(self):
        with mock_osv(clean_results_for) as (base_url, state):
            code, stdout, stderr = run_scanner([
                '--lock', str(LOCK), '--api-url', base_url, '--timeout', '5'])
        self.assertEqual(code, 0, stderr)
        self.assertIn('no known OSV PyPI advisories returned for 19 locked package(s)', stdout)
        self.assertIn('point-in-time check only', stdout)
        self.assertEqual(stderr, '')
        self.assertEqual(len(state['requests']), 1)
        request = state['requests'][0]
        self.assertEqual(request['method'], 'POST')
        self.assertEqual(request['path'], '/v1/querybatch')
        self.assertEqual(request['headers'].get('content-type'), 'application/json')
        self.assertNotIn('authorization', request['headers'])
        queries = request['json']['queries']
        self.assertEqual(len(queries), 19)
        self.assertIn({'package': {'name': 'fastapi', 'ecosystem': 'PyPI'}, 'version': '0.166.0'},
                      queries)
        self.assertTrue(all(query['package']['ecosystem'] == 'PyPI' for query in queries))

    def test_scanner_batches_large_lock_queries(self):
        with mock_osv(clean_results_for) as (base_url, state):
            code, stdout, stderr = run_scanner([
                '--lock', str(LOCK), '--api-url', base_url, '--batch-size', '5'])
        self.assertEqual(code, 0, stderr)
        self.assertIn('19 locked package(s)', stdout)
        self.assertEqual([len(request['json']['queries']) for request in state['requests']],
                         [5, 5, 5, 4])

    def test_advisory_match_fails_with_package_and_advisory_ids(self):
        def factory(request_record):
            results = []
            for query in request_record['json']['queries']:
                if query['package']['name'] == 'fastapi':
                    results.append({'vulns': [
                        {'id': 'GHSA-test-0001', 'aliases': ['CVE-2099-0001']},
                    ]})
                else:
                    results.append({'vulns': []})
            return 200, {'results': results}

        with mock_osv(factory) as (base_url, _state):
            code, stdout, stderr = run_scanner([
                '--lock', str(LOCK), '--api-url', base_url])
        self.assertEqual(code, 1)
        self.assertEqual(stderr, '')
        self.assertIn('VULNERABLE fastapi==0.166.0: GHSA-test-0001 (CVE-2099-0001)', stdout)
        self.assertIn('FAIL: 1 OSV advisory match(es) across 1 locked package(s)', stdout)
        self.assertNotIn('OK:', stdout)

    def test_scan_errors_fail_closed_instead_of_claiming_clean(self):
        def http_error(_request_record):
            return 503, {'error': 'service unavailable'}

        def malformed_json(_request_record):
            return 200, b'not-json'

        def wrong_result_count(_request_record):
            return 200, {'results': []}

        def malformed_vuln(_request_record):
            return 200, {'results': [{'vulns': [{}]}] + [{'vulns': []} for _ in range(18)]}

        cases = (
            ('http_error', http_error, 'HTTP 503'),
            ('malformed_json', malformed_json, 'invalid JSON'),
            ('wrong_result_count', wrong_result_count, 'refusing to treat a mismatched response as clean'),
            ('malformed_vuln', malformed_vuln, 'advisory without an id'),
        )
        for label, factory, expected_error in cases:
            with self.subTest(case=label):
                with mock_osv(factory) as (base_url, _state):
                    code, stdout, stderr = run_scanner([
                        '--lock', str(LOCK), '--api-url', base_url])
                self.assertEqual(code, 2)
                self.assertEqual(stdout, '')
                self.assertIn('did not complete', stderr)
                self.assertIn(expected_error, stderr)
                self.assertIn('No clean result is claimed', stderr)


class A46DocumentationTests(unittest.TestCase):
    """A46: the evidence doc must keep coverage, digest and residual limits visible."""

    def test_document_records_verified_digest_scan_and_honest_limits(self):
        self.assertTrue(DOC.is_file())
        text = DOC.read_text(encoding='utf-8')
        for marker in (
            VERIFIED_INDEX_DIGEST,
            'scripts/check_dependency_vulnerabilities.py',
            'https://api.osv.dev/v1/querybatch',
            'requirements-platform.lock',
            '19 exact-pin',
            '--hash',
            'npm',
            'base image',
            'GitHub Actions',
            'CI-green',
            'NOT YET READY',
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, text)
        # Every relative markdown link in the new doc must resolve on disk.
        for target in re.findall(r'\[[^\]]+\]\(([^)]+)\)', text):
            if target.startswith(('http://', 'https://', '#')):
                continue
            with self.subTest(link=target):
                self.assertTrue((DOC.parent / target).resolve().exists(), f'missing link target {target}')
        # Deploy READMEs that describe the Dockerfile tag must not claim the tag is unpinned.
        for relative in ('deploy/render/README.md', 'deploy/mining-demo/README.md'):
            readme = (ROOT / relative).read_text(encoding='utf-8')
            with self.subTest(readme=relative):
                self.assertIn(VERIFIED_INDEX_DIGEST, readme)
                self.assertNotIn('uses the version tag only', readme)


if __name__ == '__main__':
    unittest.main()
