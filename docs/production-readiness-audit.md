# Production readiness audit

**Date:** 2026-12-14 · **Release under review:** Phase 19, migration 0044 · **Verdict: NOT production-ready.**

The engineering artefacts for production are in place: hardened images, a production compose file, backups, a deploy and rollback script, CI definitions, monitoring rules. But none of them has run in a real staging or production environment, and several external prerequisites are missing.

## Status scale

| Status | Meaning |
|---|---|
| READY | Built and verified. |
| BUILT, NOT VERIFIED | Code or configuration exists but has never run in a real environment. |
| GAP | Something is missing in the repository. |
| BLOCKED | Needs something external. |

## Assessment

| Item | Status | Evidence | What is missing |
|---|---|---|---|
| Deployment architecture | BUILT, NOT VERIFIED | `docker-compose.prod.yml`: Caddy TLS edge, `*_FILE` secrets, read-only containers, `cap_drop: [ALL]`, `no-new-privileges`, bundled-db profile. `docs/phase16-production-architecture.md`. | Servers or cloud account, DNS, TLS certificates, managed Postgres, S3. |
| Staging environment | **BLOCKED** | `deploy.yml` has a `staging` environment job; `infra/env/staging.env.example`. | No staging host exists. No deployment has ever happened (Phases 16–19 closures). |
| Database backup | BUILT, NOT VERIFIED (off-host) | `infra/backup/backup.sh`: `pg_dump` custom format, checksum, manifest, read-back verification, retention. Plus `verify.sh` and `restore.sh`. A Phase 16 local restore drill is documented. | Off-host copies are explicitly the operator's job (`phase16-backup-disaster-recovery.md:36`). |
| PITR | **GAP / BLOCKED** | Bundled DB: daily dumps only (RPO ≤ 24 h). PITR is documented as "use a managed database", or WAL-G/pgBackRest for self-managed. | No WAL archiving configured in the repository. Needs a managed DB or WAL shipping. |
| Object storage backup | GAP | Files live in MinIO/S3. The DR doc covers restore pairing but no backup job for objects. | Bucket versioning, replication or lifecycle policy. |
| Encryption-key recovery | **GAP** | All encrypted PII and bank files depend on `SECRETS_ENCRYPTION_KEY` (SEC-02). | Key escrow procedure, rotation support, DR test that restores DB + objects + key together. |
| Disaster recovery | BUILT, NOT VERIFIED | Runbook `phase16-backup-disaster-recovery.md`, `restore.sh`. | A DR exercise in a second environment; measured RTO. |
| Monitoring | BUILT, NOT VERIFIED | `infra/monitoring/prometheus.yml` scrapes `backend:8000`. `alerts.yml` defines 13 alerts: API down, DB down, Redis down, 5xx, slow, rate-limited, worker stalled, worker job failing, queue backlog, import backlog, DB connections high, DB growing. Token-protected `/health/metrics`. | **No Alertmanager or receiver is configured**, so alerts have nowhere to go. No Prometheus service in the prod compose file. |
| Alerting | **GAP** | See above. | Alertmanager or a hosted equivalent, plus an on-call route. |
| Centralised logging | **GAP** | JSON logs with request id (`app/core/logging.py`). The Docker `json-file` driver keeps 10 × 20 MB per container (`docker-compose.prod.yml:68-72`). | Log shipping (Loki, ELK, CloudWatch…) and retention policy. |
| Error tracking | BUILT, NOT VERIFIED | Optional Sentry with PII scrubbing (`app/core/error_tracking.py`). | DSN; frontend error tracking. |
| Secrets management | BUILT, NOT VERIFIED | `*_FILE` secret loading (`core/config.py:355`). The production startup guard refuses dev secrets. gitleaks is configured. | A real secret store. Rotation procedure (see SEC-02). |
| CI/CD | BUILT, NOT VERIFIED | `ci.yml`: lint, types, migration checks, tests, pip-audit, npm audit, gitleaks, bandit, Trivy, E2E. `release.yml`: signed images to GHCR. `deploy.yml`: staging, then production behind `PRODUCTION_DEPLOY_ENABLED` and environment approval. | **The project folder is not a git repository**, so no CI run can be evidenced. |
| Rollback | BUILT, NOT VERIFIED | `infra/deploy/rollback.sh` (previous images; migrations additive). Auto-rollback rehearsed locally in Phase 16. | A rollback in staging. |
| Load testing | **Stale** | Phase 9: 50,000-employee test (`docs/load-test-50k.md`, 30 Oct 2026). Phase 16: `backend/scripts/loadtest.py` run on 12 Dec 2026 (`phase16-performance-report.md`). Both on one laptop. | No load test covers Phase 17–19 endpoints (rosters, MFA sign-in, bank files, GL, helpdesk). No production-like hardware. |
| External penetration test | **BLOCKED** | None in `docs/`. | An external tester and a staging target. |
| Integration credentials | **BLOCKED** | All live providers are unconfigured: Razorpay (test mode not verified, Phase 13), SMTP, Twilio, VAPID, Anthropic, S3, OIDC/SAML IdP, e-signature, biometric vendors, job boards, ATS vendors, OCR. | Contracts and credentials, then verification per provider. |
| Data migration strategy | PARTIAL | CSV import of users, employees and org data with validation and dry run (`import_service.py`). | **No import of payroll history or YTD opening balances** (YTD is computed only from in-system runs: `tax_service.py:297-364`). No leave-balance or loan opening-balance import. Customers moving mid-year cannot get correct TDS. |
| Compliance sign-off | **BLOCKED** | Statutory engines and gratuity await expert approval (Phases 2, 3, 18). | Qualified payroll-compliance review. |
| Schema migrations | READY (locally) | 45 revisions, 0001–0044. Phase 19 round trips are clean; the dev DB is at 0044. CI step "migrations apply cleanly and match the models". | CI evidence (see above). |
| Health checks | READY (locally) | Compose healthchecks for all services; `worker_health` script. | — |

## Production blockers (must close before go-live)

1. A staging environment, and one complete deploy, smoke test and rollback there.
2. An external penetration test against staging.
3. Platform-console MFA (SEC-01).
4. An encryption-key rotation and escrow procedure (SEC-02).
5. Alert routing and centralised logs.
6. A managed database with PITR, or WAL shipping, plus off-host object and backup copies.
7. Credentials for the providers the first customers need. At minimum SMTP and object storage, plus payments if billing is live.
8. Compliance sign-off before statutory payroll is enabled for any customer.
9. A green CI run in a real repository.
