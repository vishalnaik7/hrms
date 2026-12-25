# Foundation HR modules (Phase 4)

Employee records, profiles, documents, onboarding, offboarding, notifications, announcements
and HR reports. Code: services in [backend/app/services/](../backend/app/services/)
(`employee_service`, `document_service`, `checklist_service`, `notification_service`,
`announcement_service`, `report_service`), routers in [backend/app/api/v1/](../backend/app/api/v1/)
(`employees`, `documents`, `checklists`, `notifications`, `reports`), pages in
[frontend/src/features/hr/](../frontend/src/features/hr/). The backend enforces every rule below;
the UI only reflects it.

## 1. Identity model (what is reused, what is separate)

| Concept | Where | Notes |
|---|---|---|
| Authentication user | `users` | Global identity: e-mail, password, lock state |
| Company membership | `tenant_memberships` | Role, **account status** (invited / active / deactivated) |
| Employee business profile | `employees` | Phase 1 table, extended (no second employee table) |
| Organisational assignment | `employees.department_id/location_id/manager_id` + `employee_org_assignments` history | Phase 3 |
| Employment lifecycle | `employees.status` (probation / active / on notice / exited) | Independent of account status |

Account status and employment status are deliberately separate: finishing an offboarding sets the
employment status to *exited*; deactivating the account is a separate, explicitly chosen action.

New employee fields: middle name, display name (shown instead of first + last when set), work
phone, preferred language, profile photo, created by / updated by. Salary already existed from
the Foundation work; it remains hidden without `employees:read:compensation` and is not extended.
Directory list responses never include salary, birth date, personal contact details or gender.

## 2. Permissions and entitlements

| Permission | Company Admin | HR Admin | HR Executive | Payroll | Manager | Finance | Employee |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| `employees:export` | ✓ | ✓ | ✓ | | | | |
| `documents:read` / `documents:upload` | ✓ | ✓ | ✓ | | | | |
| `documents:read:sensitive` / `documents:manage` | ✓ | ✓ | | | | | |
| `documents:upload:self` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `onboarding:read` / `onboarding:manage` | ✓ | ✓ | ✓ | | | | |
| `offboarding:read` | ✓ | ✓ | ✓ | | | | |
| `offboarding:manage` (incl. exit reasons, finalise) | ✓ | ✓ | | | | | |
| `announcements:manage` | ✓ | ✓ | | | | | |
| `reports:read` | ✓ | ✓ | ✓ | ✓ | | | |
| `reports:export` | ✓ | ✓ | | | | | |

Everyone reads their own notifications, published announcements for their audience, their own
documents and the tasks assigned to them. Managers get no HR module access by default (their
reporting-line access to employee records is unchanged); companies can grant more with custom
roles (Phase 3 delegation rules apply).

Features (Phase 2 entitlement engine, decided per request): `core.employee_documents`,
`core.onboarding`, `core.offboarding`, `core.notifications`, `core.announcements`,
`core.basic_hr_reports` (plus the existing `core.employee_directory`). Migration 0006 marks
them implemented and adds the three new ones to every HRMS plan version that already included the
core onboarding module (Foundation and above). Routes declare `require_feature(...)`; writes need a
writable subscription state. The sidebar hides modules the plan does not grant.

## 3. Employee records

- Create / edit / view / search / filter / sort / paginate: unchanged Phase 1 endpoints under
  `/api/v1/employees`, extended with the new fields. Employee code and work e-mail stay unique per
  company (database constraints); the employee limit is still enforced with the atomic usage
  counter, so concurrent creates cannot exceed the plan.
- **Photo** `POST/DELETE/GET /employees/{id}/photo`: PNG, JPEG or WebP ≤ 2 MB, checked by content
  signature (no SVG). HR (`employees:update`) for anyone, employees for themselves. Served only to
  users who can see the employee; the browser fetches it with the session token.
- **Activity** `GET /employees/{id}/activity`: the 50 most recent audit events about the employee
  and their documents, onboarding and offboarding (field names, not values). For HR or the employee
  themself. An expression index on `audit_logs (tenant_id, metadata->>'employee_id')` keeps it fast.
- **Export** `GET /employees/export.csv` (`employees:export`): the caller's visible directory with the
  current filters, streamed in batches (`yield_per`), directory fields only, formula-safe, audited
  with the row count. Nothing is stored on the server.
- **Access deactivation** uses the Phase 3 user actions (Users & access, or offboarding finalisation).

## 4. Employee documents

