# Phase 18 — Security review

Date: 13 December 2026.

**Method:**

1. Code review of every new service and router.
2. A permission and tenant matrix exercised by the backend tests, and E2E calls against the running
   stack.
3. A grep of every `audit_service.record` call in the new services, to check what goes into logs.
4. An RLS check of the migrated schema on a scratch database.

## Tenant isolation and RLS

* All 23 new tables carry `tenant_id` (NOT NULL, foreign key to `tenants`, indexed). The 0040
  migration enables RLS and creates the standard `rls_tenant` policy (company scope or system scope)
  on each of them.
* Verified on a scratch database after upgrade: `relrowsecurity` is true for 23/23 tables, and the
  `rls_tenant` policy exists on 23/23.
* The application connects as `hrms_app` (NOBYPASSRLS). The backend tests run as that role.
* Every service query also filters on `ctx.tenant_id` (defence in depth). Every by-id lookup returns
  404 for another company's id.
* **Tests.** Each `tests/test_phase18_*.py` file has a cross-tenant case (recruitment analytics, which has no tables of its own, checks that another company's records never enter the figures): Globex tokens or ids get
  404 or empty lists. A direct RLS check reads under the other tenant's scope and gets 0 rows.
* **E2E.** Globex tokens cannot open an Acme 1:1 or grievance.

## RBAC

Eleven permissions were added:

| Permission | Default holders |
|---|---|
| `payroll:compliance:validate` | Company Admin |
| `compensation:manage` | HR Admin |
| `compensation:approve` | Finance |
| `timesheets:submit` | Everyone (self-service) |
| `timesheets:approve` | Team approvers |
| `timesheets:manage` | HR Admin |
| `feedback:give` | Everyone (self-service) |
| `one_on_ones:use` | Everyone (self-service) |
| `grievances:submit` | Everyone (self-service) |
| `grievances:manage` | HR Admin |
| `grievances:confidential` | Company Admin |

Company Admin holds every tenant permission. The catalogue is frozen in migration 0040 with
`sync_catalogue`, and the downgrade restores the previous catalogue and removes the new grants.

Separation of duties is enforced in the service layer and, where possible, by database check
constraints as well:

| Rule | Service | DB constraint |
|---|---|---|
| Salary revision: approver ≠ proposer, approver ≠ employee | 403 `self_approval` / `own_compensation` | `ck_compensation_proposals_four_eyes` |
| Timesheet: approver ≠ owner | 403 | `ck_timesheets_not_self` |
| Statutory expert ≠ rule drafter, submitter or approver | 403 `self_validation` | — |
| Production statutory calculation only with every rule in force validated | 409 `validation_incomplete` | — |
| Grievance respondent can never view, handle or be assigned the case | `_handles` returns false; 403 `conflict_of_interest` on assign | `ck_grievance_cases_respondent` (respondent ≠ complainant) |

## Sensitive data handling

* **Grievances.**
  * Only grievance handlers have access. Confidential cases additionally need
    `grievances:confidential` or being the assignee.
  * The complainant sees their own case with internal messages and events removed and handler names
    masked as "Case handler".
  * No grievance data is exposed through employee, manager, directory, dashboard, report-builder or
    notification APIs. Notification bodies hold only the reference, never the subject or
    description.
  * Every handler view is audited (`grievance.viewed`).
* **Private 1:1 notes.**
  * A note is returned only to its author. The other participant gets `my_private_note: null` for
    their own note slot.
  * HR (`performance:read:all`) gets the meeting summary only: no agenda, no shared notes, no
    private notes.
  * This was verified by backend tests and by the E2E journey: the manager's and HR's responses do
    not contain the employee's note text.
* **Feedback.** It is not wired to any decision process: no domain events, and no reads from
  review, compensation or termination code. API answers carry the notice "not used to decide pay,
  promotion or employment". `manager_only` feedback is never shown to the recipient.
* **Compensation letters.** The PDF is served only to the employee or to compensation
  managers/approvers. A manager or approver download is audited (`letter_viewed`).

### Logs and audit

The audit metadata of the new services is limited to identifiers, statuses, counts, field names and
short reasons. No feedback text, note text, grievance subject, description or message, salary amount
or statutory input values are logged.

* **Checked:** each `metadata=` in `feedback_service`, `one_on_one_service`, `grievance_service`,
  `compensation_service`, `timesheet_service` and `statutory_validation_service`.
* **Exceptions:** the feedback-removal reason and the production-gate note (≤ 300 and ≤ 200
  characters), which are administrative statements, not employee content.

### Input validation

* Every request model uses bounded lengths and enums. Feedback and grievance models use
  `extra="forbid"`.
* Statutory case inputs are validated against the engine's own input models (422 with field paths).
* Money fields use `Decimal` with bounded digits.
* Dates are checked: 1st of the month, Monday week start, future 1:1 times, no future time entries,
  ranges of at most one or two years.

### Concurrency

* Advisory locks serialise: the leave-year config, manual accrual runs, grievance reference
  allocation, cycle apply, rule validation and the production toggle.
* Optimistic `version` checks protect cycles, proposals, timesheets, meetings and cases.

## Findings during the phase

| # | Finding | Severity | Status |
|---|---|---|---|
| 1 | A grievance handler named as the respondent could open the case through the handler queue (first implementation) | High | **Fixed**: `_handles` excludes the respondent; covered by a test |
| 2 | An autoflush in category save could insert a partly built row on a name clash | Low (integrity) | **Fixed**: the clash check runs before `db.add` |
| 3 | Money values in some new dict responses were serialised as floats | Low (precision) | **Fixed**: decimal strings |
| 4 | Grievance, feedback and note texts are stored in plain text columns, protected by RLS and RBAC but not field-encrypted | Informational | **Open**: same posture as other HR records; encryption at rest depends on the deployment's disk or volume encryption |
| 5 | Statutory parameters in the demo data are unconfirmed, and no expert validation is recorded | Compliance | **Blocked by design**: production statutory calculation stays disabled until a qualified expert records validations |

## E2E add-on grants

The E2E journeys for timesheets and recruitment analytics grant Acme the Projects or Recruitment
add-on through the existing platform-owner override API. Each grant:

* has a reason and a 30-minute expiry;
* is audited;
* is revoked in `finally`.

After the run, no active override remains (checked in the database: 3 projects and 2 recruitment
overrides, all revoked).

## Not covered

* No external penetration test.
* No load test for the new endpoints beyond what is in the test report.
* No legal review of statutory parameters. No compliance expert has used the validation workflow on
  real rules.
