# Production readiness (Phase 9)

Operational and security notes for the Phase 9 work. The requirement-by-requirement status lives
in [phase9-gap-matrix.md](phase9-gap-matrix.md).

## 1. PostgreSQL row-level security

Tenant isolation now has two independent layers:

1. **Application layer** (unchanged): every query filters on the tenant resolved from the host.
2. **Database layer**: PostgreSQL row-level security (RLS) policies on every tenant-owned table,
   enforced for the application role.

### Roles

| Role | Used by | Privileges |
|---|---|---|
| `hrms` (owner, `DATABASE_URL`) | migrations (`alembic upgrade`), `app.scripts.db_roles`, backups | owns the schema; superuser in the dev stack. **Never used by the API or workers.** |
| `hrms_app` (`APP_DATABASE_URL`) | API, workers, scripts | `SELECT/INSERT/UPDATE/DELETE` on tables, sequences; no DDL, no `alembic_version`; `NOSUPERUSER NOBYPASSRLS`, not the owner → RLS applies |

Migration `0011` creates `hrms_app` (NOLOGIN) and its grants (plus default privileges for future
tables). `python -m app.scripts.db_roles` (run by the compose `migrate` service after Alembic)
enables login with `APP_DB_PASSWORD`; re-running it rotates the password. In production the
configuration refuses to start when `APP_DATABASE_URL` is missing or equal to `DATABASE_URL`.

### Tenant context

`app/db/rls.py` keeps a scope on each SQLAlchemy session and applies it with
`set_config('app.scope' / 'app.tenant_id', …, true)` at the start of **every** transaction (and
immediately when it changes). `true` = transaction-local: the values vanish at commit/rollback, so
a pooled connection never carries one request's tenant into the next (tested with a one-connection
pool). Scopes:

| Scope | Set by | Sees |
|---|---|---|
| `tenant` | host resolution for a company host | that company's rows only |
| `platform` | host resolution for the platform console | tenant catalogue and billing tables (subscriptions, invoices, payments, usage, overrides, domains, company profiles); only platform rows of `audit_logs` / `refresh_tokens`; **no employee data** |
| `system` | workers, company registration, logout, provider webhooks | all rows (application filters still apply) |
| *(none)* | anything else | **no tenant rows** (fail closed) |

Narrow, named elevations (`rls.elevated(db, reason)`) exist for: revoking a user's sessions in all
companies (password reset/change), platform aggregate user counts. Worker items that belong to one
company run in `rls.tenant_scope(...)` (workflow runs, report generation, file scans).

### Policies and exceptions (migration `0011`)

- `rls_tenant` on all 119 tenant-owned tables: `scope = 'system' OR tenant_id = app.tenant_id`
  (+ platform clauses above), for reads and writes (`WITH CHECK`), so a row cannot be inserted
  into, or moved to, another company.
- Children without `tenant_id` (`invoice_lines`, `subscription_items`, `poll_options`): visible only
  when the parent row is visible.
- `roles`: built-in roles (`tenant_id IS NULL`) readable everywhere.
- `tenant_domains`: readable everywhere (host routing happens before a tenant is known; hostnames
  are public); writes tenant/system-scoped.
- `audit_logs`: rows without a tenant (account/platform events) may be inserted from any scope
  but read only by the platform scope.
- Global tables (`tenants`, `users`, plans, features, permissions, token tables, webhook events)
  hold no company data and have no policy.

Guard tests (`tests/test_rls.py`) fail if a table with `tenant_id` lacks RLS or a new route runs
without host resolution without being reviewed. The whole backend test suite runs as `hrms_app`.

### Rollout and rollback

1. Back up the database.
2. `alembic upgrade head` (owner) → `python -m app.scripts.db_roles` with `APP_DB_PASSWORD`.
3. Deploy with `APP_DATABASE_URL` pointing at `hrms_app`.
4. Rollback: point `APP_DATABASE_URL` back to the owner (RLS is bypassed by the owner) and, if
   needed, `alembic downgrade 0010` (drops policies and grants, keeps the role).

