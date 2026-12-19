"""Single-instance cloud runtime; local desktop startup semantics are unchanged."""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
from http.server import ThreadingHTTPServer
import ipaddress
import os
from pathlib import Path
import re
import signal
import threading
from urllib.parse import urlsplit


@dataclass(frozen=True)
class CloudConfig:
    origin: str
    access_token: str
    data_dir: str = '/var/data/atlasiq'
    port: int = 10000
    auto_ai: bool = False
    daily_attempts: int = 8
    pilot_only: bool = False
    # Explicit local-development opt-in only; load_config defaults this to false.
    local_development: bool = False


def load_config(environ=None):
    env = os.environ if environ is None else environ
    origin = env.get('ATLASIQ_PUBLIC_ORIGIN') or env.get('RENDER_EXTERNAL_URL', '')
    if not isinstance(origin, str) or origin != origin.strip() or any(ord(c) < 33 for c in origin):
        raise ValueError('Configure an exact HTTPS public origin')
    parsed = urlsplit(origin)
    try:
        port = parsed.port
    except ValueError:
        raise ValueError('Configure an exact HTTPS public origin') from None
    hostname = parsed.hostname or ''
    if (parsed.scheme != 'https' or not hostname or parsed.username is not None or parsed.password is not None
            or parsed.path not in ('', '/') or parsed.query or parsed.fragment or port not in (None, 443)
            or hostname == 'localhost' or hostname.endswith(('.local', '.localhost', '.internal', '.test', '.invalid', '.localdomain'))):
        raise ValueError('Configure an exact HTTPS public origin')
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        labels = hostname.split('.')
        if (len(labels) < 2 or len(hostname) > 253 or not hostname.isascii()
                or not any(c.isalpha() for c in labels[-1])
                or any(not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label) for label in labels)):
            raise ValueError('Use a public HTTPS hostname') from None
    else:
        if not address.is_global:
            raise ValueError('Use a public HTTPS hostname')
    token = env.get('ATLASIQ_ACCESS_TOKEN', '')
    if not isinstance(token, str) or not 32 <= len(token) <= 1024 or any(ord(c) < 33 or ord(c) > 126 for c in token):
        raise ValueError('Configure a private access token of at least 32 characters')
    raw_port = env.get('PORT', '10000')
    if not isinstance(raw_port, str) or not raw_port.isascii() or not raw_port.isdecimal() or not 1 <= int(raw_port) <= 65535:
        raise ValueError('PORT must be an integer from 1 to 65535')
    mode = env.get('ATLASIQ_CLOUD_AUTO_AI', 'false')
    if mode not in ('true', 'false'):
        raise ValueError('ATLASIQ_CLOUD_AUTO_AI must be true or false')
    raw_cap = env.get('ATLASIQ_CLOUD_DAILY_ATTEMPTS', '8')
    if not isinstance(raw_cap, str) or not raw_cap.isascii() or not raw_cap.isdecimal() or not 1 <= int(raw_cap) <= 24:
        raise ValueError('ATLASIQ_CLOUD_DAILY_ATTEMPTS must be from 1 to 24')
    pilot_only_raw = env.get('ATLASIQ_PILOT_ONLY', 'false')
    if pilot_only_raw not in ('true', 'false'):
        raise ValueError('ATLASIQ_PILOT_ONLY must be true or false')
    local_dev_raw = env.get('ATLASIQ_CLOUD_LOCAL_DEV', 'false')
    if local_dev_raw not in ('true', 'false'):
        raise ValueError('ATLASIQ_CLOUD_LOCAL_DEV must be true or false')
    if mode == 'true' and not (env.get('OPENAI_API_KEY', '').strip() and env.get('OPENAI_MODEL', '').strip()):
        raise ValueError('Cloud automatic AI requires model credentials in the host secret manager')
    directory = env.get('ATLASIQ_DATA_DIR', '/var/data/atlasiq')
    if not isinstance(directory, str) or not directory or not Path(directory).is_absolute():
        raise ValueError('ATLASIQ_DATA_DIR must be an absolute persistent directory')
    canonical_host = '[' + hostname + ']' if ':' in hostname else hostname
    return CloudConfig(
        'https://' + canonical_host, token, directory, int(raw_port),
        mode == 'true', int(raw_cap), pilot_only_raw == 'true',
        local_dev_raw == 'true')


def prepare_data_directory(path):
    """Bootstrap only the fixed mounted app folder, then run without root."""
    directory = Path(path)
    if not directory.is_absolute() or any(p.is_symlink() for p in (directory, *directory.parents)):
        raise ValueError('Persistent data must use a nonsymlink absolute path')
    if os.geteuid() == 0:
        if str(directory) != '/var/data/atlasiq':
            raise ValueError('Root bootstrap is restricted to /var/data/atlasiq')
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Never recursively change existing records or migrate another user's DB.
        os.chown(directory, 10001, 10001)
        os.chmod(directory, 0o700)
        os.setgroups([])
        os.setgid(10001)
        os.setuid(10001)
    else:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.stat().st_uid != os.geteuid():
            raise ValueError('Persistent data directory must belong to the service user')
        os.chmod(directory, 0o700)
    os.umask(0o077)
    if not os.access(directory, os.R_OK | os.W_OK | os.X_OK):
        raise ValueError('Persistent data directory is not writable')
    return directory


