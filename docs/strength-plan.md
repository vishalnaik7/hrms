# Strength plan modules (Phase 7)

What the Strength plan adds to ConnectHiveCRM, the rules behind each module, and what is
deliberately not done. Code references are relative to `backend/app/` and `frontend/src/`.

## 1. Principles

- **Same security model as Phases 1–6.** Every endpoint checks, on the server: the company
  (from the host, never from the request), the subscription state, the module's feature, the
  user's permissions and — where relevant — whether the integration is configured. Hidden
  menu items are convenience only.
- **Nothing pretends to work.** External integrations (e-signature, SMS, identity providers)
  show a clear *not configured* state until a real provider is set up and tested. No booking,
  device-management, biometric or payment action exists anywhere.
- **Reuse.** Templates extend the Phase 4 checklists, travel uses the Phase 5 approval history,
  attendance checks extend the Phase 5 punch, reminders and report notifications go through the
  Phase 6 notification service (preferences, queued e-mail), files use the private storage and
  content checks of Phase 4.
- **History is kept.** Template versions, asset events, signature events, report runs and
  approval records are only ever added to.

## 2. Plan features

| Feature key | Module | Notes |
|---|---|---|
| `strength.advanced_onboarding` | Checklist templates, progress dashboards, overdue report, activity | Basic onboarding (Phase 4) stays on every plan |
| `strength.esignature` | E-signature requests | Needs a configured and tested provider |
| `strength.travel_desk` | Travel requests | |
| `strength.asset_tracking` | Assets | |
| `analytics.people_analytics` | People analytics | Existing catalogue key, now implemented |
| `strength.employee_timeline` | Employee timeline | |
| `strength.exit_surveys`, `strength.employee_pulse`, `strength.employee_surveys` | Surveys | Each survey is checked against the feature of its kind |
| `strength.advanced_reports` | Report library | Basic reports (Phase 4) stay on every plan |
| `strength.advanced_notifications` | Reminder rules | |
| `strength.selfie_attendance`, `attendance.geofencing` | Clock-in checks | Existing geofencing key, now implemented; a check the plan lacks is off |
| `strength.sso`, `strength.mobile_otp` | Sign-in | Need an identity provider / SMS provider |

Migration `0009` grants these to every plan version that already granted people analytics
(Strength, Growth, Enterprise). **Custom roles stay on every plan** (decision for Phase 7): they
already existed in Phase 3 and removing them from Foundation would break existing companies.

## 3. Permissions

| Permission | Meaning | Default roles |
|---|---|---|
| `travel:request` / `travel:approve` / `travel:read:all` / `travel:manage` | Request / approve (reporting line, or all with read:all) / see all and budgets / mark completed | everyone / Manager, HR Exec, HR Admin / HR, Finance / HR Admin |
| `assets:read:self` / `assets:read` / `assets:manage` | Own assets / all assets / change assets | everyone / HR Admin, HR Exec / HR Admin, HR Exec |
| `analytics:read` | People analytics | HR Admin |
| `timeline:read:self` / `timeline:read` | Own timeline / timelines of employees one can see | everyone / Manager, HR Exec |
| `surveys:respond` / `surveys:manage` / `surveys:responses:read` | Answer / run surveys and see aggregates / read individual answers of *named* surveys | everyone / HR Admin / Company Admin only |
| `reminders:manage` | Reminder rules | HR Admin |
| `esignature:send` / `esignature:configure` | Send documents / configure the provider | HR Admin / Company Admin only |
| `attendance:verification:manage` / `:review` | Configure checks / see photos and coordinates and review | HR Admin |
| `security:manage` | SSO and OTP settings | Company Admin only |

Company Admin holds every company permission. Custom roles can include these permissions only
if the person creating the role holds them (Phase 3 delegation rule, tested for the new ones).

## 4. Modules

### Onboarding and offboarding templates (`services/template_service.py`)

- Templates hold tasks in **immutable versions**; saving tasks creates version N+1. A checklist
  records the version it was generated from and is never rewritten by later changes.
- Tasks have a category, an owner (person who starts the checklist, the employee, their
  manager, or a named user — falling back to the person who started it), a due offset,
  employee visibility, an optional document to collect and optional conditions (employment
  type, department, location, designation).
- Templates can target department/location/designation/employment type; the most specific
  active match is suggested when starting a checklist.
- Generation is **idempotent**: each task carries `source_key = "tpl:<task id>"` with a unique
  index per checklist, so retries or duplicate events create nothing new. A checklist cannot be
  regenerated from a different template.
- Progress dashboard (open, completion, overdue by category and department), overdue-task report
  with CSV, and an activity history (from the audit log: action, actor, field names only).
- Reminders: the Phase 4 due/overdue reminders keep working; a company that turns on the task
  reminder rule gets the rule's reminders instead (no duplicates).

### Travel desk (`services/travel_service.py`)

Draft → submitted → under review → approved / rejected; withdrawal by the requester before a
decision (or before an approved trip starts); HR marks trips completed once started. Rejection
needs a reason; nobody decides their own request; every step is in the approval history and audit
log. Dates are validated (end ≥ start, at most 180 days, not in the past when submitted). Up to
five supporting documents per request (content-checked). Budgets show *estimates* of approved
trips. **Nothing is booked**, and an approved trip is never shown as booked.

