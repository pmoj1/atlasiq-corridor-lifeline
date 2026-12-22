"""A454 pilot-readiness gate evidence guard.

Deterministic docs-only checks over
``docs/agent-team/pilot-readiness-gate-evidence.md``. No network, no writes,
no provider calls, no secret values; synthetic/local text checks only.

The guard pins the honesty of the A454 refresh:
- ``NOT YET READY FOR PILOTS`` is retained;
- no gate box is ticked without evidence (in fact none is ticked);
- every A454 gate box is evidence-linked to landed A-numbers/files and has an
  explicit residual fail/unproven clause;
- the founder gates remain one list (Fly token secure-entry/deployment/DNS/SMTP
  secrets, pricing, Codex frontend, buyer sending approval with outreach PAUSED
  since Jaydeane 2026-12-21 02:08 AWST);
- the Tendai-verified 2142 tests OK skipped=1 at ``f8dd0ff`` baseline is cited
  as Tendai's verification, not as an A454 rerun;
- historical sections and the A254 refresh remain preserved.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs" / "agent-team"
EVIDENCE_DOC = DOCS / "pilot-readiness-gate-evidence.md"
FOUNDER_GATES = DOCS / "founder-gates.md"
AGENT_COMMS = DOCS / "AGENT-COMMS.md"
TASK_BOARD = DOCS / "TASK-BOARD.md"

SECTION6_MARKER = "## 6. A454 pilot-readiness gate evidence refresh"
CHECKBOX_LINE = re.compile(r"^- \[([ xX])\] \*\*(.+?)\*\* — (.*)$")
ARTIFACT_TOKEN = re.compile(r"`((?:corridor_lifeline|tests|docs|scripts)/[A-Za-z0-9_./-]+)`")
COMMIT_TOKEN = re.compile(r"`([0-9a-f]{7,40})`")

EXPECTED_LANDED_ARTIFACTS = (
    "corridor_lifeline/mining_server.py",
    "corridor_lifeline/pilot_invites.py",
    "corridor_lifeline/pilot_password_resets.py",
    "corridor_lifeline/pilot_mfa_totp.py",
    "corridor_lifeline/pilot_backup_drill.py",
    "corridor_lifeline/pilot_deploy_preflight.py",
    "corridor_lifeline/pilot_support_tickets.py",
    "corridor_lifeline/pilot_support_sla.py",
    "corridor_lifeline/pilot_privacy_evidence.py",
    "corridor_lifeline/pilot_success_metrics.py",
    "tests/test_pilot_invites.py",
    "tests/test_pilot_password_resets.py",
    "tests/test_pilot_mfa_totp.py",
    "tests/test_pilot_backup_drill.py",
    "tests/test_pilot_deploy_preflight.py",
    "tests/test_production_honesty_guard.py",
    "tests/test_cli_backend_integration.py",
    "tests/test_pilot_corridor_routes.py",
    "docs/api/pilot-openapi.json",
    "docs/agent-team/dashboard-api-contract.md",
    "docs/agent-team/demo-data-removal-checklist.md",
    "docs/agent-team/pilot-onboarding-backend-checklist.md",
    "docs/agent-team/cli-integration-evidence.md",
    "docs/agent-team/founder-gates.md",
)

EXPECTED_LANDED_COMMITS = (
    "f8dd0ff",   # A445 DONE / Tendai baseline
    "5ffd17a",   # A438 routes
    "a14d796",   # A438 DONE
    "c5b7a52",   # A439 invites
    "16e3e3f",   # A440 backup drill
    "f6b7f2c",   # A441 onboarding checklist
    "158ea3d",   # A442 honesty guard
    "72a096a",   # A443 CLI integration
    "9f5bb09",   # A444 password resets
    "4c4256a",   # A445 MFA TOTP
    "23d0209",   # A446 support tickets
    "15afbe8",   # A447 permit hygiene test fix
    "541ef6b",   # A449 support SLA
    "62d21a8",   # A450 privacy evidence
    "c24c647",   # A451 success metrics
    "0c82a3d",   # A452 deployment preflight
    "50a4f91",   # A452 DONE
    "fa1ad0f",   # A11 buyer packet preparation
)

EXPECTED_GATE_BOXES = (
    "Auth / tenancy",
    "Ingestion / runway",
    "Backup / restore",
    "API contract",
    "Onboarding checklist",
    "CLI / load",
    "Buyer packet",
    "Support / privacy / success metrics / deployment preflight (supplementary evidence, not a cleared gate)",
)

FOUNDER_ITEMS = (
    ("Fly token secure-entry / deployment / DNS / SMTP secrets",
     ("Fly token", "secure-entry", "deployment", "DNS", "SMTP", "secrets",
      "G02", "G09", "no deployment")),
    ("Pricing", ("Pricing", "G05", "proposals only", "no signed pilot")),
    ("Codex frontend", ("Codex frontend", "G07", "parked for Codex",
                        "Safari/WebKit")),
    ("Buyer sending approval", ("Buyer sending approval", "G01",
                                "NOT APPROVED — NOT SENT",
                                "PAUSED since Jaydeane 2026-12-21 02:08 AWST")),
)

FORBIDDEN_SECTION6_PATTERNS = (
    ("secret assignment", re.compile(r"(?i)\b(?:FLY_API_TOKEN|SMTP_PASSWORD|OPENAI_API_KEY|ATLASIQ_ACCESS_TOKEN)\s*[=:]\s*\S")),
    ("secret-like token", re.compile(r"\b(?:sk-[A-Za-z0-9]{10,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,})")),
    ("email address", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("marketing customer claim", re.compile(r"(?i)\b(?:trusted by|chosen by|used by|relied on by)\s+(?:over\s+)?(?:[1-9]\d*\+?|several|many|multiple|dozens|hundreds|leading|major|top|our|real|live|paying)\b")),
)


def _doc_text() -> str:
    return EVIDENCE_DOC.read_text(encoding="utf-8")


def _section6(text: str) -> str:
    index = text.find(SECTION6_MARKER)
    if index == -1:
        raise AssertionError("A454 section 6 heading is missing")
    return text[index:]


class PilotGateEvidenceGuardTests(unittest.TestCase):
    def test_doc_file_and_historical_sections_preserved(self):
        self.assertTrue(EVIDENCE_DOC.is_file())
        self.assertTrue(FOUNDER_GATES.is_file())
        text = _doc_text()
        for heading in (
            "## 1. Evidence basis and reading notes",
            "## 2. Gate evidence matrix",
            "## 3. Still-open lanes and residual engineering gaps",
            "## 4. Jaydeane-only blockers — one list",
            "## 5. Verdict and required next actions",
        ):
            self.assertIn(heading, text)
        self.assertIn("A254 refreshed this pack docs-only at claim", text)
        self.assertIn("NOT YET READY FOR PILOTS", text)
        self.assertIn("## 4. Jaydeane-only blockers — one list", text)
        self.assertIn("docs/agent-team/founder-gates.md", text)

    def test_a454_verdict_and_tendai_baseline_stated_honestly(self):
        section = _section6(_doc_text())
        self.assertIn("**VERDICT: NOT YET READY FOR PILOTS.**", section)
        self.assertIn(
            "Tendai-verified baseline: 2142 tests OK, skipped=1 at `f8dd0ff`",
            section,
        )
        self.assertIn("A454 did not rerun the long full suite", section)
        self.assertIn("invents no counts", section)
        self.assertIn("origin/main truth at/after `f8dd0ff`", section)
        self.assertIn("snapshot `616f561f5697c4f3762bd8ae1b1a710e87608728`", section)

    def test_no_gate_box_is_ticked_anywhere(self):
        text = _doc_text()
        self.assertNotRegex(text, r"(?m)^\s*- \[[xX]\]")
        self.assertNotIn("✅", text)
        self.assertNotIn("✔", text)

    def test_a454_gate_boxes_are_evidence_linked_and_unchecked(self):
        section = _section6(_doc_text())
        boxes = []
        for line in section.splitlines():
            match = CHECKBOX_LINE.match(line)
            if match:
                boxes.append((match.group(1), match.group(2), match.group(3)))
        self.assertEqual(len(boxes), len(EXPECTED_GATE_BOXES), boxes)
        self.assertEqual(tuple(box[1] for box in boxes), EXPECTED_GATE_BOXES)
        for state, title, body in boxes:
            with self.subTest(gate=title):
                self.assertEqual(state, " ")
                self.assertIn("Evidence-linked landed A-numbers/files", body)
                self.assertRegex(body, r"\bA\d{2,3}\b")
                self.assertIn("Still fails / unproven", body)
                self.assertIn("`", body)
                self.assertIn("A4", body)

    def test_gate_boxes_cite_existing_repo_artifacts(self):
        section = _section6(_doc_text())
        cited = set(ARTIFACT_TOKEN.findall(section))
        self.assertTrue(cited)
        for missing in sorted(EXPECTED_LANDED_ARTIFACTS):
            with self.subTest(artifact=missing):
                self.assertIn(missing, cited)
                self.assertTrue((ROOT / missing).exists(), missing)
        for token in sorted(cited):
            with self.subTest(cited=token):
                self.assertTrue((ROOT / token).exists(), token)
                self.assertNotRegex(token, r"(?i)frontend|dashboard_assets|website|\.css$|\.html$|\.tsx?$")

    def test_founder_gates_are_one_list_with_paused_buyer_outreach(self):
        section = _section6(_doc_text())
        heading = "### A454 founder gates — one list (all open; none cleared by A454)"
        self.assertIn(heading, section)
        after_heading = section.split(heading, 1)[1]
        founder_block = after_heading.split(
            "**Other founder gates in the same register", 1)[0]
        numbered = re.findall(r"(?m)^\d+\. \*\*(.+?)\*\*", founder_block)
        self.assertEqual(len(numbered), 4, numbered)
        for index, (label, needles) in enumerate(FOUNDER_ITEMS, 1):
            marker = "%d. **%s" % (index, label)
            with self.subTest(founder_gate=label):
                self.assertIn(marker, founder_block)
                start = founder_block.index(marker)
                next_marker = "\n%d. **" % (index + 1)
                end = founder_block.find(next_marker, start)
                item_text = founder_block[start:] if end == -1 else founder_block[start:end]
                for needle in needles:
                    self.assertIn(needle, item_text)
        self.assertIn("NOT APPROVED — NOT SENT", founder_block)
        self.assertIn("0 candidate rows populated from repo evidence", founder_block)
        self.assertIn("**PAUSED since Jaydeane 2026-12-21 02:08 AWST**", founder_block)
        self.assertIn("outreach is **PAUSED since Jaydeane 2026-12-21 02:08 AWST**", founder_block)
        self.assertIn("No email sending, buyer contact", founder_block)
        self.assertIn("clears no gate", founder_block)
        self.assertIn("docs/agent-team/founder-gates.md", after_heading)
        self.assertIn("all open; none cleared by A454", heading)

    def test_landed_evidence_and_exclusions_pinned(self):
        section = _section6(_doc_text())
        for a_num in ("A438", "A439", "A440", "A441", "A442", "A443", "A444",
                      "A445", "A446", "A447", "A449", "A450", "A451", "A452"):
            with self.subTest(landed=a_num):
                self.assertRegex(section, r"- \*\*%s\*\*" % a_num)
        self.assertRegex(
            section,
            r"\*\*Excluded / not counted as landed evidence at this snapshot:\*\* "
            r"\*\*A448\*\*.*\*\*A453\*\*",
        )
        excluded_line = next(
            line for line in section.splitlines()
            if line.startswith("- **Excluded / not counted as landed evidence")
        )
        self.assertIn("in flight", excluded_line)
        self.assertIn("untouched", excluded_line)
        self.assertIn("not edited or counted", excluded_line)
        for a_num in ("A448", "A453"):
            self.assertNotRegex(
                section, r"- \*\*%s\*\*" % a_num,
                "%s must not be listed as landed evidence" % a_num,
            )

    def test_commit_tokens_are_lowercase_hex_and_expected_set_present(self):
        section = _section6(_doc_text())
        tokens = set(COMMIT_TOKEN.findall(section))
        self.assertTrue(tokens)
        for token in sorted(tokens):
            with self.subTest(commit=token):
                self.assertRegex(token, r"^[0-9a-f]{7,40}$")
        for expected in EXPECTED_LANDED_COMMITS:
            with self.subTest(expected=expected):
                self.assertIn(expected, tokens)

    def test_section6_has_no_secrets_contacts_or_fabricated_claims(self):
        section = _section6(_doc_text())
        for name, pattern in FORBIDDEN_SECTION6_PATTERNS:
            with self.subTest(pattern=name):
                self.assertIsNone(pattern.search(section), name)
        self.assertIn("no secret values appear in code, prompts, logs or evidence", section)
        self.assertIn("Synthetic/local evidence only", section)
        self.assertIn("no real customers, contacts, licences, prices, secrets, buyer contact or email sending", section)

    def test_a454_claim_and_own_board_row_exist(self):
        comms = AGENT_COMMS.read_text(encoding="utf-8")
        board = TASK_BOARD.read_text(encoding="utf-8")
        claim_lines = [
            line for line in comms.splitlines()
            if "A454" in line and "CLAIM" in line
        ]
        self.assertTrue(claim_lines, "A454 CLAIM entry missing from AGENT-COMMS.md")
        rows = [
            line for line in board.splitlines()
            if line.startswith("| 453 |")
        ]
        self.assertEqual(len(rows), 1, rows)
        self.assertIn("A454", rows[0])
        self.assertIn("pilot-readiness gate evidence refresh", rows[0])


if __name__ == "__main__":
    unittest.main()
