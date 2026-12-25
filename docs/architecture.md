# ConnectHiveCRM — Architecture

System design for the multi-tenant HRMS: how requests are routed to a company, how companies are
isolated, how authentication and permissions work, and the data conventions every module follows.

**Status:** Phase 1 (SaaS foundation) and Phase 2 (plans, subscriptions, billing, entitlements)
implemented. Billing and entitlement policies are documented in [billing.md](billing.md).

---

## 1. Shape of the system

A **modular monolith**: one FastAPI application and one PostgreSQL database, organised into domain
packages. One container image; no microservices until scale or operations justify them.

```mermaid
flowchart LR
  B["Browser at acme.example.com<br/>or admin.example.com"] -- HTTPS --> LB["Load balancer / nginx<br/>wildcard TLS, Host passed through"]
  LB -- "static files" --> SPA[React SPA]
  LB -- "/api" --> API
  subgraph API["FastAPI (stateless replicas)"]
    MW["Middleware: request id, body limit,<br/>security headers"] --> R[Routers /api/v1]
    R --> H["Tenant resolver<br/>Host → apex | platform | tenant"]
    H --> A["Authentication<br/>token ↔ host ↔ membership"]
    A --> P["Authorisation<br/>deny by default"]
    P --> E["Entitlements<br/>plan · state · limits"]
    E --> S["Services: rules, transactions, audit"]
  end
  S --> PG[(PostgreSQL)]
  S --> RD[(Redis: rate limits, cache)]
  S -. "after commit" .-> M["E-mail adapter<br/>SMTP (Mailpit locally)"]
```

Layering: routers call services; services own the transaction and write the audit entry in it;
repositories hold reusable tenant-scoped queries; models import nothing from the layers above.

## 2. Hosts and tenant resolution

Every request is classified by its `Host` header ([app/tenancy/hostnames.py](../backend/app/tenancy/hostnames.py),
[resolver.py](../backend/app/tenancy/resolver.py)):

| Host | Kind | Serves |
|---|---|---|
| `connecthivecrm.com` (a `TENANT_BASE_DOMAINS` entry) | apex | Public site, company registration |
| `admin.connecthivecrm.com` (a `PLATFORM_HOSTS` entry) | platform | Platform-owner console |
| `acme.connecthivecrm.com` | tenant subdomain | That company's app, if `acme...` is a **verified row in `tenant_domains`** |
| `hr.acme.com` | custom domain | Only when `ALLOW_CUSTOM_DOMAINS` is on and the domain is verified (no verification flow yet) |
| anything else | — | `404 unknown_tenant` |

Rules:
- Hostnames are lower-cased and stripped of port and trailing dot; malformed names, IP literals, nested subdomains and reserved names are rejected before any database lookup.
- A subdomain never creates or guesses a tenant. Only registration creates tenants and their domains.
- The host *selects* a tenant; it never *authorises*. Authenticated requests must also hold an active membership in that tenant (§4).
- Behind a proxy the original `Host` must be passed through; `X-Forwarded-Host` is ignored. `X-Forwarded-For/Proto` are trusted only from `FORWARDED_ALLOW_IPS`.
- Locally, `*.localhost` resolves to the loopback address in browsers, so `acme.localhost:5173` works without hosts-file changes.

The SPA asks `GET /auth/host` on load and mounts the matching route tree: public site, console, the
company app, a "company not found" page, or an "account not active" page.

## 3. Multi-tenancy model

Shared database, shared schema, `tenant_id` on every tenant-owned row.

- `TenantScoped` mixin adds a non-null, indexed `tenant_id` FK. Composite indexes and unique constraints lead with `tenant_id`, e.g. `(tenant_id, employee_code)`.
- The tenant for a request comes only from the resolved host plus the caller's membership; request bodies and query strings naming a tenant are ignored (tested).
- Every service query filters on `ctx.tenant_id`; client-supplied references (department, manager, employee) are checked to belong to the same tenant. Records outside scope return 404 so IDs cannot be probed.
- Tenants are deactivated, never deleted, by the platform owner. Deleting a tenant (data retention requests) cascades through its rows; that operation is not exposed yet.
- `tests/test_tenant_isolation.py` and `tests/test_tenancy.py` exercise Company A vs Company B on every endpoint family.

