# Claims lane continuation — 18 December 2026

## Outcome and scope

Created `docs/pilot-claims-register.md`: supported/assumed/blocked claims for runway calculations, HTTP tenant auth, synthetic/live provenance, savings/prediction, commercial data rights, backup/security and privacy/terms. Includes honest pilot copy and requirements for professional agreement/privacy review, not legal certification.

Read `AGENTS.md`, README, `agents/STATUS.md`, `agents/roles/data.md`, `AGENT-COMMS.md`, `TASK-BOARD.md`, the pilot offer/readiness plan, pilot UI/API wiring notes, relevant source and source-rights/historical evidence. Current assignment overrides coordination instructions to pull/push/update shared files: this specialist made no shared coordination edits, commits, pushes or additional agents.

## Top commercial blockers

1. **Integrated data boundary acceptance:** pilot HTTP source now exists locally, while earlier board/UI notes say unwired and API verification is pending. Lead must report final integrated HTTP tenant/auth/security tests and connected pilot UI evidence. Do not infer deployment from source.
2. **Commercial source permissions:** open/free endpoints are not blanket commercial grants. Resolve or disable restricted sources, including Open-Meteo evaluation and provisional VicEmergency/BOM uses; record attribution, caching/export and redistribution rights.
3. **Recovery and security operations:** persistent storage and old local restore evidence do not establish scheduled, off-host pilot backups or current production recovery. Integrate the backup/security lanes' exact findings without upgrading synthetic drills into production readiness.
4. **Agreement/data handling:** pricing, accuracy targets and reference rights are proposals. Unconditional confidentiality/deletion claims exceed the evidence; settle processors/residency, retention, backup exceptions, incident handling, secure intake and offboarding. Get appropriate legal review.
5. **Public HTTPS and policy verification:** root-domain TLS hostname validation failed here. No current website claims or terms/privacy presence/absence could be verified.

## Website observation limits

`webfetch` GET failed with a transport error. Read-only follow-up:

```sh
curl --head --location --max-time 30 --proto '=https' --proto-redir '=https' https://atlasiqco.com
```

Actual result: exit 60, certificate subject name does not match `atlasiqco.com`. No bypass, downgrade, form submission, sending, spending or deployment. The prior task-board “honest/no terms/privacy visible” observation remains historical and was not independently reproduced. Local website drafts/snapshots do not establish current public deployment.

## Verification

Documentation-only lane: no product suite, runtime smoke test or paid model run. Historical test counts referenced by other documents were not rerun or adopted as new results.

- `git diff --check -- docs/pilot-claims-register.md docs/agent-team/claims-continuation.md` → exit 0, no output. These new files are untracked until lead integration, so this alone is not a content check.
- `python3 - <<'PY'` with a read-only `pathlib`/`re` checker over exactly these two files → exit 0: `Checked 2 owned documents and 20 repository path anchors; 0 errors`. The checker checked backtick-delimited repository file paths, relative Markdown link targets if present, and trailing whitespace. There are no relative Markdown hyperlinks in these drafts; primary URLs were not availability-tested except the failed website probe above.
- Source symbol check: `calculate_continuity` exists in `corridor_lifeline/mining.py`; the reading calculation and HTTP handlers were read directly. These are consistency checks, not executable correctness/security tests.

## Handoff

Lead owns integration and coordination. Reconcile dated “unwired” notes with final HTTP implementation, append actual acceptance evidence, incorporate security/backup results and decide which gates block first real data. Review offer amendments before external use; do not imply founder acceptance of proposed terms. Only the two assigned new documents were edited by this lane.
