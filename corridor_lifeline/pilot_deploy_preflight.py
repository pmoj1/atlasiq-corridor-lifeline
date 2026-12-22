"""Read-only pilot deployment preflight checker (A452, stdlib only).

Audit of existing code before adding this module (2026-12-22):
- ``pilot_readiness_checks.py`` (A308) already provides the reusable
  composable checks this module composes instead of duplicating:
  ``config_presence_check`` (presence/blankness of env variable names only;
  never returns values), ``store_check`` (read-only SQLite ``mode=ro``
  integrity + required tables), ``DependencyCheck`` and
  ``run_readiness_checks`` (per-check timeout/exception isolation). Its
  ``DEFAULT_REQUIRED_TABLES`` covers ``auth.sqlite3`` and ``pilot.sqlite3``.
- ``cloud_server.py`` ``load_config`` validates actual deployment environment
  values (origin/token/port/flags/data-dir) fail-closed; this preflight does
  **not** call it, import it or read/validate any secret value. It only checks
  variable-name presence and reports gaps.
- ``pilot_backup.py`` / ``sqlite_backup.py`` / ``pilot_backup_drill.py`` own
  local backup/restore and synthetic drill proof; ``scripts/ops_check.py`` is
  a read-only local SQLite/audit inspector; ``mining_server.py`` serves
  ``/api/health`` and ``/api/ready``; ``docs/agent-team/fly-pilot-runbook.md``
  and ``docs/agent-team/founder-gates.md`` document Fly.io, DNS/TLS, SMTP and
  pricing as Jaydeane-only. None is edited, duplicated, called out to or
  deployed by this module.
- No reusable deployment-preflight report existed: this module adds ONE new
  standalone read-only checker that returns deterministic ``pass``/``fail``/
  ``gap`` items. It never imports network, provider, SMTP, subprocess or
  deployment libraries, never prints/logs, never deploys, never reads env
  values into output and writes no persistent files (a transient empty probe
  file is created and removed to verify data-dir writability on the supplied
  synthetic/temp path).

Public contract:
- Constants: ``CHECKER_NAME='pilot_deploy_preflight'``, ``PREFLIGHT_VERSION=1``,
  status values ``pass``/``fail``/``gap``, required env variable **names**
  (``ATLASIQ_PUBLIC_ORIGIN``, ``ATLASIQ_ACCESS_TOKEN``, ``ATLASIQ_DATA_DIR``,
  ``ATLASIQ_PILOT_ONLY``), optional recommended variable names (``PORT``,
  ``ATLASIQ_CLOUD_AUTO_AI``, ``ATLASIQ_CLOUD_DAILY_ATTEMPTS``), founder-gate
  item names (``founder_fly_token``, ``founder_dns``, ``founder_smtp``,
  ``founder_pricing``) and ``AWAITING_JAYDEANE``.
- ``run_deploy_preflight(data_dir, *, environ=None, required_env_names=
  REQUIRED_ENV_NAMES, optional_env_names=OPTIONAL_ENV_NAMES,
  required_databases=None, required_tables=None, timeout_seconds=1.0)``:
  runs exactly four local probes via ``pilot_readiness_checks`` and appends
  four static founder-gate items. ``environ=None`` uses the process
  environment mapping; tests/callers may inject a synthetic mapping. Only
  variable-name presence is checked: values are never copied, formatted,
  logged or returned. ``data_dir`` must be an explicit existing synthetic/temp
  directory; writability is proved with a zero-byte ephemeral probe file that
  is removed before return (no data-dir creation, no persistent mutation).
  SQLite integrity/required-table checks open the supplied synthetic DBs
  strictly read-only and never create/migrate files.
- Each item has fixed keys: ``item``, ``category``, ``status``
  (``pass``/``fail``/``gap``), ``code``, ``detail``, ``required``,
  ``founder_gate``, ``awaiting`` and ``label``. The four founder-gate items
  are always ``status='gap'``, ``code='awaiting_jaydeane'``,
  ``founder_gate=True``, ``awaiting='Jaydeane'`` and
  ``label=AWAITING_JAYDEANE`` (Fly token, DNS/TLS origin, SMTP/email sending,
  pricing/commercial terms) regardless of environment; a present token never
  clears a founder gate and is never read into output.
- Report has fixed deterministic keys: checker/version, ``preparation_only``,
  ``read_only``, ``deployment_performed=False``, ``network_calls=0``,
  ``external_calls=0``, ``persistent_mutations=0``,
  ``ephemeral_probe_removed=True``, ``secret_values_in_output=False``,
  ``secret_values_logged=False``, ``ready_for_deployment=False``,
  ``not_yet_ready_for_pilots=True``, ``founder_gates_open=True``,
  ``verdict='not_ready'``, ``overall_status`` (``fail`` when any item failed,
  otherwise ``gap`` because founder gates await Jaydeane), ``blocking_failures``
  (failed item ids only), ``founder_gates_awaiting_jaydeane`` (four ids),
  ``counts`` (total/pass/fail/gap), ordered ``items`` and ``notice``. No paths,
  timestamps, durations, env values or secret values are included, so repeated
  runs on the same inputs produce equal reports. Invalid arguments fail with
  fixed secret-free ``ValueError`` messages (or the underlying readiness
  checker's fixed validation message). Synthetic/local only; no real
  compliance, safety or certification claim; **NOT YET READY FOR PILOTS**
  retained.
"""
from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
import tempfile
from typing import Any

