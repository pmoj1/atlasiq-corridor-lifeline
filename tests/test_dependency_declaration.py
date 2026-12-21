"""Drift guard for dependency declarations (A22 + A31 install-path guard).

Stdlib-only checks over the real files in the repo:
- requirements.txt and requirements-dev.txt are direct requirements with a
  floor or exact pin (not bare names).
- requirements-platform.lock contains only exact ``name==version`` pins, with
  no duplicate or conflicting pins.
- Every direct requirement is present in the lock and its locked version
  satisfies its floor/pin.
- A31: every actual install path (Makefile setup and deploy/render,
  deploy/mining-demo, deploy/workflows, deploy/fly Dockerfiles) COPYs/installs
  only that canonical exact-pin lock and never a direct-declaration manifest or
  unpinned package argument; a Dockerignore allowlist must allow the lock through.

The guard intentionally does not install packages or edit any file. If a
declaration, lock or install path disagrees, the test fails with the exact
names/paths rather than letting the files drift apart.
"""
from pathlib import Path
import re
import shlex
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / 'requirements.txt'
DEV_REQUIREMENTS = ROOT / 'requirements-dev.txt'
LOCK = ROOT / 'requirements-platform.lock'
MAKEFILE = ROOT / 'Makefile'
DOCKERFILES = (
    ROOT / 'deploy/render/Dockerfile',
    ROOT / 'deploy/mining-demo/Dockerfile',
    ROOT / 'deploy/workflows/Dockerfile',
    ROOT / 'deploy/fly/Dockerfile',
)
CANONICAL_LOCK_NAME = 'requirements-platform.lock'
DIRECT_REQUIREMENT_NAMES = ('requirements.txt', 'requirements-dev.txt')
_PIP_VALUE_OPTIONS = {
    '-r', '--requirement', '-c', '--constraint', '--index-url',
    '--extra-index-url', '-f', '--find-links', '-t', '--target',
    '--platform', '--python-version', '--implementation', '--abi',
    '--no-binary', '--only-binary', '--progress-bar', '--root', '--prefix',
    '--src', '--upgrade-strategy', '--report', '--timeout', '--retries',
    '--log', '--proxy', '--cert', '--client-cert', '--cache-dir',
}

_NAME = r'[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?'
_PIN_RE = re.compile(rf'^({_NAME})\s*==\s*([0-9]+(?:\.[0-9]+)*)$')
_DIRECT_RE = re.compile(rf'^({_NAME})(.*)$')
_CLAUSE_RE = re.compile(r'^(==|>=|<=|~=|!=|>|<)\s*([0-9]+(?:\.[0-9]+)*)$')


class DeclarationError(AssertionError):
    """The requirement declarations and lock do not agree."""


def normalize_name(name):
    """PEP 503-style normalisation for comparing package names."""
    return re.sub(r'[-_.]+', '-', name).strip().lower()


def parse_version(raw, context='version'):
    if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)*', raw):
        raise DeclarationError(f'invalid numeric version {raw!r} in {context}')
    return tuple(int(part) for part in raw.split('.'))


def compare_versions(left, right):
    width = max(len(left), len(right))
    left = left + (0,) * (width - len(left))
    right = right + (0,) * (width - len(right))
    return (left > right) - (left < right)


def version_satisfies(locked, operator, target):
    comparison = compare_versions(locked, target)
    if operator == '==':
        return comparison == 0
    if operator == '>=':
        return comparison >= 0
    if operator == '<=':
        return comparison <= 0
    if operator == '>':
        return comparison > 0
    if operator == '<':
        return comparison < 0
    if operator == '!=':
        return comparison != 0
    if operator == '~=':
        if len(target) < 2 or comparison < 0:
            return False
        width = len(target) - 1
        padded_locked = locked + (0,) * max(0, width - len(locked))
        return tuple(padded_locked[:width]) == target[:width]
    raise DeclarationError(f'unsupported version operator {operator!r}')


def _logical_lines(path):
    text = path.read_text(encoding='utf-8')
    for line_number, raw in enumerate(text.splitlines(), 1):
        line = raw.split('#', 1)[0].strip()
        if line:
            yield line_number, raw, line


