# Independent HTTP boundary review

18 December 2026. **Final re-review verdict: scoped pass — all three P1
findings and the P2 below are resolved and independently rechecked.**
No P0 cross-tenant payload disclosure or authorization bypass was reproduced.
This is **not production signoff**.

The original findings/reproductions are preserved below as historical evidence;
the final resolution section at the end records the current disposition.

The reviewer did not author the HTTP/persistence/admin/API implementation or
its HTTP tests. The reviewer previously repaired auth/ingestion core modules;
that earlier work is not independently certified by this review. This task
changed only this report, with no implementation/test/coordination edits,
commits, deployment, paid calls or external requests.

## Original required fixes — resolved in final re-review

### P1 — Reading-existence oracle remains in tenant-visible audit

**Source:** `corridor_lifeline/mining_server.py:368–376,420–424`.

`pilot_get_reading` returns immediately for a nonexistent record, but invokes
`require_tenant` for an existing foreign record. The latter writes a
`tenant_access_denied` event to the requesting tenant's audit. Its details no
longer expose the foreign tenant identifier, but the event's presence still
confirms that the probed reading exists.

**Reproduction:** create a reading as tenant B; sign in as A. Read A's audit,
GET `/api/pilot/readings/<B-reading-id>`, and read A's audit again. Repeat with
`/api/pilot/readings/rd_000000000000000000000000`.

Observed:

```text
foreign_status=404, missing_status=404
foreign_denial_increment=1, missing_denial_increment=0
```

Opaque identifiers make blind discovery impractical, but a known/leaked ID can
be tested. This violates the intended indistinguishable not-found boundary.
Do not remove legitimate security logging; produce indistinguishable visible
denial events for missing and foreign records, or keep the distinction only
in a non-tenant-visible administrative security log. Add an HTTP regression
comparing both the response and caller-visible audit effects.

### P1 — SQLite date conversion does not order all accepted timestamps correctly

**Source:** `corridor_lifeline/pilot_data.py:112–152`; consumed by
`corridor_lifeline/mining_server.py:379–400`.

The prior ordinary timezone-string-ordering bug is repaired with
`ORDER BY julianday(measured_at)`. However, ingestion accepts Python
`datetime.fromisoformat` timestamps that SQLite cannot parse, and SQLite date
functions do not retain full microsecond precision.

Two independently reproduced paths, each using a separate site:

1. POST the genuinely newer `2026-12-18T05:00:00+00:00:01`, then the older
   `2026-12-18T02:00:00+00:00`. Both return 201. The first date converts to SQL
   NULL, and GET `/api/pilot/sites/<site>/runway` selects the older 02:00 record.
2. POST `2026-12-18T05:00:00.000200Z`, then the older
   `2026-12-18T05:00:00.000100Z`. Both return 201. The dates collapse at SQLite
   precision and `rowid DESC` selects the older .000100 record.

Lists, export order and site latest timestamps share the same conversion.
Use a canonical sortable UTC representation/integer instant that preserves
the accepted precision, while retaining the original observation timestamp
for provenance. Alternatively constrain the documented accepted timestamp
format/precision consistently; never silently coerce existing history.
Regress both offset-seconds and microsecond ordering, not only whole-minute
offsets.

### P1 — Future readings are treated as fresh and can displace real observations

**Source:** `corridor_lifeline/mining_server.py:331–344,379–400`, combined with
the latest-record queries in `pilot_data.py`.

POST a valid manual reading with `measured_at: "2099-01-01T00:00:00Z"`.
It returns 201. GET its site's runway returns 200 with `stale: false`,
current `as_of`, and normal runway results. There is no invalid-future or
unusable-evidence state. A future timestamp sorts above real current
observations and keeps those observations from becoming the latest reading.

The comparison at line 393 checks only age greater than 24 hours; any negative
age is fresh. Define an explicit small clock-skew policy and reject excessive
future observation timestamps, or expose a separate invalid/future state
that cannot be interpreted as current operational evidence. Apply the same
policy to CSV and manual inputs. Historical data and explicit scenario inputs
must remain distinguishable from actual future-dated observations.

## Original nonblocking finding — resolved in final re-review

### P2 — Non-ASCII CSRF header terminates a request without a response

**Source:** `corridor_lifeline/mining_server.py:715`.

