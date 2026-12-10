# Initial audit count correction and legacy availability note

This supplement preserves the already sealed initial evidence and report unchanged.

- The exact legacy HTTP request count is **25**, as recorded by the machine-readable `legacy-endpoint-verification.json` and `context.json`. The initial prose report and progress message said27 in error. Use125 mining HTTP requests plus25 legacy requests; do not add these to unrelated test totals.
- The legacy `/road-simulation` route returned400 because its generated `output/road-simulation/index.html` file is absent from this checkout. It must be classified **PARTIAL / unavailable generated page**, not an operational route merely because the handler exists. `/rail-replay`, its CSV and local geometry endpoints returned200; weather/satellite/context responses were explicit fixtures, not verified live integrations.
- This does not change the reproduced schema/readiness, validation, idempotency, tenancy or backup findings. No new product repair or main-data mutation occurred.
