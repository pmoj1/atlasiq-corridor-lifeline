"""Isolated UI audit server. No credential loading or automatic source/model work.

Run with OPENAI_API_KEY='' OPENAI_MODEL='' from the checkout. The copied database
is a local QA ledger, never a source of customer or main-workspace decisions.
"""
import json
from pathlib import Path
import secrets
import threading
from http.server import ThreadingHTTPServer
from datetime import datetime, timezone
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.dashboard import make_handler
from corridor_lifeline.workspace import Workspace
from corridor_lifeline.roadwatch import RoadWatch

ROOT = Path(__file__).resolve().parents[3]
LOG = ROOT / 'artifacts/ui-audit/browser/requests.jsonl'
LOCK = threading.Lock()


def logged(base):
    class Handler(base):
        def log_request(self, code='-', size='-'):
            # Never record headers, cookies, CSRF token, API keys or request bodies.
            record = {'at': datetime.now(timezone.utc).isoformat(),
                      'method': self.command, 'path': self.path.split('?')[0],
                      'status': code, 'port': self.server.server_port}
            with LOCK, LOG.open('a') as output:
                output.write(json.dumps(record) + '\n')
    return Handler


if __name__ == '__main__':
    service = MiningService('/tmp/atlasiq-ui-audit-20261210')
    workspace = Workspace(ROOT / 'config/live.json', '/tmp/atlasiq-audit-legacy/live')
    workspace.road_monitor = RoadWatch('/tmp/atlasiq-audit-legacy/live')
    # Neither road monitor.start() nor MiningService.monitor.configure(True) runs.
    legacy = ThreadingHTTPServer(('127.0.0.1', 8772), logged(make_handler(
        Path('/tmp/atlasiq-audit-legacy/demo/2024/latest.json'), 60, workspace, secrets.token_urlsafe(32))))
    threading.Thread(target=legacy.serve_forever, daemon=True).start()
    with ThreadingHTTPServer(('127.0.0.1', 8781), logged(service.handler())) as server:
        print('Audit QA8781 + original desk8772; schedulers and model configuration disabled', flush=True)
        try:
            server.serve_forever()
        finally:
            legacy.shutdown()
            service.close()
