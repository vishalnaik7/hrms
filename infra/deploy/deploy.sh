#!/bin/sh
# Phase 16: deploy one release on a staging or production host (docker-compose.prod.yml).
#
#   sh infra/deploy/deploy.sh staging    v16.0.0
#   sh infra/deploy/deploy.sh production v16.0.0      # only after explicit go-live approval
#
# Steps (any failure stops the deploy):
#   1. Read infra/env/<env>.env. Refuse production unless PRODUCTION_DEPLOY_APPROVED=yes is set
#      for this command.
#   2. Pull (or build) the release images.
#   3. Back up the bundled database, if used. A managed database must have a fresh provider
#      snapshot, confirmed with SNAPSHOT_CONFIRMED=yes.
#   4. One-off "migrate": pre-deploy check, alembic upgrade, db_roles, check at head.
#   5. Roll API, worker, frontend and proxy to the new images.
#   6. Smoke checks (infra/deploy/smoke.sh). On failure the previous images are started again
#      (infra/deploy/rollback.sh). The schema is NOT downgraded automatically: see the runbook.
#
# The previous version is recorded in .deploy/<env>.previous so rollback.sh knows where to go.
set -eu

ENV_NAME="${1:?usage: deploy.sh <staging|production> <version>}"
VERSION="${2:?usage: deploy.sh <staging|production> <version>}"
case "$ENV_NAME" in staging|production) ;; *) echo "environment must be staging or production"; exit 2 ;; esac
printf '%s' "$VERSION" | grep -Eq '^v?[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?$' || { echo "invalid version $VERSION"; exit 2; }

if [ "$ENV_NAME" = "production" ] && [ "${PRODUCTION_DEPLOY_APPROVED:-}" != "yes" ]; then
  echo "Production deploys need explicit approval: re-run with PRODUCTION_DEPLOY_APPROVED=yes once go-live is approved."
  exit 3
fi

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${ENV_FILE:-$ROOT/infra/env/$ENV_NAME.env}"
[ -f "$ENV_FILE" ] || { echo "missing $ENV_FILE (copy infra/env/$ENV_NAME.env.example)"; exit 2; }
STATE_DIR="$ROOT/.deploy"
mkdir -p "$STATE_DIR"

PROFILES=""
if grep -q '^BUNDLED_DB=true' "$ENV_FILE"; then PROFILES="--profile bundled-db"; fi
dc() { APP_VERSION="$VERSION" docker compose -f "$ROOT/docker-compose.prod.yml" --env-file "$ENV_FILE" $PROFILES "$@"; }
log() { printf '[deploy %s %s] %s\n' "$ENV_NAME" "$(date -u +%H:%M:%SZ)" "$1"; }

CURRENT="$(cat "$STATE_DIR/$ENV_NAME.current" 2>/dev/null || echo none)"
log "deploying $VERSION (currently $CURRENT)"
dc config --quiet

# Images come from the registry by tag. DEPLOY_LOCAL_IMAGES=yes uses images already present on the
# host (built with "docker compose -f docker-compose.prod.yml build"), e.g. for a rehearsal. A failed
# pull never silently falls back to building: the release must be the reviewed, CI-built image.
if [ "${DEPLOY_LOCAL_IMAGES:-}" = "yes" ]; then
  log "using local images for $VERSION"
  docker image inspect "$(dc config --images | grep hrms-backend | head -1)" >/dev/null
  docker image inspect "$(dc config --images | grep hrms-frontend | head -1)" >/dev/null
else
  log "pulling images"
  dc pull backend frontend
fi

if [ -n "$PROFILES" ]; then
  log "backup of the bundled database"
  dc run --rm --entrypoint sh backup /scripts/backup.sh
elif [ "${SNAPSHOT_CONFIRMED:-}" != "yes" ]; then
  echo "Managed database: take a provider snapshot first, then re-run with SNAPSHOT_CONFIRMED=yes."
  exit 4
fi

log "migrations (pre-deploy check, upgrade, roles, check at head)"
dc --profile migrate run --rm migrate

log "rolling services"
if dc up -d --remove-orphans redis clamav backend worker frontend proxy \
  && sh "$ROOT/infra/deploy/smoke.sh" "$ENV_FILE" "$VERSION"; then
  [ "$CURRENT" != "none" ] && [ "$CURRENT" != "$VERSION" ] && echo "$CURRENT" > "$STATE_DIR/$ENV_NAME.previous"
  echo "$VERSION" > "$STATE_DIR/$ENV_NAME.current"
  log "deployed $VERSION"
else
  log "rollout or smoke checks FAILED"
  if [ "$CURRENT" != "none" ]; then
    log "rolling back to $CURRENT"
    sh "$ROOT/infra/deploy/rollback.sh" "$ENV_NAME" "$CURRENT"
  fi
  exit 5
fi