POST `/api/pilot/login` with a syntactically valid JSON body, allowed Host and
Origin, and `X-AtlasIQ-Token: é` using a raw HTTP-capable client.
`secrets.compare_digest` on non-ASCII strings raises `TypeError` outside the
handler's controlled-error block. The client observes `RemoteDisconnected`
instead of 403. This does not bypass authorization, but malformed headers
should be rejected without uncaught worker exceptions. Validate ASCII/bounds
or compare safely encoded bytes and add a raw-header regression.

## Boundaries verified successfully

- Real per-user cookies resolve to stored principals; payload/query
  `tenant_id`/actor spoofing does not select another tenant.
- Tenant lists, same-site runway, single/all-site exports and audit data are
  tenant-filtered. Foreign record and missing record responses are both 404;
  the residual audit-side distinction above remains.
- A shared demo session cannot authenticate pilot routes. Pilot-cookie
  presence blocks legacy and typed demo routes even with both cookies,
  invalid/empty pilot cookies, or tokenless demo configuration.
- Deliberately anonymous tokenless **demo** mode remains available with no
  pilot cookie. This is not a pilot-data bypass: pilot APIs still return 401.
  Treat the whole deployment as a mixed demo/pilot service, not a wholly
  tenant-isolated application.
- Host checks, same-origin mutation checks and required CSRF headers reject
  the tested ordinary invalid values. Cookies are HttpOnly/SameSite=Strict,
  and Secure is enabled for configured HTTPS public origins.
- JSON is bounded at 32 KiB and rejects duplicate fields, invalid UTF-8,
  nonfinite constants and non-object bodies. CSV is bounded at 1 MB,
  rejects transfer encoding and parser failures, and rejects the entire
  import when any row fails. No successful prefix is silently persisted.
- A synthetic SQLite trigger aborting the second import row rolls back both
  readings and audit entries. Logout storage failure returns 503 without
  clearing the cookie or falsely asserting successful revocation.
- Normal mixed `+08:00`/UTC dates are ordered correctly across runway, lists,
  sites and exports. The accepted-format edge cases above are not.
- Exports return `text/csv; charset=utf-8`, attachment disposition,
  `Cache-Control: no-store`, and `X-Content-Type-Options: nosniff`.
  Site-derived filenames are sanitized before being put in headers.
- Direct ASGI requests, including a spoofed `atlasiq_authorized` HTTP header,
  return 403. Authorization state is supplied internally by the gateway, not
  read from a client header.
- Pilot login is source-address limited to 20 attempts/minute in the
  process-local gateway. Behind a reverse proxy that address may identify the
  proxy rather than an individual client; deployment behavior is unverified.
- Provisioning is local CLI-only, has no default account, and obtains passwords
  with `getpass`, not a command-line password argument. No remote provisioning
  route or remote shell execution was found in the assigned files.

## Lockout documentation correction

The stable gateway at `mining_server.py:775–784` intentionally maps every
`AuthError` from pilot login, including a locked account, to the same generic
**401** response. The focused test verifies that correct credentials remain
blocked after five failures and the internal `login_locked` event is recorded.
The sixth attempt is not a lockout-specific 429; 429 is for the separate
per-source request limiter.

This supersedes the earlier security-continuation report's HTTP/429
compatibility statements. The core's distinct locked-account exception is
not exposed verbatim by this gateway. No older report was edited because this
assignment owns this new report only.

## Actual verification

Working directory:
`/private/var/folders/0m/hb36v0d526sdtfyrh3wvf3j00000gn/T/opencode/atlasiq-loop`.

```sh
"/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python" -m unittest tests.test_pilot_http tests.test_api_v1 tests.test_api_workflows tests.test_workflow_stream_gateway -v
```

**26 tests passed in 14.168 seconds**: 21 HTTP tests, two typed API tests,
one workflow API test, two stream-gateway tests. An existing Starlette/httpx
deprecation warning was emitted. No live provider calls were made.

Additional offline probes used the same interpreter with `python - <<'PY'`,
imported `PilotHTTPTests`, called `setUp()` to create temporary synthetic
databases and an ephemeral loopback HTTP server, and always called
`tearDown()`. Reproduction body for the P1 cases:

