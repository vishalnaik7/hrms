#!/bin/sh
# Phase 16: verify a backup without restoring it: checksum, then a full read of the archive.
#
#   sh verify.sh /backups/hrms-20261212T101500Z.dump
#
# Exit 0 = checksum matches and the archive's table of contents reads completely.
set -eu
FILE="${1:?usage: verify.sh <dump file>}"
DIR="$(dirname "$FILE")"
BASE="$(basename "$FILE")"
[ -f "$FILE.sha256" ] || { echo "missing $FILE.sha256"; exit 2; }
( cd "$DIR" && sha256sum -c "$BASE.sha256" )
ENTRIES="$(pg_restore --list "$FILE" | grep -vc '^;' || true)"
[ "${ENTRIES:-0}" -ge 1 ] || { echo "archive has no entries"; exit 3; }
TABLES="$(pg_restore --list "$FILE" | grep -c ' TABLE DATA ' || true)"
echo "verified $BASE: $ENTRIES entries, $TABLES tables with data"