## 2. Shared object storage

`STORAGE_BACKEND=s3` stores files in an S3-compatible bucket (AWS S3; MinIO in the dev stack).
Objects are private; keys are server-generated `<tenant>/<purpose>/<uuid>.<ext>`; metadata stays
in `stored_files`. Downloads stream through the API after authorisation; presigned URLs
(`STORAGE_S3_PUBLIC_ENDPOINT`, `STORAGE_SIGNED_URL_SECONDS`) are only issued when an endpoint
reachable by browsers is configured. Uploads use multipart streaming (`put_stream`).

| Variable | Meaning |
|---|---|
| `STORAGE_BACKEND` | `local` (development / single node only; refused in production) or `s3` |
| `STORAGE_S3_BUCKET`, `STORAGE_S3_REGION` | bucket (must block public access) |
| `STORAGE_S3_ENDPOINT` | internal endpoint (empty = AWS) |
| `STORAGE_S3_ACCESS_KEY`, `STORAGE_S3_SECRET_KEY` | credentials from the secret store; prefer an IAM role/policy limited to the bucket |
| `STORAGE_S3_PUBLIC_ENDPOINT` | optional, for presigned downloads |
| `STORAGE_LOCAL_FALLBACK` | read not-yet-migrated files from `STORAGE_LOCAL_ROOT` |

**Dev stack:** `minio` service, image `bitnamilegacy/minio:2025.4.22` (the MinIO project no longer
publishes community images; this frozen image is unpatched — development and tests only), ports
bound to `127.0.0.1` only, data in the `miniodata` volume, bucket `hrms-files` created at start.

### Moving existing files

`python -m app.scripts.migrate_storage` (owner of nothing; runs as `hrms_app` in system scope):
checks each local file against its recorded SHA-256 (mismatch → `failed`, never uploaded),
uploads, reads back and verifies, records the outcome in `storage_migrations`. Safe to repeat.
Originals are deleted only with `--delete-verified-sources` for files verified at least
`--older-than-days` (default 7) ago, after verifying the object again. Until then, rollback is
`STORAGE_BACKEND=local`.

## 3. Malware scanning

`DOCUMENT_SCANNER=clamav` scans every user upload through clamd (`CLAMAV_HOST`, `CLAMAV_PORT`).

- Infected uploads are refused (`file_infected`) and logged/audited (`security.upload_rejected`,
  signature name only).
- Scanner unavailable → the file is stored as `pending_scan` and **blocked**; the worker retries
  with backoff and marks it `scan_failed` after `SCAN_MAX_ATTEMPTS`. Nothing is ever labelled clean
  without a scan.
- Files existing before scanning become `pending_scan` (migration `0013`) and are scanned by the
  worker; a file found infected later is `quarantined` (kept for investigation, never served,
  audited `security.file_quarantined`).
- Blocked files cannot be downloaded, sent for e-signature or imported; a CSV import is refused
  outright while the scanner is down (it is parsed immediately).
- Server-generated report exports are `not_required`.
- `DOCUMENT_SCANNER=none` (refused in production) labels files "not scanned".

**Dev stack:** `clamav` service (`clamav/clamav:1.4`), first start downloads signatures (several
minutes), signatures persist in the `clamavdata` volume, port bound to `127.0.0.1`.

## 4. Payments: Razorpay, refunds, tax and invoices

### Razorpay (`BILLING_PROVIDER=razorpay`)

Built from Razorpay's documentation (2026-10). **Not verified against a live Razorpay sandbox: no
test credentials were available.** Automated tests use documented payload shapes and a mock HTTP
transport; they prove our signature checks, mapping, idempotency and state rules only.

