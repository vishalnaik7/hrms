# Company administration, organisation structure, users and RBAC

Phase 3 design and policy reference. Code: services in [backend/app/services/](../backend/app/services/)
(`company_service`, `org_service`, `user_service`, `invitation_service`, `role_service`,
`import_service`), routers in [backend/app/api/v1/](../backend/app/api/v1/) (`company`, `org`,
`users`, `imports`), pages in [frontend/src/features/admin/](../frontend/src/features/admin/) and
[frontend/src/features/org/](../frontend/src/features/org/). Everything here is enforced by the
backend; the UI only reflects it.

## 1. Tenancy rules that apply to everything below

- The company is always the one resolved from the request host and the caller's active
  membership. No endpoint accepts a tenant id, and an uploaded file cannot choose one.
- Every referenced record (parent department, head, team lead, team member, manager, role,
  invitation, import) is checked to belong to the same company; otherwise the API answers 404 or
  422, never with another company's data.
- Nothing is deleted. Departments, locations, teams and custom roles are **deactivated**; team
  memberships and assignments are **ended** with a date; users are **deactivated**.
- Every change is written to the audit log in the same transaction, with before/after values.
  Passwords, token hashes and invitation tokens never enter the audit log or API responses.

## 2. Company profile, settings and logo

| Area | Endpoint | Permission |
|---|---|---|
| Profile (name, legal name, contact, address, country, time zone, currency, financial year, work week) | `GET/PATCH /company/profile` | read: `org:read` (every member); write: `org:settings:manage` |
| Typed settings (language, date and time format, week start, employee-code prefix) | `GET/PATCH /company/settings` | same |
| Logo | `POST/DELETE /company/logo`; public `GET /company/logo` on the company host | `org:settings:manage` |

- Settings are a closed, typed list (`CompanySettings` in `schemas/company.py`), stored one row
  per key. Unknown keys and invalid values are refused (422); missing keys use defaults.
- **Logo:** PNG, JPEG or WebP up to 512 KB, recognised by file signature (the declared type and
  name are ignored). SVG is refused because it can carry scripts. The bytes go to the storage
  adapter under a server-generated key; metadata (size, SHA-256, uploader) goes to
  `stored_files`. Replaced logos are kept for the audit trail. The public endpoint sends
  `X-Content-Type-Options: nosniff` and `Content-Security-Policy: default-src 'none'; sandbox`.
  URLs carry the file id (`?v=`), so a new logo is a new URL.
- **Storage:** only a local-filesystem adapter exists (`STORAGE_BACKEND=local`,
  `STORAGE_LOCAL_ROOT`, a named volume in Docker). Several API replicas need shared storage or an
  object-storage adapter, which is **not implemented**.

## 3. Organisation structure

| Entity | Rules |
|---|---|
| **Department** | Name and code unique per company (case-insensitive). Optional parent (same company, active), head (a live employee) and description. **No cycles**: re-parenting walks the new parent's ancestors with a recursive CTE and refuses if the department is among them; a DB check forbids self-parenting. Deactivation is refused while it has employees, active sub-departments or active teams (`409 department_in_use`); a child cannot be reactivated under an inactive parent. |
| **Location** (formerly branch) | Code unique per company; address, region, postal code, country, optional IANA time zone (empty = company time zone). At most one primary location (partial unique index); setting a new primary clears the old one in the same transaction. The primary location, or one with employees, cannot be deactivated. |
| **Team** | Name unique per company; optional department (active) and lead (who is added as a member). Members are employees of the company; adding is idempotent; removing ends the membership (`ended_at`) and re-joining creates a new row, so history is kept. Archiving an employee ends their team memberships. Inactive teams refuse new members. |
| **Designation** | Title unique per company, level 1–20. |
| **Reporting lines** | `employees.manager_id`, validated against cycles. `GET /org/chart?manager_id=` returns one level at a time with direct-report counts, so large companies stay fast. |
| **Assignment history** | `employee_org_assignments` keeps department, location and manager with `effective_from`/`effective_to`. Every change through the API closes the open row and opens a new one (a same-day change updates the open row). One open row per employee (partial unique index). Migration 0005 opened a row for every live employee. `GET /org/employees/{id}/assignments`. |

Inactive departments and locations remain visible on existing employee records but cannot be
chosen for new assignments (`422`).

Permissions: `org:read` (everyone) to read; `org:departments:manage` (also designations),
`org:locations:manage`, `org:teams:manage` to change. The org chart and assignment history need
`employees:read:all` (history also `employees:update`). Organisation endpoints are gated by the
`core.org_structure` entitlement (writes need a writable subscription state).

