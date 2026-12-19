#!/usr/bin/env python3
"""Local loopback load/smoke check for the AtlasIQ pilot server (A9).

Stdlib only (no third-party packages, no deployment, no provider calls).
By default this script:

1. Creates a disposable temporary data directory and home directory.
2. Provisions one synthetic pilot tenant/account with a random password.
3. Starts the local pilot server (`corridor_lifeline.mining_server`) on
   loopback (`127.0.0.1`, ephemeral port) with `ATLASIQ_PILOT_ONLY=true`,
   no public origin, no shared access token, no monitor/collectors, and
   empty model credentials.
4. Runs concurrent synthetic requests: health, pilot login, session check,
   runway read, CSV import and CSV export.
5. Prints a JSON summary with latency percentiles (milliseconds) and error
   counts only. It never prints credentials, cookies, CSRF tokens, email
   addresses, site IDs, reading values, file paths, request IDs or response
   bodies. All synthetic data is removed on exit.

Usage:
    python scripts/load_check.py
    python scripts/load_check.py --concurrency 4 --rounds 2

Limits: loopback single-process smoke/load check only. It does not test TLS,
a reverse proxy, Render limits, multi-instance contention, production
credentials, PBKDF2 configuration other than the local default, sustained
soak behaviour, backup/restore or real customer data. It starts the same
local entrypoint used for desktop/local runs, not the cloud runtime.
"""
import argparse
import concurrent.futures
import http.client
import json
import math
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

REPO_ROOT = Path(__file__).resolve().parents[1]
CHECK_NAME = "atlasiq-local-loopback-load-check"
MAX_CONCURRENCY = 8  # pilot login IP limit is 20/min; one login per worker
MAX_ROUNDS = 20
SITE_ID = "load-site"
SYNTHETIC_EMAIL = "load-check@example.invalid"
BASE_TIMESTAMP = datetime(2000, 1, 1, tzinfo=timezone.utc)
TEMPLATE_HEADER = ("site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,"
                   "reserve_l,next_delivery_at,next_delivery_l,delivery_confirmed")
WORKLOAD_OPERATIONS = ("health", "pilot_session", "runway", "csv_import", "csv_export")
EXPECTED_OPERATIONS = ("health", "pilot_login", "pilot_session", "runway",
                       "csv_import", "csv_export")
_PROVISION_CODE = """
import json, sys
from corridor_lifeline.tenant_auth import TenantAuthStore
request = json.load(sys.stdin)
store = TenantAuthStore(request["auth_path"])
try:
    tenant = store.create_tenant(request["tenant_name"])
    store.create_user(tenant, request["email"], request["password"], "admin")
finally:
    store.close()
print("provisioned")
"""