| Variable | Meaning |
|---|---|
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` | API keys (test keys `rzp_test_…` for the sandbox) — secret store only |
| `RAZORPAY_WEBHOOK_SECRET` | secret configured on the webhook in the Razorpay dashboard |

Setup: in the Razorpay dashboard add a webhook to `https://<api host>/api/v1/webhooks/billing/razorpay`
with the secret, for `payment_link.paid`, `payment_link.expired`, `payment_link.cancelled`,
`payment.failed`, `refund.processed`, `refund.failed`.

- Checkout = hosted **Payment Link** (`reference_id` = our payment reference); no card data or
  provider script reaches the application. Returning to the callback URL changes nothing.
- Webhooks: HMAC-SHA256 of the raw body (`X-Razorpay-Signature`), deduplicated by
  `x-razorpay-event-id`; amount and currency must match the payment; settled payments never move
  backwards.
- Reconciliation: payment links are looked up by `reference_id`.
- Not supported: automatic renewal charges (needs recurring payments/mandates). Renewal invoices
  stay open, normal dunning applies, and the job records `renewal_charge_unavailable`.
- The `mock` simulator stays for development only and is refused in production.

### Refunds

`POST /api/v1/platform/payments/{id}/refunds` (platform role with subscription management):
explicit `confirm: true`, a reason, and an `Idempotency-Key` header (a retry returns the same
refund). Partial refunds are allowed up to the refundable balance. The refund is `pending` until
the provider's verified webhook reports `succeeded` or `failed`; a provider error marks it
`failed` immediately. Payments become `refunded` when fully refunded.

### Tax

The product ships **without tax rates**. The platform owner adds effective-dated components
(`POST /api/v1/platform/tax-rates`, approval note required; rates are ended, never edited) for
the seller's country, each applying to `same_region`, `other_region`, `cross_border` or `any`
supply (e.g. GST: CGST+SGST within a state, IGST across states). Seller identity:
`BILLING_SELLER_NAME`, `BILLING_SELLER_ADDRESS`, `BILLING_SELLER_COUNTRY`, `BILLING_SELLER_REGION`,
`BILLING_SELLER_TAX_ID`. Companies record their legal name, tax id, country and region in their
billing tax profile. Without rules, the legacy flat `BILLING_TAX_RATE_BP` (default 0) applies and
the invoice says so. **Rules must be validated by qualified tax personnel before production use.**

### Invoices

Each invoice freezes its tax components, seller and customer details and a tax note when issued;
PDFs (`/company/subscription/invoices/{id}/pdf`, `/platform/invoices/{id}/pdf`) are rendered from
those frozen values, so later price, rate or profile changes never alter an issued invoice.

## 5. Notifications: e-mail summaries and SMS

### E-mail summaries (digests)

People choose *Off* (default), *Daily* or *Weekly (Mondays)* under Notification preferences. The
worker sends at most one summary per person per period (unique `period_key`, company time zone,
after 07:00). The e-mail holds counts per group and a link only — never titles, names or amounts —
and a generic subject. `accepted` means the mail server accepted it, not that it was delivered. A
failed send is recorded (`notification_digest_runs.status = failed`) and those notifications are
counted again in the next summary.

### SMS (`SMS_BACKEND=twilio`)

Used for mobile one-time codes. Set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, and
`TWILIO_MESSAGING_SERVICE_SID` (preferred) or `TWILIO_FROM_NUMBER`. Set
`TWILIO_STATUS_CALLBACK_URL` to the exact public URL of `/api/v1/webhooks/sms/twilio`: Twilio signs
callbacks over that URL, and requests with a missing or wrong `X-Twilio-Signature` get 403.
Twilio's `accepted`/`sent` are stored as such; only `delivered` is recorded as delivered.

**Verification status:** the adapter is tested against a mock HTTP API and an independent
computation of Twilio's signature algorithm. No Twilio account was available, so live sending and
live callbacks are **not verified**. Before production, send a code to a test number and confirm the
callback updates `otp_challenges.delivery_status`.

