# Ingestion and runway correctness / unknown-data-never-invented evidence map (A13 gate item)

**Prepared:** 21 December 2026 (AWST) by OpenCode for A207 (BACKEND/DOCS ONLY;
frontend/UI/styles/templates parked for Codex and untouched).
**Claim:** `b63f1d0e6263ab6ac63b5f4b3969870364f45602`.
**Verified code/test base:** `f73c3a92b8001fbbdd8ce029a8f8dce80f4245d0` (A207 claim is
docs-only on top of this base; no production/test file was changed by A207).
**Scope:** docs-only claim-to-evidence map for gate item **A13** — manual/CSV
fuel ingestion validation, timezone/ordering/duplicates, atomic partial-failure
imports, CSV export, audit completeness, runway/options arithmetic and unknown /
missing / corrupt / non-finite data never inventing a number. This document is a
source/test evidence map, not a production-readiness certificate, security
review or acceptance of founder gates.

**Verdict for this map:** local synthetic evidence strongly supports the A13
claims listed below, but **the pilot gate remains NOT YET READY FOR PILOTS**.
Residual limits and explicitly out-of-model items are listed under
[Honest gaps and limits](#honest-gaps-and-limits); Jaydeane-only founder gates
remain open in [founder-gates.md](founder-gates.md).

**Local verification snapshot (A207):**

- Related 27 ingestion/runway/options/validation modules (all listed in the
  sections below): **Ran 152 tests in 34.459s, OK (0 failures/errors/skips),
  exit 0**.
- Full Python suite on the code/test tree above: `python3 -m unittest discover -s
  tests -p 'test_*.py'` → **Ran 1021 tests in 231.306s, OK (0
  failures/errors/skips), exit 0** on Python 3.12.16 with
  `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL=''`; synthetic
  temp-SQLite/loopback tests only. `git diff --check` clean.
- Test counts below are current test-definition counts on the verified base,
  not stale historical claims (for example A13's initial
  `tests/test_ingestion_runway_integrity.py` had 25 tests; current file has 27
  because A24 added 2 Unicode-prefix export-defence tests at `:281,305`).

**A213 citation-fix refresh (docs-only, 21 December 2026 AWST):** corrected the A209-flagged minor range finding against current `origin/main`: `corridor_lifeline/pilot_options.py:251-697` is the full `build_runway_options` span (`:251` def through final `return` at `:697`), replacing `:251-694` in the entry-point table and source citations in this document; claims and limits are unchanged. A213 ran no tests; code/test tree is unchanged since `00b1667` (`git diff --name-only 00b1667..origin/main` contains no `corridor_lifeline/`, `tests/`, `scripts/` or `docs/api/` changes); assignment-verified baseline: Tendai suite **1021 tests OK, skipped=1 at `00b1667`**. Corrected citation verified against current `origin/main` at snapshot baseline `372967067df8a838fdb6ab93e22c3d95c2046105`; `git diff --check` clean; **NOT YET READY FOR PILOTS**.

## Source entry points mapped

| Area | Current source entry points |
|---|---|
| Manual/CSV limits and field parsers | `corridor_lifeline/fuel_ingestion.py:22-108` (`TEMPLATE_HEADER`, `_MAX_ROWS=500`, `_MAX_BYTES=1_000_000`, `_MAX_FIELD=4096`, `_text`, `_num`, `_timestamp`) |
| Reading validation + finite/timezone/delivery/capacity/burn/reserve/report | `corridor_lifeline/fuel_ingestion.py:110-165` (`validate_reading`) |
| Unknown runway + finite guards | `corridor_lifeline/fuel_ingestion.py:168-211` (`_finite_number`, `_confirmed_flag`, `_unknown_runway`); `corridor_lifeline/pilot_options.py:130-203` (`_finite`, `_parse_iso`, `_confirmed_flag`, `_delivery_details`) |
| Runway arithmetic / unknown output | `corridor_lifeline/fuel_ingestion.py:213-299` (`runway`) |
| CSV parse/format/limits/row errors | `corridor_lifeline/fuel_ingestion.py:300-362` (`parse_csv`; current lines after A128's +3 shift) |
| CSV export + spreadsheet neutralisation + audit snapshot | `corridor_lifeline/fuel_ingestion.py:365-403` (`export_csv`, `_spreadsheet_safe`), `:405-426` (`audit_record`) |
| Runway-first options engine + parameter bounds + caveats | `corridor_lifeline/pilot_options.py:32-127` (`COST_FEASIBILITY_NOTE`, `CLOSURE_TIMING_NOTE`, `PARAMETER_BOUNDS`, `parse_options_query`), `:251-697` (`build_runway_options`), overflow/reduced-burn guards at `:435-499,519-570,592` |
| Tenant-scoped persistence, duplicate identity, ordering, atomic quota/audit | `corridor_lifeline/pilot_data.py:38-56` (`utc_instant`, `observation_cutoff`, `_stamp`), `:68-109` (`reading_duplicate_identity`), `:227-280` (`insert_readings`), `:282-385` (`insert_csv_readings`), `:387-443` (`add_audit`/deletion transaction), `:450-515` (`list_readings`/`latest_reading`/`export_readings`/`list_audit`) |
| HTTP ingestion/runway/options/export/audit wiring and strict errors | `corridor_lifeline/mining_server.py:30-31,196-216,641-656,673-745,747-848,1110-1159,1340-1646` (`MAX_BODY`, `MAX_CSV_BODY`, query parsing, manual/CSV handlers, `pilot_runway`, `pilot_export`, `pilot_audit`, strict protocol guards) |
| Deliberately out-of-model caveats/notes | `corridor_lifeline/pilot_options.py:32-41` (`COST_FEASIBILITY_NOTE`, `CLOSURE_TIMING_NOTE`, `CLOSURE_TIMING_NEEDED`), `corridor_lifeline/fuel_ingestion.py:22-28` (pilot template has no corridor-closure/provider field) |

## Claim-to-evidence map

### 1. Manual ingestion validates and rejects invalid/missing/non-finite input atomically; unknown inputs never invent a number

**Claim:** manual reading validation requires complete bounded text/scalar
fields, timezone-aware timestamps, positive capacity/burn, paired delivery
time/quantity, non-negative finite quantities, valid `delivery_confirmed`, and
rejects non-scalar/negative/non-finite/naive/before-measurement inputs without
storing partial readings; a stored reading whose legacy/missing/corrupt data
cannot be computed returns explicit unknown/None runway/options values rather
than crash, negative, or invented numbers.

**Source evidence:**

- `corridor_lifeline/fuel_ingestion.py:39-108` rejects non-text/too-long fields, booleans/invalid
  numeric shapes, underscores, NaN/Infinity/overflow, naive/malformed
  timestamps; `:110-165` validates capacity/level/burn/reserve, paired
  delivery fields, confirmed flag, delivery ordering against `measured_at`, and
  rejects out-of-range runway computation; `:168-211` and `:213-299` keep
  unknown/None outputs explicit and finite; `:192-208` (A128 fix) sanitises
  unknown runway outputs.
- `corridor_lifeline/mining_server.py:641-656` normalises manual fields; `:673-700` rejects
  scalar-shape violations, validation errors and future observations with
  `reading_rejected` bounded audit rows; `corridor_lifeline/pilot_data.py:227-280` stores reading
  rows + per-reading audit records in one transaction with quota/cap rollback.
- `corridor_lifeline/pilot_options.py:130-203,251-697` validates finite inputs/delivery fields and
  emits `unknown`/unavailable options with `data_still_needed` rather than
  invented cost/supplier/price/feasibility values; `COST_FEASIBILITY_NOTE` and
  `CLOSURE_TIMING_NOTE` at `:32-41` state unmodelled cost/feasibility and
  corridor/route timing.

**Test evidence (current defs):**

- `tests/test_ingestion_runway_integrity.py:54` zero/negative burn explicit
  unknown; `:64` missing/invalid inputs unknown; `:91` valid runway/confirmed
  delivery capacity cap; `:107` reserve/delivery-at-breach boundaries; `:139`
  string `"no"` delivery not counted; `:148` zero/negative burn/missing fields
  rejected; `:160` ambiguous numeric underscores rejected; `:171` timezone
  equivalence/delivery order; `:375` future readings never become latest or
  invent runway; `:405` complete audit rows atomic; `:431` empty batch/audit
  failure rollback; `:454` `add_audit` failure rollback; `:468` microsecond
  cutoff/stamp width; `:514` missing/future/stale/corrupt readings never invent.
- `tests/test_fuel_ingestion.py:20` valid runway; `:29` unconfirmed delivery not
  counted; `:34` above-capacity/naive time rejection; `:40` zero burn/bad
  numbers; `:44` below-reserve flagged; `:63` audit blank actor rejection; `:70`
  manual type safety; `:77` JSON numeric/bool handling; `:83` non-finite/overflow
  rejection; `:90` huge Python integers bounded; `:101` timestamp edge cases;
  `:108` site-id formula/control/length rejection; `:156` audit snapshot
  delivery/capacity; plus CSV cases `:50,58,114,120,129,137,146`.
- `tests/test_pilot_runway_unknown_data.py:85` missing/non-finite
  burn/level/reserve never invent values; `:123` missing tank keeps baseline
  known but options flag capacity needed; `:169` partial/non-finite delivery
  never invents delivery/values; `:229` stale+unknown flags no invented numbers;
  `:315` corrupt/partial/non-finite stored rows degrade finite unknown 200.
- `tests/test_pilot_burn_rate_boundaries.py:119` invalid burn manual/CSV atomic
  rejection, `:179` near-zero burn finite/out-of-range only, `:234` extreme high
  burn finite JSON no NaN/Infinity; `tests/test_pilot_capacity_tank_boundaries.py:154`
  invalid capacity atomic bounded 422, `:250` huge finite capacity bounded
  deterministic, `:300` zero top-up headroom no invented extension, `:382`
  capacity isolation; `tests/test_pilot_options.py:117,325,345,361` no invented
  cost/supplier/currency/claims, invalid manuals unknown, stale/future headline
  variants, parameter bounds/errors; `tests/test_pilot_options_extreme_invariants.py:91,123,212`
  near-min-burn/reduction overflow explicit out-of-range, extreme tank/burn/target
  finite bounded, HTTP extreme finite 200.

**Key SHAs:** A13 `2f8b45f0c2035f9cfce47c3940fbbff6477f7629` (initial hardening +
`tests/test_ingestion_runway_integrity.py`); A100
`e9666bd5708cc0ce9be60abeaa33bfbcd028e086` (extreme burn/top-up guard);
A111 `02aa87b71a51e61a33805e6c667c97d4ff7263eb` (reduced-burn overflow guards);
A128 `0c85735b38b97f081546ade63d979c3b0dfffe92` (unknown-runway sanitisation);
A113 `a0906cb37c4780530d6faf92b76db075b75c4588` (capacity/tank boundaries).

### 2. CSV ingestion is bounded, format-variant aware, atomic on row errors and exact-duplicate idempotent

**Claim:** CSV parsing enforces byte/row/header/duplicate-header/field limits,
accepts documented header/case/BOM/whitespace/reordered-optional-column/CRLF/
quoted formats, rejects naive/invalid/future/mixed-invalid batches atomically
with bounded row errors and physical row numbers, does not echo raw secret/
foreign values, and exact duplicate re-import skips without double-counting or
new reading/import audit rows while returning duplicates referencing the
existing reading; genuinely different same-timestamp rows follow existing rules;
concurrent identical imports insert each row once.

**Source evidence:**

- `corridor_lifeline/fuel_ingestion.py:22-36` template/limits; `:300-362` `parse_csv` enforces
  size/header/required columns/row limit/field/validation errors/duplicate
  site+measured instant per file with physical row starts; `corridor_lifeline/mining_server.py:702-745`
  handles UTF-8/future cutoff/row errors/duplicate outcome bounded responses;
  `corridor_lifeline/pilot_data.py:68-109` canonical duplicate identity (site, UTC instant,
  normalized numbers/delivery fields) and `:282-385` transactional duplicate
  check/insert/skip summary audit `csv_import_duplicates_skipped` with quota
  rollback; `corridor_lifeline/mining_server.py:1400-1427` request content-type/size/encoding/CSV
  error guards.

**Test evidence (current defs):**

- `tests/test_ingestion_runway_integrity.py:192` duplicate across timezones and
  distinct sites; `:204` row limit counts records not physical lines; `:232`
  header-only/blank-data rejected; `:240` physical row starts skip blanks; `:491`
  header-only atomic 422 and blank lines not row limit.
- `tests/test_fuel_ingestion.py:50,58,120,129,137,146` CSV roundtrip/missing
  columns/duplicate headers/timezone duplicate/malformed bounded/row limit+BOM;
  `tests/test_pilot_csv_row_errors.py:148` mixed valid+row-error batch atomic
  counts/shape/no leak/idempotent, `:305` unknown-site valid batch creates once
  and reimport idempotent; `tests/test_pilot_csv_format_variants.py:143` header
  BOM/whitespace/case, `:182` reordered/missing optional columns, `:235`
  CRLF/trailing blanks/quoted commas/padded values, `:272` quoted newline physical
  row numbers atomic, `:309` tenant isolation/spoofed `tenant_id` column
  rejected; `tests/test_pilot_bulk_import_atomicity.py:148` one invalid row
  rejects zero partial success, `:246` duplicate rows within one batch rejected
  atomically, `:292` cross-tenant spoofed column cannot write other tenant.
- `tests/test_csv_reimport_idempotency.py:58` exact reimport skips/report rows,
  `:115` leaves runway/count/IDs unchanged, `:147` partial overlap/new rows and
  different same-timestamp row, `:198` timezone-equivalent duplicate skipped,
  `:215` cross-tenant same CSV isolated, `:254` duplicate reimport at reading
  cap without extra rows, `:270` concurrent identical imports insert once;
  `tests/test_pilot_ingestion_idempotency.py:146` manual resubmit no double
  count, `:204` CSV reimport of exact manual reading skips, `:252` conflicting
  in-file duplicate atomic generic no leak, `:287` cross-tenant conflicting
  duplicate isolated; `tests/test_pilot_ingestion_timestamp_boundaries.py:136`
  naive CSV timestamps atomic exact timezone errors, `:176` out-of-order DST/
  offsets/Z UTC order, `:298` future cutoff boundary atomic.
- `tests/test_pilot_delivery_idempotency.py:163` duplicate confirmed delivery
  manual rows count once, `:251` cross-tenant delivery write spoof/read
  isolation, `:348` invalid delivery quantity/timestamp/flag manual+CSV exact
  422 no leak.

**Key SHAs:** A49 `28de5b88d82392fb21d896a9224068f87a5e2bef` (exact duplicate
re-import semantics); A65 `1d795e0ce9384126d0a971703f2fd220dcee26a4`
(concurrent CSV safety); A162 `f9f0455651dbad3fcd2c3b5b65ab418021180768`
(bulk atomicity); A168 `8fe8a68a9160708002e7ecf470075e704c54c5c1` (delivery
idempotency/validation).

### 3. Timezone/ordering/latest-reading semantics are deterministic and never aggregate unrelated readings

**Claim:** timestamps require timezone awareness and compare as canonical UTC
not text order; mixed offsets/DST/future evidence select the correct latest
reading with deterministic UTC+rowid tie-break; multiple readings for a site are
not summed/averaged and one tenant/site's readings never affect another's
runway; past/future stale rules are explicit.

**Source evidence:**

- `corridor_lifeline/pilot_data.py:38-56` UTC normalisation/cutoff/microsecond stamp; `:450-485`
  tenant-scoped list/latest/export ordering by `utc_instant(measured_at)` + rowid
  and observation cutoff; `corridor_lifeline/mining_server.py:774-803` runway from latest
  tenant/site reading only; `corridor_lifeline/pilot_options.py:206-232` freshness assumptions/
  data-needed wording.

**Test evidence (current defs):**

- `tests/test_ingestion_runway_integrity.py:171` timezone equivalence/delivery
  order, `:354` out-of-order mixed timezones select/export by UTC, `:375` future
  readings never latest/invent runway, `:393` duplicate instant deterministic
  tie-break, `:468` microsecond cutoff/stamp; `tests/test_pilot_ingestion_timestamp_boundaries.py:176`
  out-of-order DST/offsets/Z; `tests/test_pilot_runway_aggregation.py:156` empty
  tenant/site set no invented aggregate, `:191` multiple same-site readings not
  aggregated/latest wins, `:283` multi-site listing no aggregate/independent
  runways; `tests/test_pilot_runway_freshness.py:120` exact 24h stale/fresh
  headline/options, `:164` future boundary/absent readings no invented data,
  `:231` mixed fresh/stale/corrupt sites isolated; `tests/test_pilot_runway_stale_data.py:174`
  stale vs fresh same-site tenants flags/timestamps/assumptions/no leak;
  `tests/test_pilot_delivery_runway.py:259` past/late/at-measurement deliveries
  do not double-count.

**Key SHAs:** A13 `2f8b45f...`; A76
`1f0f23b91efd26bce76a3ca989565c25184dbef5` (measured_at timezone/ordering
proof); A90 `cb900bdc12e27715bef24d06cd695cb9a660b579` (freshness/staleness
boundary); A157 `1241ad6320fb278546ef3853c13777ddbfc5eb66` (stale-data honesty).

### 4. Runway/options arithmetic is deterministic, monotonic and honest at reserve/burn/capacity/delivery/closure edges

**Claim:** runway hours to reserve are deterministic arithmetic on stated
assumptions; reserve/burn/capacity/delivery edges clamp/preserve non-negative
finite semantics; confirmed future delivery extends only once subject to
capacity and timing policy (unconfirmed/pending/late/at-measurement never
silently extends); options obey parameter bounds/invariants (top-up and
combined monotonicity, no option breach earlier than baseline, extreme overflow
explicit out-of-range/unknown); closure/route timing and cost/supplier/price/
feasibility are explicitly not modelled.

**Source evidence:**

- `corridor_lifeline/fuel_ingestion.py:213-299` `runway` arithmetic/unknown/finite checks;
  `corridor_lifeline/pilot_options.py:47-127` parameter ranges, strict query parsing
  (unsigned decimals, no duplicates/blank/NaN/Infinity/out-of-range), defaults;
  `:251-697` baseline, bring-delivery-forward, emergency top-up, reduce-burn,
  combined options with capacity/finite guards, `cost_feasibility` and
  closure/route timing notes; `:435-499,519-570,592` overflow/reduced-burn target
  safeguards (A100/A111); `corridor_lifeline/pilot_data.py:466-485` latest/export source.

**Test evidence (current defs):**

- `tests/test_ingestion_runway_integrity.py:54,64,91,107,139,148,514`;
  `tests/test_fuel_ingestion.py:20,29,34,40,44,83,156`.
- `tests/test_pilot_runway_monotonicity.py:75` more usable stock never reduces
  hours, `:118` higher burn never increases hours, `:174` larger confirmed
  delivery never worsens runway/options, `:242` higher reserve never increases
  usable runway; `tests/test_pilot_runway_determinism.py:64` same inputs twice
  identical/no mutation, `:122` repeated option application no drift, `:161`
  query parse deterministic/pure, `:266` HTTP repeated requests identical/
  read-only; `tests/test_pilot_delivery_runway.py:129` confirmed future delivery
  exact timing/magnitude/cap, `:172` unconfirmed/pending never silently extend,
  `:214` other tenant/site never affects, `:259` past/late/at-measurement no
  double-count; `tests/test_pilot_runway_reopening_recovery.py:197` legacy
  closed reopens to pre-closure/pilot exact, `:282` stale/unknown degrade
  honestly across reopening no NaN/Inf;
  `tests/test_pilot_closure_delivery_runway.py:151` legacy closure
  context isolated from pilot late delivery, `:227` confirmed delivery
  clamped/cap extends once and flags closure timing, `:292` unconfirmed never
  extends/near-reserve latest-safe flagged.
- `tests/test_pilot_options.py:77` baseline/option order, `:106` runway-first
  headline, `:117` no invented cost/supplier/currency, `:126` bring-forward
  confirmed/latest safe, `:146` unconfirmed conditional, `:157` delivery
  after breach no extension/missing delivery, `:181` delivery before
  measurement unknown, `:188` top-up capacity checked/target sizing, `:218`
  capacity overflow not modelled, `:243` reduce-burn framing/parameter, `:257`
  combined composition, `:280` below-reserve/top-up/delivery policy, `:325`
  zero/negative/missing burn invalid unknown, `:345` stale/future headline
  variants/notes, `:361` bounds/generic parse errors, `:480` HTTP defaults/
  error contract, `:530` tenant isolation/no foreign oracle, `:573` stale/
  below-reserve/future variants, `:601` CLI headline first/bounded flags.
- `tests/test_pilot_options_invariants.py:55` top-up monotonic, `:106`
  burn-reduction monotonic, `:140` combined never below single gains, `:183`
  breach time never earlier than baseline, `:245` deterministic/no mutation,
  `:283` headline hours match baseline/runway; `tests/test_pilot_options_extreme_invariants.py:91,123,212`
  extreme overflow out-of-range/finite bounded/HTTP finite 200;
  `tests/test_pilot_burn_rate_boundaries.py:179,234` near-zero/extreme burn
  finite/no NaN+Inf; `tests/test_pilot_burn_schedule_runway.py:64,95,207,248`
  variable continuity burn schedule rejects negatives/mid-window zero/out-of-order
  chronological/higher burn shortens/tenant-site isolation (see limits: this
  variable schedule is the legacy continuity planner `mining.calculate_continuity`,
  not pilot's per-reading constant `burn_lph`); `tests/test_pilot_reserve_threshold.py:126,168,238,299`
  reserve zero/at/below/non-negative, top-up headroom, reserve-zero/invalid
  boundaries, tenant/site isolation; `tests/test_pilot_capacity_tank_boundaries.py:154,250,300,382`;
  `tests/test_pilot_options_param_boundaries.py:122` invalid boundary families
  generic 422 no stack/secret, `:183` invalid params no data/audit/session side
  effects, `:244` valid decimal min/max edge values; `tests/test_pilot_options_openapi_contract.py:170`
  live runway schema matches OpenAPI/no undocumented fields, `:252` bounds/defaults/
  422 envelope match live policy.

**Key SHAs:** A68 `cb6cb6fe175fda4bead90055f55af627e0f7e401` (runway-first options
engine); A75 `0366bc116788f72069bfe08dd2da84142df688f7` (options invariants);
A94 `f64a7d7808b1fc00d2fcaea82b96f2bafd0ec5d3` (confirmed-delivery runway/options);
A96 `923875770dcafb9a9ca1a07321c78f70b9365e69` (burn-schedule/continuity +
constant-burn pilot assertions); A99 `62f736653034edfbb43c3dd3661b8d90810c65a3`
(reserve threshold); A100 `e9666bd5708cc0ce9be60abeaa33bfbcd028e086`; A111
`02aa87b71a51e61a33805e6c667c97d4ff7263eb`; A113
`a0906cb37c4780530d6faf92b76db075b75c4588`; A121
`ce55106f8029c49ad7782cf7c1f28d595d8a481a`; A173
`9341d68ffcdcc973d3eec1ec3800e77759c1d69e` (closure/route wording + delivery
honesty); A193 `135b56348e24d8514c61a3141b37daf14d6db6cc` (legacy corridor
reopening recovery + pilot no-cul-de-sac/no-NaN/Infinity assertions).

### 5. Export, audit and HTTP error/read-isolation behavior are complete and bounded

**Claim:** own-tenant CSV export emits all template fields in deterministic order
with formula neutralisation and audit side effects; audit rows capture complete
per-reading snapshots/hashes in atomic transactions with bounded rejected-write
rows; API/CLI reads and options are tenant-scoped, bounded, strict-finite JSON,
and invalid/malformed/oversized/non-finite inputs fail cleanly without stack/
secret/foreign leakage.

**Source evidence:**

- `corridor_lifeline/fuel_ingestion.py:365-426`; `corridor_lifeline/pilot_data.py:227-280,282-385,387-443,450-515`;
  `corridor_lifeline/mining_server.py:641-745,747-848,1110-1159,1340-1646`; `corridor_lifeline/pilot_options.py:67-127`
  strict query bounds.

**Test evidence (current defs):**

- `tests/test_ingestion_runway_integrity.py:250` export roundtrip all fields,
  `:265` string `"no"` unconfirmed, `:271` formula prefixes neutralised, `:281`
  Unicode-prefixed formula defence all text cells, `:305` legitimate values
  preserved, `:319` audit snapshot/hash/validation, `:354,375,393` UTC ordering/
  future/tie-break, `:405,431,454,491,514`.
- `tests/test_fuel_ingestion.py:114,120,137,146,156`; `tests/test_pilot_csv_row_errors.py:148,305`;
  `tests/test_pilot_delivery_idempotency.py:163,251,348`; plus focused suite
  modules for export/audit/tenant isolation cited by A55/A167/A179/A190
  (`tests/test_pilot_export_completeness.py`, `tests/test_pilot_tenant_export_isolation.py`,
  `tests/test_pilot_audit_export_isolation.py`, `tests/test_pilot_export_roundtrip_isolation.py`)
  and API/JSON/options guard modules (`tests/test_pilot_http.py`,
  `tests/test_pilot_http_error_contract.py`, `tests/test_pilot_json_request_guards.py`,
  `tests/test_pilot_api_abuse_boundaries.py`, `tests/test_pilot_options.py:480,530`,
  `tests/test_pilot_options_param_boundaries.py:122,183,244`).

**Key SHAs:** A55 `b3a615fc7f1b338aabd97dfde63ee16c9d686ef6` (export completeness
proof); A13 `2f8b45f0c2035f9cfce47c3940fbbff6477f7629`; A172
`4ea25b59f81d09972f8e7bd8eb02cfcefffe76ff` (site validation/tenant honesty
context for ingestion HTTP); A168 `8fe8a68a9160708002e7ecf470075e704c54c5c1`.

## Honest gaps and limits

- **Synthetic/local only:** all cited proofs use temporary SQLite, loopback
  HTTP, synthetic fixtures and/or pure stdlib calculations. None proves hosted
  Render deployment, production data, real provider feeds, TLS, multi-replica
  consistency, disk failure recovery or real customer workload; local test
  passes are not production readiness.
- **Not a financial/operational forecast:** `corridor_lifeline/pilot_options.py:32-41` explicitly
  marks cost/feasibility and corridor/route closure/transport timing as not
  modelled. Supplier prices, contract terms, lead-time guarantees, feasibility,
  road closures and recovery status are not inputs/features; no invented
  external facts are allowed.
- **Pilot closure/route boundary:** pilot reading schema (`TEMPLATE_HEADER`
  `corridor_lifeline/fuel_ingestion.py:22-28`) has no corridor closure status/forecast input.
  A173/A193 closure/reopening evidence concerns legacy `engine.py` fixture
  behavior and static pilot caveat wording/no-closure-penalty isolation; it does
  **not** prove a pilot closure-recovery model. The legacy continuity planner
  accepts piecewise `burn_schedule` while pilot readings use one constant
  `burn_lph` per reading; A96 only asserts pilot constant burn via HTTP plus
  legacy continuity schedule behavior separately.
- **Unknown-data scope:** unknown/never-invented claims cover current parsing/
  validation/runway/options paths and tested missing/corrupt/non-finite legacy
  payloads (`tests/test_pilot_runway_unknown_data.py:315`). They do not prove behavior
  for arbitrary future schema fields or direct out-of-band database tampering;
  audit hash chains are local tamper-evidence, not WORM/immutable storage.
- **Existing citation/count flags from upstream reviews stay recorded, not
  erased:** A13's initial 25-test file count grew to 27 after A24's two added
  export tests; current `parse_csv` lines are `300-362` after A128's +3-line
  shift (A127's old `297-359` citation is stale); A173's DONE/board full-suite
  count was recorded as 994 while static loader on its cited `9341d68` tree was
  996 (A177/A182 review flags); A111's DONE commit had an unrelated board
  duplicate-row scope discrepancy recorded by A117/A109 review. This map cites
  current feature/test evidence and the verified lane commits above, not
  unreviewed historical prose claims.
- **No founder gate cleared:** this docs-only map does not approve deployment,
  DNS/TLS, host secrets, pricing, Codex frontend, provider rights, backups,
  monitoring, retention/offboarding, support, budget, qualified pilot or final
  residual-risk acceptance. Buyer outreach remains paused by Jaydeane (2026-12-21
  02:08 AWST) and must not be resumed. **NOT YET READY FOR PILOTS.**

## SHA index (all verified commits on `origin/main` at A207 base)

- A13 `2f8b45f0c2035f9cfce47c3940fbbff6477f7629`
- A49 `28de5b88d82392fb21d896a9224068f87a5e2bef`
- A55 `b3a615fc7f1b338aabd97dfde63ee16c9d686ef6`
- A65 `1d795e0ce9384126d0a971703f2fd220dcee26a4`
- A68 `cb6cb6fe175fda4bead90055f55af627e0f7e401`
- A75 `0366bc116788f72069bfe08dd2da84142df688f7`
- A76 `1f0f23b91efd26bce76a3ca989565c25184dbef5`
- A90 `cb900bdc12e27715bef24d06cd695cb9a660b579`
- A94 `f64a7d7808b1fc00d2fcaea82b96f2bafd0ec5d3`
- A96 `923875770dcafb9a9ca1a07321c78f70b9365e69`
- A99 `62f736653034edfbb43c3dd3661b8d90810c65a3`
- A100 `e9666bd5708cc0ce9be60abeaa33bfbcd028e086`
- A111 `02aa87b71a51e61a33805e6c667c97d4ff7263eb`
- A113 `a0906cb37c4780530d6faf92b76db075b75c4588`
- A121 `ce55106f8029c49ad7782cf7c1f28d595d8a481a`
- A128 `0c85735b38b97f081546ade63d979c3b0dfffe92`
- A157 `1241ad6320fb278546ef3853c13777ddbfc5eb66`
- A162 `f9f0455651dbad3fcd2c3b5b65ab418021180768`
- A168 `8fe8a68a9160708002e7ecf470075e704c54c5c1`
- A172 `4ea25b59f81d09972f8e7bd8eb02cfcefffe76ff`
- A173 `9341d68ffcdcc973d3eec1ec3800e77759c1d69e`
- A193 `135b56348e24d8514c61a3141b37daf14d6db6cc`
- A207 claim `b63f1d0e6263ab6ac63b5f4b3969870364f45602`; verified code/test
  base `f73c3a92b8001fbbdd8ce029a8f8dce80f4245d0`.
