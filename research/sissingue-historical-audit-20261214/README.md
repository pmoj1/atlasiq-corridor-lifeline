# Sissingué evidence audit and reproducible execution

Read [FINDINGS.md](FINDINGS.md). **No historical savings amount or warning lead time is proven.** The existing positive financial scenario remains an assumption-based what-if, with downside loss retained.

Run from repository root, using a fresh destination:

```sh
.venv/bin/python research/sissingue-historical-audit-20261214/replay.py --out /tmp/atlasiq-sissingue-audit-new-run
```

Requires the existing project interpreter and Node for the already-published financial calculator. No new packages, collectors or model calls. Product hashes are pinned; if they differ, inspect the change before rerunning rather than weakening the check. Inputs and outcomes are separate. `actual-output/` contains the observed UNKNOWN assessment, drafts/history, scenario outputs and financial comparison bridges. `verification.json` records reproduction and test scope.

The calculator snapshot is copied unchanged from the already-published AtlasIQ code at a9d58b7. The raw NASA acquisition and site-gap data remain in [the existing replay](../sissingue-replay/README.md) and [acquisition pack](../sissingue-acquisition/README.md). All122regional CSV values matched the retained raw NASA response. No mine rain is invented.

Original company/government pages were opened with web research; direct downloads failed403/certificate checks and are logged in `sources/manifest.json`. Links and publication dates are in FINDINGS.md and SOURCE_REGISTER.md. Nothing bypassed certificate verification. No full third-party PDFs are redistributed in this audit.