@contextmanager
def cloud_lock(directory):
    fd = os.open(Path(directory) / '.cloud-server.lock', os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('A cloud HTTP process already owns this data directory') from None
        yield
    finally:
        os.close(fd)


def _restricts_to_public_origin(config):
    """Cloud HTTPS mode restricts Host/Origin to the exact public origin.

    Local/demo mode (no public origin), explicit local-development opt-in and
    non-HTTPS local configurations keep the existing loopback behaviour.
    """
    if getattr(config, 'local_development', False) is True:
        return False
    origin = getattr(config, 'origin', '')
    if not isinstance(origin, str) or not origin:
        return False
    parsed = urlsplit(origin.rstrip('/'))
    return parsed.scheme == 'https' and bool(parsed.netloc)


def _public_origin_handler(handler, service, origin):
    """Wrap the real MiningService handler with exact Host/Origin enforcement."""
    if not isinstance(origin, str) or not origin:
        return handler
    allowed_origin = origin.rstrip('/')
    parsed = urlsplit(allowed_origin)
    if parsed.scheme != 'https' or not parsed.netloc:
        return handler
    if not isinstance(handler, type) or not all(
            hasattr(handler, name) for name in
            ('valid_host', 'reply', 'do_POST', 'do_DELETE')):
        return handler  # Offline test doubles are left untouched.
    allowed_host = parsed.netloc

    class CloudOriginHandler(handler):
        def valid_host(self):
            return self.headers.get('Host') == allowed_host and super().valid_host()

        def _cloud_origin_allowed(self):
            return self.headers.get('Origin') == allowed_origin

        def do_POST(self):
            if not self.valid_host():
                return self.reply({'error': 'Host not allowed'}, 403)
            path = urlsplit(self.path).path
            blocker = getattr(service, 'pilot_only_blocked', None)
            if (getattr(service, 'pilot_only', False) and callable(blocker)
                    and blocker(path)):
                return self.reply({'error': 'Not found'}, 404)
            if not self._cloud_origin_allowed():
                return self.reply(
                    {'error': 'Same-origin authorization required. Reload the page.'}, 403)
            return super().do_POST()

        def do_DELETE(self):
            if not self.valid_host() or not self._cloud_origin_allowed():
                return self.reply(
                    {'error': 'Same-origin authorization required. Reload the page.'}, 403)
            return super().do_DELETE()

    return CloudOriginHandler


def _cloud_handler(service, config):
    handler = service.handler()
    if not _restricts_to_public_origin(config):
        return handler
    return _public_origin_handler(handler, service, config.origin)


def run_cloud(config, stop_event=None, service_factory=None, server_factory=None, workflow_runner=None):
    """Run one shared MiningService and one existing deterministic CLI worker.

    Factories are injected only by offline tests. Secrets are never logged.
    Caller validates configuration and prepares/drops privileges before entry.
    """
    if service_factory is None:
        from .mining_server import MiningService
        service_factory = MiningService
    if workflow_runner is None:
        from .workflow_worker import run_worker
        workflow_runner = run_worker
    server_factory = server_factory or ThreadingHTTPServer
    stop = stop_event or threading.Event()
    service = server = None
    workers = []
    failures = []
    with cloud_lock(config.data_dir):
        try:
            service = service_factory(config.data_dir, config.access_token, config.origin, config.pilot_only)
            server = server_factory(('0.0.0.0', config.port), _cloud_handler(service, config))
            service.chief.start()
            service.live_agents.start()
            service.chief_monitor.start()
            service.monitor.configure(True)
            for name in ('global_intelligence', 'hazard_intelligence', 'open_operations', 'news_intelligence'):
                getattr(service, name).start()
            if config.auto_ai:
                # Explicit deployment policy only. Existing history/counts stay intact.
                service.live_agents.configure(True, config.daily_attempts)
            def workflow():
                try:
                    result = workflow_runner(config.data_dir, interval_seconds=1, stop_event=stop)
                    if result not in (None, 0) or not stop.is_set():
                        failures.append('workflow')
                except Exception:
                    failures.append('workflow')
                finally:
                    stop.set()
            def http():
                try:
                    server.serve_forever(poll_interval=.2)
                    if not stop.is_set():
                        failures.append('http')
                except Exception:
                    failures.append('http')
                finally:
                    stop.set()
            for name, target in (('AtlasIQ-cloud-workflows', workflow), ('AtlasIQ-cloud-http', http)):
                thread = threading.Thread(target=target, name=name, daemon=True)
                workers.append(thread)
                thread.start()
            while not stop.wait(.2):
                if not all(thread.is_alive() for thread in workers):
                    failures.append('worker')
                    break
            return 1 if failures else 0
        finally:
            stop.set()
            if server is not None:
                http_thread = next((t for t in workers if t.name == 'AtlasIQ-cloud-http'), None)
                if http_thread and http_thread.is_alive():
                    server.shutdown()
                server.server_close()
            for thread in workers:
                thread.join(timeout=10)
            if service is not None:
                service.close()


def main():
    try:
        config = load_config()
        prepare_data_directory(config.data_dir)
    except (ValueError, OSError):
        print('Cloud configuration or persistent-storage permissions are invalid; no services started.', flush=True)
        return 2
    stop = threading.Event()
    def halt(_signum, _frame):
        stop.set()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, halt)
    try:
        print('AtlasIQ cloud runtime starting; monitoring policy and source health remain visible in the app.', flush=True)
        return run_cloud(config, stop_event=stop)
    except (ValueError, OSError):
        print('Cloud runtime could not start; check private storage, singleton ownership and service configuration.', flush=True)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