### Push notifications (Web Push)

Off unless `WEBPUSH_VAPID_PUBLIC_KEY` and `WEBPUSH_VAPID_PRIVATE_KEY` are set (generate once with
`python -m app.scripts.vapid_keys`; rotating the pair invalidates every browser subscription) and
`WEBPUSH_SUBJECT` is a `mailto:` or `https://` contact. People turn push on per device under
Notification preferences; at most 10 devices per person.

- **Privacy:** every push says only "You have a new notification." and opens `/notifications`.
  Titles can name people, amounts or decisions and would show on a lock screen, so they are never
  sent. Payloads are encrypted for the browser (aes128gcm).
- **SSRF:** the server POSTs to the endpoint the browser supplies, so only HTTPS endpoints on the
  known push services are accepted (`fcm.googleapis.com`, `updates.push.services.mozilla.com`,
  `web.push.apple.com`, `*.notify.windows.com`); no IP addresses, other ports or credentials in the
  URL, redirects are not followed and proxy environment variables are ignored. Allow outbound HTTPS
  to those hosts from the worker.
- **Outcomes:** `notifications.push_status` is `accepted` when at least one push service took the
  message (not proof it was displayed), retried up to `EMAIL_MAX_ATTEMPTS`, then `failed`. A 404/410
  answer deletes the dead subscription. Notifications already read in the app are not pushed.
- **Verification status:** tested against a mock push service; the payload is decrypted with a real
  browser-style key pair in the tests. A real browser receiving a push from FCM/Mozilla/Apple was
  **not verified** in this environment (the service worker registers only in production builds).

## 6. Single sign-on and outbound calls to customer URLs

### Outbound HTTP to customer-configured URLs (`app/integrations/safe_http.py`)

Identity-provider URLs (and, later, workflow webhooks) are typed by company administrators, so the
server never fetches them with a plain HTTP client. Every call: `https` only, ports 443/8443, no
credentials in the URL; the host is resolved by us and refused if **any** address is private,
loopback, link-local (including `169.254.169.254`), carrier-grade NAT, multicast or reserved
(IPv4, IPv6 and IPv4-mapped); the connection goes to the address that was checked while TLS still
verifies the hostname (no DNS rebinding); redirects are never followed; proxy environment variables
are ignored. `OUTBOUND_ALLOW_PRIVATE_NETWORKS=true` relaxes this for a local test IdP in
development and is refused in production. Network egress filtering at the firewall is still
recommended as a second layer.

### OpenID Connect

As before (PKCE, nonce, single-use state, asymmetric algorithms only, issuer/audience/azp/expiry
checks), plus: the issuer and every discovered endpoint must pass the checks above; a discovery
document pointing at an internal address fails the test sign-in with `discovery_unsafe_endpoint`.

### SAML 2.0 (python3-saml + xmlsec)

Choose *SAML 2.0* under Sign-in security. Give the IdP our **entity ID** and **ACS URL** (or the
metadata at `/api/v1/auth/sso/saml/metadata` on the company address), then paste the IdP entity ID,
its HTTP-Redirect sign-in URL (https) and its signing certificate. The certificate's SHA-256
fingerprint and expiry are shown; an expired certificate is refused.

- Assertions must be **signed** (SHA-256 or stronger; SHA-1 rejected). Audience, recipient,
  destination, `NotBefore`/`NotOnOrAfter` and `InResponseTo` are checked by the library.
- Only **SP-initiated** sign-in: the response must answer an AuthnRequest we issued and whose
  single-use state is still open, so IdP-initiated and replayed responses are refused.
- The ACS is a cross-site POST, so it does not set the session cookie. It returns a small page
  that moves the browser to `/api/v1/auth/sso/saml/finish?handoff=…` on the company address; the
  handoff code is single use, valid 60 seconds and bound to the company.
