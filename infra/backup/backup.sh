#!/bin/sh
# Phase 16: PostgreSQL logical backup with integrity check, checksum, manifest and retention.
#
# Runs in any image that has the PostgreSQL 17 client tools (the pgvector/pgvector:pg17 image used
# by docker-compose.prod.yml's "backup" service). Connect as the OWNER role, never as hrms_app:
# row-level security would hide every company's rows from the restricted role.
#
# Environment:
#   PGHOST, PGPORT, PGUSER, PGDATABASE   connection (standard libpq variables)
#   PGPASSWORD or PGPASSWORD_FILE        password (a file is preferred: Docker / Kubernetes secret)
#   BACKUP_DIR                           destination directory (default /backups)
#   BACKUP_RETENTION_DAYS                delete dumps older than this (default 14)
#   BACKUP_KEEP_MIN                      but always keep at least this many newest dumps (default 7)
#   BACKUP_PREFIX                        file name prefix (default hrms)
#
# Output per run: <prefix>-<UTC timestamp>.dump, plus .dump.sha256 and .dump.json (manifest).
# The dump is written to a temporary name and renamed only after "pg_restore --list" has read it
# back completely, so a half-written file never looks like a good backup.
# Exit status: 0 = backup written and verified; non-zero = failed (alert on it).
set -eu

if [ -n "${PGPASSWORD_FILE:-}" ] && [ -z "${PGPASSWORD:-}" ]; then
  PGPASSWORD="$(tr -d '\r\n' < "$PGPASSWORD_FILE")"
  export PGPASSWORD
fi

BACKUP_DIR="${BACKUP_DIR:-/backups}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
KEEP_MIN="${BACKUP_KEEP_MIN:-7}"
PREFIX="${BACKUP_PREFIX:-hrms}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
NAME="${PREFIX}-${STAMP}.dump"
TMP="${BACKUP_DIR}/.${NAME}.partial"

mkdir -p "$BACKUP_DIR"
umask 077

log() { printf '{"ts":"%s","component":"backup","msg":"%s"}\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1"; }

trap 'rm -f "$TMP"' EXIT

log "starting dump of ${PGDATABASE:-?} on ${PGHOST:-?}"
START=$(date +%s)
REVISION="$(psql -XAtqc 'SELECT version_num FROM alembic_version' 2>/dev/null || echo unknown)"
pg_dump --format=custom --compress=6 --no-password --file="$TMP"

# Integrity: the archive's table of contents must be readable to the end.
ENTRIES="$(pg_restore --list "$TMP" | grep -vc '^;' || true)"
if [ "${ENTRIES:-0}" -lt 1 ]; then
  log "integrity check failed: archive has no entries"
  exit 2
fi

mv "$TMP" "${BACKUP_DIR}/${NAME}"
( cd "$BACKUP_DIR" && sha256sum "$NAME" > "${NAME}.sha256" )
SIZE="$(wc -c < "${BACKUP_DIR}/${NAME}" | tr -d ' ')"
SHA="$(cut -d' ' -f1 "${BACKUP_DIR}/${NAME}.sha256")"
END=$(date +%s)
cat > "${BACKUP_DIR}/${NAME}.json" <<EOF
{"file":"${NAME}","created_utc":"${STAMP}","database":"${PGDATABASE:-}","alembic_revision":"${REVISION}","bytes":${SIZE},"sha256":"${SHA}","toc_entries":${ENTRIES},"seconds":$((END-START))}
EOF
log "backup written ${NAME} (${SIZE} bytes, ${ENTRIES} entries, revision ${REVISION}, $((END-START))s)"

# Retention: delete dumps older than RETENTION_DAYS, but never below KEEP_MIN newest dumps.
COUNT=0
for f in $(ls -1t "$BACKUP_DIR"/"${PREFIX}"-*.dump 2>/dev/null); do
  COUNT=$((COUNT+1))
  if [ "$COUNT" -le "$KEEP_MIN" ]; then
    continue
  fi
  if [ -n "$(find "$f" -mtime +"$RETENTION_DAYS" 2>/dev/null)" ]; then
    rm -f "$f" "$f.sha256" "$f.json"
    log "retention removed $(basename "$f")"
  fi
done
log "done"
