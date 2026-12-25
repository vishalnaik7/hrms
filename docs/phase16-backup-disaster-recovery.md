# Phase 16: backup and disaster recovery

## 1. What must be backed up

Back up all four together; none of them is enough on its own.

| Asset | How | Why |
|---|---|---|
| PostgreSQL | **Managed database (recommended):** provider automated backups + point-in-time recovery (PITR).<br>**Bundled database:** the `backup` service (`infra/backup/backup.sh`), plus copies off the host. | All records. |
| Object storage bucket | Bucket versioning plus cross-region replication, or a scheduled `mc mirror` / `aws s3 sync` to a second account. | Documents, receipts, logos, exports. |
| `secrets_encryption_key` | Your secret manager, kept **separately** from database backups. | Without it, the encrypted bank account numbers, SSO client secrets and integration secrets in a backup cannot be read. |
| Other secrets (`jwt_secret`, provider credentials) | Secret manager. | Sessions and integrations. |

Dumps are taken as the **owner** role (`hrms`). The restricted `hrms_app` role sees no rows without a tenant scope, so a dump taken with it would be empty. The restore drill below proves this.

## 2. Targets

These are proposed and need business sign-off.

| Measure | Managed database with PITR | Bundled database with daily dumps |
|---|---|---|
| RPO (data loss) | ≤ 5 minutes (WAL shipping) | ≤ 24 hours (`BACKUP_INTERVAL_SECONDS=86400`). Shorten the interval if needed. |
| RTO (time to restore) | ~30–60 minutes (provider restore plus repointing) | ~5 minutes per 50 MB dump locally (see §5), plus repointing and smoke checks. |
| Retention | Provider PITR window (e.g. 7–35 days), plus monthly snapshots kept 12 months | `BACKUP_RETENTION_DAYS=14` (default), always keeping at least `BACKUP_KEEP_MIN=7` dumps. |

## 3. Tools (in the repository)

| File | What it does |
|---|---|
| `infra/backup/backup.sh` | Runs `pg_dump -Fc` to a temporary name, then:<br>1. reads the archive back completely (`pg_restore --list`) as an integrity check;<br>2. renames the file;<br>3. writes a `.sha256` checksum and a `.json` manifest (revision, size, entries, duration);<br>4. applies retention.<br>Exits non-zero on any failure. Logs are JSON. |
| `infra/backup/verify.sh` | Checks the checksum, then fully reads the archive. No restore. |
| `infra/backup/restore.sh` | Verifies, then restores into a **new** database (`RESTORE_TARGET_DB`) with `--exit-on-error`. It **refuses to overwrite an existing database**. Prints the revision and key row counts. |
| `docker-compose.prod.yml` service `backup` (profile `bundled-db`) | Runs `backup.sh` every `BACKUP_INTERVAL_SECONDS`, into the `backups` volume. |
| `python -m app.scripts.predeploy_check --require-head` | After a restore, confirms:<br>- revision at head;<br>- `hrms_app` has no superuser, no BYPASSRLS and owns no tables;<br>- RLS is enabled on every tenant table. |

**Off-host copies are your responsibility.** For example, a nightly `aws s3 cp /var/lib/docker/volumes/<project>_backups/_data s3://<backup-bucket>/ --recursive` to a bucket in another account, with object lock. A backup kept only on the database host does not survive the loss of that host.

### Point-in-time recovery

PITR is supported only through the database platform:
- **Managed PostgreSQL** (AWS RDS / Aurora, Azure Flexible Server, Cloud SQL): enable automated backups with PITR, and set a retention window.
- **Self-managed PostgreSQL:** set `archive_mode=on` with an `archive_command` (or pgBackRest / WAL-G) shipping WAL to object storage, plus a weekly base backup.

The bundled `pgvector/pgvector:pg17` container in `docker-compose.prod.yml` does **not** configure WAL archiving. It offers logical dumps only, so its RPO is the dump interval. **PITR has not been configured or tested in this project.** Doing so needs the target database platform.

## 4. Restore procedure

1. **Declare the incident.** Stop writes so that nothing lands on the database being replaced:
   ```
   docker compose -f docker-compose.prod.yml --env-file infra/env/production.env stop backend worker
   ```
   Then publish a platform incident banner (Phase 15) if the console is still reachable.
2. **Choose the restore point.**
   - Managed database: restore the provider snapshot or PITR timestamp to a **new** instance.
   - Bundled database: pick the dump, then run `sh infra/backup/verify.sh <dump>`.