## 4. Users and account status

A user's access to a company is a `tenant_memberships` row: one role, one optional employee
record, a status. The status shown to administrators is derived:

| Account status | Meaning | Can sign in to this company |
|---|---|---|
| `invited` | Invitation sent, not accepted | No |
| `pending_verification` | Active, but the e-mail address is not verified (when `REQUIRE_EMAIL_VERIFICATION`) | No (asked to verify) |
| `active` | — | Yes |
| `locked` | `ACCOUNT_LOCK_THRESHOLD` (10) consecutive wrong passwords; locked for `ACCOUNT_LOCK_MINUTES` (30) or until unlocked | No |
| `deactivated` | Removed by an administrator, or the linked employee was archived | No |

- **List** `GET /company/users`: search (name, e-mail, employee code), filters (role, account
  status, department, location), sort (name, e-mail, last sign-in, created), pagination.
- **Detail** `GET /company/users/{id}`: role, employee, department, location, designation, teams,
  latest invitation, and the 20 most recent user-related audit events.
- **Actions**: `PUT /users/{id}/role` (`users:update`), `POST /users/{id}/deactivate` with an
  optional reason, `/reactivate`, `/unlock` (`users:deactivate`). Role changes and deactivation
  revoke the user's refresh tokens in this company; permissions are re-read on every request, so
  existing access tokens get the new rights immediately.
- **Lockout** is per user identity (it protects the account everywhere). The "locked" error is
  shown only when the correct password is given, so it cannot be used to discover accounts; wrong
  passwords during a lock do not extend it. An administrator of any company the person belongs to
  can unlock them.
- **Last Company Admin:** the company must keep at least one active Company Admin. Deactivating
  or demoting the last one is refused (`409 last_admin`) — even by a custom role that holds every
  permission.

## 5. Invitations

| Step | Behaviour |
|---|---|
| Invite `POST /company/invitations` (`users:invite`) | E-mail, role, and one of: link an existing employee, create a minimal employee record (`new_employee`; needs `employees:create`, reserves an employee slot, code generated from the company prefix and a per-tenant sequence), or none. Creates the user identity if the address is new (with an unusable password) and an `invited` membership. Refused if the address is already a member (`already_member`), already invited (`already_invited`, resend instead), was deactivated after being active (`user_deactivated`, reactivate instead), or the employee already has a user. |
| Token | 256-bit from `secrets`; only its SHA-256 is stored; the plain token exists only in the e-mailed link. Single use; expires after `INVITATION_TTL_HOURS` (72); works only on the inviting company's host. Lookup and acceptance take the token in the request body, never in an API URL, and the accept page removes it from the address bar. |
| Resend | New token (the previous link stops working), new expiry, `send_count + 1`. Cooldown `INVITATION_RESEND_COOLDOWN_SECONDS` (60) per invitation; per-company limit `INVITATIONS_PER_TENANT_PER_HOUR` (200) for invites and resends. An expired invitation can be resent (it takes its seat again). |
| Revoke | The link stops working; the membership is deactivated (never activated, so it may be invited again). |
| Expiry | Expired invitations stop working immediately; the worker marks them `expired` and frees their seats. |
| Accept `POST /auth/invitation/accept` (public, company host) | **New account:** choose a password (strength rules), optionally a name; the e-mail counts as verified (the link proved it). **Existing ConnectHiveCRM account:** confirm with its current password (rate-limited like sign-in, lockout respected); the password is unchanged. Then the membership becomes active and the user is signed in. |

**Seats:** a pending invitation counts towards the plan's user limit (and the admin limit for
Company Admin), checked under a row lock on the subscription, so concurrent invitations cannot
overshoot (tested with 8 parallel requests). Acceptance therefore never exceeds the plan.

## 6. Roles and permissions

- **System roles** (`tenant_id IS NULL`) are defined in [permissions.py](../backend/app/core/permissions.py),
  installed by migrations and cannot be edited or deactivated.
- **Custom roles** belong to one company, contain tenant permissions only, and have a code prefixed
  `c_`. Create, edit, clone (any visible role, including system roles), deactivate (refused while
  assigned to a user or pending invitation) and reactivate: `roles:manage`. Names are unique per
  company, including system role names.
- Memberships reference roles by id; a composite foreign key on `(role_id, role_scope)` keeps
  platform roles out of company memberships.

**No privilege escalation — the delegation rule.** A caller may assign a role, create a role or
change a role only if every permission in it is one they hold themselves (`can_delegate`). They may
manage a user only if they could assign that user's current role, may not change a role they hold
themselves, and may never change their own role or status. Platform permissions can never be
delegated inside a company. Consequences with the system roles: HR Admin can assign Employee,
Manager, HR Executive and Payroll Admin but not Company Admin or Finance (Finance holds
`billing:read`, which HR Admin does not).