```python
import json
from tests.test_pilot_http import PilotHTTPTests
case = PilotHTTPTests()
case.setUp()
try:
    case.login_b()
    _, foreign, _ = case.request(
        '/api/pilot/readings', case.reading_body(site_id='review-b'))
    case.login_a()
    def denials():
        return sum(x['event'] == 'tenant_access_denied'
                   for x in case.request('/api/pilot/audit')[1]['auth_entries'])
    before = denials()
    foreign_status = case.request(
        '/api/pilot/readings/' + foreign['reading']['id'])[0]
    after_foreign = denials()
    missing_status = case.request(
        '/api/pilot/readings/rd_' + '0' * 24)[0]
    after_missing = denials()
    print(foreign_status, missing_status,
          after_foreign - before, after_missing - after_foreign)
    for site, newer, older in (
        ('offset-seconds', '2026-12-18T05:00:00+00:00:01',
         '2026-12-18T02:00:00+00:00'),
        ('microseconds', '2026-12-18T05:00:00.000200Z',
         '2026-12-18T05:00:00.000100Z'),
    ):
        for at in (newer, older):
            print(case.request('/api/pilot/readings', case.reading_body(
                site_id=site, measured_at=at))[0])
        print(case.request('/api/pilot/sites/' + site + '/runway')
              [1]['measured_at'])
    print(case.request('/api/pilot/readings', case.reading_body(
        site_id='future-review', measured_at='2099-01-01T00:00:00Z'))[0])
    print(case.request('/api/pilot/sites/future-review/runway')[1]['stale'])
finally:
    case.tearDown()
```

Actual outputs, reduced to nonsensitive fields:

```text
existence: foreign 404 / missing 404; denial event increments 1 / 0
offset-seconds: both inserts 201; selected 2026-12-18T02:00:00+00:00
microseconds: both inserts 201; selected 2026-12-18T05:00:00.000100+00:00
future: insert 201 / runway 200 / stale false
non-ASCII CSRF: RemoteDisconnected
export: 200 / no-store true / nosniff true / CSV type true / attachment true
Transfer-Encoding chunked: 400
direct ASGI authorization header spoof: 403
```

No durable test files were added in this read-only assignment; the
implementation owner should turn the reproduced findings into regressions.

## Reviewed snapshot

SHA-256 hashes taken after the focused run and probes:

| File | SHA-256 |
| --- | --- |
| `corridor_lifeline/mining_server.py` | `09f57118f79c866b34cbc7efb4e316654804694924a8170dedcca2d8868089f1` |
| `corridor_lifeline/pilot_data.py` | `6238d104da5416efccdd0323394be2287c1f75fe83bb2c347cb92b6e77089990` |
| `corridor_lifeline/pilot_admin.py` | `90089340a539fd0987350c315ae699243cb36e7e148f008a8fb5a2d03e9344bf` |
| `corridor_lifeline/api_v1.py` | `2fcf73dcf5c8b013f40f4da0ae76996f4e82631d571017d09199697d3873e663` |
| `tests/test_pilot_http.py` | `89537ea051761501f4b91c8b785bcc3b5d48c483ce7689d9defd6d23641f9df5` |

## Original limits and next action

Request fixes and regressions for the three P1s, then independent recheck.
Production proxy/TLS, cross-process deployment/load, browser rendering,
operational timestamp policy, retention and customer data handling were not
validated. No production readiness or production security signoff is given.

## Final independent re-review — all scoped findings resolved

The implementation owner repaired the findings; this reviewer changed only
this report. No implementation/test repairs, commits, publication, deployment
or paid calls were performed by the reviewer.

### Resolution evidence

