# Growth plan (Phase 8)

Workflow automation, a custom report builder, headcount planning and advanced pre-boarding.
Entitlement keys: `workflows.workflow_automation` (existing key, now implemented),
`growth.custom_report_builder`, `growth.headcount_planning`, `growth.advanced_preboarding`. Migration
`0010` grants them to every plan version that already grants workflow automation (Growth and
Enterprise). Every endpoint checks the entitlement and permissions on the server; the UI only hides
what the API would refuse anyway.

## 1. Workflow automation

### Model

| Table | Purpose |
|---|---|
| `domain_events` | Transactional outbox. Written in the same transaction as the change it describes, so a rolled-back change leaves no event. Written only if the company has an active workflow for that trigger. Optional dedupe key (unique per company). |
| `workflows` | Name, trigger, status (`draft`, `active`, `paused`, `archived`), the editable draft and the current published version. |
| `workflow_versions` | Immutable published definitions (version 1, 2, …). |
| `workflow_executions` | One run per (workflow, event) — unique, so a duplicate event delivery creates nothing — pinned to the version current at dispatch. Status `queued`, `running`, `waiting_approval`, `waiting_until`, `succeeded`, `stopped`, `failed`; attempts, next attempt, error summary. |
| `workflow_execution_steps` | One record per (run, step): status and a short summary. |
| `workflow_approvals` | Approval tasks raised by approval steps. |

### Triggers (from real operations only)

Employee created; employee joins a department; pre-boarded employee joined; onboarding begins;
onboarding task overdue; offboarding begins; leave submitted / approved; expense submitted /
approved; asset assigned; asset return due; employee document expiring; started by another
workflow. The date-based ones (overdue task, return due within 3 days, document expiring within 30
days) are raised by the worker once per occurrence (dedupe key per item and date).
Event payloads contain only allowlisted fields (department, location, employment type, dates,
amounts, category ids) — never names, salaries or free text.

### Conditions and actions

A definition holds at most 10 conditions and 20 steps. Conditions name a field of the trigger, an
operator allowed for its type (`ref`/`enum`: equals, not equal, one of, present, absent; `number`:
equals, not equal, greater/less than; `date`: equals, before, after; `string`: equals, not equal,
contains) and a typed value; reference values must belong to the company. There is no expression
language, no SQL and nothing from a definition is executed.

Actions: in-app notification; e-mail (via the configured mail provider, generic subject); create a
checklist task on the employee's open onboarding/offboarding checklist; approval (manager, everyone
with a role, or a named user — never the employee the run is about); wait N days; audit note; start
another workflow whose trigger is "Started by another workflow". There is no action that changes
permissions, roles, payroll, employee records or employment status, deletes anything, or touches
another company.

### Engine

The worker polls every 5 seconds: `dispatch_events` turns pending events into runs (conditions are
evaluated in Python on the allowlisted payload), `run_executions` claims due runs with
`SKIP LOCKED` and executes them step by step, committing after each step.

- **Idempotency:** notifications use the dedupe key `wf:<run>:<step>`, tasks a unique source key,
  approval tasks a unique (run, step), chained events a dedupe key. A step repeated after a crash or
  retry creates nothing new; a retried run continues at the step that failed.
- **Retries:** an unexpected error re-queues the run with exponential backoff (1, 2, 4, 8 … minutes,
  capped at 60) up to `WORKFLOW_MAX_ATTEMPTS` (5); then it is `failed` (kept as the dead-letter
  record), the workflow's author is notified and an administrator can retry it. Configuration
  problems (e.g. no open checklist, no eligible approver) fail immediately without retries.
- **Limits:** chain depth `WORKFLOW_MAX_DEPTH` (3), at most `WORKFLOW_MAX_RUNNING_PER_TENANT` (5)
  running runs per company, 60 seconds per pass (a longer run is failed), a workflow cannot start
  itself and the target must use the "Started by another workflow" trigger.
- **Approvals:** the run pauses; the approver decides on *Workflow approvals*. Rejection needs a
  reason and stops the run; expiry (1–60 days) stops it too. The employee the run is about can
  never decide (`self_approval`), even if they hold the role.
- **Plan:** if the company loses the feature, pending events create no runs and due runs fail with
  an explanation.