**Default policy (decided for Phase 3):** Company Admin holds **every** company permission,
including salary visibility, billing and role management — it is the account owner's role.
Companies that want separation of duties clone a system role or create custom roles (for example an
administrator without `employees:read:compensation`) and assign those instead.

| Permission | Company Admin | HR Admin | HR Exec | Payroll | Manager | Finance | Employee |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| `org:read`, own record | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `org:departments/locations/teams:manage` | ✓ | ✓ | | | | | |
| `org:settings:manage` | ✓ | | | | | | |
| `users:read/invite/update/deactivate` | ✓ | ✓ | | | | | |
| `roles:read` / `roles:manage` | ✓ / ✓ | ✓ / — | | | | | |
| `employees:read:compensation` | ✓ | ✓ | | ✓ | | | |
| `audit:read` | ✓ | ✓ | | | | | |
| `billing:read` / `billing:manage` | ✓ / ✓ | | | | | ✓ / — | |

`GET /company/permissions` returns the catalogue grouped by module for the role editor.

## 7. Bulk user import

1. **Template** `GET /company/imports/template.csv`.
2. **Upload** `POST /company/imports` (multipart, `users:invite`): at most `IMPORT_MAX_BYTES` (5 MB;
   the body limit is raised for this path only) and `IMPORT_MAX_ROWS` (10,000);
   `IMPORTS_PER_TENANT_PER_HOUR` (10). UTF-8 only; NUL bytes, missing or duplicate headers,
   malformed quoting and cells over 255 characters are rejected with clear messages. Columns:
   `email, first_name, last_name` (required), `role, employee_code, department_code,
   location_code, designation, manager_email, date_of_joining, employment_type`. Unknown
   columns — including any tenant or company id — are ignored and listed back.
3. **Validation** happens immediately and per row, with bulk lookups (no query per row): e-mail
   format and duplicates within the file, role (must be active and delegable by the uploader),
   active department and location codes, designation, date format, employment type, manager
   (an existing employee or another row of the file), existing members/invitations, existing
   employees (linked, not duplicated), employee-code clashes. Nothing is created.
4. **Preview**: counts, per-row errors, the plan's remaining employee slots and user seats, and the
   ignored columns.
5. **Confirm** `POST /company/imports/{id}/confirm` queues the valid rows (optionally without
   sending e-mails). Creating employee records needs `employees:create`.
6. **Processing** in the worker: imports are claimed with `FOR UPDATE SKIP LOCKED`; rows are
   processed in batches of `IMPORT_BATCH_SIZE` (200), one savepoint per row, through the same
   services as the UI — so plan limits, delegation and validation apply per row and a failing
   row (e.g. over the plan limit) is recorded while the rest continue. Managers that are other
   rows of the file are linked in a second pass (cycle-checked). The confirming user's **current**
   rights are re-checked at processing time; if they lost access the import stops.
   Invitation e-mails are sent after each batch commits. Progress is polled by the UI.
7. **Retry** `POST /{id}/retry` re-queues rows that failed during processing (validation errors need
   a corrected file). Imports interrupted by a crashed worker return to the queue automatically.
8. **Error report** `GET /{id}/errors.csv`: invalid and failed rows with messages. Cells starting
   with `=`, `+`, `-`, `@`, tab or carriage return are prefixed with `'` so spreadsheets do not
   execute them.

## 8. Administration overview

`GET /company/overview` (any administration permission): users by account status and pending
invitations (`users:read`), active/inactive departments, locations and teams, employees without a
manager, department or location, plan usage (`billing:read`), recent administrative audit events
(`audit:read`), imports in the last 30 days. Sections the caller may not see are `null`.

## 9. Background worker

`python -m app.scripts.worker` (the `worker` compose service, replacing `billing-worker`): polls for
queued imports every 5 s; every 5 minutes runs the billing pass, invitation expiry and recovery of
interrupted imports. Safe to run several: imports are claimed with `SKIP LOCKED`, the billing pass
takes an advisory lock.

## 10. Migration 0005

Adds the tables above and, for existing data: copies branches into `locations` (same ids) and
re-points employees; opens an assignment-history row per live employee; switches memberships from
role codes to role ids; renames membership status `inactive` → `deactivated` and records
`activated_at`; splits `org:manage` and `users:manage` into the finer permissions (system roles are
re-synced, the old codes removed). It has a downgrade (custom roles' holders fall back to Employee;
pending invitations are dropped). Back up before upgrading.
