#!/bin/sh
# Phase 16: post-deploy smoke checks against the running stack, from inside the backend container
# (no public DNS needed). Read-only. The checks:
#   1. /health/live answers with the expected version;
#   2. /health/ready reports the database ok;
#   3. the worker container is healthy;
#   4. an unknown Host is refused (tenant resolution is on);
#   5. the API docs are off when API_DOCS_ENABLED=false;
#   6. the proxy serves https (when SMOKE_PUBLIC_HOST is set).
#
#   sh infra/deploy/smoke.sh infra/env/staging.env v16.0.0
set -eu
ENV_FILE="${1:?usage: smoke.sh <env file> <version>}"
VERSION="${2:?usage: smoke.sh <env file> <version>}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
dc() { APP_VERSION="$VERSION" docker compose -f "$ROOT/docker-compose.prod.yml" --env-file "$ENV_FILE" "$@"; }
py() { dc exec -T backend python -c "$1"; }
fail=0
check() { if eval "$2"; then echo "PASS $1"; else echo "FAIL $1"; fail=1; fi; }

# Wait up to 120 s for the API to become healthy.
i=0
until py "import urllib.request; urllib.request.urlopen('http://localhost:8000/health/ready', timeout=3)" >/dev/null 2>&1; do
  i=$((i+1)); [ "$i" -ge 40 ] && break; sleep 3
done

check "live version is $VERSION" \
  "py \"import json,urllib.request; v=json.load(urllib.request.urlopen('http://localhost:8000/health/live'))['version']; assert v=='$VERSION', v\""
check "ready: database ok" \
  "py \"import json,urllib.request; c=json.load(urllib.request.urlopen('http://localhost:8000/health/ready'))['checks']; assert c['database']=='ok', c\""
check "unknown host refused" \
  "py \"import urllib.request,urllib.error
r=urllib.request.Request('http://localhost:8000/api/v1/auth/me', headers={'Host':'smoke-unknown.invalid'})
try:
    urllib.request.urlopen(r); raise SystemExit(1)
except urllib.error.HTTPError as e:
    assert e.code in (400, 401, 404), e.code\""
if grep -q '^API_DOCS_ENABLED=false' "$ENV_FILE"; then
  check "API docs disabled" \
    "py \"import urllib.request,urllib.error
try:
    urllib.request.urlopen('http://localhost:8000/api/docs'); raise SystemExit(1)
except urllib.error.HTTPError as e:
    assert e.code == 404, e.code\""
fi
# Up to 90 s for the first worker heartbeat.
i=0
until dc exec -T worker python -m app.scripts.worker_health >/dev/null 2>&1; do
  i=$((i+1)); [ "$i" -ge 30 ] && break; sleep 3
done
check "worker heartbeat" "dc exec -T worker python -m app.scripts.worker_health >/dev/null"
if [ -n "${SMOKE_PUBLIC_HOST:-}" ]; then
  check "https via proxy (${SMOKE_PUBLIC_HOST})" \
    "curl -fsS ${SMOKE_CURL_OPTS:-} -o /dev/null https://${SMOKE_PUBLIC_HOST}/"
fi
[ "$fail" -eq 0 ] && echo "SMOKE PASS" || echo "SMOKE FAIL"
exit "$fail"
