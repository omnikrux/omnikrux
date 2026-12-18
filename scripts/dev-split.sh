#!/usr/bin/env bash
# Run the hub, Kubernetes and Monitoring from source, the way the images run them:
# the hub on 8080 (public) and 8081 (internal), Kubernetes on 8082, Monitoring on 8083.
# `npm run dev` in frontend/ proxies /api to the hub as before. Ctrl C stops all three.
# Uses OMNIKRUX_JOIN_KEY_<APP> when set, otherwise fresh keys for this run. Data: backend/.omnikrux-data/
# hub and .../monitoring (an older backend/.omnikrux-data/omnikrux.db moves there once with
# `python -m omnikrux.hub.migrate --from .omnikrux-data --hub ... --monitoring ...`).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/backend"
# One join key per app: the hub gets them all, each app only its own.
for name in KUBERNETES MONITORING EMAIL CALENDAR INFRA COMPLIANCE SECOPS ASSISTANT; do
  var="OMNIKRUX_JOIN_KEY_$name"
  export "$var=${!var:-$(python -c 'import secrets; print(secrets.token_hex(32))')}"
done
export OMNIKRUX_LISTEN="${OMNIKRUX_LISTEN:-127.0.0.1}"

pids=()
trap 'kill "${pids[@]}" 2>/dev/null || true' EXIT INT TERM
mkdir -p .omnikrux-data/hub .omnikrux-data/monitoring
for app in hub kubernetes monitoring; do
  key="OMNIKRUX_JOIN_KEY_${app^^}"
  OMNIKRUX_JOIN_KEY="${!key:-}" OMNIKRUX_DATA_DIR=".omnikrux-data/$app" python -m uv run --frozen python -m "omnikrux.$app" &
  pids+=($!)
done
wait -n
