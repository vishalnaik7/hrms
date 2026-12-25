# Employee self-service and experience (Phase 6)

What employees can do for themselves in ConnectHiveCRM, the rules behind it, and what is
deliberately not done. Code references are relative to `backend/app/` and `frontend/src/`.

## 1. Principles

- **Own data only, decided by the server.** Self-service endpoints take the tenant from the host
  and the employee from the caller's active membership. No self-service endpoint accepts an
  employee id, so changing an id in a request cannot reach another person's record (tested for
  profiles, documents, payslips, leave attachments, corrections, polls and recognition).
- **Reuse, don't duplicate.** Attendance, leave, overtime, expenses, documents and payslips keep
  their Phase 4/5 endpoints (`mine=true`, `/payslips/mine`), which were already limited to the
  caller. Phase 6 adds only what was missing.
- **Real figures or an honest gap.** The employee dashboard reads each module's source of truth
  (attendance summaries, the leave ledger, issued payslips, documents, notifications,
  announcements). A section the plan does not include, the role may not use, or the company has
  not set up is returned as unavailable with a reason (`not_in_plan`, `no_permission`,
  `no_employee_record`, `not_configured`), never with invented numbers.
- **Every check on the server.** Hidden menu items and disabled buttons are convenience only:
  entitlement, permission, ownership and resource checks run on every request.

## 2. Employee dashboard — `GET /api/v1/me/dashboard`

`services/ess_service.py`. One bounded request (fixed number of indexed queries, small result
lists) returns:

| Section | Source | Notes |
|---|---|---|
| Welcome | employee record | display name, designation, department, manager; profile completion from phone, personal e-mail, address, photo and required document categories |
| Today | attendance (Phase 5) | status, first in / last out, worked time; clock in/out from the card |
| Leave | leave ledger | available balance per type, pending requests, next approved leave; "not set up" when the company has no leave types |
| Pay | issued payslips | latest finalized payslip, pay date, payment status as recorded; never a computed figure |
| Documents | employee documents | count, three most recent, required-document completion (sensitive categories only if the user may read them) |
| My requests | each module | pending corrections, leave, overtime, expense claims in progress, profile corrections, open checklist tasks |
| Updates | notifications, announcements | unread counts and recent items; announcements honour their audience |

Measured once on the Docker demo stack (Acme, 10,000 employees, one sequential client):
p50 ≈ 60–75 ms per dashboard request. This is a sanity check, not a capacity figure.

## 3. My profile

- `GET /me/profile` returns the caller's record **without compensation** (salary is on payslips).
- `PATCH /me/profile` changes only: display name (if the company setting
  `ess_allow_display_name_edit` is on, default on), preferred language, phone, personal e-mail and
  address. Unknown fields are rejected (422); the request carries the record version (optimistic
  locking, 409 when stale); every change is audited as `employee.updated`.
- Photos use the Phase 4 photo endpoint (owner or HR).
- **Correction requests** for official fields — first/middle/last name, date of birth, gender,
  work phone, date of joining, employment type, department, designation, location, manager:
  `POST /me/profile/correction-requests` (validated: types, ids belonging to the company, not the
  current value; one pending request per field). Reviewers need `profile:correction:review` **and**
  `employees:update`; they cannot review their own record. Approval applies the change through the
  same path as an HR edit (reference checks, reporting-cycle check, assignment history, audit).
  Employees can withdraw pending requests. Role and permissions are never self-editable.

## 4. Documents, attendance, leave, payslips and expenses

- **Documents:** the Phase 4 service — private storage, content-signature checks, size limits,
  short-lived HMAC-signed download links, ownership checks; employees upload with
  `documents:upload:self`. No second storage system.
- **Attendance and leave:** Phase 5 APIs. New: leave policies may require a supporting document
  for requests longer than N days (`attachment_required_over_days`); the requester attaches a PDF
  or image (checked by content, ≤ 5 MB) to their own pending request; approval is refused
  (`attachment_required`) until it is attached. Attachments are readable by the requester and
  reviewers who can see the request (views by others are audited).
- **Payslips:** finalized (approved-run) payslips only; `GET /payslips/mine?year=`; a printable,
  self-contained HTML download (`GET /payslips/{id}/download`, `no-store`, restrictive CSP) with
  the same access rule as viewing. Payroll is never calculated or changed here.
- **Expenses:** Phase 5 claims with receipts; claim lists can be filtered by creation date.
  "Reimbursed" still appears only after a recorded payment.

## 5. My onboarding and offboarding — `GET /me/onboarding`

Shows the caller's own checklists with overall progress, their own tasks and tasks HR marked
**visible to the employee** (new `employee_visible` flag; default tasks owned by the employee are
visible). Exit reasons, notes and other people's hidden tasks are never included. Employees can
complete only tasks assigned to them (`PATCH /me/onboarding/{kind}/tasks/{id}`); finalising an
offboarding stays an HR action (Phase 4).

