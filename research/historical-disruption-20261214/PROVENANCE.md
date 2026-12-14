# Evidence and replay provenance

- `sources/manifest.json`: actual retrieval clocks, URL, status, size, SHA256 and direct-download failures. Full successful HTML/PDF snapshots are preserved. These are December2026 downloads, not archived2019 fetches.
- `CASES.md`: page/document publication dates, precision, short extracts and source roles. SEC originals were opened/read through web research; direct download403 is retained rather than silently replaced.
- `inputs/warning-normalized.xml`: paraphrased research transcription, not BOM feed bytes. Council internal advice time used for age calculation; timezone inferred as AWST. Exact online availability uncertain. Page nominal midnight cannot be trusted as the online clock.
- `inputs/weather-missing.json` and `rail-missing.json`: explicit missing observations/verification, no invented values.
- `inputs/mining-missing.json`: null customer inputs. No demonstration stock substituted.
- `code-before.json`: original commit, SHA256 of executed product dependencies and git status before experiment. Existing unrelated untracked screenshot/tmp preserved.
- `actual-output/`: copied final temporary-run files, including exact stdout, summaries, drafts and SQLite histories. Generated `fetched_at` is a replay clock, not historical collection evidence. Draft email files were never sent.
- `replay.py`: read-only offline harness using existing application functions. No source fetching on replay, no product changes, no LLM.
- `acquisition-session.py`: one-off executed acquisition audit, not an instruction to rerun/overwrite frozen evidence.

The main score inputs and later outcomes are separate. Outcome source files are never read by replay.py. Default shipped freshness thresholds are asserted, not tuned. The configurable Pilbara keyword list is a manual regional configuration; the default east–west keyword diagnostic is also saved. No route geometry, station rainfall, hourly forecast, inventory, consumption, shipment timing or cost is inferred from later outcomes.

Additional snapshot attempts: AIDR direct download failed certificate verification and Riley BOM direct download returned403; browser research opened/read both originals. No certificate checks were bypassed. DFES Riley warning downloaded successfully. These failures remain in manifest.json.
