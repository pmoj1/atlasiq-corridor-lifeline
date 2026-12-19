"""Drift guard for dependency declarations (A22).

Stdlib-only checks over the real files in the repo:
- requirements.txt and requirements-dev.txt are direct requirements with a
  floor or exact pin (not bare names).
- requirements-platform.lock contains only exact ``name==version`` pins, with
  no duplicate or conflicting pins.
- Every direct requirement is present in the lock and its locked version
  satisfies its floor/pin.

The guard intentionally does not install packages or edit any file. If a
declaration and the lock disagree, the test fails with the exact names and
versions rather than letting the files drift apart.
"""
from pathlib import Path
import re
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / 'requirements.txt'
DEV_REQUIREMENTS = ROOT / 'requirements-dev.txt'
LOCK = ROOT / 'requirements-platform.lock'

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


if __name__ == '__main__':
    unittest.main()