- SAML has no "e-mail verified" claim, so members are never linked by e-mail: they link while
  signed in (Account page). SSO never creates users.
- We do not sign AuthnRequests or accept encrypted assertions (no SP private key is stored).

**Verification status:** OIDC and SAML are tested against fake identity providers (SAML responses
are signed with real XML signatures in the tests). No real IdP (Okta, Entra ID, Google, Keycloak)
was available, so live interoperability is **not verified**. Run a test sign-in against your IdP
before turning SSO on (the product requires it).

### E-signature

Still simulated only (refused in production). No provider was chosen and no sandbox credentials
were available, so no real e-signature adapter was built in Phase 9.

## 7. Custom domains

Set `ALLOW_CUSTOM_DOMAINS=true` and `CUSTOM_DOMAIN_CNAME_TARGET` (the hostname of your edge proxy or
load balancer). Company admins (*Company settings → Domains*, permission `org:settings:manage`):

1. Add `hr.example.com`. The claim is **pending** and does not route.
2. Publish `TXT _chcrm-challenge.hr.example.com` = `chcrm-domain-verification=<token>` (shown in
   the app) and a CNAME from `hr.example.com` to the target, then press **Verify**. The server looks
   the TXT record up itself; only a matching record marks the domain verified, and only verified
   domains are routed by the host resolver.
3. A verified domain can be made the **primary** address (e-mailed links use it).

Rules: one company per hostname (a second claim gets the same "in use or waiting" answer whoever
holds it); platform base domains, console hosts, IP addresses and internal names (`.local`,
`.internal`, `.test`, …) are refused; at most 5 custom domains per company; manual checks at most
every 30 seconds. Unverified claims are released after **7 days**. Verified domains are re-checked
daily; after **3 failed checks in a row** the domain stops routing and the platform subdomain becomes
primary again (audited as `domain.verification_lost`).

**TLS.** Certificates for custom domains are issued by the edge proxy, not the application. With
Caddy on-demand TLS, point `on_demand_tls { ask http://backend:8000/api/v1/tls/ask }` at the API: it
answers 200 only for verified company hosts (and platform subdomains), so certificates are never
requested for arbitrary names. Keep `/api/v1/tls/ask` reachable from the proxy only.

**Verification status:** DNS answers are stubbed in tests; routing is exercised through the real
host resolver. No real domain was available, so live DNS lookups and certificate issuance are
**not verified**.

## 8. Workflow additions

- **If / otherwise** (`branch`): conditions use only the trigger's fields and operators (same
  allowlist as workflow conditions), matched with *all* or *any*. When they do not hold, the run
  continues at a later step; a **Continue at** (`goto`) step ends a "then" block. Jumps can only go
  forward, so a workflow always ends (at most 20 steps). Skipped steps appear as *skipped* in the run.
- **Multi-level approvals**: add approval steps one after another (e.g. manager → HR role → named
  admin). Each level is created only when the previous one is approved; the employee the run is about
  can never approve; rejection or expiry stops the run. The validator warns when two consecutive
  levels have the same approver.
- **Webhooks**: generate the workflow's signing secret (shown once, stored encrypted), then add a
  *Call a webhook* step with an `https` URL. Requests are sent through the SSRF-safe client (§6).
  Headers: `X-CHCRM-Delivery` (stable per run and step — de-duplicate on it), `X-CHCRM-Timestamp`,
  `X-CHCRM-Signature: v1=<hex HMAC-SHA256(secret, timestamp + "." + body)>`. The body holds IDs only
  (event, workflow, run, employee ID, department/location/employment type) — no names or e-mails.
  2xx = delivered; 408/429/5xx and network errors are retried with backoff (up to
  `WORKFLOW_MAX_ATTEMPTS`); redirects and other 4xx fail the step. Receivers should reject requests
  whose timestamp is more than 5 minutes old.