3. **Make sure the restricted role exists.** On a new cluster, `hrms_app` must exist before its grants can be restored: run the migrations' role creation, or create it with `CREATE ROLE hrms_app NOLOGIN`.
4. **Restore into a new database.**
   ```
   RESTORE_TARGET_DB=hrms_restore_YYYYMMDD sh infra/backup/restore.sh <dump>
   ```
   Connect as the owner. The script prints the revision and row counts.
5. **Point the application at the restored database.** Update the `database_url` and `app_database_url` secret files, then run:
   ```
   docker compose ... run --rm migrate
   ```
   This runs the pre-deploy check, `alembic upgrade head` (normally a no-op), `db_roles` (sets the app role password) and the check at head.
6. **Start and verify.**
   - `docker compose ... up -d backend worker`, then `sh infra/deploy/smoke.sh <env file> <version>`.
   - Sign in, open a document, and check that stored files still download (object keys must match the bucket).
   - Run **Audit → Verify integrity**: the audit hash chains must be intact after a restore.
7. **Record** the restore point, the data-loss window and the timings in the incident report. Keep the old database until the business confirms the restore.

## 5. Restore drill: executed 12 Dec 2026 (local Docker, dev database)

Environment:
- Docker Desktop on the development laptop.
- Source: the dev database `hrms` at revision `0036`.
- The scripts ran in the same `pgvector/pgvector:pg17` image that the production backup service uses, attached to the compose network.

| Step | Command (abridged) | Result |
|---|---|---|
| Backup | `docker run … pgvector/pgvector:pg17 sh /scripts/backup.sh` (PGUSER=hrms) | **OK**: `hrms-20261212T093407Z.dump`, 45,580,639 bytes, 2,797 TOC entries, revision `0036`, **47 s**. Manifest and sha256 written. |
| Verify | (inside restore.sh) `verify.sh` | **OK**: checksum OK; 2,797 entries; 226 tables with data. |
| Restore | `RESTORE_TARGET_DB=hrms_restore_drill sh /scripts/restore.sh …` | **OK**: restored in **22 s**, `alembic_revision=0036`. |
| Row counts vs source | `SELECT count(*) …` on both | **Identical**: tenants 133, users 194, employees 60,127, audit_logs 4,444, payroll_runs 1. |
| Pre-deploy check on the restored DB | `predeploy_check --require-head` | **PASS**: at head `0036`; `hrms_app` has no superuser, no BYPASSRLS and owns no tables; RLS on every tenant table. |
| RLS after restore | `psql -U hrms_app`: count employees without and with system scope | Without a scope: **0 rows**. With `app.scope=system`: 60,127. Grants and policies survived the restore. |
| Audit integrity after restore | `audit_integrity_service.verify` for every sealed scope | **134 scopes intact**, 140 sealed ranges checked, 0 problems. |
| Overwrite protection | Restore again into `hrms_restore_drill` | **Refused** (exit 3, "already exists; restore refuses to overwrite"). |
| Corruption detection | One byte flipped in a copy of the dump, then `verify.sh` | **Detected** (exit 1, "computed checksum did NOT match"). |
| Clean-up | `DROP DATABASE hrms_restore_drill` | Done. The dev database was never modified. |

What the drill does **not** prove:
- object-storage restore and the `SECRETS_ENCRYPTION_KEY` pairing on a separate stack;
- restore to a different host or cluster;
- PITR;
- restore at production data volume;
- the off-host copy.

Repeat the drill on staging infrastructure before go-live, then quarterly.

## 6. Migration safety and rollback

| Situation | Action |
|---|---|
| Before every deploy | Back up: `deploy.sh` runs `backup.sh` for the bundled database, or demands `SNAPSHOT_CONFIRMED=yes` for a managed one. Then `predeploy_check` lists the pending revisions. |
| New code fails, schema unchanged or additive | `infra/deploy/rollback.sh <env> [version]` restarts the previous images. All migrations so far are additive, except those listed in the per-phase guides (for example, the Phase 11 downgrade notes). |
| A migration itself must be undone | `alembic downgrade <revision>` **only** after reading that migration's downgrade notes. Some downgrades drop tables (for example, 0030 drops integrations) or refuse while data exists (for example, 0027). Export first. |
| Data was damaged | Restore into a new database (§4). Writes made after the restore point are lost. |

CI runs `alembic upgrade head`, `alembic downgrade -1`, `alembic upgrade head` and `alembic check` on every change (`.github/workflows/ci.yml`). In this phase the full 0036 → 0035 → 0036 round trip was also run on `hrms_test` (see the test report).