| Original finding | Current source and independently observed result |
| --- | --- |
| P1 audit existence oracle | `mining_server.py:392–400` sends both missing and foreign IDs through the same generic denial guard. Fresh HTTP probes returned equal 404 response bodies, one denial event per request, and identical caller-visible event fields excluding the ordinary event timestamp. No foreign tenant/record ownership was included. |
| P1 accepted timestamp ordering | `pilot_data.py:21–29,48,131–175` registers an exact UTC conversion SQL function and compares fixed-precision six-digit UTC timestamps, not SQLite floating-point Julian dates. Fresh probes covered offset seconds, fractional offset seconds and 100-microsecond differences across runway, lists, site summaries and exports. The actual newer instant won in every case, while original timestamp provenance was preserved. |
| P1 legacy timestamp ordering | The same SQL conversion applies to existing stored timestamps without rewriting or deleting them. Independent probes inserted old-format records directly through the persistence seam, verified all HTTP ordering surfaces, closed/reopened the store, and verified the registered conversion still selected them correctly after restart. |
| P1 future evidence marked fresh | `mining_server.py:343–345,350–375` rejects measurements more than five minutes ahead in manual and CSV submissions. A six-minute-ahead manual reading returned 422; a mixed valid/future CSV returned 422, `imported: 0`, row 3 error and unchanged stored count. |
| P1 previously stored future evidence | `pilot_data.py:144–175` excludes observations beyond the five-minute cutoff from latest-reading selection and site latest timestamps. A direct persisted future fixture remained stored but produced 404 runway and a null site latest timestamp. The targeted regression also proves a valid current reading wins over that stored future record. |
| P1 tolerated skew | `mining_server.py:411–426` explicitly marks a tolerated two-minute-future observation `stale: true` and `future_clock_skew: true`; it is not presented as fresh evidence. |
| P2 malformed CSRF header | `mining_server.py:742–746` checks ASCII and exact token length before constant-time comparison. Fresh non-ASCII and 1000-character-token probes both returned structured 403 responses without disconnection. |
| Lockout contract | Five wrong attempts returned generic 401; a subsequent correct credential was still denied with the identical generic 401 body and `login_locked` audit event. Rate-limit 429 remains a different policy, not the account-lockout response. |

No remaining P0/P1 blocker was reproduced in the assigned HTTP boundary scope.
This closes the original findings at the tested snapshot, not an unrestricted
claim of constant-time behavior, tamper-proof logging or production readiness.

### Independently executed commands and results

Working directory remains the integration checkout listed above.

```sh
env OPENAI_API_KEY='' OPENAI_MODEL='' PYTHONDONTWRITEBYTECODE=1 "/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python" -m unittest tests.test_pilot_http tests.test_api_v1 tests.test_api_workflows tests.test_workflow_stream_gateway -v
```

**30 tests passed in 16.020 seconds**, exit 0 (25 HTTP, two typed API,
one workflow API, two stream gateway). Existing Starlette/httpx deprecation
warning only.

An additional independent inline probe was executed with the same environment
prefix and interpreter using `python - <<'PY'`. It reused only the HTTP test's
temporary-server setup/request helpers, supplied its own assertions, and
closed the server/stores in `finally`. Its data consisted solely of synthetic
fixtures. It exercised the original reproducers plus fractional offset seconds,
directly persisted legacy records and persistence reopen, six-minute future
manual/CSV rejection, old future exclusion, tolerated skew, malformed CSRF and
correct-password rejection during lockout.

Actual probe output:

```text
PASS denial responses and visible audit effects identical
PASS exact ordering on all routes for new and legacy records; preserved after reopen
PASS >5min manual/CSV rejection is atomic; stored future excluded; tolerated skew nonfresh
PASS nonascii/oversize CSRF 403; enforced lockout generic401
```

### Final reviewed snapshot

The earlier snapshot table remains historical. Current SHA-256 hashes taken
after the independent rerun/probes:

| File | SHA-256 |
| --- | --- |
| `corridor_lifeline/mining_server.py` | `39e0c8360454c69bf3b757d6f626a10294393920a64e246b969609ac0449b36e` |
| `corridor_lifeline/pilot_data.py` | `054e369f2b9446b2cbf196a729ae58cfa8d271b521a9529ee9a0c3bd93c1fe0b` |
| `corridor_lifeline/pilot_admin.py` | `90089340a539fd0987350c315ae699243cb36e7e148f008a8fb5a2d03e9344bf` |
| `corridor_lifeline/api_v1.py` | `2fcf73dcf5c8b013f40f4da0ae76996f4e82631d571017d09199697d3873e663` |
| `tests/test_pilot_http.py` | `fec192446e8da4ee89fe37da1771d1e2d8fe535f495433458c4daa8977ec16f1` |

### Final limits and next action

Lead should run the final integrated full suite before checkpointing. No new
full-suite result is claimed here. Production proxy/TLS, client-IP attribution,
multi-process load, large-history query performance, retention, browser
rendering and real customer-data handling remain outside this re-review.
Retained future history remains available in raw lists/exports for portability
but is excluded from operational latest selection beyond the tolerance.
**Scoped local pass only; no production signoff.**
