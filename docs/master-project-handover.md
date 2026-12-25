# ConnectHiveCRM HRMS — Master project handover

**As of:** 2026-12-14, after Phase 19 (migration 0044). **This document supersedes older handover and status documents wherever they disagree.** The evidence behind every statement is in the six audit documents listed in §7.

## 1. What the product is

ConnectHiveCRM is a multi-tenant HRMS SaaS:
- **Backend:** FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 17 with row-level security, Redis, and a polling worker.
- **Frontend:** React and TypeScript (Vite, TanStack Query, `react-router`), installable as a PWA.
- **Storage:** MinIO/S3, with a ClamAV scanning hook.

Each company is reached on its own host. A separate platform console runs the SaaS business: plans, billing, tenants, operations.

## 2. Current status

| Item | Status |
|---|---|
| Phases completed | 1–19. Phase 19 has 20 modules: 16 COMPLETE, 4 PARTIAL, 0 NOT STARTED. |
| Consolidated feature status (92 capabilities) | 60 COMPLETE, 8 PARTIAL, 10 BLOCKED, 2 UNVERIFIED, 12 MISSING ([matrix](phase1-19-feature-consolidated-matrix.md)) |
| Schema | 45 Alembic revisions, head `0044`. Dev DB `hrms` is at 0044, with 304 tables, 289 with RLS. |
| Deployment | **None.** Not deployed to staging or production. |
| Production-ready | **No**: see [production-readiness-audit.md](production-readiness-audit.md). |
| Phase 20 | **Not started.** Needs explicit owner approval. |

## 3. Running it locally

**Stack** (repo root):

```
POSTGRES_HOST_PORT=5434 FRONTEND_HOST_PORT=8081 docker compose up -d --build backend worker frontend
```

**Backend tests** (in `backend/`):

```
TEST_DATABASE_URL=postgresql+psycopg://hrms:hrms@localhost:5434/hrms_test \
  .venv/Scripts/python -m pytest -o addopts="" -q -p no:cacheprovider
```

- A full run takes about 12 minutes.
- Never run a second pytest against `hrms_test` while a full run is going: they share the schema.

**Frontend** (in `frontend/`):
- `npx vitest run`
- `npx tsc -b --noEmit`
- `npm run build`

**E2E** (PowerShell, in `frontend/`):

```
$env:E2E_ORIGIN="localhost:8081"; npx playwright test --workers=1
```

- The demo company **acme** lacks the recruitment and projects add-ons. The specs grant a temporary platform override and revoke it afterwards.
- The MFA journey must not be repeated within 15 minutes, because of the per-user attempt limit.

## 4. Things a new engineer must know

- **Tenant isolation has two layers.** The server-side tenant filter in every query, and the PostgreSQL RLS policies.
  - The app connects as `hrms_app`, with no BYPASSRLS. System scope (`rls.system_session` / `rls.elevated`) is used only by workers, scripts and maintenance steps.
  - Analyse query performance as `hrms_app`, never as the owner.
- **Permissions are re-read on every request**, from the role in the DB. Feature gating uses the plan entitlement engine (`require_feature`); the `implemented` flag lives in code (`app/billing/features.py`).
- **Encrypted data** (bank accounts, PAN, UAN, ESI, MFA secrets, integration secrets, bank files) depends on one key, `SECRETS_ENCRYPTION_KEY`. **Never change it**: rotation is not supported yet (roadmap P0-2).
- **Payroll rules:**
  - statutory engines stay in `external` mode until a compliance expert approves;
  - maker-checker applies to payroll runs, bank files and statutory rules;
  - exports never modify payroll.
- **No live integration is connected.** Every provider is either a documented adapter refused with `provider_not_connected`, or a dev-only stand-in that production refuses to start with.
- **Docs:** each phase has `docs/phaseNN-*.md`. Older documents (for example `connecthivecrm-current-capabilities.md`, competitor audits) predate later phases. Where they disagree, trust code and this handover.

## 5. Open risks and blockers (summary)

**Security**
- SEC-01: platform console without MFA.
- SEC-02: single unrotatable encryption key.
- SEC-03: access tokens valid up to 15 minutes after revocation.
- SEC-04: per-IP MFA limit vs shared NAT.
- SEC-05: no API keys for integrations.

**Production**
- No staging, no pentest, no CI evidence (not a git repository).
- Alerts not routed, logs not shipped.
- No PITR on the bundled database.
- No provider credentials, no compliance sign-off.

**Data:** no payroll YTD, leave or loan opening-balance import.

**Debt**
- 433 FKs without leading indexes.
- Main bundle at 599 kB.
- No ESLint or coverage.
- One timing-sensitive vitest test: the full vitest run is currently 267/268.

## 6. Recommended next step

The proposed Phase 20 scope:
- the P0 and P1 engineering items in [phase20-recommendation-roadmap.md](phase20-recommendation-roadmap.md);
- the external track (staging, pentest, repository and CI), which runs in parallel.

**Nothing in Phase 20 has been started.**

## 7. Audit documents (2026-12-14)

1. [master-project-health-audit.md](master-project-health-audit.md)
2. [phase1-19-feature-consolidated-matrix.md](phase1-19-feature-consolidated-matrix.md)
3. [enterprise-security-audit.md](enterprise-security-audit.md)
4. [production-readiness-audit.md](production-readiness-audit.md)
5. [technical-debt-register.md](technical-debt-register.md)
6. [phase20-recommendation-roadmap.md](phase20-recommendation-roadmap.md)
7. this handover
