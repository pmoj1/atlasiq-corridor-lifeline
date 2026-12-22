"""A442 production honesty guard: deterministic backend/docs policy checks.

Scans backend Python/scripts and backend docs (never frontend assets/UI/styles/
templates) for forbidden production claims and secret patterns. No network,
no provider calls, no writes; synthetic temp/sample self-checks only.

The explicitly allowlisted synthetic-labelled local demo seed from A424 is
``scripts/seed_demo_tenant.py``. It is permitted to contain clearly labelled
synthetic demo identity/email/tenant wording, but it is still scanned for
secrets and hardcoded passwords, and it must never be imported/served by the
production backend. Everything else must follow the same honest-labelling
and no-fabricated-customer/pilot rules as production backend/docs.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]

# Explicit, documented allowlist from A424 (see checklist section "Allowlist").
ALLOWLISTED_SYNTHETIC_DEMO_SEED = "scripts/seed_demo_tenant.py"
ALLOWLIST = {ALLOWLISTED_SYNTHETIC_DEMO_SEED: (
    "A424 local-only synthetic demo seed; explicitly labelled SYNTHETIC/NOT REAL, "
    "reserved example.invalid email, hidden/stdin password, never bundled/served "
    "by production frontend/backend")}
CHECKLIST_PATH = ROOT / "docs/agent-team/demo-data-removal-checklist.md"

# Files outside the backend/docs scope: dashboard/frontend assets are parked for
# Codex and intentionally not scanned here.
FRONTEND_DIR_NAMES = {
    "dashboard_assets", "website", "desktop", "macos", "creative",
    "business-brand-kit", "research", "fixtures", "artifacts", "output",
}

CUSTOMER_CLAIM_PATTERNS = (
    re.compile(
        r"(?i)\b(?:trusted by|chosen by|used by|relied on by)\s+(?:over\s+)?"
        r"(?:[1-9]\d*\+?|several|many|multiple|dozens|hundreds|leading|major|top|"
        r"our|real|live|paying|wa|australian)\b[^.\n]{0,80}\b"
        r"(?:mining\s+companies|companies|mines|operators|sites|customers|clients|pilots)\b"),
    re.compile(
        r"(?i)\b(?:we|atlasiq)\s+(?:currently\s+|already\s+)?"
        r"(?:serve|serves|have|has|count|counts|support|supports|onboarded|signed|"
        r"work with|works with)\s+(?:over\s+)?"
        r"(?:[1-9]\d*\+?|several|many|multiple|dozens|hundreds|paying|live|active|"
        r"real|existing)\b[^.\n]{0,60}\b"
        r"(?:customers|clients|pilots|operators|mines|mining companies|companies)\b"),
    re.compile(
        r"(?i)\b(?:our|existing|current|live|paying|active)\s+"
        r"(?:mining\s+)?(?:customers|clients|pilots|operators)\b"),
    re.compile(
        r"(?i)\b[1-9]\d*\+?\s+(?:wa\s+|australian\s+|mining\s+)?"
        r"(?:customers|clients|pilots|operators|mines|companies)\s+"
        r"(?:trust|use|rely|are live|are active|signed|onboarded|deployed)\b"),
    re.compile(
        r"(?i)\b(?:customer testimonials?|customer case stud(?:y|ies)|"
        r"pilot testimonials?|pilot case stud(?:y|ies)|customer logos?|"
        r"logo wall|trusted by industry leaders)\b"),
    re.compile(
        r"(?i)\b(?:we|atlasiq)\s+(?:have|has)\s+(?:signed|closed|onboarded)\s+"
        r"(?:[1-9]\d*|several|multiple|many)\s+(?:paid\s+)?"
        r"(?:pilots?|customers?|clients?|contracts?)\b"),
)
CLAIM_NEGATION_OR_HEDGE = re.compile(
    r"(?i)\b(?:no|not|never|zero|none|without|neither|nor|cannot|can't|won't|"
    r"isn't|aren't|doesn't|don't|didn't|unverified|unknown|future|proposed|"
    r"proposal|target|planned|plan|draft|mock|fictional|synthetic|example|"
    r"placeholder|whether|unresolved|needs review|blocked|conditional|may|might|"
    r"could|would|should|if|unless|until|pending|hypothetical)\b")

SYNTHETIC_AS_REAL_PATTERNS = (
    re.compile(
        r"(?i)\b(?:synthetic|demo|mock|fictional|simulated)\s+"
        r"(?:data|readings?|tenants?|sites?|mines?|suppliers?|inventory|"
        r"telemetry|measurements?|records?|scenario)\b[^.\n]{0,50}\b"
        r"(?:is|are|is presented as|are presented as|is shown as|are shown as|"
        r"is treated as|are treated as|is reported as|are reported as)\s+"
        r"(?:real|actual|live|verified|production)\b"),
    re.compile(
        r"(?i)\b(?:present(?:s|ed)?|treat(?:s|ed)?|label(?:s|led)?|show(?:s|n)?|"
        r"report(?:s|ed)?)\s+(?:(?:our|the|these|those)\s+)?"
        r"(?:(?:synthetic|demo|mock|fictional|simulated)\s+){1,2}"
        r"(?:data|readings?|tenants?|sites?|mines?|suppliers?|inventory|telemetry|"
        r"measurements?|records?|scenario)\s+(?:as|to be)\s+"
        r"(?:real|actual|live|verified|production)\b"),
)
SYNTHETIC_AS_REAL_SKIP = re.compile(
    r"(?i)\b(?:no|not|never|zero|none|without|neither|nor|cannot|can't|won't|"
    r"isn't|aren't|doesn't|don't|didn't|unverified|unknown|future|proposed|"
    r"proposal|target|planned|plan|draft|placeholder|whether|unresolved|blocked|"
    r"conditional|may|might|could|would|should|if|unless|until|pending|"
    r"hypothetical|labeled|labelled)\b")

SECRET_PATTERNS = (
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),
    ("sk-style API key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("Slack token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("Google API key", re.compile(r"AIza[0-9A-Za-z_\-]{20,}")),
    ("Stripe key", re.compile(r"\b(?:sk|pk)_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("JWT-shaped token", re.compile(
        r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("credentials in URL", re.compile(r"https?://[^\s/:@]+:[^\s/@]+@")),
    ("quoted password/secret assignment", re.compile(
        r"(?i)\b(?:password|passwd|api[_-]?key|secret|token)\b\s*[:=]\s*"
        r"[\"'][^\"'\n]{8,}[\"']")),
    ("secret-bearing env assignment", re.compile(
        r"(?im)^\s*(?:export\s+)?(?:ATLASIQ_ACCESS_TOKEN|OPENAI_API_KEY|"
        r"AWS_SECRET_ACCESS_KEY|GITHUB_TOKEN)\s*=\s*[\"']?[A-Za-z0-9_\-]{12,}")),
)

AUTH_BACKEND_FILES = (
    "corridor_lifeline/tenant_auth.py",
    "corridor_lifeline/mining_server.py",
    "corridor_lifeline/cloud_server.py",
    "corridor_lifeline/pilot_admin.py",
    "corridor_lifeline/pilot_tenant_provisioning.py",
    "corridor_lifeline/pilot_credential_rotation.py",
    "corridor_lifeline/runtime_config.py",
    "scripts/atlasiq",
)
AUTH_FORBIDDEN_PATTERNS = (
    ("inbox", re.compile(r"(?i)\binbox\b")),
    ("demo code", re.compile(
        r"(?i)\b(?:demo|master|magic|universal|fixed|default|backdoor)[ _-]?"
        r"(?:code|otp|passcode)\b")),
    ("demo/inbox credential", re.compile(
        r"(?i)\b(?:demo|inbox)[ _-]?(?:inbox|code|otp|passcode|credential|auth)\b")),
    ("auth bypass", re.compile(
        r"(?i)\b(?:bypass|skip)[ _-]?(?:auth|login|verification|confirmation|code|otp|csrf)\b")),
    ("backdoor/magic bypass", re.compile(
        r"(?i)\b(?:backdoor|magic[ _-]?link|always[ _-]?valid|hardcoded[ _-]?code)\b")),
    ("six-digit literal code", re.compile(r"[\"'][0-9]{6}[\"']")),
    ("bare six-digit literal", re.compile(r"(?<![\w.])[0-9]{6}(?![\w.])")),
)
SYNTHETIC_IDENTITY_RE = re.compile(
    r"(?i)(?:[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9.-]+\.invalid)\b|"
    r"synthetic\.demo\.admin|SYNTHETIC DEMO TENANT)")
FILE_SYNTHETIC_LABEL = re.compile(
    r"(?i)\b(?:synthetic|demo|fixture|simulated|fictional|not real|"
    r"placeholder|mock)\b")


def backend_files():
    """Return scoped backend Python/script files, excluding frontend assets."""
    files = []
    for path in (ROOT / "corridor_lifeline").rglob("*.py"):
        if any(part in FRONTEND_DIR_NAMES for part in path.parts):
            continue
        files.append(path)
    for path in (ROOT / "scripts").rglob("*"):
        if path.is_file() and (path.suffix == ".py" or path.name == "atlasiq"):
            files.append(path)
    return sorted(set(files))


def doc_files():
    """Return backend documentation/contract files, never frontend assets."""
    files = [ROOT / "README.md", ROOT / "AGENTS.md"]
    for folder, patterns in (
            ("docs", ("*.md", "*.json")),
            ("cli", ("*.md",)),
            ("deploy", ("*.md",))):
        base = ROOT / folder
        if not base.exists():
            continue
        for pattern in patterns:
            files.extend(base.rglob(pattern))
    return sorted({path for path in files if path.is_file()})


def scoped_files():
    return backend_files() + doc_files()


def iter_lines(paths):
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            yield path, lineno, line


def _relative(path):
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def customer_claim_violations(paths):
    violations = []
    for path, lineno, line in iter_lines(paths):
        for pattern in CUSTOMER_CLAIM_PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            window = line[max(0, match.start() - 70):match.end() + 70]
            if CLAIM_NEGATION_OR_HEDGE.search(window):
                continue
            violations.append((_relative(path), lineno, match.group(0)))
            break
    return violations


def synthetic_as_real_violations(paths):
    violations = []
    for path, lineno, line in iter_lines(paths):
        for pattern in SYNTHETIC_AS_REAL_PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            window = line[max(0, match.start() - 60):match.end() + 60]
            if SYNTHETIC_AS_REAL_SKIP.search(window):
                continue
            violations.append((_relative(path), lineno, match.group(0)))
            break
    return violations


def secret_violations(paths):
    violations = []
    for path, lineno, line in iter_lines(paths):
        for name, pattern in SECRET_PATTERNS:
            if pattern.search(line):
                violations.append((_relative(path), lineno, name))
    return violations


def auth_demo_code_violations(paths):
    violations = []
    for path in paths:
        rel = _relative(path)
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for name, pattern in AUTH_FORBIDDEN_PATTERNS:
                if name == "bare six-digit literal" and path.suffix != ".py":
                    continue
                if pattern.search(line):
                    violations.append((rel, lineno, name))
    return violations


class ProductionHonestyGuardTests(unittest.TestCase):
    def test_scope_backend_and_docs_only_with_explicit_a424_allowlist(self):
        backend = backend_files()
        docs = doc_files()
        self.assertGreater(len(backend), 100)
        self.assertGreater(len(docs), 50)
        for path in backend + docs:
            relative = path.relative_to(ROOT)
            self.assertFalse(any(part in FRONTEND_DIR_NAMES for part in relative.parts),
                             f"frontend/asset path entered scope: {relative}")
            self.assertNotEqual(relative.parts[0], "tests")
        allow_path = ROOT / ALLOWLISTED_SYNTHETIC_DEMO_SEED
        self.assertIn(allow_path, backend)
        self.assertEqual(set(ALLOWLIST), {ALLOWLISTED_SYNTHETIC_DEMO_SEED})
        self.assertIn("A424", ALLOWLIST[ALLOWLISTED_SYNTHETIC_DEMO_SEED])
        self.assertIn("synthetic", ALLOWLIST[ALLOWLISTED_SYNTHETIC_DEMO_SEED].lower())
        seed_text = allow_path.read_text(encoding="utf-8")
        for marker in (
                "SYNTHETIC DEMO TENANT", "NOT REAL",
                'DEMO_ADMIN_EMAIL = "synthetic.demo.admin@example.invalid"',
                "SYNTHETIC_LABEL = (",
                '"synthetic": True', "synthetic_seed_version"):
            self.assertIn(marker, seed_text)
        self.assertNotRegex(
            seed_text,
            r"(?i)\b(?:DEMO_)?PASSWORD\s*=\s*[\"'][^\"'\n]+[\"']")
        # The local demo seed must never be imported/wired into production backend.
        for path in backend:
            if path == allow_path:
                continue
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(
                text,
                r"(?i)(?:from\s+[\w.]+\s+import\s+[^\n]*seed_demo_tenant|"
                r"import\s+seed_demo_tenant|seed_demo_tenant\.seed_demo_tenant\()",
                f"production file references A424 seed: {_relative(path)}")

    def test_no_invented_customer_or_pilot_claims(self):
        violations = customer_claim_violations(scoped_files())
        self.assertEqual(violations, [], f"fabricated customer/pilot claims: {violations}")
        for sample in (
                "Trusted by 40 WA mining companies since 2024.",
                "We serve 12 paying customers across the Pilbara.",
                "Our pilots include three mine sites.",
                "Read our customer case study for proof.",
                "50 mining companies use AtlasIQ every day."):
            self.assertTrue(customer_claim_violations_for_text(sample), sample)
        for honest in (
                "No customers or pilots exist; prototype with synthetic data only.",
                "We do not claim real customers, signed pilots or revenue.",
                "Target: 1 paid pilot signed by end of February 2027 (proposal only)."):
            self.assertFalse(customer_claim_violations_for_text(honest), honest)

    def test_synthetic_data_never_presented_as_real_and_demo_surface_gated(self):
        violations = synthetic_as_real_violations(scoped_files())
        self.assertEqual(violations, [], f"unlabelled synthetic-as-real claims: {violations}")
        for sample in (
                "Our synthetic demo data is verified production telemetry.",
                "Synthetic demo readings are real customer records.",
                "We present synthetic demo readings as real measurements."):
            self.assertTrue(synthetic_as_real_violations_for_text(sample), sample)
        server = (ROOT / "corridor_lifeline/mining_server.py").read_text(encoding="utf-8")
        self.assertRegex(
            server,
            r"mode\s*=\s*'pilot'\s+if\s+self\.pilot_only\s+else\s+'synthetic'")
        self.assertIn("'mode': 'synthetic'", server)
        blocked = re.search(
            r"PILOT_ONLY_BLOCKED_EXACT\s*=\s*frozenset\(\{([^}]*)\}\)", server,
            re.S)
        self.assertIsNotNone(blocked)
        for route in ("/api/login", "/api/historical-replays", "/evidence-replays",
                      "/sissingue-replay", "/reroute-demo"):
            self.assertIn(route, blocked.group(1))
        gate = re.search(r"def pilot_only_blocked\(self, path\):.*?(?=\n    def )",
                         server, re.S)
        self.assertIsNotNone(gate)
        for fragment in ("/office", "/api/mining", "/api/v1",
                         "/assets/evidence-replays", "/assets/reroute-demo"):
            self.assertIn(fragment, gate.group(0))

    def test_demo_inbox_or_hardcoded_auth_codes_absent_from_backend_auth_paths(self):
        auth_paths = [ROOT / name for name in AUTH_BACKEND_FILES]
        for path in auth_paths:
            self.assertTrue(path.is_file(), path)
        violations = auth_demo_code_violations(auth_paths)
        self.assertEqual(violations, [], f"auth demo/inbox/bypass code smells: {violations}")
        self.assertTrue(auth_demo_code_violations_for_text(
            "demo inbox code = '123456'"))
        self.assertTrue(auth_demo_code_violations_for_text("bypass_verification = True"))
        self.assertFalse(auth_demo_code_violations_for_text(
            "code = '%06d' % secrets.randbelow(1_000_000)"))
        tenant_auth = (ROOT / "corridor_lifeline/tenant_auth.py").read_text(
            encoding="utf-8")
        self.assertIn("secrets.randbelow(1_000_000)", tenant_auth)
        self.assertIn("_hash_password(code, self._iterations)", tenant_auth)
        self.assertIn("code_hash TEXT NOT NULL", tenant_auth)
        self.assertIn("max_attempts", tenant_auth)
        # The A424 seed is explicitly allowlisted only as a labelled local demo
        # utility; it still must not contain fixed/hardcoded credential values.
        seed_text = (ROOT / ALLOWLISTED_SYNTHETIC_DEMO_SEED).read_text(
            encoding="utf-8")
        self.assertFalse(auth_demo_code_violations_for_text(
            seed_text, include_bare=False))

    def test_no_secret_patterns_in_backend_and_docs(self):
        violations = secret_violations(scoped_files())
        self.assertEqual(violations, [], f"secret-like patterns found: {violations}")
        aws_sample = "AKIA" + "ABCDEFGHIJKLMNOP"
        github_sample = "ghp_" + "A" * 24
        key_header = "-----BEGIN " + "PRIVATE KEY-----"
        sk_sample = "sk-" + "A" * 24
        creds_url = "https://" + "user" + ":" + "syntheticpass" + "@example.invalid"
        password_literal = "password = " + "'synthetic-example-value'"
        for sample in (aws_sample, github_sample, key_header, sk_sample, creds_url,
                       password_literal):
            self.assertTrue(secret_violations_for_text(sample), sample)
        # Allowlisted demo seed does not bypass secret scanning.
        seed_text = (ROOT / ALLOWLISTED_SYNTHETIC_DEMO_SEED).read_text(
            encoding="utf-8")
        self.assertEqual(secret_violations_for_text(seed_text), [])

    def test_synthetic_reserved_identities_are_labelled_or_a424_allowlisted(self):
        for path in backend_files():
            text = path.read_text(encoding="utf-8")
            hits = [line for line in text.splitlines()
                    if SYNTHETIC_IDENTITY_RE.search(line)]
            if not hits:
                continue
            relative = _relative(path)
            self.assertIn(
                relative,
                {ALLOWLISTED_SYNTHETIC_DEMO_SEED,
                 "corridor_lifeline/pilot_backup_drill.py",
                 "scripts/load_check.py"},
                f"unexpected synthetic identity in {relative}")
            self.assertTrue(FILE_SYNTHETIC_LABEL.search(text),
                            f"synthetic identity unlabelled in {relative}")
            if relative == ALLOWLISTED_SYNTHETIC_DEMO_SEED:
                self.assertIn("SYNTHETIC DEMO", text)
        # A production backend module must never hardcode the A424 demo email.
        for path in backend_files():
            if _relative(path) == ALLOWLISTED_SYNTHETIC_DEMO_SEED:
                continue
            self.assertNotIn("synthetic.demo.admin@example.invalid",
                             path.read_text(encoding="utf-8"),
                             f"A424 demo identity leaked into {_relative(path)}")

    def test_removal_checklist_lists_dashboard_demo_artefacts_and_actions(self):
        self.assertTrue(CHECKLIST_PATH.is_file(), CHECKLIST_PATH)
        checklist = CHECKLIST_PATH.read_text(encoding="utf-8")
        for expected in (
                "NOT YET READY FOR PILOTS", "Codex",
                "ATLASIQ_PILOT_ONLY=true", "/api/pilot/*",
                "scripts/seed_demo_tenant.py",
                "dashboard_assets/reroute-demo.html",
                "dashboard_assets/reroute-demo.js",
                "dashboard_assets/sissingue-replay.html",
                "dashboard_assets/sissingue-replay.js",
                "dashboard_assets/evidence-replays.html",
                "dashboard_assets/evidence-replays.js",
                "dashboard_assets/office/",
                "dashboard_assets/atlas-navigation.js",
                "dashboard_assets/mining.html",
                "dashboard_assets/mining.js",
                "loadDemo", "/api/mining/demo",
                "Start Mining Demo.command"):
            self.assertIn(expected, checklist)
        self.assertIn("Allowlist", checklist)
        self.assertIn("A424", checklist)


def customer_claim_violations_for_text(text):
    return customer_claim_violations([_TextPath(text)])


def synthetic_as_real_violations_for_text(text):
    return synthetic_as_real_violations([_TextPath(text)])


def secret_violations_for_text(text):
    return secret_violations([_TextPath(text)])


def auth_demo_code_violations_for_text(text, *, include_bare=True):
    violations = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for name, pattern in AUTH_FORBIDDEN_PATTERNS:
            if name == "bare six-digit literal" and not include_bare:
                continue
            if pattern.search(line):
                violations.append(("<text>", lineno, name))
    return violations


class _TextPath:
    """Minimal path stand-in so scanners can self-test sample text offline."""

    def __init__(self, text):
        self._text = text

    def read_text(self, encoding="utf-8"):
        return self._text

    def relative_to(self, _root):
        return Path("<sample>")


if __name__ == "__main__":
    unittest.main()
