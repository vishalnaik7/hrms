#!/bin/sh
# Phase 16: restore a backup into a NEW, empty database. It never overwrites an existing database.
#
#   RESTORE_TARGET_DB=hrms_restore_20261212 sh restore.sh /backups/hrms-20261212T101500Z.dump
#
# Connect (PGHOST, PGPORT, PGUSER and PGPASSWORD or PGPASSWORD_FILE) as the owner role, i.e. the
# role that owned the source database. Roles are cluster-wide and not part of the dump: the
# restricted role (hrms_app) must already exist on the target cluster (python -m app.scripts.db_roles)
# for its grants to be restored.
#
# Steps:
#   1. verify.sh: checksum and archive read;
#   2. refuse if RESTORE_TARGET_DB exists;
#   3. CREATE DATABASE;
#   4. pg_restore --exit-on-error;
#   5. print the alembic revision and row counts of key tables.
#
# To promote the restored database, point DATABASE_URL / APP_DATABASE_URL at it and run
# "python -m app.scripts.predeploy_check --require-head". See docs/phase16-backup-disaster-recovery.md.
set -eu

if [ -n "${PGPASSWORD_FILE:-}" ] && [ -z "${PGPASSWORD:-}" ]; then
  PGPASSWORD="$(tr -d '\r\n' < "$PGPASSWORD_FILE")"
  export PGPASSWORD
fi

FILE="${1:?usage: RESTORE_TARGET_DB=<new db> restore.sh <dump file>}"
TARGET="${RESTORE_TARGET_DB:?set RESTORE_TARGET_DB to a new database name}"
case "$TARGET" in
  *[!a-z0-9_]*) echo "RESTORE_TARGET_DB may contain only a-z, 0-9 and _"; exit 2 ;;
esac

sh "$(dirname "$0")/verify.sh" "$FILE"

EXISTS="$(psql -XAtq -d postgres -c "SELECT 1 FROM pg_database WHERE datname = '$TARGET'")"
if [ "$EXISTS" = "1" ]; then
  echo "database $TARGET already exists; restore refuses to overwrite. Choose a new name."
  exit 3
fi

START=$(date +%s)
psql -XAtq -d postgres -c "CREATE DATABASE \"$TARGET\""
pg_restore --exit-on-error --no-password --dbname="$TARGET" "$FILE"
END=$(date +%s)

echo "restored into $TARGET in $((END-START))s"
psql -XAtq -d "$TARGET" -c "SELECT 'alembic_revision=' || version_num FROM alembic_version"
psql -XAtq -d "$TARGET" -c "
SELECT 'tenants=' || (SELECT count(*) FROM tenants)
    || ' users=' || (SELECT count(*) FROM users)
    || ' employees=' || (SELECT count(*) FROM employees)
    || ' audit_logs=' || (SELECT count(*) FROM audit_logs)
    || ' payroll_runs=' || (SELECT count(*) FROM payroll_runs)"
