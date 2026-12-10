#!/bin/zsh
set -eu
cd -- "${0:A:h}"
mining_python="/Users/a111/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"
if [[ -x ".venv/bin/python" ]]; then
  mining_python="$PWD/.venv/bin/python"
fi
if [[ ! -x "$mining_python" ]]; then
  mining_python="$(command -v python3)"
fi
print 'Open http://127.0.0.1:8780 after the server starts. Keep this Terminal window open.'
exec "$mining_python" -m corridor_lifeline.mining_server --port 8780 --monitor