**Row-level security (decided: deferred, not rejected).** PostgreSQL RLS would add a second barrier,
keyed on a per-connection `app.tenant_id`. It needs that setting managed on pooled connections
(set per request, reset on checkin) and an explicit bypass for platform listings, registration,
migrations and the seed. It will be added together with the background workers, when more code paths
touch the database outside request handling. Until then isolation rests on the application layer
and its tests.

## 4. Identity, memberships and roles

```text
users ─┬─< tenant_memberships >── tenants ──< tenant_domains
       │        (role_id, status,     ├── company_profiles (1:1)
       │         employee_id)         └── roles (custom roles, tenant_id set)
       └─< platform_memberships (role_id → platform_owner)
```

- **users** is identity only: e-mail (stored as entered), `normalized_email` (lower-cased, **globally unique**), password hash, name, status, `email_verified_at`. No tenant column.
- **tenant_memberships** grants a user a role in one company (and links their employee record there), with status `invited` → `active` ↔ `deactivated`. One user can belong to several companies (an invitation to an existing address joins that identity); each sign-in is to one company.
- **platform_memberships** grants platform roles. A Platform Owner has no tenant membership by default and therefore no tenant data access.
- **Role scope is enforced by the database.** `roles(id, scope)` is unique; each membership table has a fixed `role_scope` column (check constraint) and a composite FK `(role_id, role_scope) → roles(id, scope)`. A tenant membership cannot reference the Platform Owner role, even through a bug. System roles have `tenant_id IS NULL` (code unique among them); custom roles belong to one company and are always tenant-scoped (check constraint).

Roles ([app/core/permissions.py](../backend/app/core/permissions.py)):