### Assets (`services/asset_service.py`)

Default categories (laptop, desktop, mobile phone, monitor, accessories, security device, other)
plus company-defined ones; unique tag and serial number per company. Assign, transfer, return
(with condition), maintenance, lost, retired. At most one open assignment per asset — enforced by
a row lock **and** a partial unique index (tested with six simultaneous requests). Assignments are
closed, never deleted; every movement adds an `asset_events` row and an audit entry. Offboarding
can add one "return asset" task per held asset; returning the asset completes it. Formula-safe CSV
export. **No device-management action** (lock, wipe, access revocation) exists.

### People analytics (`services/analytics_service.py`)

Server-side SQL aggregates for a date range (default: last 12 months, at most 36) in the company's
time zone, filterable by current department and location: headcount trend, joiners and exits,
breakdown by department/location/employment type, tenure, onboarding completion, and — when the
plan and the viewer's permissions allow — leave days by type, attendance rate, overtime, expenses
and asset statuses. Each section carries its definition.

- **Small groups are hidden**: counts below the company's minimum group size (setting
  `analytics_min_group_size`, default 5, minimum 3) are shown as "fewer than N", with a second
  value hidden when only one would be, so it cannot be derived from the total. A department or
  location filter that leaves fewer than N employees shows nothing.
- **Nothing is invented**: exits come only from completed or finalised offboardings; employees
  marked exited without one are reported as a data-quality count and left out of trends. No
  attrition prediction, engagement score, productivity measure or inference about individuals.

### Employee timeline (`services/timeline_service.py`)

Read-only, assembled from existing records (no copy): record created, department/location/manager
history, audited record changes (field names only), documents, onboarding/offboarding milestones,
approved leave and attendance corrections, asset movements, approved travel. Each source follows
its module's visibility (e.g. sensitive documents only with sensitive access; offboarding only for
HR, never for the employee; managers see their reporting line without documents or assets).
Salary changes, exit reasons, survey answers and payroll never appear. Filter by type and dates,
paginated.

### Surveys (`services/survey_service.py`)

Pulse, engagement and exit surveys with rating, 0–10 scale, single/multiple choice, yes/no and
text questions. The privacy model is fixed at creation:

- **Anonymous**: answers are stored without the person, their invitation or the exact time (month
  only); the invitation records that they answered but not when; no audit entry is written for
  the submission; results appear only from `min_group_size` responses; text answers are shuffled;
  individual answers cannot be retrieved by anyone through the application or exports.
  *Limits*: the web server's request log records that a user called the submit endpoint, and a
  database administrator with access to internal row metadata could attempt to correlate rows
  written in the same transaction. The application never does either.
- **Named**: answers are stored with the respondent; individual answers need
  `surveys:responses:read` and every view or export is audited. Exports contain name and employee
  code only.

One answer per invitation (row lock; tested with six parallel submissions). Pulse/engagement
surveys invite their audience (everyone or a department) when opened; exit surveys are sent to a
leaver from their offboarding. Optional retention deletes answers N days after closing (exit:
after the submission month). Answers are never used to score anyone.

### Report library and reminders (`services/report_library_service.py`, `reminder_service.py`)

Eight approved report definitions (employee directory without salary, joiners and leavers, leave
taken, attendance summary, onboarding status, asset register, travel requests, expense claims)
with validated filters and relative periods (this/last month, quarter, year, last 30/90 days,
custom). No free-form queries. Preview shows 50 rows; exports are queued, generated by the worker
as formula-safe CSV, downloadable only by the requester (permissions re-checked at run and
download time), and expire after `REPORT_FILE_RETENTION_DAYS`. Saved reports can run daily,
weekly or monthly; each scheduled time creates at most one run.

Reminder rules (task due, pending approvals digest, expiring documents, asset returns, unanswered
surveys, upcoming trips) have "days before", "repeat every" and "at most N"; each reminder carries a
dedupe key for its scheduled slot, so re-runs never duplicate. Notification e-mail subjects are now
generic ("Leave update in ConnectHiveCRM") — titles go in the body only — and failed e-mails are
retried with backoff (1, 2, 4… minutes, at most an hour apart) up to `EMAIL_MAX_ATTEMPTS`.

### Clock-in checks: selfie and location (`services/verification_service.py`)

Per company: photo and location each off / optional / required; outside-geofence action *flag*
(record and review) or *block* (refuse with a clear message; the employee can request a
correction); required accuracy; retention for photos and coordinates; purpose text.

- Consent per kind and per version of the purpose text (changing it asks again); withdrawable.
- **Exemptions** (no camera, accessibility, field work) are the alternative; exempt employees
  clock in normally.
- Location is read only during the clock-in/out action (the pre-check stores nothing); circular
  geofences, boundary inclusive; low accuracy and unreadable locations are explained.
- Photos are **never analysed** (no face recognition or biometric matching); a missing photo never
  blocks attendance — it is flagged for a person to review. Reviews never change attendance.
