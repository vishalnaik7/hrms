#!/bin/sh
# Phase 16: application rollback. Start an earlier release's images again; no schema change.
#
#   sh infra/deploy/rollback.sh staging                 # to .deploy/staging.previous
#   sh infra/deploy/rollback.sh production v15.0.0      # to a named version
#
# Database migrations in this project are additive (new tables and columns), so the previous release
# normally runs on the newer schema. Check the release notes for exceptions before rolling back
# across a migration. Downgrading the schema is a separate, manual decision: export affected data,
# then "alembic downgrade <rev>". Restoring a backup is the last resort, because it loses writes made
# since the backup. See docs/phase16-deployment-runbook.md §6.
set -eu
ENV_NAME="${1:?usage: rollback.sh <staging|production> [version]}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${ENV_FILE:-$ROOT/infra/env/$ENV_NAME.env}"
TARGET="${2:-$(cat "$ROOT/.deploy/$ENV_NAME.previous" 2>/dev/null || true)}"
[ -n "$TARGET" ] || { echo "no previous version recorded; pass one explicitly"; exit 2; }
PROFILES=""
if grep -q '^BUNDLED_DB=true' "$ENV_FILE"; then PROFILES="--profile bundled-db"; fi

echo "[rollback $ENV_NAME] starting $TARGET"
APP_VERSION="$TARGET" docker compose -f "$ROOT/docker-compose.prod.yml" --env-file "$ENV_FILE" $PROFILES \
  up -d backend worker frontend proxy
if sh "$ROOT/infra/deploy/smoke.sh" "$ENV_FILE" "$TARGET"; then
  echo "$TARGET" > "$ROOT/.deploy/$ENV_NAME.current"
  echo "[rollback $ENV_NAME] now running $TARGET"
else
  echo "[rollback $ENV_NAME] smoke checks failed on $TARGET too: follow the incident runbook"
  exit 1
fi