| Role | Scope | Permissions |
|---|---|---|
| Platform Owner | platform | `platform:*` only |
| Company Admin | tenant | every tenant permission (policy: the account owner's role) |
| HR Admin, HR Executive, Payroll Admin, Manager, Finance | tenant | subsets (see [administration.md](administration.md#6-roles-and-permissions)) |
| Employee | tenant | own record, own contact details, read company structure |
| Custom roles | tenant | any subset of tenant permissions, defined per company |

Delegation rule (replaces the earlier fixed grant table): a caller may assign, create or edit a
role only if every permission in it is a tenant permission they hold, may manage only users whose
current role they could assign, and never changes their own role or status. A company always keeps
at least one active Company Admin. Platform roles are never grantable from inside a company;
Platform Owners are created only with `python -m app.scripts.create_platform_owner`.

**Enforcement:** routers depend on `require(*perms)` (tenant) or `require_platform(*perms)`
(console). Both deny when the caller lacks any listed permission, and deny everyone when none is
listed. Row-level visibility (all / reporting line / self) and field-level rules (salary) are
applied in services and repositories. Frontend guards only hide what the API already refuses.

## 5. Authentication

| Item | Design |
|---|---|
| Passwords | Argon2id (`argon2-cffi`), transparent rehash; ≥ 10 chars with upper, lower and digit |
| Sign-in | `POST /auth/login` on a company host requires an active membership in **that** company; on the platform host, an active platform membership. Every credential failure returns the same message. Correct password + unverified e-mail returns `403 email_not_verified` (reveals nothing new) |
| Access token | HS256 JWT, 15 min, memory only. Claims: `sub` (user), `mid` (membership), `tid` (tenant or null), `scp` (`tenant`/`platform`). Each request re-reads the membership, user and tenant; a `tid` that differs from the host's tenant is rejected and audited (`auth.cross_tenant_rejected`) |
| Refresh token | 384-bit random, SHA-256 stored, 7 days, rotated on use with family reuse detection. Stored with its `tenant_id`; it only refreshes on the same company host (or the console for platform sessions). Cookie is `HttpOnly`, `SameSite=Strict`, host-only, `Path=/api/v1/auth`, `Secure` in production |
| CSRF | Cookie endpoints require `X-Requested-With`; other endpoints use the bearer header |
| Password reset | `forgot-password` always answers generically; a 256-bit token (hash stored) valid 30 min, single use via an atomic `UPDATE … WHERE used_at IS NULL AND expires_at > now() RETURNING`; issuing a new one retires older ones. Reset revokes all sessions and e-mails a notice. Only users with a membership on the requesting host receive a link |
| E-mail verification | Same token mechanics, 24 h. Required before sign-in when `REQUIRE_EMAIL_VERIFICATION` (default on). Completing a password reset also verifies the address |
| Rate limits | Failed logins per e-mail and per IP; forgot-password and resend per IP (429) and per address (silent); registration per IP |
| Deactivation | User, membership or tenant deactivation takes effect on the next request; refresh tokens are revoked |

## 6. Company registration

`POST /auth/register-company` (no role field exists in the request):

1. Validate company (name, subdomain, business e-mail, ISO country, IANA time zone) and admin (name, e-mail, password + confirmation).
2. Normalise the subdomain: 3–40 chars, lower-case letters/digits/single hyphens, no punycode, not reserved (built-in list + `RESERVED_SUBDOMAINS`). Full URLs and dotted names are rejected, not cleaned up.
3. Friendly pre-checks for taken subdomain/e-mail, then **one transaction** creates `tenants`, `tenant_domains` (`<slug>.<primary base domain>`, primary, verified), `company_profiles`, `users` (unverified), `tenant_memberships` (Company Admin), the verification token and an audit entry.
4. Unique constraints on `tenants.slug`, `tenant_domains.hostname` and `users.normalized_email` decide races; the losing request gets 409 with the field to fix. Any other failure rolls everything back (tested).
5. The verification e-mail is sent after commit.

## 7. Platform console

`/platform/*` is served only on platform hosts to platform memberships. It lists and searches
companies (one query with user counts and primary hostname joined in), shows configuration and
counts, never people, and activates/deactivates companies. Every change is audited as a platform
event (`tenant_id` NULL, `resource_id` = the company) with the reason given.

## 8. Data conventions

| Concern | Convention |
|---|---|
| Identifiers | UUID v4 for every externally exposed record; BIGINT identity for append-only logs |
| Tenant | `tenant_id` on tenant rows; NULL `tenant_id` in `audit_logs` means a platform event |
| Timestamps | `timestamptz` in UTC; `created_at`/`updated_at` set by the database |
| Company time zone | `company_profiles.timezone` (IANA; mirrored to `tenants`). The UI renders timestamps in it |
| Money | `NUMERIC(14,2)` plus ISO 4217 currency; never floats |
| Status values | Lower-snake strings with CHECK constraints |
| Soft delete | Tenants, users, memberships are deactivated (status), employees archived (`archived_at`) |
| Concurrency | Optimistic `version` on editable records; row locks in balance-changing updates; uniqueness by constraints |
| Secrets in data | Passwords, tokens and salaries never appear in audit metadata (`REDACTED_FIELDS`) |
| Constraint names | Deterministic naming convention (`pk_`, `fk_`, `uq_`, `ix_`, `ck_`) |
| Migrations | Each revision embeds a frozen copy of the RBAC catalogue it needs, so migrations replay identically on a fresh database after the code moves on. CI runs `alembic upgrade head` and `alembic check` |

## 9. Schema

```mermaid
erDiagram
  tenants ||--o{ tenant_domains : "resolves from"
  tenants ||--|| company_profiles : has
  tenants ||--o{ tenant_memberships : grants
  users ||--o{ tenant_memberships : holds
  users ||--o| platform_memberships : holds
  roles ||--o{ tenant_memberships : "role (tenant scope)"
  roles ||--o{ platform_memberships : "role (platform scope)"
  roles ||--o{ role_permissions : ""
  permissions ||--o{ role_permissions : ""
  users ||--o{ refresh_tokens : sessions
  tenants |o--o{ refresh_tokens : "bound to"
  users ||--o{ password_reset_tokens : ""
  users ||--o{ email_verification_tokens : ""
  tenants ||--o{ employees : employs
  tenant_memberships }o--o| employees : "login for"
  tenants |o--o{ audit_logs : records

  tenants { uuid id PK
    string name
    string slug UK
    string status
    string country
    string timezone }
  tenant_domains { uuid id PK
    uuid tenant_id FK
    string hostname UK
    bool is_primary "one per tenant"
    bool is_verified }
  company_profiles { uuid id PK
    uuid tenant_id FK "UK"
    string display_name
    string legal_name
    string business_email
    string country
    string timezone
    string default_currency
    smallint fiscal_year_start_month
    smallint_array work_week }
  users { uuid id PK
    string email
    string normalized_email UK
    string password_hash
    string full_name
    string status
    timestamptz email_verified_at
    timestamptz last_login_at }
  tenant_memberships { uuid id PK
    uuid tenant_id FK
    uuid user_id FK
    int role_id FK
    string role_scope "= tenant"
    uuid employee_id FK
    string status "invited|active|deactivated"
    timestamptz activated_at }
  platform_memberships { uuid id PK
    uuid user_id FK "UK"
    int role_id FK
    string role_scope "= platform"
    string status }
  password_reset_tokens { uuid id PK
    uuid user_id FK
    string token_hash UK
    timestamptz expires_at
    timestamptz used_at }
  audit_logs { bigint id PK
    uuid tenant_id FK "null = platform"
    uuid actor_user_id FK
    string action
    string resource_type
    string resource_id
    jsonb metadata }
```

`email_verification_tokens` mirrors `password_reset_tokens`. `employees` and `designations` are
tenant-scoped HR tables from the Foundation work; Phase 3 tables (`locations`, hierarchical
`departments`, `teams`, `team_memberships`, `employee_org_assignments`, `company_settings`,
`stored_files`, `user_invitations`, `user_imports`, `user_import_rows`, `tenant_sequences`) are
described in [administration.md](administration.md).

Migrations: `0001` initial schema; `0002` Manager/Finance roles and company settings; `0003` SaaS
tenancy — renames organisations → tenants (data preserved), adds domains, profiles, memberships,
platform roles and account tokens, and moves each existing login into a membership. `0003` is
irreversible (users can now span companies); back up before upgrading. `0004` billing (below).
`0005` company administration: locations replace branches (same ids), department hierarchy, teams,
assignment history, settings, stored files, invitations, imports, custom roles (memberships switch
to role ids), membership status `deactivated`, finer `org:*`/`users:*`/`roles:*` permissions.

## 10. Subscriptions and entitlements (Phase 2)

Summary; the full policy is in [billing.md](billing.md).

- `app/billing/` holds the feature registry, the subscription state machine, the entitlement engine,
  usage limits, plan/subscription/billing services, webhook processing, background jobs and the
  payment-provider interface (development simulator only).
- Every tenant has one subscription with items (base plan + add-ons) pointing at **plan versions**,
  so agreed prices survive catalogue changes. Lifecycle changes go through one transition table and
  are recorded in `subscription_events` and the audit log.
- Tenant APIs add `require_feature(key, write=...)` to their permission checks. The decision order is
  tenant active → subscription state → plan/override → implemented → role; denials are
  `403 entitlement_denied` with a stable reason code.
- The employee limit uses a per-tenant counter changed atomically in the insert's transaction
  (`UPDATE … WHERE quantity < limit`), reconciled by the billing job.
- Webhooks are verified, stored once per provider event id and processed idempotently; payments only
  move forward. External calls never run inside database transactions.
- Migration `0004` adds the tables, seeds the example catalogue, and moves existing companies to the
  unlisted Enterprise plan with manual billing.

## 11. Assumptions and decisions

| Topic | Decision |
|---|---|
| E-mail uniqueness | Global (normalised). One person = one account, possibly in several companies later |
| Roles | Phase 1's Platform Owner / Company Admin / Employee, plus the Foundation HR roles kept as additional tenant roles |
| E-mail verification | Required before sign-in by default; configurable |
| Registration conflicts | Reveal "e-mail already registered" / "subdomain taken" so the form can be fixed; rate-limited per IP |
| Domain name | Configurable (`TENANT_BASE_DOMAINS`, `PLATFORM_HOSTS`); nothing is hard-coded to a production domain |
| Default jurisdiction | Chosen at registration (country, time zone); currency defaults to INR and is editable |
| E-mail provider | Only an adapter, a console backend and SMTP (tested with Mailpit). No real provider is claimed |
| Capacity | No figure claimed; load-test scripts and a dated reference run are in the README |
| Payments | Provider interface plus a labelled development simulator; no real provider until an adapter is written and tested |
| Example prices | Illustrative INR prices seeded for the example catalogue; platform owners set real ones |
| Upgrades / downgrades | Upgrades immediate after payment with pro-rata credit; downgrades at period end |
| Lapsed subscriptions | Grace, cancelled and expired are read-only (data kept and visible); suspended blocks feature APIs |

## 12. Company administration (Phase 3)

Summary; the full policy is in [administration.md](administration.md).

- Company profile (contact, address, logo via a storage adapter with signature-checked raster
  images), typed company settings, departments with hierarchy and cycle checks, locations with one
  primary, teams with history-preserving memberships, reporting lines loaded level by level, and an
  effective-dated history of each employee's department, location and manager.
- Users join by **invitation** (hashed, single-use, expiring tokens bound to the company host). A
  pending invitation holds a plan seat, so acceptance never exceeds limits. Accounts can be
  deactivated, reactivated and unlocked (per-account lockout after repeated wrong passwords).
- **Custom roles** per company under the delegation rule above, so no administrator can grant
  more than they hold.
- **Bulk CSV import**: parsed and validated up front (preview, plan headroom), then processed by
  the background worker in batches with one savepoint per row through the same services as the
  UI; error reports are formula-injection safe.
- A general **worker** (`app.scripts.worker`) runs imports, invitation expiry and the billing pass.

## 13. Foundation HR modules (Phase 4)

Summary; the full policy is in [hr-modules.md](hr-modules.md).

- The Phase 1 `employees` table stays the single employee profile (extended with display name,
  work phone, preferred language, photo and created/updated by); account status (membership) and
  employment status (employee) remain separate.
- Documents use the storage adapter with content-signature checks and HMAC-signed, short-lived,
  host-bound download links served by the API; a scanner adapter reports "not scanned" until one is
  configured.
- Onboarding and offboarding share one checklist service; overdue is computed in the company time
  zone; offboarding finalisation is explicit and only deactivates the account on request.
- Notifications are rows per recipient created inside business transactions (deduplicated
  reminders from the worker); announcements are filtered by audience at read time instead of fanned
  out.
- Reports are SQL aggregates; CSV exports are streamed and never stored.
- Migration `0006` adds the tables, an audit expression index for employee activity, the permissions
  and the Foundation feature catalogue changes.

## 14. Time, leave, payroll and expenses (Phase 5)

Summary; the full rules are in [time-and-payroll.md](time-and-payroll.md).

- New modules: `models/{time,leave,payroll,expense}.py`, services `schedule_service` (schedule
  resolution with a batch `Resolver`), `attendance_service`, `leave_service`, `overtime_service`,
  `payroll_engine` (pure `Decimal` calculation, no I/O), `payroll_service`, `expense_service`, and
  `approval_service` (reach rules, self-approval refusal, advisory locks, insert-only
  `approval_records`).
- Raw data is append-only (punches, leave ledger, approval records); derived data (daily summaries) is
  recalculable; rules are effective-dated versions (attendance and leave policies, salary
  configurations).
- Concurrency: per-subject advisory locks (`pg_advisory_xact_lock`) plus `FOR UPDATE` re-reads for
  punches, approvals and payroll; partial unique indexes for one pending correction per day, one
  active overtime claim per day, one live payroll run per period and idempotent ledger periods.
- Payroll reproducibility: input snapshot and SHA-256 hash per item; an SQL inputs fingerprint taken
  when calculation starts is compared at approval (clock-independent).
- Statutory handling: never calculated; approval requires an audited per-period external declaration.
- Worker: resumable batched payroll calculation; once-per-company-and-day attendance finalisation and
  leave jobs claimed atomically in `tenant_sequences`.
- Migration `0007` adds 28 tables, the Phase 5 permissions and role mappings, and the feature catalogue
  changes (two new features; four placeholders now implemented; tax management stays unimplemented).

## 15. Employee self-service and experience (Phase 6)

Summary; the full rules are in [self-service.md](self-service.md).

- `ess_service` builds the employee dashboard from each module's source of truth in one bounded
  request and reports unavailable sections with a reason; the self-service profile reuses the
  employee update path (optimistic locking, audit) and hides compensation.
- Profile corrections (`profile_correction_requests`) apply on approval through the same
  validation as HR edits; reviewers cannot review their own record.
- Notification preferences (`notification_preferences`) are applied inside `notify`; e-mail copies
  are queued on the notification row and sent by the worker with `SKIP LOCKED`, storing only what
  the adapter reported.
- Polls: anonymous polls store counts on `poll_options` and a participation row only; named polls
  also store `poll_responses`. Recognition posts have an insert-only moderation table.
- Checklist tasks gained `employee_visible`; leave policies an attachment rule and leave requests an
  attachment (private storage, content-checked).
- Frontend: lazy-loaded self-service pages, a mobile bottom tab bar, PWA manifest and a service
  worker that never intercepts `/api/`.
- Migration `0008` adds 11 tables and 7 columns, the Phase 6 permissions and four features.

## 16. Strength plan (Phase 7)

Summary; the full rules are in [strength-plan.md](strength-plan.md).

- New models in `models/strength.py` (templates and versions, travel, assets and asset events,
  surveys, saved reports and runs, reminder rules), `models/integrations.py` (e-signature
  configuration, requests, recipients, events, webhook events; SSO configuration, login states,
  linked identities; tenant sign-in settings; OTP challenges) and `models/verification.py`
  (clock-in check policy, geofences, consents, exemptions, per-punch verification records).
  `users` gained a verified mobile number; checklist records a template version; tasks a category,
  document category and unique source key; notifications e-mail retry columns; approval records
  accept travel requests.
- Credentials are encrypted with `core/secrets.py`. Phase 20: AES-256-GCM with versioned keys (`ench1:<key id>:…`), and the older Fernet values (key id `legacy`) stay readable; rotation is in `encryption_rotation_service` (see `infra/env/README.md`).
- Integrations sit behind adapters: `integrations/oidc.py` (httpx, replaceable transport for
  tests), `integrations/sms.py` (none/console), `integrations/esignature.py` (simulated only).
- Concurrency: one asset holder (row lock + partial unique index), one survey answer per invitation
  (row lock), idempotent template generation and asset return tasks (unique source keys),
  once-per-slot reminders and scheduled report runs (dedupe keys / unique index), webhook events
  processed once (unique event id).
- Worker additions: rule reminders, scheduled reports and report generation, report-file expiry,
  survey answer retention, clock-in photo/coordinate retention, SSO login-state clean-up, e-mail
  retries.
- Frontend: Strength pages are code-split; profiles gained Timeline and Assets tabs; checklists a
  template picker and insights; clock-in a consent/photo/location dialog when a company uses checks;
  sign-in shows SSO and mobile-code options only when the company offers them.
- Migration `0009` adds 32 tables and 12 columns, the Phase 7 permissions and thirteen features, and
  marks the existing geofencing and people-analytics features implemented.

## 17. Growth plan (Phase 8)

Summary; the full rules are in [growth-plan.md](growth-plan.md).

- New models in `models/growth.py`: the event outbox (`domain_events`), workflows, versions,
  executions, step records and approval tasks; custom reports; headcount scenarios, planned
  positions, position fills, expected departures and scenario versions; pre-boarding records, tasks
  and portal invitations. Onboarding templates gained the `preboarding` kind; approval records
  accept headcount scenarios.
- Events are written by the services that perform the change (`workflow_service.publish_event` /
  `emit`) in the same transaction, only when an active workflow listens. The catalog of triggers,
  fields, operators and actions is code (`services/workflow_catalog.py`).
- Concurrency and idempotency: runs unique per (workflow, event); runs and events claimed with
  `SKIP LOCKED`; step effects keyed by run and step (notification dedupe keys, unique task source
  keys, unique approval per step); per-company running cap; scenario and record changes under row
  locks; one open pre-boarding record per personal e-mail and one active invitation per record
  (partial unique indexes).
- The report builder compiles catalog identifiers to SQLAlchemy (`services/report_builder_service.py`)
  and reuses the report library's queued runs for exports (`report_key = "custom:<id>"`).
- The candidate portal (`/api/v1/preboarding-portal`) authenticates with its own token type
  (`typ=preboarding`), which `decode_access_token` refuses; every request re-checks the invitation.
- Worker additions: event dispatch and workflow runs on every 5-second poll; date-based workflow
  events, approval expiry and pre-boarding reminders on the periodic pass.
- Frontend: Growth pages are code-split (`features/growth`); the portal is a public route on the
  company host; chart colours are fixed categorical tokens (`--color-series-1` to `-6`) validated
  for colour-vision deficiency, and every chart has a table view.
- Migration `0010` adds 15 tables, the Phase 8 permissions and three features, and marks workflow
  automation implemented.