- Photos and precise coordinates are visible only with `attendance:verification:review`; every
  photo view is audited; both are erased by the worker after the retention periods, keeping the
  outcome. The ordinary clock-in is refused only while a required check applies and the employee
  is not exempt.
- The web app sends `Permissions-Policy: camera=(self), geolocation=(self)`; nothing runs in the
  background and there is no offline clock-in.

### Single sign-on (`services/sso_service.py`)

OpenID Connect, authorisation code with PKCE. Configuration: issuer (https), client ID, encrypted
client secret, scopes, button label. The redirect URI is computed by the server for the company's
address. A **test sign-in** (no session) must succeed before SSO can be turned on; changing the
provider requires a new test. The callback validates single-use state (bound to the company,
10-minute expiry), the nonce, the ID-token signature against the provider's JWKS with asymmetric
algorithms only (`none` and shared-secret algorithms are refused), issuer, audience (and `azp`),
expiry and issued-at. SSO never creates users or memberships, never signs anyone into the
platform console, and an e-mail domain never grants access: people link their account while
signed in, or — only if the company enables it — on first sign-in when the provider asserts a
verified e-mail of an existing active member. Tokens and secrets are never logged or returned.
Password sign-in is unchanged. **SAML is not implemented.**

### Mobile OTP (`services/otp_service.py`)

Users verify their mobile number with a code; the company can then allow sign-in with an SMS
code. Codes: 6 digits, 5 minutes, stored only as a keyed HMAC, 5 attempts, 60-second resend
cooldown per number, per-number and per-IP hourly limits, same answer whether or not a number is
known. Verified numbers are unique across accounts. **No SMS provider is implemented**: with
`SMS_BACKEND=none` (the default) the settings page says setup is required and nothing is sent.
`SMS_BACKEND=console` is a development/test stand-in that keeps messages in memory (never logged)
and is refused in production.

### E-signature (`services/esignature_service.py`, `integrations/esignature.py`)

A provider adapter interface plus one adapter: **simulated** (development/test only, no network
calls, signs nothing, refused in production). Configuration stores the API key and webhook secret
encrypted; a connection test is required before sending. Sending requires read access to the
document under the normal document rules; the employee signs first, optionally followed by a
company signatory. Webhooks: HMAC signature with a timestamp tolerance (replays refused), each
provider event processed once, the request found by the provider's id so a result can only affect
the company that sent it, forward-only statuses. On completion the signed copy is stored as a new
employee document in the same category (same access rules) with the SHA-256 of the sent file kept.
**No real provider is configured or tested**; legal validity depends on the provider and process.

### Custom roles

Phase 3 custom roles (create, clone, edit, deactivate, delegation limits, last-admin protection,
audit) are unchanged and remain on every plan. Phase 7 adds a members list per role (needs
`users:read`) and tests that the new sensitive permissions cannot be delegated by someone who
lacks them, that platform permissions never enter company roles, and that a role never bypasses
the plan.

## 5. Configuration

| Setting | Default | Purpose |
|---|---|---|
| `SECRETS_ENCRYPTION_KEY` | dev value (refused in production) | Encrypts stored integration credentials |
| `SMS_BACKEND` | `none` | `console` for development only |
| `OTP_TTL_SECONDS`, `OTP_MAX_ATTEMPTS`, `OTP_RESEND_COOLDOWN_SECONDS`, `OTP_REQUESTS_PER_PHONE_PER_HOUR`, `OTP_REQUESTS_PER_IP_PER_HOUR` | 300, 5, 60, 5, 30 | OTP limits |
| `ESIGNATURE_PROVIDERS` | `["simulated"]` | Adapters offered; production must not include `simulated` |
| `SELFIE_MAX_BYTES`, `TRAVEL_ATTACHMENT_MAX_BYTES` | 3 MB, 5 MB | Upload limits |
| `REPORT_FILE_RETENTION_DAYS`, `REPORT_MAX_ROWS` | 14, 200 000 | Report exports |
| `EMAIL_MAX_ATTEMPTS` | 5 | Notification e-mail retries |
| `SSO_HTTP_TIMEOUT_SECONDS`, `SSO_STATE_TTL_SECONDS` | 10, 600 | OIDC calls and login state |

New dependencies: `cryptography` (encryption, RS/ES/PS token verification) and `httpx` (identity
provider calls).

## 6. Limitations

- No real e-signature provider, SMS provider or identity provider has been configured or tested;
  only the simulated/console stand-ins and a simulated OIDC provider in automated tests.
- SAML single sign-on, push notifications, travel booking, device management, face recognition
  and offline clock-in are not implemented.
- Analytics use employees' *current* department and location; historical moves are not
  reconstructed. Exit trends need completed or finalised offboardings.
- Survey anonymity holds within the application and its data; see the limits above for server
  logs and database internals.
- Report exports are generated in memory up to `REPORT_MAX_ROWS` rows; larger exports fail with a
  message to narrow the filters. Files are stored on local disk (no object storage adapter yet).
- New endpoints were tested functionally (including real parallel requests for assets and
  surveys); no load test at 50 000 employees has been run for them.
