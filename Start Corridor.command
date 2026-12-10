#!/bin/zsh
set -u
cd "${0:A:h}" || exit 1
desk_python='/usr/bin/python3'
if [[ ! -x "$desk_python" ]]; then
  print 'AtlasIQ needs a working Python installation.'
  exit 1
fi
desk_url='http://127.0.0.1:8770/'
desk_logdir="$HOME/Library/Logs/AtlasIQ"
desk_ready() {
  /usr/bin/curl --noproxy '*' --silent --fail --max-time 1 "${desk_url}api/health" | /usr/bin/grep -q '"version": "desktop-4"'
}
if ! desk_ready; then
  # Replace only a verified AtlasIQ dashboard occupying this application's port.
  # An unrelated listener is never killed or silently reused.
  desk_listener=$(/usr/sbin/lsof -nP -t -iTCP:8770 -sTCP:LISTEN 2>/dev/null | /usr/bin/sort -u)
  if [[ -n "$desk_listener" ]]; then
    if [[ "$desk_listener" == *$'\n'* ]]; then
      print 'Several processes occupy port 8770. Close the old AtlasIQ workspace and try again.'
      exit 1
    fi
    desk_command=$(/bin/ps -p "$desk_listener" -o command=)
    desk_cwd=$(/usr/sbin/lsof -a -p "$desk_listener" -d cwd -Fn 2>/dev/null | /usr/bin/sed -n 's/^n//p')
    if [[ "$desk_command" != *' -m corridor_lifeline.dashboard'* || "$desk_cwd" != "$PWD" ]]; then
      print 'Port 8770 is occupied by another application. AtlasIQ did not stop it.'
      exit 1
    fi
    /bin/kill -TERM "$desk_listener" || exit 1
    desk_stop_deadline=$((SECONDS + 5))
    while /bin/kill -0 "$desk_listener" 2>/dev/null; do
      if (( SECONDS >= desk_stop_deadline )); then
        print 'The previous AtlasIQ server did not stop. Quit it before trying again.'
        exit 1
      fi
      /bin/sleep 0.2
    done
  fi
  /bin/mkdir -p "$desk_logdir" || exit 1
  desk_pid=$("$desk_python" - "$desk_logdir/corridor.log" <<'PYLAUNCH'
import subprocess, sys
with open(sys.argv[1], 'ab', buffering=0) as log:
    process = subprocess.Popen([sys.executable, '-u', '-m', 'corridor_lifeline.dashboard', '--port', '8770'],
        stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
print(process.pid)
PYLAUNCH
) || exit 1
  desk_deadline=$((SECONDS + 60))
  while ! desk_ready; do
    if ! /bin/kill -0 "$desk_pid" 2>/dev/null; then
      print "AtlasIQ server exited. See $desk_logdir/corridor.log"
      exit 1
    fi
    if (( SECONDS >= desk_deadline )); then
      print "AtlasIQ dashboard files did not become ready within 60 seconds. See $desk_logdir/corridor.log"
      exit 1
    fi
    /bin/sleep 0.25
  done
fi
if [[ "${1:-}" != '--no-open' ]]; then /usr/bin/open "${desk_url}#weather"; fi
