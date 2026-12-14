# AtlasIQ historical disruption evidence pack

Start with [FINDINGS.md](FINDINGS.md), then [CASES.md](CASES.md).

Verdict: **partial evidence**, not a successful advance-warning or savings claim.

Run offline from the repository root:

```sh
.venv/bin/python research/historical-disruption-20261214/replay.py --out /tmp/atlasiq-historical-replay-your-new-folder
```

Use a new output folder. The harness refuses overwrites and verifies the audited product hashes. It calls existing application functions; it changes no product code and uses no network, model key or cloud database. Actual final results are in `actual-output/`; original source download successes/failures, URLs, retrieval clocks and hashes are in `sources/manifest.json`. SEC pages opened successfully through the research browser but direct downloads returned 403; short attributed extracts are in CASES.md. Research RSS is explicitly manually normalized. Its issue timestamp is not proof of online publication.

`acquisition-session.py` records the original one-off acquisition commands, with fixed local paths. It is an audit record, not the reproduction entry point; do not rerun it over the frozen baseline. Reproduction requires only replay.py, inputs/ and code-before.json with matching product code. Original full-source snapshots remain private local research files; no publication or commercial-use permission is implied.