class LoadCheckError(Exception):
    """Fatal local harness error with a fixed, non-sensitive code."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class CheckFailure(Exception):
    """One request failed validation; category is a safe fixed label."""

    def __init__(self, category):
        super().__init__(category)
        self.category = category


@dataclass
class Sample:
    operation: str
    ok: bool
    latency_ms: float
    error_class: str = None


def _minimal_env(data_dir, home_dir):
    """Only synthetic local settings; never inherit parent secrets or credentials."""
    return {
        "HOME": str(home_dir),
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": str(REPO_ROOT),
        "ATLASIQ_DATA_DIR": str(data_dir),
        "ATLASIQ_PILOT_ONLY": "true",
        "ATLASIQ_CLOUD_AUTO_AI": "false",
        "ATLASIQ_ACCESS_TOKEN": "",
        "ATLASIQ_PUBLIC_ORIGIN": "",
        "OPENAI_API_KEY": "",
        "OPENAI_MODEL": "",
    }


def _free_loopback_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _provision_synthetic_account(data_dir, home_dir, email, password):
    """Create one disposable synthetic pilot account without argv/env secrets."""
    request = {
        "auth_path": str(data_dir / "auth.sqlite3"),
        "tenant_name": "Load Check Synthetic Tenant",
        "email": email,
        # Default local hash cost is used so login latency is representative.
        "password": password,
    }
    try:
        result = subprocess.run(
            [sys.executable, "-c", _PROVISION_CODE],
            input=json.dumps(request),
            text=True,
            capture_output=True,
            cwd=str(REPO_ROOT),
            env=_minimal_env(data_dir, home_dir),
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        raise LoadCheckError("provisioning_failed") from None
    if result.returncode != 0:
        raise LoadCheckError("provisioning_failed")


def _start_server(port, data_dir, home_dir):
    command = [sys.executable, "-m", "corridor_lifeline.mining_server",
               "--host", "127.0.0.1", "--port", str(port)]
    try:
        return subprocess.Popen(
            command,
            cwd=str(REPO_ROOT),
            env=_minimal_env(data_dir, home_dir),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError:
        raise LoadCheckError("server_start_failed") from None


def _stop_server(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _http_request(port, method, path, headers=None, body=None, timeout=15.0):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        raw = response.read()
        return response.status, {key.lower(): value for key, value in response.getheaders()}, raw
    finally:
        connection.close()


def _json_object(raw):
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError):
        raise CheckFailure("invalid_response") from None
    if not isinstance(value, dict):
        raise CheckFailure("invalid_response")
    return value


def _wait_for_health(port, process, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise LoadCheckError("server_exited_before_ready")
        try:
            status, _, raw = _http_request(port, "GET", "/api/health", timeout=1.0)
            if status == 200:
                data = _json_object(raw)
                if (data.get("service") == "AtlasIQ mining demo"
                        and data.get("status") == "ok" and data.get("mode") == "synthetic"):
                    return
        except (OSError, http.client.HTTPException, CheckFailure):
            pass
        time.sleep(0.1)
    raise LoadCheckError("server_not_ready")


def _fetch_csrf(port, timeout):
    try:
        status, _, raw = _http_request(port, "GET", "/pilot", timeout=timeout)
    except (OSError, http.client.HTTPException):
        raise LoadCheckError("csrf_token_unavailable") from None
    if status != 200:
        raise LoadCheckError("csrf_token_unavailable")
    match = re.search(r'<meta\s+name="atlasiq-token"\s+content="([^"]+)"', raw.decode("utf-8", "replace"))
    if not match or not match.group(1) or match.group(1) == "__MINING_TOKEN__":
        raise LoadCheckError("csrf_token_unavailable")
    return match.group(1)


def _probe_pilot_only(port, timeout):
    """Confirm the started server really blocks a legacy surface (404)."""
    try:
        status, _, raw = _http_request(port, "GET", "/api/v1/sites", timeout=timeout)
        if status != 404:
            raise LoadCheckError("pilot_only_gate_not_active")
        data = _json_object(raw)
        if data.get("error") != "Not found":
            raise LoadCheckError("pilot_only_gate_not_active")
    except CheckFailure:
        raise LoadCheckError("pilot_only_gate_not_active") from None
    except (OSError, http.client.HTTPException):
        raise LoadCheckError("pilot_only_gate_not_active") from None


def _timed(operation, action):
    started = time.perf_counter()
    try:
        value = action()
    except CheckFailure as exc:
        return Sample(operation, False, (time.perf_counter() - started) * 1000, exc.category), None
    except (TimeoutError, socket.timeout):
        return Sample(operation, False, (time.perf_counter() - started) * 1000, "timeout"), None
    except http.client.HTTPException:
        return Sample(operation, False, (time.perf_counter() - started) * 1000, "protocol_error"), None
    except OSError:
        return Sample(operation, False, (time.perf_counter() - started) * 1000, "connection_error"), None
    except Exception:
        return Sample(operation, False, (time.perf_counter() - started) * 1000, "unexpected_error"), None
    return Sample(operation, True, (time.perf_counter() - started) * 1000, None), value


def _expect_status(status, expected):
    if status != expected:
        raise CheckFailure("http_" + str(int(status)))


def _op_health(port, timeout):
    status, _, raw = _http_request(port, "GET", "/api/health", timeout=timeout)
    _expect_status(status, 200)
    data = _json_object(raw)
    if not (data.get("service") == "AtlasIQ mining demo"
            and data.get("status") == "ok" and data.get("mode") == "synthetic"):
        raise CheckFailure("invalid_response")


def _op_login(port, csrf, origin, email, password, timeout):
    body = json.dumps({"email": email, "password": password}).encode("utf-8")
    headers = {"Content-Type": "application/json", "Origin": origin,
               "X-AtlasIQ-Token": csrf}
    status, response_headers, raw = _http_request(
        port, "POST", "/api/pilot/login", headers=headers, body=body, timeout=timeout)
    _expect_status(status, 200)
    data = _json_object(raw)
    if data.get("status") != "authenticated" or not isinstance(data.get("principal"), dict):
        raise CheckFailure("invalid_response")
    set_cookie = response_headers.get("set-cookie", "")
    cookie = set_cookie.split(";", 1)[0].strip()
    prefix = "atlasiq_pilot_session="
    if not cookie.startswith(prefix) or len(cookie) <= len(prefix):
        raise CheckFailure("missing_cookie")
    return cookie


def _op_session(port, cookie, timeout):
    status, _, raw = _http_request(
        port, "GET", "/api/pilot/session", headers={"Cookie": cookie}, timeout=timeout)
    _expect_status(status, 200)
    data = _json_object(raw)
    principal = data.get("principal")
    if not isinstance(principal, dict) or not principal.get("tenant_id"):
        raise CheckFailure("invalid_response")


def _op_runway(port, cookie, timeout):
    status, _, raw = _http_request(
        port, "GET", "/api/pilot/sites/" + SITE_ID + "/runway",
        headers={"Cookie": cookie}, timeout=timeout)
    _expect_status(status, 200)
    data = _json_object(raw)
    runway = data.get("runway")
    if (data.get("site_id") != SITE_ID or not isinstance(runway, dict)
            or not isinstance(runway.get("hours_to_reserve"), (int, float))):
        raise CheckFailure("invalid_response")


def _csv_payload(measured_at):
    return (TEMPLATE_HEADER + "\n"
            + SITE_ID + "," + measured_at
            + ",500000,185000,4200,50000,,,\n").encode("utf-8")


def _op_csv_import(port, cookie, csrf, origin, measured_at, timeout):
    headers = {"Cookie": cookie, "Origin": origin,
               "X-AtlasIQ-Token": csrf, "Content-Type": "text/csv; charset=utf-8"}
    status, _, raw = _http_request(
        port, "POST", "/api/pilot/readings/import", headers=headers,
        body=_csv_payload(measured_at), timeout=timeout)
    _expect_status(status, 201)
    data = _json_object(raw)
    if data.get("imported") != 1:
        raise CheckFailure("invalid_response")


def _op_csv_export(port, cookie, timeout):
    status, response_headers, raw = _http_request(
        port, "GET", "/api/pilot/sites/" + SITE_ID + "/export.csv",
        headers={"Cookie": cookie}, timeout=timeout)
    _expect_status(status, 200)
    if (not response_headers.get("content-type", "").startswith("text/csv")
            or not raw.startswith(b"site_id,") or SITE_ID.encode("ascii") not in raw):
        raise CheckFailure("invalid_response")


def _run_job(operation, port, cookie, csrf, origin, measured_at, timeout):
    if operation == "health":
        sample, _ = _timed(operation, lambda: _op_health(port, timeout))
    elif operation == "pilot_session":
        sample, _ = _timed(operation, lambda: _op_session(port, cookie, timeout))
    elif operation == "runway":
        sample, _ = _timed(operation, lambda: _op_runway(port, cookie, timeout))
    elif operation == "csv_import":
        sample, _ = _timed(operation, lambda: _op_csv_import(
            port, cookie, csrf, origin, measured_at, timeout))
    else:
        sample, _ = _timed(operation, lambda: _op_csv_export(port, cookie, timeout))
    return sample


def _percentile(ordered, percentile):
    """Nearest-rank percentile over an already sorted non-empty list."""
    if not ordered:
        return None
    rank = max(1, math.ceil(percentile / 100.0 * len(ordered)))
    return round(ordered[min(rank, len(ordered)) - 1], 3)


def _latency_summary(values):
    ordered = sorted(values)
    return {
        "p50": _percentile(ordered, 50),
        "p95": _percentile(ordered, 95),
        "p99": _percentile(ordered, 99),
        "max": round(ordered[-1], 3) if ordered else None,
    }


def summarize(samples):
    """Aggregate samples into safe counts/percentiles only; no payloads or IDs."""
    grouped = {}
    all_latencies = []
    all_errors = {}
    for sample in samples:
        entry = grouped.setdefault(sample.operation, {"latencies": [], "errors": {}})
        entry["latencies"].append(sample.latency_ms)
        all_latencies.append(sample.latency_ms)
        if not sample.ok:
            category = sample.error_class or "error"
            entry["errors"][category] = entry["errors"].get(category, 0) + 1
            all_errors[category] = all_errors.get(category, 0) + 1
    operations = {}
    for name in sorted(grouped):
        entry = grouped[name]
        errors = dict(sorted(entry["errors"].items()))
        operations[name] = {
            "requests": len(entry["latencies"]),
            "errors": sum(errors.values()),
            "error_classes": errors,
            "latency_ms": _latency_summary(entry["latencies"]),
        }
    totals = {
        "requests": len(samples),
        "errors": sum(all_errors.values()),
        "error_classes": dict(sorted(all_errors.items())),
        "latency_ms": _latency_summary(all_latencies),
    }
    return {"operations": operations, "totals": totals}


def run_load_check(concurrency=4, rounds=2, timeout=15.0):
    """Run the local loopback harness and return the safe report dictionary."""
    password = secrets.token_urlsafe(24)
    samples = []
    with tempfile.TemporaryDirectory(prefix="atlasiq-load-check-") as temporary:
        root = Path(temporary)
        data_dir = root / "data"
        home_dir = root / "home"
        data_dir.mkdir(mode=0o700)
        home_dir.mkdir(mode=0o700)
        _provision_synthetic_account(data_dir, home_dir, SYNTHETIC_EMAIL, password)
        port = _free_loopback_port()
        process = _start_server(port, data_dir, home_dir)
        try:
            _wait_for_health(port, process, timeout)
            csrf = _fetch_csrf(port, timeout)
            origin = "http://127.0.0.1:" + str(port)
            _probe_pilot_only(port, timeout)
            with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
                login_futures = [
                    pool.submit(_timed, "pilot_login",
                                lambda: _op_login(port, csrf, origin, SYNTHETIC_EMAIL, password, timeout))
                    for _ in range(concurrency)
                ]
                login_results = [future.result() for future in login_futures]
                samples.extend(sample for sample, _ in login_results)
                cookies = [cookie for _, cookie in login_results if cookie]
                if len(cookies) != concurrency:
                    raise LoadCheckError("pilot_login_failed")
                # Seed one synthetic site reading so runway read/export have data.
                try:
                    _op_csv_import(port, cookies[0], csrf, origin, BASE_TIMESTAMP.isoformat(), timeout)
                except CheckFailure as exc:
                    raise LoadCheckError("seed_import_failed_" + exc.category) from None
                futures = []
                job_index = 0
                for cookie in cookies:
                    for _ in range(rounds):
                        for operation in WORKLOAD_OPERATIONS:
                            job_index += 1
                            measured_at = (BASE_TIMESTAMP + timedelta(seconds=job_index)).isoformat()
                            futures.append(pool.submit(
                                _run_job, operation, port, cookie, csrf, origin, measured_at, timeout))
                samples.extend(future.result() for future in futures)
        finally:
            _stop_server(process)
    summary = summarize(samples)
    expected_counts = {"pilot_login": concurrency}
    for name in WORKLOAD_OPERATIONS:
        expected_counts[name] = concurrency * rounds
    operations = summary["operations"]
    ok = (summary["totals"]["errors"] == 0
          and all(operations.get(name, {}).get("requests") == expected_counts[name]
                  for name in EXPECTED_OPERATIONS))
    return {
        "check": CHECK_NAME,
        "synthetic_data_only": True,
        "loopback_only": True,
        "pilot_only": True,
        "concurrency": concurrency,
        "rounds": rounds,
        "operations": operations,
        "totals": summary["totals"],
        "ok": ok,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Local loopback pilot load/smoke check (stdlib only; synthetic data only)")
    parser.add_argument("--concurrency", type=int, default=4,
                        help="concurrent workers and pilot logins (1-%d; default 4)" % MAX_CONCURRENCY)
    parser.add_argument("--rounds", type=int, default=2,
                        help="workload rounds per worker (1-%d; default 2)" % MAX_ROUNDS)
    parser.add_argument("--timeout", type=float, default=15.0,
                        help="per-request/server-start timeout in seconds (1-60; default 15)")
    args = parser.parse_args(argv)
    if not 1 <= args.concurrency <= MAX_CONCURRENCY:
        parser.error("--concurrency must be from 1 to %d" % MAX_CONCURRENCY)
    if not 1 <= args.rounds <= MAX_ROUNDS:
        parser.error("--rounds must be from 1 to %d" % MAX_ROUNDS)
    if not 1.0 <= args.timeout <= 60.0:
        parser.error("--timeout must be from 1 to 60 seconds")
    try:
        report = run_load_check(args.concurrency, args.rounds, args.timeout)
    except LoadCheckError as exc:
        print(json.dumps({"check": CHECK_NAME, "synthetic_data_only": True,
                          "ok": False, "error": exc.code}, sort_keys=True))
        return 1
    except Exception:
        print(json.dumps({"check": CHECK_NAME, "synthetic_data_only": True,
                          "ok": False, "error": "unexpected_error"}, sort_keys=True))
        return 1
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