from . import pilot_readiness_checks

CHECKER_NAME = 'pilot_deploy_preflight'
PREFLIGHT_VERSION = 1
STATUS_PASS = 'pass'
STATUS_FAIL = 'fail'
STATUS_GAP = 'gap'
PREFLIGHT_STATUSES = frozenset({STATUS_PASS, STATUS_FAIL, STATUS_GAP})
REQUIRED_ENV_NAMES = (
    'ATLASIQ_PUBLIC_ORIGIN',
    'ATLASIQ_ACCESS_TOKEN',
    'ATLASIQ_DATA_DIR',
    'ATLASIQ_PILOT_ONLY',
)
OPTIONAL_ENV_NAMES = (
    'PORT',
    'ATLASIQ_CLOUD_AUTO_AI',
    'ATLASIQ_CLOUD_DAILY_ATTEMPTS',
)
FOUNDER_GATE_NAMES = (
    'founder_fly_token',
    'founder_dns',
    'founder_smtp',
    'founder_pricing',
)
AWAITING_JAYDEANE = 'awaiting Jaydeane'
AWAITING_OWNER = 'Jaydeane'
FOUNDER_GATE_LABEL = AWAITING_JAYDEANE
RECORD_SOURCE = 'synthetic_local_preflight'
DEFAULT_TIMEOUT_SECONDS = 1.0
PROBE_PREFIX = '.atlasiq-deploy-preflight-'
NOTICE = (
    'Preparation-only read-only preflight; no deployment, DNS, SMTP, network, '
    'provider call, pricing decision or secret audit was performed. Founder '
    'gates await Jaydeane. NOT YET READY FOR PILOTS.'
)

_FOUNDER_GATE_DEFINITIONS = (
    {
        'item': 'founder_fly_token',
        'gate': 'G02/G04',
        'detail': (
            'Fly.io deployment and Fly token (FLY_API_TOKEN) approval are '
            'Jaydeane-only; no token value is read, printed, stored or used '
            'by this preflight.'
        ),
    },
    {
        'item': 'founder_dns',
        'gate': 'G03',
        'detail': (
            'DNS/TLS and public HTTPS origin approval are Jaydeane-only; no '
            'DNS lookup, certificate action or network call is performed.'
        ),
    },
    {
        'item': 'founder_smtp',
        'gate': 'G01/G04',
        'detail': (
            'SMTP/email sending approval is Jaydeane-only; no SMTP connection, '
            'message delivery or mail credential read is performed.'
        ),
    },
    {
        'item': 'founder_pricing',
        'gate': 'G05',
        'detail': (
            'Pricing and commercial terms confirmation are Jaydeane-only; no '
            'price, customer or commitment is decided or invented.'
        ),
    },
)