- **SMS**: *Send an SMS* texts recipients with a **verified** mobile number through the configured
  SMS provider (≤160 characters). Without a provider the step fails with a clear message. A provider's
  "accepted" is not proof of delivery.

## 9. Cross-source reports

The Employees data source offers *related measures* (current calendar year, company time zone):
approved leave days, days present, days absent, approved expense claims, assets currently held and
travel requests. Each is a fixed correlated subquery in code with its own company filter; a viewer
needs that module's permission (e.g. `expenses:read:all`) and plan feature, otherwise the measure is
shown as unavailable and refused if requested. Measures can be columns, filters and totals. There is
still no SQL, join or table chosen by users.

## 10. Employee personal records

- **Emergency contacts** — the employee and HR (`employees:update`) edit; `employees:read:all`
  reads; managers do not see them. At most five, exactly one primary.
- **Bank details** — account numbers are encrypted with `SECRETS_ENCRYPTION_KEY` (rotating the key
  makes stored numbers unreadable: re-collect them). Only the last four digits are shown. Payroll
  (`payroll:read`) sees the masked list; `payroll:process` may reveal the full number (audited as
  `employee.bank_account_revealed`) and verify or reject. Any change returns the account to
  *pending verification* and sends the employee an in-app and e-mail notice. Payroll exports should
  use verified accounts only (this release does not generate bank payment files).
- **Tax declarations** — no items, limits or tax rules ship. Payroll (`payroll:configure`) defines
  items and optional limits confirmed by the company's advisers, and the declaration window per
  year label; employees declare amounts inside the window; `payroll:process` approves or rejects
  (never their own). Proof documents go through the Documents module (malware-scanned).
- **Policies** — `documents:manage` drafts and publishes versions; each publish notifies everyone
  with an employee record; acknowledgements are tied to the version read, with time and IP.

## 11. Operations: health, shutdown, backups

### Health probes

- `GET /health/live` — the process is up (use for liveness).
- `GET /health/ready` — `503` only when PostgreSQL is unreachable. Redis, object storage and the
  malware scanner are reported as `ok`/`degraded`/`disabled` and make `status: "degraded"` without
  failing readiness (uploads fail closed on their own; pulling every instance out of the load
  balancer because MinIO or ClamAV blinked would stop all traffic). Storage and scanner checks are
  cached for 10 seconds; the scanner probe times out after 2 seconds. Alert on `degraded`.

### Graceful shutdown

- API: uvicorn finishes in-flight requests on SIGTERM.
- Worker: SIGTERM/SIGINT finishes the current pass and exits (`worker stopped` in the log);
  `stop_grace_period: 75s` in Compose (a workflow pass is capped at 60 s). Work is claimed with
  `SKIP LOCKED` and is idempotent, so a hard kill only delays work — it never duplicates it.

### Backups and restore

Back up all of these together; none is enough alone:

| What | How | Why |
|---|---|---|
| PostgreSQL | `pg_dump -Fc` (or continuous WAL archiving / managed PITR) as the **owner** role `hrms`, not `hrms_app` (RLS would hide rows from the restricted role) | all records |
| Object storage bucket | versioning + replication, or a scheduled `mc mirror` to a second location | documents, receipts, payslip-related files, logos |
| `SECRETS_ENCRYPTION_KEY` | your secret manager, separately from the database backups | without it, bank account numbers, SSO client secrets and webhook signing secrets in the backup are unreadable |
| `JWT_SECRET`, provider credentials (Razorpay, Twilio, VAPID) | secret manager | sessions and integrations |

Restore drill (do it before go-live and then quarterly): restore the dump into an empty database
as `hrms`, run `alembic upgrade head` and `python -m app.scripts.db_roles`, point a staging stack at
it with the restored bucket and the same `SECRETS_ENCRYPTION_KEY`, sign in, open a document and a
masked bank account, and check that a few stored files download (object keys must match).
This drill has **not** been performed in this environment.