def parse_direct_requirements(path):
    """Return {normalised_name: entry} for one direct-requirements file."""
    if not path.is_file():
        raise DeclarationError(f'missing requirements file: {path}')
    requirements = {}
    for line_number, raw, line in _logical_lines(path):
        if line.startswith('-'):
            raise DeclarationError(
                f'{path.name}:{line_number}: options/includes are not supported in direct requirements: {raw.strip()!r}')
        match = _DIRECT_RE.match(line)
        if not match:
            raise DeclarationError(f'{path.name}:{line_number}: cannot parse requirement: {raw.strip()!r}')
        name, rest = match.group(1), match.group(2).strip()
        if any(character in rest for character in '[];@'):
            raise DeclarationError(
                f'{path.name}:{line_number}: extras, markers and direct URLs are not supported here: {raw.strip()!r}')
        if not rest:
            raise DeclarationError(
                f'{path.name}:{line_number}: {name} must declare a floor or exact pin, not a bare name')
        specifiers = []
        for clause in rest.split(','):
            clause = clause.strip()
            clause_match = _CLAUSE_RE.match(clause)
            if not clause_match:
                raise DeclarationError(
                    f'{path.name}:{line_number}: invalid version specifier {clause!r} for {name}')
            operator, raw_version = clause_match.groups()
            target = parse_version(raw_version, f'{path.name}:{line_number}')
            specifiers.append((operator, raw_version, target))
        key = normalize_name(name)
        if key in requirements:
            raise DeclarationError(
                f'{path.name}:{line_number}: duplicate direct requirement {name!r} '
                f'(first at {requirements[key]["source"]})')
        requirements[key] = {
            'name': name,
            'specifiers': specifiers,
            'source': f'{path.name}:{line_number}',
        }
    if not requirements:
        raise DeclarationError(f'{path.name} contains no direct requirements')
    return requirements


def parse_lock(path):
    """Return {normalised_name: entry}; every non-comment line must be an exact pin."""
    if not path.is_file():
        raise DeclarationError(f'missing lock file: {path}')
    pins = {}
    for line_number, raw, line in _logical_lines(path):
        match = _PIN_RE.match(line)
        if not match:
            raise DeclarationError(
                f'{path.name}:{line_number}: lock entries must be exact name==version pins, '
                f'got {raw.strip()!r}')
        name, version = match.groups()
        key = normalize_name(name)
        if key in pins:
            raise DeclarationError(
                f'{path.name}:{line_number}: duplicate/conflicting pin for {key!r} '
                f'({pins[key]["name"]}=={pins[key]["version"]} at line {pins[key]["line"]}, '
                f'found {name}=={version})')
        pins[key] = {
            'name': name,
            'version': version,
            'parsed': parse_version(version, f'{path.name}:{line_number}'),
            'line': line_number,
        }
    if not pins:
        raise DeclarationError(f'{path.name} contains no pinned entries')
    return pins


def validate_declarations(runtime_path, dev_path, lock_path):
    """Validate both direct files against the lock; raise on any mismatch."""
    direct = {}
    for path in (runtime_path, dev_path):
        for key, entry in parse_direct_requirements(path).items():
            if key in direct:
                raise DeclarationError(
                    f'duplicate direct requirement {key!r} across {direct[key]["source"]} '
                    f'and {entry["source"]}')
            direct[key] = entry
    pins = parse_lock(lock_path)
    for key, entry in sorted(direct.items()):
        if key not in pins:
            raise DeclarationError(
                f'direct requirement {entry["name"]!r} from {entry["source"]} is missing from {lock_path.name}')
        locked = pins[key]
        for operator, raw_version, target in entry['specifiers']:
            if not version_satisfies(locked['parsed'], operator, target):
                raise DeclarationError(
                    f'{entry["name"]} {operator}{raw_version} in {entry["source"]} is not satisfied by '
                    f'{locked["name"]}=={locked["version"]} at {lock_path.name}:{locked["line"]}')
    return direct, pins