Company policy documents for onboarding are not modelled yet; the page does not pretend otherwise.

## 6. Announcements, polls and recognition

- **Announcements:** Phase 4 audience rules; new read receipts (`POST /announcements/{id}/read`,
  "New" badges and unread counts).
- **Polls** (`services/poll_service.py`, feature `ess.company_polls`): HR (`polls:manage`) drafts,
  publishes, closes, archives and deletes polls (2–10 answers, audience, optional start/end,
  results visibility: always / after voting / after closing / HR only). People in the audience
  with `polls:vote` answer once; duplicates are refused by a primary key, also under parallel
  requests (tested with committed data).
  - **Anonymous polls store only per-answer counts and the fact that someone voted.** No table
    links a person to an answer, so neither HR in the app nor anyone with database access can see
    individual choices; the audit log records only that a vote happened. Named polls store each
    answer and HR can list them (that listing is audited).
  - Retention: polls are kept until deleted; only drafts and archived polls can be deleted, which
    removes their answers.
- **Recognition** (`services/recognition_service.py`, feature `ess.employee_recognition`): anyone
  with `recognition:create` and an employee record thanks an active colleague (not themselves),
  optionally with a company value; at most 20 posts per person per day. Posts are visible to the
  company and show names and the message only; they are never turned into ratings. Members report a
  post once each; moderators (`recognition:moderate`) hide, restore, remove or dismiss reports —
  every decision is stored in `recognition_moderation_actions` and the audit log. Removing a post
  erases its message immediately.

## 7. Notification preferences

`services/notification_service.py`, feature `ess.notification_preferences`. Per category
(attendance, leave, payroll, expenses, documents, onboarding, announcements) a user can switch the
in-app copy and an e-mail copy (e-mail off by default). Other notification types are always
delivered in-app. Account-security e-mails (password reset, password changed, verification) are
sent by the auth flows and cannot be switched off.

E-mail copies are queued (`email_status = 'pending'`) and sent by the worker through the existing
e-mail adapter; the stored status is exactly what the adapter reported (`sent` or `failed`).
"Sent" means the mail server accepted the message — not that it was delivered or read. Only the
console (development) and Mailpit-backed SMTP paths have been exercised.

## 8. Mobile and PWA

- Responsive layouts with a bottom tab bar on phones (Dashboard, Attendance, Leave, Payslips,
  More), touch-sized actions (≥ 44 px), mobile keyboards for phone/e-mail fields, and tables that
  scroll inside their card. An end-to-end test checks that six employee pages have no horizontal
  overflow at 375 px; it found and fixed a real overflow caused by visually hidden table labels.
- PWA readiness: `manifest.webmanifest` (theme `#FF7900`), icons, an offline page and a service
  worker (`public/sw.js`, production builds only). The service worker **never intercepts `/api/`**
  or cross-origin requests and never caches personal data; it precaches only the offline page,
  icons and manifest, and caches hashed application code after use. There is no offline clock-in
  or background sync. This is a responsive web app, not a native mobile app.
- **Icons are placeholders** (a honeycomb mark in brand colours generated by
  `frontend/scripts/generate-icons.py`): no official logo file is in the repository. Replace the
  files in `frontend/public/icons/` with the approved assets.

## 9. Permissions and features

| New permission | Meaning | Default roles |
|---|---|---|
| `profile:correction:request` | Ask HR to correct official fields | everyone |
| `profile:correction:review` | Approve/reject corrections (with `employees:update`) | HR Admin, HR Executive |
| `polls:vote` / `polls:manage` | Answer polls / run polls and see results | everyone / HR Admin |
| `recognition:create` / `recognition:moderate` | Post and report / moderate | everyone / HR Admin |

The suggested `ess.*.read_own` style permissions map onto existing self permissions
(`employees:read:self`, `employees:update:self`, `documents:upload:self`, `attendance:punch`,
`leave:request`, `overtime:request`, `payslips:read:self`, `expenses:submit`). New features:
`ess.profile_self_service`, `ess.notification_preferences`, `ess.company_polls`,
`ess.employee_recognition` (granted to Foundation and higher plan versions by migration 0008;
platform owners can change plan contents). The dashboard itself is not a separate feature: each
section follows its module's feature. PWA files are static and not plan-gated.

## 10. Limitations

- No emergency contacts, bank details or tax declarations (not modelled; not exposed).
- No onboarding "company policy" documents or acknowledgements.
- E-mail copies only (no push notifications, SMS or digests); delivery confirmation beyond the
  mail server's acceptance is not available.
- Recognition has no reactions, comments, points or rewards; polls are single-choice.
- The dashboard and new endpoints were measured with one client on the 10,000-employee demo
  company only; no load test at 50,000 employees or under concurrency has been run for them.
- PWA icons are placeholders until the official logo assets are supplied.
