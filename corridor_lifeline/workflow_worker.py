"""Independent local deterministic workflow worker, not a hosted service.

No frontend, paid model, provider fetch or external notification is required.
Run against the same trusted demo data directory as the API. Database leases
coordinate node claims; a process lock limits this CLI scheduler to one instance.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import math
import os
from pathlib import Path
import signal
import tempfile
import threading


@contextmanager
def worker_lock(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(directory / '.workflow-worker.lock', flags, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('A workflow CLI worker already owns this data directory.') from None
        yield
    finally:
        os.close(fd)


def _heartbeat(directory, state, last_success_at=None):
    payload = {'status': state, 'checked_at': datetime.now(timezone.utc).isoformat(),
               'last_successful_tick_at': last_success_at, 'pid': os.getpid(),
               'scope': 'Local deterministic workflow scheduler; not provider, AI, cloud or tenant readiness.'}
    fd, temporary = tempfile.mkstemp(prefix='.workflow-worker-', dir=directory)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(payload, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, Path(directory) / 'workflow-worker-status.json')
    finally:
        Path(temporary).unlink(missing_ok=True)


def run_worker(data_dir, interval_seconds=1, once=False, stop_event=None, engine_factory=None):
    if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, (int, float)) or not math.isfinite(interval_seconds) or not 0.05 <= interval_seconds <= 60:
        raise ValueError('Worker poll interval must be finite and between 0.05 and 60 seconds.')
    # Import lazily: health/status reads and --help never initialize application
    # workers, local credentials or a live provider connection.
    from .mining_server import Store
    if engine_factory is None:
        from .workflow_engine import WorkflowEngine
        engine_factory = WorkflowEngine
    stop_event = stop_event or threading.Event()
    directory = Path(data_dir)
    with worker_lock(directory):
        class WorkerContext:
            pass
        service = WorkerContext()
        service.store = Store(directory / 'mining.sqlite3')
        engine = engine_factory(service, start_worker=False)
        success_at = None
        failed = False
        try:
            while not stop_event.is_set():
                try:
                    engine.run_due()
                    engine.run_pending()
                    success_at = datetime.now(timezone.utc).isoformat()
                    _heartbeat(directory, 'running', success_at)
                    failed = False
                except Exception:
                    failed = True
                    # Never print provider/storage messages, workflow payloads,
                    # credentials or customer records into process logs.
                    print('Workflow tick failed; persistent execution history remains authoritative.', flush=True)
                    try:
                        _heartbeat(directory, 'degraded', success_at)
                    except OSError:
                        pass
                if once:
                    return 1 if failed else 0
                stop_event.wait(interval_seconds)
            return 0
        finally:
            engine.close()
            try:
                _heartbeat(directory, 'stopped', success_at)
            except OSError:
                pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', default=os.environ.get('ATLASIQ_DATA_DIR', 'output/mining'))
    parser.add_argument('--interval', type=float, default=1, help='Local scheduler poll seconds; not an external provider cadence')
    parser.add_argument('--once', action='store_true', help='Run one scheduler/pending-work tick, then exit')
    args = parser.parse_args(argv)
    stop = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_args: stop.set())
    try:
        return run_worker(args.data_dir, args.interval, args.once, stop)
    except (ValueError, OSError):
        parser.exit(2, 'Workflow worker could not start. Check the trusted data directory, singleton lock and configuration.\n')


if __name__ == '__main__':
    raise SystemExit(main())