Lifecycle in the UI: create a draft → edit the step builder → save → validate (errors and warnings
with paths, plus a plain-language preview) → publish (confirmation) → pause/resume → archive. Clone
copies the draft. Each run shows the exact version it used, read-only.

## 2. Custom report builder

Data sources and fields are defined in code (`report_builder_service.SOURCES`): employees, leave
requests, daily attendance, onboarding, expense claims, assets and travel requests. Each source names
the permissions and module feature it needs; each field its type, operators, aggregations,
whether it can be grouped and its sensitivity. *Annual CTC* is `compensation` and needs
`employees:read:compensation` — for columns, filters and totals. Fields such as date of birth,
gender, bank details or passwords are not in the catalog.

A definition holds only catalog identifiers: up to 20 columns, 10 filters, 2 groups (dates by day,
month or year), 5 totals (count, count distinct, sum, average, minimum, maximum), 3 sort keys, a
period, and a chart (table, bar, line, pie, KPI). It is compiled into a SQLAlchemy query with the
company filter always applied; there is no SQL text, column name or expression from the client.
Chart rules are validated (charts need exactly one group; a line chart a date group; a KPI one
total and no group). Previews return at most `REPORT_BUILDER_PREVIEW_ROWS` (200) rows under a
10-second statement timeout. Attendance needs a period of at most 93 days.

Reports are private to their owner. With `reports:share` the owner can share a report with chosen
company roles; viewers can run and copy it but not change it, and every run uses the viewer's own
permissions (a shared salary report fails for someone without salary access). Exports go through
the report library's queue (`report_key = "custom:<id>"`): generated by the worker, formula-safe CSV,
downloadable only by the requester, files expire after `REPORT_FILE_RETENTION_DAYS`; permissions are
re-checked when the file is generated and again when it is downloaded.

Permissions: `reports:read` to see shared reports, `reports:build` to build (HR Admin, HR
Executive, Company Admin), `reports:share` (HR Admin, Company Admin), `reports:export` to export.

## 3. Headcount planning

A scenario has a name, description, assumptions, a period (at most three years), optional
departments and locations, planned positions (title, department, location, designation, employment
type, count, target start date, status, budget per person) and expected departures per month
(optionally per department). Statuses: draft → submitted (frozen) → approved or rejected (editable
again, resubmitted as a new version) → archived. Every submission and decision stores a snapshot and
an approval record. Approvers need `headcount:approve` and may not have created or submitted the
scenario. Budgets are visible and editable only with `headcount:budget` (Finance, Company Admin); HR
edits keep budgets set by others.

Metric definitions (also returned with every dashboard response):

- **Active employees** — employees in scope who have joined by the date and not left (exit date of a
  completed or finalised offboarding; employees marked exited without one are excluded).
- **Planned positions** — sum of planned counts of positions with status "planned".
- **Filled** — real employees HR linked to those positions. **Open** = planned − filled.
- **Approved headcount** — active employees recorded at approval (baseline) + planned positions.
- **Remaining capacity** — approved headcount − active employees today (negative = over plan).
- **Forecast** for a month — baseline + planned hires with a start date by month end − expected
  departures entered up to that month. Arithmetic on entered numbers, not a prediction about any
  person; no AI, no individual attrition scores. **Actual** is shown only for past and current months.

The dashboard defaults to the approved plan covering today and breaks the numbers down by department
and location. Comparison shows two to four scenarios side by side. Planning never creates
employees or job openings; linking a position to a real employee is the only "fill".

## 4. Advanced pre-boarding

A pre-boarding record is a future joiner: no employee record, no user account, no HRMS access. One
open record per personal e-mail. Tasks come from versioned *pre-boarding templates* (the checklist
template editor's third kind; template tasks owned by "employee" become joiner tasks, due offsets
count days before joining) or are added by HR: owner (joiner or HR), kind (task, information,
document), assignee, due date, exceptions with internal notes, reopen and cancel. The record becomes
"ready" when no task is pending.

### Candidate portal

- HR sends a personal link to the personal e-mail. A 256-bit random token travels only in the URL
  fragment (never reaches server logs); only its SHA-256 is stored. It expires after
  `PREBOARDING_INVITATION_TTL_DAYS` (14), and is revoked when a new link is sent, by HR, when the
  person withdraws and when they join. Session creation is rate-limited per IP address.
