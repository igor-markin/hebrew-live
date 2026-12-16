#!/bin/sh
# Tirgum core server: the Mac stays awake while it runs on power (caffeinate -s), the tailnet reaches it through
# Tailscale Serve (https://<mac>.<tailnet>.ts.net:8770 -> 127.0.0.1:8770). Funnel is never used.
cd "$(dirname "$0")"
# local settings, never committed: TIRGUM_* variables, one per line (e.g. TIRGUM_FINAL_ASR=whisper)
if [ -f ./server.env ]; then set -a; . ./server.env; set +a; fi
PY="${TIRGUM_PY:-./venv/bin/python}"
tailscale serve --bg --https=8770 http://127.0.0.1:8770 >/dev/null || echo "tailscale serve failed: the phone will not reach the Mac" >&2
exec caffeinate -s "$PY" server.py "$@"