_CATEGORY_BY_CHECK = {
    'env_presence': 'environment_names',
    'data_dir_writable': 'filesystem',
    'sqlite_integrity': 'sqlite_integrity',
}


def _coerce_data_dir(data_dir: Any) -> Path:
    if data_dir is None or isinstance(data_dir, (bool, int, float, bytes)):
        raise ValueError('data_dir must be a filesystem path')
    if isinstance(data_dir, str) and not data_dir.strip():
        raise ValueError('data_dir must be a filesystem path')
    try:
        path = Path(data_dir)
    except (TypeError, ValueError, OSError):
        raise ValueError('data_dir must be a filesystem path') from None
    if not str(path):
        raise ValueError('data_dir must be a filesystem path')
    return path


def _probe_result(status: str, code: str, detail: str) -> dict[str, str]:
    return {'status': status, 'code': code, 'detail': detail}


def _probe_data_dir_writable(path: Path) -> dict[str, str]:
    """Check writability on a temp/synthetic path with a removed empty probe."""
    try:
        if path.is_symlink():
            return _probe_result(
                pilot_readiness_checks.STATUS_FAILED,
                'data_dir_symlink', 'data_dir must not be a symlink')
        if not path.exists():
            return _probe_result(
                pilot_readiness_checks.STATUS_FAILED,
                'data_dir_missing', 'data_dir does not exist')
        if not path.is_dir():
            return _probe_result(
                pilot_readiness_checks.STATUS_FAILED,
                'data_dir_not_directory', 'data_dir is not a directory')
    except OSError:
        return _probe_result(
            pilot_readiness_checks.STATUS_FAILED,
            'data_dir_unavailable', 'data_dir is unavailable')
    file_descriptor = None
    probe_path = None
    try:
        file_descriptor, probe_path = tempfile.mkstemp(
            prefix=PROBE_PREFIX, dir=str(path))
        os.close(file_descriptor)
        file_descriptor = None
        os.unlink(probe_path)
        probe_path = None
        return _probe_result(
            pilot_readiness_checks.STATUS_OK,
            'data_dir_writable',
            'ephemeral writability probe created and removed')
    except OSError:
        return _probe_result(
            pilot_readiness_checks.STATUS_FAILED,
            'data_dir_not_writable', 'data_dir is not writable')
    finally:
        if file_descriptor is not None:
            try:
                os.close(file_descriptor)
            except OSError:
                pass
        if probe_path is not None:
            try:
                os.unlink(probe_path)
            except OSError:
                pass


def _mapped_status(readiness_status: str) -> str:
    if readiness_status == pilot_readiness_checks.STATUS_OK:
        return STATUS_PASS
    if readiness_status == pilot_readiness_checks.STATUS_DEGRADED:
        return STATUS_GAP
    return STATUS_FAIL


def founder_gate_items() -> list[dict[str, Any]]:
    """Return fresh static founder-gate gap items (always awaiting Jaydeane)."""
    items = []
    for definition in _FOUNDER_GATE_DEFINITIONS:
        items.append({
            'item': definition['item'],
            'category': 'founder_gate',
            'status': STATUS_GAP,
            'code': 'awaiting_jaydeane',
            'detail': definition['detail'],
            'required': True,
            'founder_gate': True,
            'awaiting': AWAITING_OWNER,
            'label': FOUNDER_GATE_LABEL,
        })
    return items


