# ConnectHiveCRM — HRMS SaaS platform

A multi-tenant HRMS: many companies share one deployment, each at its own address
(`acme.connecthivecrm.com`), with strictly separated data. **Phase 1 (SaaS foundation)** is
implemented: company registration, sign-in with password reset and e-mail verification,
hostname-based tenant resolution, tenant isolation, role-based access control, a platform-owner
console, company-admin and employee dashboards, and an audit trail. **Phase 2 (plans,
subscriptions, billing and entitlements)** adds a versioned plan catalogue, subscription lifecycle,
backend-enforced feature entitlements and usage limits, invoices, a payment-provider interface with a
clearly labelled development simulator, verified webhooks, and subscription screens for platform
owners and company admins. **Phase 3 (company administration)** adds the company profile with logo
and settings, departments with hierarchy, locations, teams, reporting lines with assignment
history, user invitations and account administration, custom roles with privilege-escalation
protection, bulk CSV user import, and an administration overview. **Phase 4 (Foundation HR
modules)** extends employee profiles (photo, activity history, server-side export) and adds employee
documents with signed downloads, onboarding and offboarding checklists with explicit exit
finalisation, in-app notifications, company announcements and HR reports, inside a rebranded
ConnectHiveCRM interface (orange, white and dark text, collapsible sidebar, design tokens).
**Phase 5 (time, leave, payroll and expenses)** adds attendance with append-only punches, daily
status calculation and corrections; shifts (including overnight), work calendars and holidays; leave
types with effective-dated policies, a balance ledger, accrual, carry-forward and approvals; overtime
claims; deterministic `Decimal` payroll with locked approvals, manual payment recording and payslips;
and expense claims with receipts and reimbursement records. Statutory deductions are **not**
calculated: approval requires an audited per-period declaration that they are handled outside the
product.
**Phase 6 (employee self-service and experience)** adds an employee home dashboard built from real
records, self-service profile editing with HR-approved correction requests for official fields, a
personal onboarding/offboarding view, leave attachments, payslip downloads, announcement read
receipts, company polls (with genuinely anonymous polls), colleague recognition with audited
moderation, per-category notification preferences with queued e-mail copies, a mobile tab bar and
PWA readiness (manifest, offline page, a service worker that never caches API data).
**Phase 7 (Strength plan)** adds versioned onboarding/offboarding templates with progress
dashboards, a travel desk, asset tracking, people analytics with small-group suppression,
employee timelines, exit/pulse/engagement surveys (anonymous or named), a report library with
saved and scheduled exports, reminder rules, optional selfie and geofenced clock-in checks with
consent and exemptions, OpenID Connect single sign-on, mobile OTP and an e-signature adapter.
No external provider is configured: e-signature and SMS show a clear *not configured* state.
**Phase 8 (Growth plan)** adds workflow automation (event outbox, versioned definitions, a
step builder, retries, approvals, run history), a custom report builder over an approved field
catalog with charts, private/role sharing and queued CSV exports, headcount planning (scenarios,
approval with separation of duties, defined metrics and a transparent forecast) and advanced
pre-boarding with a secure joiner portal and an explicit joining transition.
**Phase 9 (production readiness)** adds PostgreSQL row-level security with a restricted application
role, S3/MinIO storage, ClamAV scanning, Razorpay/tax/refund/invoice-PDF support, payroll approval
stages, digests, SMS/push adapters, SAML, custom domains, workflow branching/webhooks and a 50k load
test ([docs/phase9-gap-matrix.md](docs/phase9-gap-matrix.md)).
**Phase 10 (Recruitment, Project Management, AI assistant)** adds recruitment (requisitions with
approval, candidates with duplicate handling and retention, a configurable pipeline, deterministic
resume parsing with recruiter review, evidence-only skill matching, interviews with structured
feedback, versioned offers and the hand-over to pre-boarding), projects and tasks (members and roles,
statuses with transitions, dependencies without cycles, milestones, boards, comments, notifications,
self-logged time, reports) and an AI assistant (policy answers grounded in approved documents with
validated citations, and allowlisted tools that need the user's confirmation). No AI provider key was
available: without one the assistant shows cited passages, never generated text
([docs/phase10-gap-matrix.md](docs/phase10-gap-matrix.md)).

**Phase 11 (enterprise integration and platform maturity)** adds a unified enterprise dashboard
(live, permission- and plan-gated sections with filters, drill-down and export), workflow parallel
approvals, escalation, run pause/resume/cancel, recruitment/project/schedule triggers and templates,
cross-module links (leave → project availability, department change and exit → project leads,
recruitment → headcount), AI governance (feature switches, token quota, cost estimates from
administrator prices, latency/failure monitoring, versioned settings), Excel and PDF report exports
with five new reports, notification filters and delivery health, and an integration framework
(signed outbound webhooks, Slack, signed inbound endpoints, retries and delivery logs). Performance
management is still not built, and no third-party endpoint was available for live verification
([docs/phase11-gap-matrix.md](docs/phase11-gap-matrix.md), [architecture](docs/phase11-architecture.md),
[API](docs/phase11-api-documentation.md), [testing](docs/phase11-testing-report.md),
[deployment](docs/phase11-deployment-guide.md)).

- System design (tenancy, auth, RBAC, schema): **[docs/architecture.md](docs/architecture.md)**
- Plans, subscriptions, billing and entitlement policies: **[docs/billing.md](docs/billing.md)**
- Company administration, organisation structure, users, roles and imports: **[docs/administration.md](docs/administration.md)**
- Employee profiles, documents, onboarding, offboarding, notifications, announcements, reports and the UI design tokens: **[docs/hr-modules.md](docs/hr-modules.md)**
- Attendance, shifts and calendars, leave, overtime, payroll and expenses: **[docs/time-and-payroll.md](docs/time-and-payroll.md)**
- Employee self-service, polls, recognition, notification preferences, mobile and PWA: **[docs/self-service.md](docs/self-service.md)**
- Strength plan: templates, travel, assets, analytics, timeline, surveys, reports, reminders, clock-in checks, SSO, OTP, e-signature: **[docs/strength-plan.md](docs/strength-plan.md)**
- Growth plan: workflow automation, custom reports, headcount planning, pre-boarding: **[docs/growth-plan.md](docs/growth-plan.md)**
- Production setup (RLS, storage, scanning, payments, SSO, domains, operations, Phase 10 modules and AI): **[docs/production-readiness.md](docs/production-readiness.md)**

| Layer | Stack |
|---|---|
| Frontend | React 19, TypeScript (strict), Vite, Tailwind CSS 4, React Router, TanStack Query 5, React Hook Form + Zod |
| Backend | Python 3.12+, FastAPI, Pydantic 2, SQLAlchemy 2, Alembic, PyJWT, Argon2id |
| Data | PostgreSQL 17, Redis 7 (rate limits, cache; optional locally) |
| E-mail | Adapter with console and SMTP backends; Mailpit captures mail locally |
| Quality | pytest, ruff, mypy, Vitest + Testing Library, Playwright, GitHub Actions |

## Contents

- [Quick start (Docker)](#quick-start-docker)
- [Addresses and demo accounts](#addresses-and-demo-accounts)
- [Local development without Docker](#local-development-without-docker)
- [Configuration](#configuration)
- [Running the checks](#running-the-checks)
- [Project layout](#project-layout)
- [Plans, subscriptions and billing](#plans-subscriptions-and-billing)
- [Company administration](#company-administration)
- [HR modules](#hr-modules)
- [Time, leave, payroll and expenses](#time-leave-payroll-and-expenses)
- [Employee self-service](#employee-self-service)
- [Strength plan](#strength-plan)
- [Growth plan](#growth-plan)
- [Roles and permissions](#roles-and-permissions)
- [API overview](#api-overview)
- [Security model](#security-model)
- [Scale and load testing](#scale-and-load-testing)
- [Deployment notes](#deployment-notes)
- [Known limitations](#known-limitations)

---

## Quick start (Docker)

Requires Docker Desktop (or Docker Engine with Compose v2).

```bash
docker compose up -d --build                                   # db, redis, mailpit, migrations, API, worker, web
docker compose exec backend python -m app.scripts.seed         # demo companies + platform owner
```

Migrations run automatically (`migrate` service, `alembic upgrade head`) before the API starts.
Stop with `docker compose down`; add `-v` to also delete the database.

## Addresses and demo accounts

Browsers resolve every `*.localhost` name to your machine, so no hosts-file changes are needed.

| URL (Docker) | What |
|---|---|
| http://localhost:8080 | Public site: register a company, find your company's sign-in |
| http://acme.localhost:8080 | Acme Corporation (10,000 seeded employees) |
| http://globex.localhost:8080 | Globex Industries (second tenant, for isolation checks) |
| http://admin.localhost:8080 | Platform-owner console |
| http://localhost:8025 | Mailpit: every e-mail the app sends (verification, reset) lands here |
| http://localhost:8000/api/docs | OpenAPI docs |

With `npm run dev` use port 5173 instead of 8080 (e.g. `http://acme.localhost:5173`).

Seeded logins, all with password **`Welcome@2026`** (`SEED_PASSWORD` changes it):

| E-mail | Where | Role |
|---|---|---|
| `owner@platform.example.com` | admin.localhost | Platform Owner (seeded only outside production) |
| `admin@acme.example.com` | acme.localhost | Company Admin (Enterprise plan, manual billing) |
| `hradmin@acme.example.com` | acme.localhost | HR Admin |
| `hrexec@acme.example.com` | acme.localhost | HR Executive |
| `payroll@acme.example.com` | acme.localhost | Payroll Admin |
| `finance@acme.example.com` | acme.localhost | Finance / Accounts |
| `manager@acme.example.com` | acme.localhost | Manager (sees their reporting line) |
| `employee@acme.example.com` | acme.localhost | Employee (own record only) |
| `admin@globex.example.com` | globex.localhost | Company Admin of the second tenant (Foundation trial; use it to try checkout) |

The seed skips companies that already exist. To start over: `docker compose down -v`, then up and seed again.

**Platform owners** are never created by sign-up. In production create one with:

```bash
docker compose exec backend python -m app.scripts.create_platform_owner --email you@example.com --name "Your Name"
```

## Local development without Docker

Run the infrastructure in Docker and the apps natively for hot reload:

```bash
docker compose up -d db redis mailpit
```

**Backend** (Python 3.12+):

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate                  # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
copy .env.example .env                  # macOS/Linux: cp .env.example .env
alembic upgrade head
python -m app.scripts.seed
python -m uvicorn app.main:app --reload --port 8000
```

To see real e-mails in Mailpit set `EMAIL_BACKEND=smtp` in `backend/.env`; the default
`console` backend only logs that a message was sent.

**Frontend** (Node 20.19+ or 22+):

```bash
cd frontend
npm install
npm run dev                             # http://localhost:5173, proxies /api to :8000
```

## Configuration

Backend settings come from the environment or `backend/.env`; every option is documented in
[backend/.env.example](backend/.env.example). The ones that matter most:

| Variable | Default | Notes |
|---|---|---|
| `ENVIRONMENT` | `development` | `production` refuses to start with a dev JWT secret, insecure cookies, `http` links, `localhost` domains or the console e-mail backend |
| `DATABASE_URL` | `postgresql+psycopg://hrms:hrms@localhost:5433/hrms` | PostgreSQL is published on 5433 by compose |
| `JWT_SECRET` | dev placeholder | **Required in production**, ≥ 32 random characters |
| `COOKIE_SECURE` | `false` | Must be `true` behind HTTPS (also enables HSTS) |
| `TENANT_BASE_DOMAINS` | `["localhost"]` | Companies live at `<subdomain>.<domain>`; first entry used for new companies |
| `PLATFORM_HOSTS` | `["admin.localhost"]` | Hostnames serving the platform console |
| `PUBLIC_URL_SCHEME` / `PUBLIC_URL_PORT` | `http` / `:5173` | Used to build links in e-mails |
| `REQUIRE_EMAIL_VERIFICATION` | `true` | Users must verify their address before signing in |
| `EMAIL_BACKEND` | `console` | `smtp` sends via `SMTP_HOST`/`SMTP_PORT` (Mailpit in compose) |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` (image) | Proxies whose `X-Forwarded-*` headers are trusted |
| `REDIS_URL` | `redis://localhost:6379/0` | Empty = in-process fallback (single instance only) |
| `BILLING_PROVIDER` | `mock` | Development payment simulator; refused in production. Empty disables checkout |
| `DEFAULT_TRIAL_PLAN_CODE` | `foundation` | Plan new companies trial on |
| `PAST_DUE_DAYS` / `GRACE_PERIOD_DAYS` | `7` / `7` | Full access while a payment is retried, then read-only, then expired |
| `BILLING_TAX_RATE_BP` | `0` | Invoice tax in basis points; set only after reviewing tax rules |
| `STORAGE_LOCAL_ROOT` | `var/storage` | Logos and import files (local adapter only; a volume in Docker) |
| `INVITATION_TTL_HOURS` | `72` | Invitation link lifetime; resend cooldown and hourly cap also configurable |
| `IMPORT_MAX_BYTES` / `IMPORT_MAX_ROWS` | `5242880` / `10000` | Bulk import limits |
| `ACCOUNT_LOCK_THRESHOLD` / `ACCOUNT_LOCK_MINUTES` | `10` / `30` | Per-account lock after consecutive wrong passwords |
| `DOCUMENT_MAX_BYTES` / `PHOTO_MAX_BYTES` | `10485760` / `2097152` | Employee document and photo size limits |
| `DOWNLOAD_LINK_TTL_SECONDS` | `300` | Lifetime of signed document download links |
| `DOCUMENT_SCANNER` | `none` | Virus-scanning adapter; `none` stores documents as "not scanned" |

Frontend options are in [frontend/.env.example](frontend/.env.example).

## Running the checks

**Backend** (needs the `db` container; tests use the separate `hrms_test` database and rebuild it from the migrations):

```bash
cd backend
.venv\Scripts\python -m pytest                          # 797 tests
.venv\Scripts\ruff check . ; .venv\Scripts\ruff format --check app tests
.venv\Scripts\mypy                                      # type check (mypy.ini)
.venv\Scripts\alembic check                             # models and migrations agree
```

**Frontend:**

```bash
cd frontend
npm test                                                # Vitest, 140 tests
npm run typecheck
npm run build
```

**End-to-end** (needs a running, seeded stack and Mailpit; the API must use `EMAIL_BACKEND=smtp`):

```bash
cd frontend
npx playwright install chromium                         # first time only
# against Docker (port 8080):
$env:E2E_ORIGIN="localhost:8080"; npx playwright test   # bash: E2E_ORIGIN=localhost:8080 npx playwright test
# or against a local production build (API on :8000 with EMAIL_BACKEND=smtp, PUBLIC_URL_PORT=:4173):
npm run build && npm run preview                        # one terminal
npx playwright test                                     # another (49 tests)
```

Registration e2e tests create a few throwaway companies per run; if the API's
`REGISTRATION_RATE_LIMIT` (10 per hour per IP by default) is hit, raise it for the test run.

| Suite | Covers |
|---|---|
| `tests/test_tenancy.py` | Host classification, unknown/malformed/unverified hosts, login bound to the host's company, cookie bound to its host, inactive tenants |
| `tests/test_tenant_isolation.py` | Company A vs Company B across employees, users, profile, audit; forged tenant claims; tokens replayed on another host (rejected and audited); tenant never taken from request data; platform/tenant separation |
| `tests/test_registration.py` | Successful registration, verification before sign-in, duplicate e-mail/subdomain (case-insensitive), subdomain rules, field validation, rollback on failure, no platform-owner escalation, rate limit |
| `tests/test_account_flows.py` | Argon2id, password reset (generic responses, single use, expiry, newest link only, sessions revoked), e-mail verification (resend, expiry, single use), disabled users |
| `tests/test_platform.py` | Console sign-in, tenant users locked out of it, overview/list/search/detail, deactivation blocking existing and new sessions, reactivation, platform audit, bootstrap command |
| `tests/test_billing_units.py` | State machine (valid and invalid transitions), access policy, calendar periods, proration, tax rounding, credit capping |
| `tests/test_plans.py` | Plan creation, draft/active/archived visibility, version preservation for existing subscribers, immutable published versions, feature mapping, validation |
| `tests/test_subscriptions.py` | Trials, checkout via verified payment, upgrades with credit, scheduled downgrades, over-limit acknowledgement, cancel/resume, read-only lapsed access, idempotency, jobs (trial expiry, renewal, failure → past due → grace → expired), platform actions, revenue excluding simulated payments |
| `tests/test_entitlements.py` | Included/excluded features, overrides (grant, remove, expiry), not-implemented features, decision order, read-only states, employee/admin/user limits, **8 concurrent creates near a limit** |
| `tests/test_webhooks.py` | Valid, tampered, unsigned and replayed signatures; duplicates; out-of-order events; unknown payments; amount mismatch; processing failure and retry; provider outage during checkout |
| `tests/test_billing_security.py` | Tenant isolation of subscriptions, billing roles, platform endpoints, cross-tenant simulator use, deactivated tenants |
| `tests/test_org_structure.py` | Department hierarchy and cycle refusal, head/parent from another company, deactivation rules, inactive departments refusing new assignments, locations and the single primary, teams and member history, org chart, assignment history |
| `tests/test_invitations.py` | Invite with new/existing employee or existing account, token stored only as a hash, host-bound and single use, resend rotates the token with cooldown, revoke, expiry and seat release, weak passwords, seat and employee limits, **8 concurrent invitations near the user limit**, isolation |
| `tests/test_roles.py` | Custom role create/edit/clone/deactivate, system roles immutable, assigned roles cannot be deactivated, exact permissions granted, tenant-private roles, **privilege escalation attempts** (creating, widening, assigning or editing beyond own permissions, own role) |
| `tests/test_company_admin.py` | Profile contact/address validation, typed settings, employee-code prefix, logo upload/serve/replace/remove, SVG and disguised files refused, size limit, overview sections per permission |
| `tests/test_imports.py` | Malformed, non-UTF-8, oversized and over-long files; tenant column ignored; per-row validation; existing employees linked; processing with in-file managers; plan limit mid-import and retry; confirmer losing access; formula-safe error report; rate limit; isolation |
| `tests/test_employee_profiles.py` | New profile fields and creator/updater tracking, directory never exposing sensitive fields, photo upload/visibility/permissions, activity history and access, streamed CSV export (filters, formula safety, permissions, tenant scope) |
| `tests/test_documents.py` | Default categories, accepted and disguised files, size limit, self-upload, sensitive-category access, cross-role and cross-tenant reads, signed links (tampered, expired, wrong host, revoked access), review and archive, category configuration, entitlement removal |
| `tests/test_checklists.py` | Default tasks and owner notifications, one open record per employee, status transitions, cancellation, overdue in the company time zone, owner-only completion, assignee validation, permissions, isolation, private exit reasons, explicit finalisation (with and without account deactivation), reminders sent once |
| `tests/test_notifications_reports.py` | Inbox read/unread, privacy and tenant scope, dedupe, invitation-accepted notification, announcement drafts/publishing/audience/archiving, report counts against the database, reasons never in reports, CSV export permissions and audit |
| `tests/test_concurrency.py` | Concurrent duplicate registrations (one wins, losers leave nothing), concurrent updates and creates |
| `tests/test_auth.py`, `test_permissions.py`, `test_users.py`, `test_company_profile.py`, `test_employees.py` | Sessions and tokens, role × endpoint matrix, user administration (filters, status, role change, deactivation, last admin, lockout and unlock), company profile, employee directory |
| `src/**/*.test.tsx` | Host resolution and routing per host, registration wizard, login (incl. unverified e-mail), recovery pages, route guards, platform console, admin pages (users, user detail, role editor with unheld permissions disabled, import wizard, invite dialog, settings, logo, department tree, overview), invitation acceptance, documents panel, offboarding finalisation, notifications, reports |
| `e2e/*.spec.ts` | Registration → Mailpit verification → sign-in; password reset by e-mail; platform deactivation; unknown hosts; per-role access; tenant isolation; mobile navigation; pricing page; trial → simulated payment → invoice; plan creation and publication; suspension; invitations through Mailpit; custom roles; department tree; bulk import via the worker; document upload and download; onboarding task completion; reports and notifications; HR module access |

CI runs all of the above on every push and pull request ([.github/workflows/ci.yml](.github/workflows/ci.yml)).

## Project layout

```text
HRMS/
  docker-compose.yml            # db, redis, mailpit, migrate, backend, worker, frontend
  .github/workflows/ci.yml
  docs/                         # architecture.md, billing.md, administration.md, hr-modules.md
  infra/postgres/init/          # extensions + hrms_test database
  backend/
    app/
      main.py                   # app factory, middleware, error handlers, routers
      core/                     # config, security (hashing, tokens), permissions catalogue, errors, logging
      tenancy/                  # hostnames.py (validation/classification), resolver.py (host -> tenant)
      billing/                  # features registry, lifecycle (state machine), entitlements, usage, plans,
                                # subscriptions, billing (checkout, invoices), webhooks, jobs, providers/
      api/deps.py               # authentication + deny-by-default permission dependencies
      api/v1/                   # auth, company, users, imports, platform, employees, documents, checklists,
                                # notifications, reports, org, dashboard, billing, health
      middleware/               # request body size limit
      integrations/             # email/, storage.py (local files), files.py (type detection), scanner.py
      models/ schemas/          # SQLAlchemy models, Pydantic request/response models
      repositories/ services/   # queries; business rules, transactions, audit
      db/                       # engine/session, RBAC catalogue sync
      scripts/                  # seed.py, create_platform_owner.py, worker.py, billing_jobs.py
    migrations/versions/        # 0001 initial … 0004 billing, 0005 administration, 0006 HR modules
    scripts/loadtest.py
    tests/
  frontend/
    src/
      api/                      # typed fetch client (token refresh) + endpoint functions
      components/ui.tsx         # shared UI kit
      components/layout/        # auth card layout, app shell
      features/                 # tenancy, auth, company-registration, landing, platform-owner,
                                # account, dashboard, admin, employees, org, profile, hr
      routes/                   # route trees per host kind + guards
      schemas/ types/ utils/ hooks/ layouts/ pages/
    e2e/                        # Playwright
```

## Plans, subscriptions and billing

Full policies: [docs/billing.md](docs/billing.md).

- **Catalogue:** plans with versioned commercial terms (integer minor-unit prices, explicit currency, interval, trial, limits) and feature mappings, all in the database and edited in the platform console. Publishing creates a new version for new customers; existing subscriptions keep the version and price they agreed to.
- **Lifecycle:** `trialing → active → past_due → grace_period → expired`, `cancel_at_period_end → cancelled`, `suspended`, with one declared transition table. Full access while trialing/active/past due; read-only in grace, cancelled and expired; none when suspended. Data is never deleted.
- **Entitlements:** one service decides access (tenant → subscription state → plan/override → implemented → role) and routes enforce it with `require_feature`. Employee records, Company Admins and logins are limited per plan; the employee limit is enforced with an atomic counter that concurrent requests cannot overshoot.
- **Payments:** a provider interface with a **development simulator only** (`BILLING_PROVIDER=mock`). Simulated invoices and payments are labelled everywhere and excluded from revenue. Webhooks are signature-verified, stored once per event and processed idempotently. No real payment provider is connected.
- **Background work:** the `worker` service runs trial expiry, renewals, dunning and scheduled changes every 5 minutes (`python -m app.scripts.worker`; `app.scripts.billing_jobs` still runs a single billing pass).

To try it locally: sign in as `admin@globex.example.com` (seeded on a Foundation trial), open
**Subscription**, choose a plan and complete the simulated payment. As the platform owner, use
**Billing**, **Subscriptions**, **Plans** and **Features** in the console.

## Company administration

Full policies: [docs/administration.md](docs/administration.md). Administrators find everything under
**Administration** in the sidebar (overview, company profile, organisation, users & access, company
settings, audit log, subscription).

- **Company profile and settings:** contact details, address, logo (PNG/JPEG/WebP ≤ 512 KB, checked by
  content; SVG refused), region, currency, financial year, work week; typed preferences (language,
  date/time format, week start, employee-code prefix).
- **Organisation:** departments with parents, heads and a lazily loaded tree (cycles refused),
  locations with one primary, teams with members (history kept), designations, the reporting tree
  and each employee's assignment history. Nothing is deleted; records are deactivated or ended.
- **Users & access:** users list with search, role/status/department/location filters and sorting;
  user details with recent activity; change role, deactivate (with reason), reactivate, unlock.
  New users are **invited** (72-hour single-use links); existing ConnectHiveCRM accounts confirm with
  their own password. Pending invitations hold a plan seat.
- **Roles:** system roles plus company **custom roles** built from permissions grouped by module.
  Nobody can create, edit or assign a role with permissions they do not hold.
- **Bulk import:** CSV template → upload → per-row validation and preview (including plan headroom)
  → confirm → background processing with live progress → formula-safe error report → retry.

To try it locally: sign in as `admin@acme.example.com`, open **Administration → Users & access** and
invite someone; the e-mail appears in Mailpit (http://localhost:8025).

## HR modules

Full policies: [docs/hr-modules.md](docs/hr-modules.md).

- **Employee profiles:** tabs for overview, documents, onboarding and exit, and activity history;
  profile photos; display name, middle name, work phone and preferred language; server-side CSV export
  of the visible directory (directory fields only). Employment status and account status stay separate.
- **Documents:** company-defined categories (sensitive and required flags), uploads checked by
  content, private storage, short-lived signed downloads, review and archive (never deleted). No virus
  scanner is configured: documents are labelled "not scanned".
- **Onboarding / offboarding:** checklists with owners and due dates, overdue in the company time zone,
  reminders, "My tasks" on the dashboard, private exit reasons, and explicit, audited finalisation that
  only deactivates the account when asked.
- **Notifications and announcements:** in-app inbox with unread count; announcements for everyone or
  chosen departments/locations.
- **Reports:** headcount, departments, locations, onboarding, offboarding and document completion from
  live SQL aggregates, with CSV export for authorised users (streamed, not stored).

## Time, leave, payroll and expenses

Full rules and limitations: [docs/time-and-payroll.md](docs/time-and-payroll.md).

- **Attendance:** clock in/out (duplicates refused under concurrency), daily status from punches,
  schedule, leave and the effective-dated policy (present, late, half day, absent, on leave, holiday,
  weekly off, missing punch, correction pending), corrections that keep the original punches, team
  dashboard and CSV export. Days follow the company time zone; overnight shifts count on their start day.
- **Shifts and calendars:** shift templates (overnight supported), employee and team assignments with
  overlap detection, work calendars with holidays assigned to locations or employees.
- **Leave:** types and policy versions, live request preview (working days, holidays, balance, rules),
  approvals that consume the balance exactly once, cancellation with reversal, annual/monthly accrual,
  year-end carry-forward and expiry, team calendar.
- **Overtime:** claims limited to policy-eligible minutes, approvals, immutable corrections.
- **Payroll:** components, effective-dated salaries, pay periods, runs calculated by a pure `Decimal`
  engine (batched in the worker for large companies) with input snapshots and hashes, review, approval
  by a different person, lock, manual payment recording and payslips. **Statutory deductions are not
  calculated**; approval needs an audited per-period external declaration, and payslips say so.
- **Expenses:** categories with limits and receipt rules, claims with private receipts, approvals,
  reimbursement recorded manually (with a reference) or through payroll, never implied by approval.

To try it locally: sign in as `employee@acme.example.com` (Attendance, Leave, Expenses, Payslips),
`hradmin@acme.example.com` (Time & leave settings, Approvals), `payroll@acme.example.com` (Payroll) and
`finance@acme.example.com` (payroll approval, reimbursement).

## Employee self-service

Full rules and limitations: [docs/self-service.md](docs/self-service.md).

- **Home dashboard** (`GET /me/dashboard`): today's attendance with clock in/out, leave balances and
  pending requests, latest finalized payslip, documents and required-document completion, open
  requests, notifications and announcements — each from its real source, or marked as not in the
  plan / not set up.
- **My profile:** edit display name (company setting), language, phone, personal e-mail and address;
  request corrections of official fields, which HR approves in Approvals (applied with the same
  checks and audit as an HR edit). The self-service profile never shows salary.
- **My onboarding:** own tasks and tasks HR shares, overall progress; no exit reasons or HR notes.
- **Polls and recognition:** HR-run polls (anonymous polls store only counts), colleague recognition
  with one report per person and audited moderation.
- **Notifications:** per-category in-app and e-mail choices; e-mail copies are sent by the worker
  and marked sent only when the mail server accepts them.
- **Phones:** bottom tab bar, touch-sized actions, no horizontal page overflow (tested at 375 px);
  installable PWA basics with placeholder icons (no official logo file has been supplied).

## Strength plan

Full rules, configuration and limitations: [docs/strength-plan.md](docs/strength-plan.md).

- **Checklist templates:** immutable versions, conditional tasks, owner rules, automatic matching,
  idempotent generation; progress dashboard, overdue report (CSV) and activity history.
- **Travel desk:** draft → submitted → under review → approved/rejected, withdrawal, completion,
  attachments and estimated budgets. Nothing is booked.
- **Assets:** assign, transfer, return, maintenance, lost, retired; one holder at a time (row lock +
  unique index); insert-only history; offboarding return tasks. No device management.
- **People analytics:** SQL aggregates with definitions; groups below the company's minimum size
  (default 5) are hidden; no predictions or individual scores.
- **Employee timeline:** recorded events from existing modules, each filtered by the viewer's
  permissions; no salary, exit reasons or survey answers.
- **Surveys:** pulse, engagement and exit; anonymous surveys store no link to the person and show
  results only from the minimum group size; named answers need their own permission (audited).
- **Report library and reminders:** approved report definitions, queued CSV exports, schedules,
  run history; reminder rules with once-per-slot delivery; generic e-mail subjects and e-mail
  retries with backoff.
- **Clock-in checks:** optional photo and location with consent, exemptions, flag-or-block, no
  face recognition, reviewer-only access and retention.
- **Sign-in:** OIDC single sign-on (tested against a simulated provider) and mobile OTP (needs an SMS
  provider; none is configured). Password sign-in is unchanged.
- **E-signature:** provider adapter with signed, replay-safe, idempotent webhooks; only a simulated
  development adapter exists.


## Growth plan

Full rules, configuration and limitations: [docs/growth-plan.md](docs/growth-plan.md).

- **Workflow automation:** triggers from real committed operations (transactional outbox);
  allowlisted typed conditions; notification, e-mail, checklist task, approval, wait, audit and
  start-workflow steps; immutable versions, runs pinned to their version; idempotent steps, retries
  with backoff, failure notifications, manual retry; chain depth, step and per-company concurrency
  limits; no action can change permissions, payroll, records or employment decisions.
- **Custom report builder:** sources and fields defined in code with permissions and sensitivity;
  filters, groups, totals, sort, periods; table, bar, line, pie and KPI; private by default, shared
  with chosen roles; every run uses the viewer's permissions; queued formula-safe CSV exports.
- **Headcount planning:** scenarios with positions and expected departures; submit/approve/reject
  with snapshots and no self-approval; budgets restricted; dashboard with defined metrics and a
  plan-versus-actual forecast that is arithmetic, not prediction. Never creates employees.
- **Pre-boarding:** future joiners with template tasks, exceptions, reminders and escalation; a
  personal, expiring, revocable portal link (hashed token; portal sessions useless for the HRMS
  API); explicit joining that links or creates the employee without duplicates and moves documents.

## Roles and permissions

Roles are defined in [backend/app/core/permissions.py](backend/app/core/permissions.py), copied into
the database by migrations, and **re-read from the database on every request**. The React app hides
controls using the same names; the API enforces every rule.

| Role | Scope | Purpose |
|---|---|---|
| **Platform Owner** | Platform console | Companies, plans, subscriptions, billing overview, platform audit. No access to any company's employee data. Created only by the bootstrap command. |
| **Company Admin** | One company | Every company permission: profile and settings, users, invitations, custom roles, audit log, employees incl. salaries, organisation, subscription and billing |
| HR Admin | One company | Employees incl. salaries, departments/locations/teams, users and invitations (only roles within their own permissions), roles (read), audit, all HR modules incl. sensitive documents, exit reasons, announcements and report exports; attendance, shifts, calendars, leave policies and approvals; profile corrections, polls and recognition moderation; travel, assets, people analytics, surveys (aggregates), reminders, clock-in checks, sending e-signatures |
| HR Executive | One company | Employees without salaries; documents (non-sensitive), onboarding, offboarding (read), reports; attendance and leave (read all, approve); profile corrections |
| Payroll Admin | One company | Read employees incl. salaries; reports; attendance and leave (read); payroll configuration and processing; all payslips |
| Manager | One company | Their reporting line, including leave, attendance-correction, overtime and expense approvals |
| Finance / Accounts | One company | Read-only subscription, usage and invoices; payroll approval; expense review, reimbursement and categories |
| **Employee** | One company | Own record and account; attendance, leave, overtime, payslips and expense self-service; profile corrections, polls and recognition; travel requests, own assets and timeline, answering surveys |

The three roles named in the Phase 1 brief are in bold; the HR roles are kept from the Foundation work.
Companies can add **custom roles**. Nobody can grant, create or edit a role containing permissions
they do not hold, manage a user whose role exceeds their own permissions, or change their own role or
status; a company always keeps one active Company Admin. A user's company access lives in
`tenant_memberships`, so one person can belong to several companies.

## API overview

All endpoints are under `/api/v1`; full schemas are at `/api/docs`. The **host decides the
context**: tenant endpoints only answer on a company address, platform endpoints only on a platform
host. Unknown hosts get `404 unknown_tenant`; deactivated companies get `403 tenant_inactive`.

| Method | Path | Host | Purpose |
|---|---|---|---|
| GET | `/auth/host` | any | What this host is (apex / platform / company name and status). Public |
| POST | `/auth/register-company` | any | Create a company + its Company Admin in one transaction |
| POST | `/auth/login` | company, platform | E-mail + password → access token + refresh cookie (bound to this host) |
| POST | `/auth/refresh`, `/auth/logout` | company, platform | Rotate / revoke the refresh cookie (needs `X-Requested-With`) |
| GET | `/auth/me` | company, platform | Current user, role, permissions, company |
| POST | `/auth/change-password` | company, platform | Change password; ends all sessions |
| POST | `/auth/forgot-password`, `/auth/reset-password` | company, platform | Reset by e-mailed single-use link (generic response) |
| POST | `/auth/verify-email`, `/auth/resend-verification` | any | E-mail verification |
| GET / PATCH | `/company/profile`, `/company/settings` | company | Company profile and typed settings (PATCH: `org:settings:manage`) |
| POST / DELETE / GET | `/company/logo` | company | Upload / remove (admin); GET is public on the company host |
| GET | `/company/overview` | company | Administration overview (sections follow permissions) |
| GET / PUT / POST | `/company/users[/{id}]`, `…/role`, `…/deactivate`, `…/reactivate`, `…/unlock`, `/company/users/assignable-roles` | company | User administration |
| GET / POST | `/company/invitations`, `…/{id}/resend`, `…/{id}/revoke` | company | Invitations |
| POST | `/auth/invitation/lookup`, `/auth/invitation/accept` | company | Public invitation acceptance (token in the body) |
| GET / POST / PATCH / PUT | `/company/roles[/{id}]`, `…/clone`, `…/status`, `/company/permissions` | company | Roles and the permission catalogue |
| GET / POST | `/company/imports[/{id}]`, `/template.csv`, `…/rows`, `…/errors.csv`, `…/confirm`, `…/cancel`, `…/retry` | company | Bulk user import |
| * | `/org/departments`, `/org/locations`, `/org/teams[/{id}/members]`, `/org/designations`, `/org/chart`, `/org/employees/{id}/assignments` | company | Organisation structure |
| GET / POST / DELETE | `/employees/export.csv`, `/employees/{id}/activity`, `/employees/{id}/photo` | company | Directory export, activity history, profile photo |
| * | `/employees/{id}/documents`, `/documents/{id}[/download\|/archive]`, `/documents/download/{token}`, `/documents/categories` | company | Employee documents |
| * | `/onboarding[/{id}[/tasks]]`, `/offboarding[/{id}[/tasks\|/finalize]]`, `/{kind}/tasks/{task_id}`, `/tasks/mine` | company | Onboarding and offboarding |
| * | `/notifications[/unread-count\|/{id}/read\|/read-all]`, `/announcements[/{id}[/publish\|/archive]]` | company | Notifications and announcements |
| GET | `/reports/{headcount,departments,locations,onboarding,offboarding,documents}[.csv]` | company | HR reports and CSV exports |
| * | `/attendance/{today,clock-in,clock-out,schedule,records,dashboard,export.csv,recalculate,policies,corrections}` | company | Attendance, policies and corrections |
| * | `/shifts[/assignments]`, `/calendars[/{id}/holidays\|/assignments]` | company | Shifts, assignments, calendars and holidays |
| * | `/leave/{types,balances,ledger,requests,calendar,export.csv}` | company | Leave types, policies, balances, requests and approvals |
| * | `/overtime[/eligibility\|/summary\|/export.csv\|/{id}/decision\|/{id}/correct]` | company | Overtime |
| * | `/payroll/{settings,components,salaries,periods,runs,items,adjustments}`, `/payslips[/mine\|/{id}]` | company | Payroll and payslips |
| * | `/expenses/{categories,claims,export.csv}`, `/expenses/claims/{id}/items/{item}/receipt` | company | Expenses and receipts |
| * | `/me/{dashboard,profile,profile/policy,profile/correction-requests,onboarding,notification-preferences}` | company | Employee self-service (always the caller's own data) |
| * | `/profile-corrections[/{id}/decision]` | company | HR review of profile corrections |
| * | `/company/polls[/{id}[/responses\|/publish\|/close\|/archive]]`, `/company/recognition[/categories\|/{id}/report\|/{id}/moderation]` | company | Polls and recognition |
| POST / GET | `/announcements/{id}/read`, `/payslips/{id}/download`, `/leave/requests/{id}/attachment` | company | Read receipts, payslip download, leave attachments |
| * | `/checklist-templates[/{id}[/versions]\|/match]`, `/{onboarding,offboarding}/{dashboard,overdue-tasks[.csv],{id}/generate-tasks,{id}/activity}` | company | Templates and checklist insights |
| * | `/travel-requests[/{id}[/submit\|/withdraw\|/review\|/approve\|/reject\|/complete\|/attachments]\|/summary]` | company | Travel desk |
| * | `/assets[/{id}[/assign\|/transfer\|/return\|/status\|/history]\|/categories\|/summary\|/mine\|/export.csv\|/offboarding/{id}/tasks]` | company | Asset tracking |
| GET | `/people-analytics`, `/employees/{id}/timeline`, `/me/timeline` | company | Analytics and timelines |
| * | `/surveys[/mine\|/{id}[/open\|/close\|/archive\|/invite\|/assign\|/form\|/responses[.csv]\|/results[.csv]]]` | company | Surveys |
| * | `/reports/library/{definitions,preview,saved,runs}`, `/reminder-rules[/{kind}]` | company | Report library and reminder rules |
| * | `/attendance/{verification/*,geofences,location-check,verified-punch/{in,out},verifications}` | company | Clock-in checks |
| * | `/company/security/{sso,sso/status,sso/test,otp}`, `/me/sign-in/{phone,sso}` | company | SSO and OTP settings, own phone and SSO link |
| POST / GET | `/auth/sso/oidc/start`, `/auth/sso/oidc/callback`, `/auth/otp/{request,verify}`, `/auth/login-methods` | company address | Sign-in with SSO or a mobile code |
| * | `/esignature/{config,config/test,requests[/{id}[/cancel]]}`, `POST /integrations/esignature/webhooks/{provider}` | company / any | E-signature |
| GET | `/company/roles/{id}/members` | company | Who holds a role |
| GET | `/platform/overview` | platform | Counts of companies and users |
| GET | `/platform/tenants`, `/platform/tenants/{id}` | platform | Search/paginate companies; configuration (no employee data) |
| PATCH | `/platform/tenants/{id}/status` | platform | Activate / deactivate (audited, with reason) |
| GET | `/platform/audit-logs` | platform | Platform-level events |
| GET | `/employees`, `/org/*`, `/dashboard/*`, `/audit-logs` | company | Employee directory, org structure, dashboards (entitlement-gated), company audit trail |
| GET | `/plans` | any | Public plan catalogue |
| GET/POST | `/company/subscription[/usage\|/invoices\|/preview\|/change-plan\|/checkout\|/cancel\|/resume]` | company | Subscription self-service (see docs/billing.md) |
| GET | `/company/entitlements[/{key}]` | company | Feature decisions for the UI |
| * | `/platform/plans…`, `/platform/features`, `/platform/subscriptions…`, `/platform/billing/overview` | platform | Catalogue and subscription management |
| POST | `/webhooks/billing/{provider}` | any | Signed provider callbacks |
| GET | `/health/live`, `/health/ready` (also under `/api/v1`) | any | Liveness / readiness |

Errors always have the shape `{"error": {"code", "message", "details", "request_id"}}`.

## Security model

- **Tenant isolation:** the tenant is resolved from the Host header (registered, verified hostnames only) and must match the tenant of the caller's active membership, which is re-read from the database each request. Client-supplied tenant ids are never used. Every tenant query filters on `tenant_id`; out-of-scope records return 404. A token presented on another company's host is rejected and audited.
- **Passwords:** Argon2id with transparent rehash. Unknown e-mails are checked against a dummy hash so timing does not reveal accounts.
- **Sessions:** 15-minute JWT access token in memory only; 7-day refresh token in an `HttpOnly`, `SameSite=Strict`, host-only cookie (never shared between company subdomains), stored hashed, rotated on use, with reuse detection.
- **Reset and verification tokens:** 256-bit, stored as SHA-256 hashes, single use (atomic), 30 min / 24 h, older links retired when a new one is issued. A reset ends all sessions and sends a notification.
- **No account enumeration:** generic login errors; forgot-password and resend-verification always answer the same; per-address limits are silent. Exception: registration says when an e-mail or subdomain is taken (needed to fix the form), rate-limited per IP.
- **Deny by default:** every protected endpoint declares the permissions it needs; an endpoint with none declared refuses everyone. Platform and tenant roles are separate scopes, enforced by a composite foreign key so a tenant membership can never hold the Platform Owner role.
- **Deactivation:** a deactivated company's existing tokens fail on the next request, refresh tokens are revoked and sign-in is refused; no data is deleted.
- **CSRF / headers / limits:** cookie endpoints need `X-Requested-With`; `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, HSTS when secure cookies are on, strict CSP from nginx; request bodies over 1 MB get 413; failed logins, password resets and registrations are rate-limited.
- **Invitations and uploads:** invitation tokens are 256-bit, stored only as hashes, single use, host-bound and expiring; they travel in request bodies, not URLs. Logos are accepted by file signature only (no SVG) and served with `nosniff` and a sandboxing CSP. CSV uploads are size- and row-capped, never trusted for the tenant, and error reports escape formula-like cells.
- **Audit trail:** sign-ins and failures, account locks, password changes and resets, e-mail verification, registration, invitations, role changes and custom-role edits, deactivation, organisation changes, company profile/settings/logo changes, imports, cross-tenant token attempts, and platform actions, written in the same transaction as the change. Passwords, tokens and salaries are never recorded.

## Scale and load testing

Designed for 50,000+ employees per company: every tenant table's indexes lead with `tenant_id`,
lists are paginated (max 100 per page) with single-query joins (no N+1), search uses a trigram
index, the API is stateless with bounded connection pools, and e-mail is sent after commit, never
inside a transaction.

**No capacity figure is claimed.** Throughput depends on hardware, deployment, traffic mix and data.
Measure against your own environment:

```bash
cd backend
python scripts/loadtest.py --scenario reads --concurrency 20 --duration 30   # paginated tenant queries
python scripts/loadtest.py --scenario auth  --concurrency 10 --duration 30   # login + me + refresh
python scripts/loadtest.py --scenario reports --concurrency 5 --duration 30  # report previews incl. cross-source
python -m app.scripts.seed --loadtest-company 50000                          # separate 50k company (host loadtest.localhost)
```

Reference run only, 24 Oct 2026, Windows laptop, **one** uvicorn process outside Docker, 10,001
employees: `reads` with 10 clients ≈ 68 req/s, p50 139 ms, p95 211 ms; `auth` with 5 clients ≈ 32 req/s,
login p50 339 ms (Argon2 is deliberately expensive), all requests successful.

**50,000 employees (Phase 9, 30 Oct 2026, Docker stack on one laptop):** `reads` with 20 clients ≈ 142 req/s,
p50 130 ms, p95 264 ms; cross-source report previews p95 578 ms; all requests successful. Setup, all
scenarios and what was *not* measured (bulk writes, payroll for 50k, multi-node): [docs/load-test-50k.md](docs/load-test-50k.md).

## Deployment notes

- Serve the SPA and API from the same origin per host (nginx does this) so the refresh cookie works. Point a wildcard DNS record (`*.connecthivecrm.com`) and a wildcard TLS certificate at the load balancer.
- Pass the original `Host` header through unchanged (`proxy_set_header Host $host`). `X-Forwarded-Host` is ignored.
- Set `FORWARDED_ALLOW_IPS` to your load balancer/ingress addresses only.
- Production requires `ENVIRONMENT=production`, a real `JWT_SECRET`, `COOKIE_SECURE=true`, `PUBLIC_URL_SCHEME=https`, `PUBLIC_URL_PORT=`, real `TENANT_BASE_DOMAINS`/`PLATFORM_HOSTS` and `EMAIL_BACKEND=smtp` with a real provider. The app refuses to start otherwise.
- **E-mail delivery:** only Mailpit has been tested. Configure and test a real SMTP provider before relying on verification and reset e-mails.
- Keep secrets in your platform's secret store; never commit `.env` files.

## Known limitations

- **Razorpay not yet verified live.** Phase 12 moved checkout to Razorpay Orders + Checkout with server-side signature and payment verification, order-based webhooks and a test-mode-only guard ([docs/phase12-razorpay-setup.md](docs/phase12-razorpay-setup.md), [payment flow](docs/phase12-payment-flow.md)). All of it is tested with Razorpay's API mocked: no test credentials were available, so no test-mode payment has been made ([docs/phase12-testing-report.md](docs/phase12-testing-report.md)). Off-session renewal charges are not supported (renewal invoices are paid through checkout; unpaid after 3 days → past due).
- **No tax rates ship.** Phase 9 added configurable tax rates, buyer tax profiles, tax snapshots on invoices and invoice PDFs, but GST (or any jurisdiction's) rates and rules must be entered and validated by the operator's tax adviser; nothing is pre-filled.
- Add-on products (Recruitment, Project Management) are assigned by the platform owner, not bought self-service. Storage and API-request limits are stored but not enforced until those modules exist.
- Refunds can be requested from the console (Phase 9) but are marked successful only when the provider's signed webhook confirms them; live provider refunds are unverified (see Razorpay above).
- Row-level security is enabled (Phase 9): the API and worker connect as the restricted `hrms_app` role. Migrations and backups still need the owner role; see [docs/production-readiness.md](docs/production-readiness.md).
- **Custom domains** (Phase 9) verify with a DNS TXT record and re-check daily, but were tested with stubbed DNS only; live DNS and on-demand TLS issuance are unverified. Certificates are the edge proxy's job.
- Migration 0003 cannot be downgraded; back up before upgrading an existing database.
- Registration reveals whether an e-mail address already has an account (rate-limited per IP).
- Refresh-token reuse detection can sign out a browser whose two tabs refresh at the same instant.
- Sign-in throttling is per e-mail (5 min window) and accounts lock after 10 consecutive wrong passwords (30 min), so someone who knows an address can lock it out temporarily; an administrator can unlock it.
- Object storage (S3/MinIO) is implemented and tested against MinIO (Phase 9); the MinIO image used by Compose (`bitnamilegacy/minio`) is for development only — use a managed S3-compatible service in production. Old logo files are kept, not cleaned up.
- Bulk import creates employees with the minimal fields in the template; other employee details are edited afterwards. Invitations are e-mail only (no SMS or SSO).
- **Payroll and time:** no statutory calculation, filing or remittance (no PF/ESI/TDS rules ship); no bank, payment-provider or accounting integration (payment outcomes are recorded manually; no bank payment files); monthly pay only; web clock-in only (no devices or mobile app). Phase 9 added configurable multi-stage approvals and server-generated payslip PDFs. Payroll calculation has not been measured at 50,000 employees. Details in [docs/time-and-payroll.md](docs/time-and-payroll.md#10-limitations-honest-list).
- **Self-service:** Phase 9 added emergency contacts, encrypted bank details, company-defined tax declarations (no tax computation) and versioned policy acknowledgements, plus e-mail digests and browser push. Push was tested against a mock push service only, not a real browser delivery. Details in [docs/self-service.md](docs/self-service.md#10-limitations).
- **Strength plan:** Phase 9 added a Twilio SMS adapter and SAML 2.0 and hardened OIDC (SSRF-safe), all tested against fakes only — no Twilio account or real identity provider was available. E-signature is still simulated only (no provider or sandbox), refused in production. No travel booking, device management, face recognition or offline clock-in. Details in [docs/strength-plan.md](docs/strength-plan.md#6-limitations).
- **Growth plan:** Phase 9 added if/otherwise branching, multi-level approvals, signed SSRF-safe webhooks, SMS steps and cross-source report measures, and a live Docker workflow test. Webhooks were tested against a mock receiver. Requisitions/job postings and portal e-signatures are not implemented; the workflow engine's throughput was not load-tested. Details in [docs/growth-plan.md](docs/growth-plan.md#7-limitations).
- Uploads are scanned with ClamAV (Phase 9, tested live with EICAR); files stay unavailable until clean, and a scanner outage leaves them pending, never "clean".
- Offboarding never revokes access in external systems. "Sent"/"accepted" for e-mail, SMS and push means the provider accepted the message, not that it was delivered.
- The official ConnectHiveCRM logo was not supplied; the existing app icon and a text wordmark are used until it is added. Companies' own uploaded logos appear on their sign-in page and app shell.
- **Phase 11:** performance management (and the dashboard section, reports and review workflow that need it) is not implemented. Integrations were verified with mocked HTTP and the stack's own inbound endpoint only — test each real connection with *Send test*. Inbound webhooks are verified and recorded but trigger no business action yet. AI cost figures are estimates from prices an administrator enters. Load tests ran on one laptop that was ~4× slower than during Phase 9 ([docs/load-test-50k.md](docs/load-test-50k.md)).
- **Phase 10 modules:** Recruitment and Project Management are add-on products (the Enterprise demo company does not include them until granted). AI-assisted resume screening, resource planning, revenue forecasting and AI document processing are still "coming soon". No calendar, e-signature or AI provider is configured or verified: interviews offer an `.ics` file, offer answers are recorded by recruiters, and the assistant shows cited passages instead of generated answers until a provider key is set and the company opts in. Resume parsing is deterministic (PDF/DOCX text only, no OCR); policy retrieval is PostgreSQL full-text search (measured only on a small fixture set). Project members cannot yet be added from the UI (API only), and there is no calendar/timeline project view or public careers page.
- **Phase 9 gap tracking:** the audited list of open requirements and their status is in [docs/phase9-gap-matrix.md](docs/phase9-gap-matrix.md).