| Rule | Implementation |
|---|---|
| Accepted files | PDF, PNG, JPEG, WebP, DOCX, XLSX up to `DOCUMENT_MAX_BYTES` (10 MB), recognised by content signature (Office files: ZIP with the expected main part). Extensions and declared types are ignored |
| Storage | Private storage adapter under server-generated keys (`<tenant>/employee_document/<uuid>.<ext>`); keys are validated against path traversal; metadata in `stored_files` |
| Download | `POST /documents/{id}/download` returns a link signed with HMAC (key derived from `JWT_SECRET`) valid for `DOWNLOAD_LINK_TTL_SECONDS` (300). The link works only on the company's own host and only while the requesting user's membership is active; responses are `attachment`, `no-store`, `nosniff`, sandboxed. Each download is audited |
| Read | The employee themself, or a user who can see the employee **and** holds `documents:read`; sensitive categories also need `documents:read:sensitive` (unless the document is the caller's own). Other documents answer 404 |
| Upload | `documents:upload` for visible employees; `documents:upload:self` for one's own record |
| Manage | Rename, recategorise, notes, expiry date, review (submitted / verified / rejected) and archive: `documents:manage` (+ sensitive permission for sensitive categories) |
| Categories | Per company, defaults created on first use (employment agreement*, offer letter, identity document†, address proof†, education certificate, experience letter, other; * required, † sensitive). Configurable via `/documents/categories`. A category is metadata, not proof of legal sufficiency |
| Retention | Documents are archived, never deleted by the application; archived documents stay downloadable for document managers. Physical deletion and retention periods are a later policy decision |
| Virus scanning | Adapter (`DOCUMENT_SCANNER`), currently `none`: every document is stored and shown as **not scanned**. A scanner implementation can refuse infected files |

Audit entries and notifications never include file contents; notifications for the employee
say only that a document was added or reviewed.

## 5. Onboarding and offboarding

- One implementation for both kinds (`checklist_service`). A record belongs to one employee; at most
  one open record per employee and kind (partial unique index). Optional standard tasks: onboarding
  — complete profile, submit documents, review policies (employee), joining formalities, equipment
  (HR), due relative to the start date; offboarding — recover assets, revoke application access,
  exit documentation (HR), final handover (employee), due relative to the exit date.
- Tasks have an owner (an **active user of the company**) and a due date. Owners may mark their own
  tasks done or not done; anything else needs `onboarding:manage` / `offboarding:manage`. Owners can
  open the record their task belongs to and see their tasks under **My tasks** on the dashboard.
- **Statuses:** `not_started` → `in_progress` when a task is completed → `completed` automatically
  when no task is pending (or explicitly under the same condition); `cancelled` at any time (pending
  tasks are cancelled). Closed records are history and cannot be changed.
- **Overdue:** a pending task whose due date is before *today in the company's time zone*
  (`tenants.timezone`).
- **Reminders:** the worker notifies owners of pending tasks due today or tomorrow, and once when a
  task becomes overdue (dedupe keys, so each reminder is sent once).
- **Offboarding privacy:** the exit reason category and notes are visible only with
  `offboarding:manage`, are redacted in audit metadata, and never appear in reports or exports.
- **Finalisation** `POST /offboarding/{id}/finalize` with `confirm: true`: requires every task to be
  done or cancelled; sets employment status to *exited*; deactivates the account only when
  `deactivate_account` is requested and the caller holds `users:deactivate` (Phase 3 rules apply,
  including the last-Company-Admin guard). Creating an offboarding never deactivates anything.
  **No external system access is revoked by ConnectHiveCRM**; the "revoke application access" task
  is a manual checklist item.
- Payroll settlement, gratuity and final salary are not part of Phase 4.

## 6. Notifications and announcements

- `notifications` rows per recipient (BIGINT id), created by `notification_service.notify` inside
  the business transaction, only for **active members of the same company**. Events: invitation
  accepted (to the inviter), onboarding/offboarding task assignments, due-date and overdue reminders,
  checklist completion (to its creator), document added or reviewed (to the employee). Titles are
  generic; links point to the related page, which applies its own permissions.
- Inbox `GET /notifications` (paginated, unread filter), `GET /notifications/unread-count`,
  `POST /notifications/{id}/read`, `POST /notifications/read-all`. The header bell polls the unread
  count every 60 s. No notification e-mails are sent in Phase 4 (invitations keep their e-mail).
- Announcements: drafts are editable; publishing records `published_at`; published announcements
  are not edited (archive and write a new one) so what people read stays on record; archiving hides
  them. Audience: everyone, or members whose employee record is in chosen departments or locations
  (ids validated against the company). Reading needs only membership; managing needs
  `announcements:manage`. Announcements are not fanned out into notification rows (no 50,000-row
  inserts per announcement); the dashboard shows the latest three.

## 7. HR reports

`/reports/headcount` (status, employment type, account statuses, joiners and finalised leavers in a
date range), `/reports/departments`, `/reports/locations`, `/reports/onboarding`,
`/reports/offboarding` (date range on start / exit date, overdue tasks), `/reports/documents`
(coverage of *required* categories, employees missing at least one). All computed in SQL
(aggregates, correlated `EXISTS`), tenant-scoped, detail rows paginated. CSV variants
(`/reports/<name>.csv`, `reports:export`) stream the same rows, contain no personal contact details,
salaries or exit reasons, are formula-safe and audited. **Exports are generated on request and never
stored**, so there are no export files to retain or delete.

## 8. UI and branding

Design tokens in [frontend/src/index.css](../frontend/src/index.css): the brand palette as CSS
variables, mapped onto Tailwind's `brand-*` and neutral `slate-*` scales, so components contain no raw
colour values. Contrast: white text on the brand orange is only ≈2.6:1, so orange buttons use
near-black text (≈6.8:1) and orange text uses a deeper ink (`#B34700`, ≈5.5:1). A single
`:focus-visible` outline uses the focus token. The app shell has a white collapsible sidebar with an
orange active indicator and light-orange active background (Lucide icons), a top bar with page title,
employee quick search, notification bell, help and profile menu, a mobile drawer and a skip link.
Shared components: buttons (`buttonClass` for links), toasts, confirmation dialogs, tabs, skeletons,
file upload, badges, dialogs, pagination. **The official logo has not been supplied**; a text wordmark
in [Logo.tsx](../frontend/src/components/brand/Logo.tsx) stands in and is the only place to swap it.

## 9. Migration 0006

Adds the employee columns, `document_categories`, `employee_documents`, onboarding and offboarding
records and tasks, `notifications`, `announcements`, the audit expression index, the Phase 4
permissions (system roles re-synced) and the feature catalogue changes. It has a downgrade (drops the
new tables and columns, removes the new features and permissions). Back up before upgrading.