### Security regression tests (run in CI)

- `test_auth_required.py` — every API route refuses anonymous callers except a reviewed public list.
- `test_rls.py` — every route resolves its host (tenant scope) or is a reviewed exception; database
  policies isolate companies even when application filters are bypassed.
- `test_safe_http.py`, workflow webhook and push tests — no outbound request to private networks.
- `test_logging_keys.py` — no logging call can crash on a reserved key.
- Scanning, storage, SAML/OIDC, Razorpay/Twilio signature tests (see the gap matrix).

## 12. Phase 10 modules: recruitment, projects, AI assistant

### Plans and permissions

| Module | Feature key | Sold as | Main permissions |
|---|---|---|---|
| Recruitment | `recruitment.candidate_management` | Recruitment Pro / Advanced add-on | `recruitment:read`, `:manage`, `:approve`, `:notes`, `:salary`; hiring managers by assignment |
| Projects | `projects.project_management` | PM Basic / Pro / Advanced add-on | `projects:create`, `projects:read:all`, `projects:budget`; project roles owner/manager/member/viewer |
| Policy assistant | `ai.policy_assistant` | Strength and above | `ai:assistant:use` (everyone), `ai:knowledge:manage`, `ai:usage:read` |
| Assistant tools | `ai.hr_assistant` | Growth and above | as above, plus each tool's module permission |

`recruitment.ai_resume_screening`, `projects.resource_planning`, `projects.revenue_forecasting` and
`ai.document_processing` remain **not implemented** (shown as "coming soon").

### AI provider

1. Set `AI_PROVIDER=anthropic`, `ANTHROPIC_API_KEY` (secret store) and, if needed, `AI_MODEL`
   (default `claude-opus-5-5`), `AI_EFFORT`, timeouts and daily limits.
2. A company administrator with `ai:knowledge:manage` reviews the notice and enables generated
   answers for the company (*Assistant knowledge*). Until then nothing is sent to the provider.
3. Add or import approved policy documents. Only listed, active, effective documents can be cited.

What is sent: the question and the matching policy excerpts (policy Q&A), or the message and the
user's available tool definitions (assistant actions). Employee records, salaries, bank details and
other people's data are never sent; tools run inside the application with the user's permissions.
Request rows store outcome, token counts and latency only. **No API key was available in this
environment — live generation and tool proposals by a real model are unverified.**

### Recruitment and projects operations

- Worker jobs: resume and knowledge parsing (after a clean malware scan), interview reminders,
  offer expiry, candidate retention (only when the company set a period), task due/overdue notices.
- Candidate retention: no period ships — set it in recruitment settings on legal advice; anonymized
  candidates keep only identity-free pipeline history.
- No calendar or e-signature provider is integrated: interviews offer an `.ics` file; offer answers
  are recorded by recruiters.
- Hiring hands over to pre-boarding; employees and logins are created only when HR completes joining.



## 13. Phase 11: dashboard, workflows, AI governance, reports, notifications, integrations

See [phase11-deployment-guide.md](phase11-deployment-guide.md) for deployment, verification and
rollback, and [phase11-architecture.md](phase11-architecture.md) for the design. Operational summary:

- New settings: `ENTERPRISE_DASHBOARD_CACHE_SECONDS` (60), `INTEGRATION_MAX_ATTEMPTS` (6). New
  dependency: `openpyxl`. Migrations 0027–0030. New permission `integrations:manage`.
- The worker now also delivers integration events (`integration deliveries` in its log) and raises
  weekly/monthly workflow schedules.
- Integration secrets are encrypted with `SECRETS_ENCRYPTION_KEY`; outbound calls follow the
  `safe_http` rules (https, public addresses, no redirects). A connection is `ok` only after a real
  successful test or delivery.
- AI provider/model stay environment settings; companies control feature switches, quotas and the
  prices used for cost estimates.