- Opening the link exchanges it for a portal session token (`typ=preboarding`,
  `PREBOARDING_SESSION_MINUTES`, never beyond the invitation's expiry). The HRMS API rejects it.
  Every portal request re-checks the invitation, so revocation ends an open session immediately.
  The page removes the link token from the address bar and history; the session token is kept in
  the tab's session storage.
- The portal shows the person's own joining details, joining instructions, HR contact and joiner
  tasks only — never HR tasks, internal notes, exception notes or other people. Uploads are checked
  by content (PDF, image, DOCX, XLSX, ≤ 10 MB), stored privately, never logged by name.

### Joining

Joining is an explicit HR action, never automatic on the joining date (the worker only reminds HR
that the date has arrived or passed). HR either creates a new employee (employee code and work
e-mail; refused when an employee with the same e-mail exists) or links an existing one (e.g. a
rehire; an employee can be linked to only one record). Open tasks must be confirmed. The transition
moves uploaded documents to the employee's documents, revokes portal access, fills the planned
position when its scenario is approved and has room, raises the `employee.joined` workflow event
and, optionally, starts onboarding (a failure there is reported, the joining stays). No user account
is created and no candidate access carries over; inviting the new employee to the HRMS is a separate,
normal invitation.

### Reminders

Daily worker pass: overdue tasks notify the assignee or HR owner; tasks more than three days
overdue are escalated to everyone with `preboarding:manage`; joiners starting within three days or
whose date has passed notify HR (and the manager); joiner tasks due within two days get one e-mail
reminder each (no task details, no link token). Each is sent once (dedupe keys / `reminder_sent_at`).

## 5. Permissions

| Permission | Company Admin | HR Admin | HR Executive | Finance |
|---|:-:|:-:|:-:|:-:|
| `workflows:manage` | ✓ | ✓ | | |
| `reports:build` | ✓ | ✓ | ✓ | |
| `reports:share` | ✓ | ✓ | | |
| `headcount:read` | ✓ | ✓ | | ✓ |
| `headcount:manage` | ✓ | ✓ | | |
| `headcount:approve` | ✓ | | | ✓ |
| `headcount:budget` | ✓ | | | ✓ |
| `preboarding:read` | ✓ | ✓ | ✓ | |
| `preboarding:manage` | ✓ | ✓ | | |

Workflow approvals need no permission: the approver is whoever the workflow names, checked per task.

## 6. Configuration

| Variable | Default | |
|---|---|---|
| `WORKFLOW_MAX_ATTEMPTS` | 5 | Attempts before a run is marked failed |
| `WORKFLOW_MAX_RUNNING_PER_TENANT` | 5 | Concurrent running runs per company |
| `WORKFLOW_MAX_DEPTH` | 3 | Chain depth for "start another workflow" |
| `REPORT_BUILDER_PREVIEW_ROWS` | 200 | Preview row cap |
| `PREBOARDING_INVITATION_TTL_DAYS` | 14 | Portal link lifetime |
| `PREBOARDING_SESSION_MINUTES` | 60 | Portal session lifetime |
| `PREBOARDING_UPLOAD_MAX_BYTES` | 10485760 | Joiner upload limit |

## 7. Limitations

- Not load-tested: no throughput or concurrency figures are claimed for the workflow engine, the
  report builder or the dashboards. The engine runs in the worker process(es) with a 5-second poll.
- Workflow steps cannot branch (no if/else between steps); conditions apply to the whole workflow.
  Approval steps have a single approver kind each; there is no multi-level or parallel approval.
- The e-mail action uses the platform's mail provider; there is no SMS, chat or webhook action.
- Report builder: no joins across sources, no calculated fields, no scheduled custom reports (the
  report library schedules its own reports), one chart per report.
- Headcount: positions are planning lines only — no requisitions, job postings or recruiting
  integration; budgets are amounts per person without currency conversion.
- Pre-boarding: no e-signature of offer letters inside the portal, no SMS, no background checks; the
  portal is web only. Uploaded files are not virus-scanned unless a scanner is configured.