def _readiness_item(result: Mapping[str, Any]) -> dict[str, Any]:
    name = result['name']
    return {
        'item': name,
        'category': _CATEGORY_BY_CHECK.get(name, 'local'),
        'status': _mapped_status(result['status']),
        'code': result['code'],
        'detail': result['detail'],
        'required': result['required'],
        'founder_gate': False,
        'awaiting': None,
        'label': None,
    }


def run_deploy_preflight(
        data_dir: Any,
        *,
        environ: Mapping[str, Any] | None = None,
        required_env_names: Any = REQUIRED_ENV_NAMES,
        optional_env_names: Any = OPTIONAL_ENV_NAMES,
        required_databases: Any = None,
        required_tables: Mapping[str, Any] | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run deterministic pass/fail/gap deployment preflight on synthetic inputs."""
    path = _coerce_data_dir(data_dir)
    env = os.environ if environ is None else environ
    checks = [
        pilot_readiness_checks.config_presence_check(
            env,
            required_keys=required_env_names,
            optional_keys=optional_env_names,
            name='env_presence',
            required=True,
        ),
        pilot_readiness_checks.DependencyCheck(
            name='data_dir_writable',
            probe=lambda: _probe_data_dir_writable(path),
            required=True,
        ),
        pilot_readiness_checks.store_check(
            path,
            required_databases=required_databases,
            required_tables=required_tables,
            name='sqlite_integrity',
            required=True,
        ),
    ]
    report = pilot_readiness_checks.run_readiness_checks(
        checks, timeout_seconds=timeout_seconds)
    local_items = [_readiness_item(result) for result in report['checks']]
    items = local_items + founder_gate_items()
    counts = {STATUS_PASS: 0, STATUS_FAIL: 0, STATUS_GAP: 0}
    for item in items:
        counts[item['status']] += 1
    blocking_failures = [item['item'] for item in items
                         if item['status'] == STATUS_FAIL]
    founder_ids = [item['item'] for item in items
                   if item['founder_gate'] and item['awaiting'] == AWAITING_OWNER]
    return {
        'checker': CHECKER_NAME,
        'version': PREFLIGHT_VERSION,
        'record_source': RECORD_SOURCE,
        'preparation_only': True,
        'read_only': True,
        'deployment_performed': False,
        'network_calls': 0,
        'external_calls': 0,
        'persistent_mutations': 0,
        'ephemeral_probe_removed': True,
        'secret_values_in_output': False,
        'secret_values_logged': False,
        'ready_for_deployment': False,
        'not_yet_ready_for_pilots': True,
        'founder_gates_open': True,
        'verdict': 'not_ready',
        'overall_status': STATUS_FAIL if blocking_failures else STATUS_GAP,
        'blocking_failures': blocking_failures,
        'founder_gates_awaiting_jaydeane': founder_ids,
        'counts': {
            'total': len(items),
            'pass': counts[STATUS_PASS],
            'fail': counts[STATUS_FAIL],
            'gap': counts[STATUS_GAP],
        },
        'items': items,
        'notice': NOTICE,
    }


run_preflight = run_deploy_preflight
deployment_preflight = run_deploy_preflight

__all__ = [
    'AWAITING_JAYDEANE',
    'AWAITING_OWNER',
    'CHECKER_NAME',
    'DEFAULT_TIMEOUT_SECONDS',
    'FOUNDER_GATE_LABEL',
    'FOUNDER_GATE_NAMES',
    'NOTICE',
    'OPTIONAL_ENV_NAMES',
    'PREFLIGHT_STATUSES',
    'PREFLIGHT_VERSION',
    'PROBE_PREFIX',
    'RECORD_SOURCE',
    'REQUIRED_ENV_NAMES',
    'STATUS_FAIL',
    'STATUS_GAP',
    'STATUS_PASS',
    'deployment_preflight',
    'founder_gate_items',
    'run_deploy_preflight',
    'run_preflight',
]