class DependencyDeclarationTests(unittest.TestCase):
    def test_real_declarations_and_lock_agree(self):
        runtime = parse_direct_requirements(REQUIREMENTS)
        dev = parse_direct_requirements(DEV_REQUIREMENTS)
        self.assertIn('fastapi', runtime)
        self.assertIn('pydantic', runtime)
        self.assertIn('httpx', dev)
        direct, pins = validate_declarations(REQUIREMENTS, DEV_REQUIREMENTS, LOCK)
        self.assertNotIn('httpx', runtime)  # test-only client must not become a runtime dependency
        self.assertIn('httpx', direct)
        self.assertEqual(len(direct), 3)
        for name, entry in direct.items():
            self.assertIn(name, pins)
            for operator, raw_version, target in entry['specifiers']:
                self.assertTrue(
                    version_satisfies(pins[name]['parsed'], operator, target),
                    f'{entry["name"]} {operator}{raw_version} not satisfied by lock {pins[name]["name"]}=={pins[name]["version"]}')

    def test_version_comparison_is_numeric_and_supports_basic_operators(self):
        self.assertEqual(compare_versions(parse_version('0.100.0'), parse_version('0.99.0')), 1)
        self.assertEqual(compare_versions(parse_version('2.0'), parse_version('2.0.0')), 0)
        self.assertEqual(compare_versions(parse_version('1.2.3'), parse_version('1.10.0')), -1)
        self.assertTrue(version_satisfies(parse_version('0.166.0'), '>=', parse_version('0.100.0')))
        self.assertTrue(version_satisfies(parse_version('2.14.4'), '>=', parse_version('2.0')))
        self.assertTrue(version_satisfies(parse_version('0.29.0'), '>=', parse_version('0.23.0')))
        self.assertFalse(version_satisfies(parse_version('0.99.0'), '>=', parse_version('0.100.0')))
        self.assertTrue(version_satisfies(parse_version('1.4.9'), '~=', parse_version('1.4.2')))
        self.assertFalse(version_satisfies(parse_version('1.5.0'), '~=', parse_version('1.4.2')))
        self.assertTrue(version_satisfies(parse_version('1.0.0'), '!=', parse_version('1.0.1')))
        with self.assertRaises(DeclarationError):
            parse_version('1.0rc1', 'test')

    def test_lock_rejects_non_exact_duplicate_and_conflicting_pins(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            cases = {
                'floor_in_lock.txt': 'fastapi>=0.100.0\n',
                'extras_in_lock.txt': 'fastapi[standard]==0.166.0\n',
                'duplicate_same.txt': 'pydantic==2.14.4\npydantic==2.14.4\n',
                'duplicate_normalised.txt': 'typing_extensions==4.16.0\ntyping-extensions==4.16.0\n',
                'duplicate_conflict.txt': 'fastapi==0.166.0\nfastapi==0.168.3\n',
                'unpinned.txt': 'fastapi\n',
            }
            for filename, content in cases.items():
                path = directory / filename
                path.write_text(content, encoding='utf-8')
                with self.subTest(filename=filename), self.assertRaises(DeclarationError):
                    parse_lock(path)

    def test_drift_examples_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            runtime = directory / 'requirements.txt'
            dev = directory / 'requirements-dev.txt'
            lock = directory / 'requirements-platform.lock'
            runtime.write_text('fastapi>=0.100.0\npydantic>=2.0\n', encoding='utf-8')
            dev.write_text('httpx>=0.23.0\n', encoding='utf-8')
            lock.write_text('fastapi==0.166.0\npydantic==2.14.4\nhttpx==0.29.0\n', encoding='utf-8')
            direct, pins = validate_declarations(runtime, dev, lock)
            self.assertEqual(set(direct), {'fastapi', 'pydantic', 'httpx'})
            self.assertEqual(len(pins), 3)

            # Locked version below the declared floor must fail with the exact names/versions.
            lock.write_text('fastapi==0.99.0\npydantic==2.14.4\nhttpx==0.29.0\n', encoding='utf-8')
            with self.assertRaises(DeclarationError) as caught:
                validate_declarations(runtime, dev, lock)
            self.assertIn('fastapi', str(caught.exception))
            self.assertIn('0.100.0', str(caught.exception))
            self.assertIn('0.99.0', str(caught.exception))

            # Missing lock entry must fail.
            lock.write_text('fastapi==0.166.0\npydantic==2.14.4\n', encoding='utf-8')
            with self.assertRaises(DeclarationError) as caught:
                validate_declarations(runtime, dev, lock)
            self.assertIn('httpx', str(caught.exception))

            # Bare direct requirement, duplicate direct name and unsupported option must fail clearly.
            lock.write_text('fastapi==0.166.0\npydantic==2.14.4\nhttpx==0.29.0\n', encoding='utf-8')
            bad_runtime_cases = (
                ('bare.txt', 'fastapi\npydantic>=2.0\n'),
                ('duplicate.txt', 'fastapi>=0.100.0\nfastapi>=0.100.0\n'),
                ('option.txt', '-r other.txt\nfastapi>=0.100.0\n'),
                ('range_invalid.txt', 'fastapi=>0.100.0\n'),
            )
            for filename, content in bad_runtime_cases:
                bad = directory / filename
                bad.write_text(content, encoding='utf-8')
                with self.subTest(filename=filename), self.assertRaises(DeclarationError):
                    validate_declarations(bad, dev, lock)


def _instruction_lines(path):
    """Yield non-comment text lines with trailing shell continuations joined."""
    if not path.is_file():
        raise DeclarationError(f'missing install-path file: {path}')
    pending = ''
    for raw in path.read_text(encoding='utf-8').splitlines():
        stripped = raw.strip()
        if not pending and (not stripped or stripped.startswith('#')):
            continue
        if raw.rstrip().endswith('\\'):
            pending += raw.rstrip()[:-1] + ' '
            continue
        line = (pending + raw).strip()
        pending = ''
        if line and not line.startswith('#'):
            yield line
    if pending.strip():
        yield pending.strip()


def _shell_segments(command):
    # Split simple build commands at shell chain separators. Install commands in
    # this repo do not quote &&/;/||, so a plain split is sufficient and keeps
    # parsing stdlib-only.
    return [segment.strip() for segment in re.split(r'\s*(?:&&|\|\||;)\s*', command)
            if segment.strip()]


def _pip_install_tokens(segment):
    tokens = shlex.split(segment)
    if tokens and tokens[0].upper() == 'RUN':
        tokens = tokens[1:]
    for index, token in enumerate(tokens):
        if token in ('pip', 'pip3') and index + 1 < len(tokens) and tokens[index + 1] == 'install':
            return tokens[:index], tokens[index + 2:]
    return None


def validate_install_command(segment, context):
    """Validate one pip install shell segment and return its requirement path(s).

    The canonical pinned lock is the only accepted install source. Direct
    declaration manifests (requirements.txt/requirements-dev.txt) and unpinned
    package arguments are rejected so deploy/Makefile paths cannot drift.
    """
    if any(name in segment for name in DIRECT_REQUIREMENT_NAMES):
        raise DeclarationError(
            f'{context}: install path references a direct-declaration manifest instead of {CANONICAL_LOCK_NAME}: {segment!r}')
    parsed = _pip_install_tokens(segment)
    if parsed is None:
        raise DeclarationError(f'{context}: cannot parse pip install command: {segment!r}')
    _prefix, after = parsed
    requirement_paths = []
    index = 0
    while index < len(after):
        token = after[index]
        if token in ('-r', '--requirement'):
            if index + 1 >= len(after):
                raise DeclarationError(f'{context}: -r/--requirement is missing its path: {segment!r}')
            requirement_paths.append(after[index + 1])
            index += 2
            continue
        if token.startswith('--requirement='):
            requirement_paths.append(token.split('=', 1)[1])
            index += 1
            continue
        if token in _PIP_VALUE_OPTIONS:
            if index + 1 >= len(after):
                raise DeclarationError(f'{context}: option {token!r} is missing its value in {segment!r}')
            index += 2
            continue
        if token.startswith('-'):
            index += 1
            continue
        raise DeclarationError(
            f'{context}: unpinned or extra package argument {token!r}; install only -r {CANONICAL_LOCK_NAME}')
    if not requirement_paths:
        raise DeclarationError(
            f'{context}: pip install must use -r {CANONICAL_LOCK_NAME}, got {segment!r}')
    for requirement_path in requirement_paths:
        if Path(requirement_path).name != CANONICAL_LOCK_NAME:
            raise DeclarationError(
                f'{context}: pip install requirement {requirement_path!r} is not the canonical {CANONICAL_LOCK_NAME}')
    return requirement_paths


def validate_makefile(path):
    """Return the lock paths installed by every Makefile pip install command."""
    installed = []
    for line_number, line in enumerate(_instruction_lines(path), 1):
        if not re.search(r'(?<![A-Za-z0-9_])pip3?\s+install\b', line):
            continue
        for segment in _shell_segments(line):
            if not re.search(r'(?<![A-Za-z0-9_])pip3?\s+install\b', segment):
                continue
            installed.extend(validate_install_command(segment, f'{path.name}:logical-line-{line_number}'))
    if not installed:
        raise DeclarationError(f'{path.name}: no pip install command found (expected canonical lock install)')
    return installed


def validate_dockerfile(path):
    """Validate COPY/install pairing for the canonical lock in one Dockerfile."""
    copied_lock_paths = set()
    installed = []
    for line_number, line in enumerate(_instruction_lines(path), 1):
        tokens = shlex.split(line)
        if not tokens:
            continue
        instruction = tokens[0].upper()
        if instruction == 'COPY':
            args = [token for token in tokens[1:] if not token.startswith('--')]
            if len(args) < 2:
                raise DeclarationError(f'{path.name}:logical-line-{line_number}: malformed COPY instruction: {line!r}')
            source, destination = args[-2], args[-1]
            if Path(source).name in DIRECT_REQUIREMENT_NAMES:
                raise DeclarationError(
                    f'{path.name}:logical-line-{line_number}: COPY must not use direct-declaration manifest {source!r}')
            if Path(source).name == CANONICAL_LOCK_NAME:
                copied_lock_paths.add(destination)
        elif instruction == 'RUN':
            for segment in _shell_segments(line):
                if not re.search(r'(?<![A-Za-z0-9_])pip3?\s+install\b', segment):
                    continue
                requirement_paths = validate_install_command(
                    segment, f'{path.name}:logical-line-{line_number}')
                for requirement_path in requirement_paths:
                    if requirement_path not in copied_lock_paths:
                        raise DeclarationError(
                            f'{path.name}:logical-line-{line_number}: pip install uses {requirement_path!r} '
                            f'but no preceding COPY installed the canonical lock there (copied: {sorted(copied_lock_paths)})')
                    installed.append(requirement_path)
    if not copied_lock_paths:
        raise DeclarationError(f'{path.name}: missing COPY {CANONICAL_LOCK_NAME}')
    if not installed:
        raise DeclarationError(f'{path.name}: no pip install command found for {CANONICAL_LOCK_NAME}')
    return installed


def validate_dockerignore(path):
    """If a Dockerfile.dockerignore uses an allowlist, it must allow the lock."""
    if not path.is_file():
        return
    patterns = [line.strip() for line in path.read_text(encoding='utf-8').splitlines()
                if line.strip() and not line.strip().startswith('#')]
    if patterns and patterns[0] == '*' and f'!{CANONICAL_LOCK_NAME}' not in patterns:
        raise DeclarationError(
            f'{path.name}: allowlist dockerignore must include !{CANONICAL_LOCK_NAME} so the canonical lock reaches the build context')


def validate_install_paths(root=ROOT):
    """Validate Makefile + every deploy Dockerfile/ignore use the canonical lock."""
    result = {
        'Makefile': validate_makefile(root / 'Makefile'),
        'deploy/render/Dockerfile': validate_dockerfile(root / 'deploy/render/Dockerfile'),
        'deploy/mining-demo/Dockerfile': validate_dockerfile(root / 'deploy/mining-demo/Dockerfile'),
        'deploy/workflows/Dockerfile': validate_dockerfile(root / 'deploy/workflows/Dockerfile'),
        'deploy/fly/Dockerfile': validate_dockerfile(root / 'deploy/fly/Dockerfile'),
    }
    for relative in ('deploy/render/Dockerfile', 'deploy/mining-demo/Dockerfile', 'deploy/workflows/Dockerfile',
                     'deploy/fly/Dockerfile'):
        validate_dockerignore(root / (relative + '.dockerignore'))
    return result


class DependencyInstallPathTests(unittest.TestCase):
    """A31: every Makefile/Dockerfile install path must use the canonical lock."""

    def test_all_install_paths_use_canonical_pinned_lock(self):
        installed = validate_install_paths(ROOT)
        self.assertEqual(installed['Makefile'], [CANONICAL_LOCK_NAME])
        for relative in ('deploy/render/Dockerfile', 'deploy/mining-demo/Dockerfile',
                         'deploy/workflows/Dockerfile', 'deploy/fly/Dockerfile'):
            self.assertEqual(installed[relative], [f'/app/{CANONICAL_LOCK_NAME}'])
        # The lock installed by every path must still be exact pins and satisfy
        # every direct runtime/dev declaration.
        direct, pins = validate_declarations(REQUIREMENTS, DEV_REQUIREMENTS, LOCK)
        self.assertEqual(set(direct), {'fastapi', 'pydantic', 'httpx'})
        for name in direct:
            self.assertIn(name, pins)

    def test_install_path_drift_examples_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            lock_name = CANONICAL_LOCK_NAME

            good_makefile = directory / 'Makefile'
            good_makefile.write_text(
                f'setup:\n\tpython -m pip install -r {lock_name}\n', encoding='utf-8')
            self.assertEqual(validate_makefile(good_makefile), [lock_name])

            bad_makefiles = {
                'direct.txt': 'setup:\n\tpython -m pip install -r requirements.txt\n',
                'dev.txt': 'setup:\n\tpython -m pip install -r requirements-dev.txt\n',
                'unpinned.txt': 'setup:\n\tpython -m pip install fastapi\n',
                'mixed.txt': f'setup:\n\tpython -m pip install -r {lock_name} fastapi\n',
                'missing.txt': 'setup:\n\tpython -m pip install --no-deps fastapi\n',
            }
            for filename, content in bad_makefiles.items():
                bad = directory / filename
                bad.write_text(content, encoding='utf-8')
                with self.subTest(makefile=filename), self.assertRaises(DeclarationError):
                    validate_makefile(bad)

            good_dockerfile = directory / 'Dockerfile'
            good_dockerfile.write_text(
                'FROM python:3.12-slim\n'
                f'COPY {lock_name} /app/{lock_name}\n'
                f'RUN pip install --no-cache-dir -r /app/{lock_name}\n',
                encoding='utf-8')
            self.assertEqual(validate_dockerfile(good_dockerfile), [f'/app/{lock_name}'])

            bad_dockerfiles = {
                'direct.txt': (
                    'FROM python:3.12-slim\n'
                    'COPY requirements.txt /app/requirements.txt\n'
                    'RUN pip install -r /app/requirements.txt\n'),
                'dev.txt': (
                    'FROM python:3.12-slim\n'
                    'COPY requirements-dev.txt /app/requirements-dev.txt\n'
                    'RUN pip install -r /app/requirements-dev.txt\n'),
                'unpinned.txt': (
                    'FROM python:3.12-slim\n'
                    f'COPY {lock_name} /app/{lock_name}\n'
                    'RUN pip install fastapi\n'),
                'mixed.txt': (
                    'FROM python:3.12-slim\n'
                    f'COPY {lock_name} /app/{lock_name}\n'
                    f'RUN pip install -r /app/{lock_name} fastapi\n'),
                'missing_copy.txt': (
                    'FROM python:3.12-slim\n'
                    f'RUN pip install -r /app/{lock_name}\n'),
                'wrong_dest.txt': (
                    'FROM python:3.12-slim\n'
                    f'COPY {lock_name} /tmp/{lock_name}\n'
                    f'RUN pip install -r /app/{lock_name}\n'),
            }
            for filename, content in bad_dockerfiles.items():
                bad = directory / filename
                bad.write_text(content, encoding='utf-8')
                with self.subTest(dockerfile=filename), self.assertRaises(DeclarationError):
                    validate_dockerfile(bad)

            good_ignore = directory / 'Dockerfile.dockerignore'
            good_ignore.write_text(f'*\n!{lock_name}\n!corridor_lifeline/\n', encoding='utf-8')
            validate_dockerignore(good_ignore)
            bad_ignore = directory / 'Dockerfile.dockerignore'
            bad_ignore.write_text('*\n!corridor_lifeline/\n', encoding='utf-8')
            with self.assertRaises(DeclarationError):
                validate_dockerignore(bad_ignore)


if __name__ == '__main__':
    unittest.main()
