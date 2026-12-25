# Phase 18 — API documentation

All paths are under `/api/v1` and require a Bearer token. The company comes from the host, and
row-level security confines every query to it.

**Errors** use the existing shape:

```json
{ "error": { "code": "...", "message": "...", "details": [...] } }
```

| Status | Meaning |
|---|---|
| 422 | Validation failed; `details[].field` names the field |
| 403 | No permission, self-approval, or conflict of interest |
| 404 | Not found, including another company's records or a case the user may not see |
| 409 | State conflict (`code` explains it) |
| 403 `entitlement_denied` | The plan does not include the feature |

**Lists** return `{items, total, page, page_size}` and accept `page` and `page_size`.

**Money** is returned as a decimal string.

Existing endpoints keep their contracts. The new fields are optional with defaults:

* `leave_policies`: `accrual_basis`, `proration`, `max_balance`;
* projects: `client_name`, `billable_default`;
* `time_entries`: `billable`;
* `RunOut`: `statutory_validation`;
* `PayrollSettingsOut`: `statutory_production_*`.

## 1–2. Leave year and accruals (feature `attendance.leave_management`)

| Method and path | Who | Notes |
|---|---|---|
| `GET /leave/year` | Anyone with leave access | Returns `current`, `next` (with a `transition` flag), `configs` and `history` |
| `POST /leave/year/configs` | `leave:manage` | Body: `{start_month 1–12, effective_from (1st of that month), note?}`. 422 for a wrong day or month, or for backdating over a ledger; 409 `leave_year_exists` |
| `DELETE /leave/year/configs/{id}` | `leave:manage` | Future configs only |
| `POST /leave/accruals/run` | `leave:manage` | Runs the leave jobs now. Idempotent: returns `credited` and `capped` counts and never credits a period twice |
| `GET /leave/accruals/runs` | `leave:manage` | Run log |
| `GET /leave/accruals/history?employee_id=&leave_type_id=` | Self, or reporting-line or all-leave visibility | Per period: `period_key`, `basis`, `entitled`, `credited` and `capped` |
| `POST /leave/types/{id}/policies` (existing) | `leave:manage` | Adds `accrual_frequency: quarterly`, `accrual_basis`, `proration` and `max_balance` |

## 3. Statutory validation (feature `payroll.payroll_processing`)

The prefix is `/payroll/compliance`.

| Method and path | Who | Notes |
|---|---|---|
| `GET /validation` | `payroll:statutory:read`, `payroll:compliance:manage`, `payroll:compliance:approve` or `payroll:compliance:validate` | Per approved rule in force: `state` (`validated`, `rejected` or `not_validated`), last run and validation. Also returns `production_enabled`, `ready_for_production` and the `disclaimer` |
| `GET /validation/export?format=csv\|xlsx\|pdf` | Same | Evidence report |
| `GET /validation/cases?kind=&jurisdiction=&status=` | Same | Worked examples |
| `POST /validation/cases` | `payroll:compliance:manage` or `payroll:compliance:validate` | Body: `{kind, jurisdiction, name, inputs, expected, source}`. Inputs are validated against the engine's input model, and expected keys against its outputs (422) |
| `PATCH /validation/cases/{id}` | Same | Edit a case |
| `POST /validation/cases/{id}/retire` | Same | Retire a case |
| `POST /rules/{id}/validation-runs` | `payroll:compliance:manage`, `payroll:compliance:approve` or `payroll:compliance:validate` | Runs the real engine on the active cases; stores per-case differences and the parameter hash |
| `GET /rules/{id}/validation-runs` | Read permissions | Run history |
| `POST /rules/{id}/validations` | `payroll:compliance:validate` | Body: `{outcome, validation_run_id?, validator_name, qualification, organisation?, scope, evidence[]}`. 403 `self_validation`; 409 `validation_run_required` (`validated` needs a passing run on the current parameters); 409 `not_approved` |
| `POST /validations/{id}/revoke` | `payroll:compliance:validate` | Body: `{reason}` |
| `POST /validation/production` | `payroll:compliance:validate` | Body: `{enable, note}`. 409 `validation_incomplete` unless every rule in force is validated; 409 `already_enabled` or `not_enabled` |

## 4. Compensation (feature `payroll.payroll_processing`)

The prefix is `/compensation`.

| Method and path | Who | Notes |
|---|---|---|
| `GET /cycles?status=` | `compensation:manage` or `compensation:approve` | List cycles |
| `POST /cycles` | `compensation:manage` | Body: `{name, effective_date, department_ids[], designation_ids[], employment_types[], min_service_months?, budget_percent?, note?}`. 409 `cycle_exists` |
| `GET /cycles/{id}` | Same as list | One cycle |
| `PATCH /cycles/{id}` | `compensation:manage` | Draft only, with `version` |
| `POST /cycles/{id}/transition` | `compensation:manage` | Body: `{to: open\|closed\|cancelled}` |
| `POST /cycles/{id}/apply` | `compensation:manage` | Creates new salary configurations for approved proposals. 409 `pending_decisions`, `period_locked`, `salary_changed` |
| `GET /cycles/{id}/eligible?q=` | `compensation:manage` | Employees matching the filters, with current monthly fixed pay |
| `GET /cycles/{id}/budget` | Managers and approvers | Eligible total, budget, and proposed vs approved increase |
| `GET /cycles/{id}/events` | Managers and approvers | Cycle history |
| `GET /cycles/{id}/proposals?status=` | Managers and approvers | List proposals |
| `POST /cycles/{id}/proposals` | `compensation:manage` | Body: `{employee_id, change_type: percent\|fixed, change_value, justification?}`. 403 `own_compensation`; 409 `proposal_exists`; 422 for a change outside −50…200 % |
| `PATCH /proposals/{id}` | `compensation:manage` | Draft or rejected proposals; returns it to draft |
| `POST /proposals/{id}/submit` | `compensation:manage` | Open cycle and a justification required |
| `POST /proposals/{id}/withdraw` | `compensation:manage` | Withdraw a proposal |
| `POST /proposals/{id}/decision` | `compensation:approve` | Body: `{approve, comment?}`. 403 `self_approval` (proposer) or own pay; a rejection needs a comment |
| `GET /my-letters` | Any employee | Own applied revisions |
| `GET /proposals/{id}/letter` | The employee themselves, or managers and approvers | PDF; access is audited |

## 5–6. Timesheets and billable hours (feature `projects.project_management`)

The prefix is `/timesheets`.

| Method and path | Who | Notes |
|---|---|---|
| `GET /week?week_start=` (a Monday) | `timesheets:submit` | Own week: entries, per-day minutes, status and `editable` |
| `GET /tasks?q=` | `timesheets:submit` | Tasks the user can log on |
| `POST /entries` | `timesheets:submit` | Body: `{task_id, work_date, minutes 1–1440, note?, billable?}`. 409 `week_locked` or `period_locked`; 422 for a future date |
| `PATCH /entries/{id}` | Own entries in an editable week | Edit an entry |
| `DELETE /entries/{id}` | Own entries in an editable week | Delete an entry |
| `POST /submit` | `timesheets:submit` | Body: `{week_start, version?}`. 422 for an empty week |
| `GET /?status=&week_start=&employee_id=&mine=` | Reporting line (`timesheets:approve`) or all (`timesheets:manage`) | List timesheets |
| `GET /{id}` | Same | Includes events |
| `POST /{id}/decision` | `timesheets:approve` (reporting line) or `timesheets:manage` | Body: `{approve, comment?}`. 403 on one's own sheet; a rejection needs a comment |
| `POST /{id}/reopen` | `timesheets:manage` | Body: `{reason}` |
| `GET /settings` | Anyone with the feature (the lock date affects everyone logging time) | Lock date |
| `PUT /settings` | `timesheets:manage` | Body: `{lock_before}` |
| `GET /rates` | `projects:budget` | List rates |
| `POST /rates` | `projects:budget` | Body: `{project_id?, user_id?, hourly_rate, currency, effective_from}` |
| `DELETE /rates/{id}` | `projects:budget` | Delete a rate |
| `GET /billable?from=&to=&group_by=project\|employee\|client&project_id=&format=` | `projects:budget` or `timesheets:manage` | **Approved weeks only.** `not_yet_billable_minutes` covers the rest. Amounts and `unrated_minutes` only with `projects:budget`. Range ≤ 1 year |

## 7. Feedback (feature `performance.performance_reviews`)

The prefix is `/feedback`.

| Method and path | Who | Notes |
|---|---|---|
| `POST /` | `feedback:give` | Body: `{recipient_employee_id, kind, visibility: shared\|manager_only, body 3–4000, request_id?}`. Feedback for oneself is refused (422) |
| `GET /?scope=received\|given\|team\|all` | `feedback:give`; `all` needs `performance:read:all` | Received shows shared feedback only. Each list carries `notice` |
| `GET /summary?employee_id=` | Self, the reporting line or HR | Counts only, plus the notice |
| `GET /colleagues?q=` | `feedback:give` | Name lookup; no other employee data |
| `POST /requests` | `feedback:give` | Create a feedback request |
| `GET /requests?direction=incoming\|outgoing` | `feedback:give` | List requests |
| `POST /requests/{id}/decline` | `feedback:give` | Decline a request |
| `POST /requests/{id}/cancel` | `feedback:give` | Cancel a request |
| `DELETE /{id}` | `performance:manage` | Body: `{reason}`; audited |

## 8. 1:1 meetings (feature `performance.performance_reviews`)

The prefix is `/one-on-ones`.

| Method and path | Who | Notes |
|---|---|---|
| `POST /` | `one_on_ones:use` | Body: `{with_employee_id, scheduled_at (future), duration_minutes, recurrence, title?, agenda[]}`. 403 `not_in_reporting_line` |
| `GET /?scope=upcoming\|past\|all\|company` | Participants; `company` needs `performance:read:all` | List meetings |
| `GET /{id}` | Participants get the full view plus **their own** private note | HR gets a summary only: no notes and no agenda |
| `PATCH /{id}` | Participants | Agenda, shared notes, time, `version` |
| `PUT /{id}/private-note` | Participants | Author-only note |
| `POST /{id}/action-items` | Participants | The owner must be a participant |
| `POST /action-items/{id}` | Participants | Body: `{done}` |
| `POST /{id}/complete` | Participants | Completes the meeting and schedules the next one in a series |
| `POST /{id}/cancel` | Participants | Body: `{series}` |

## 9. Recruitment analytics (feature `recruitment.candidate_management`)

`GET /recruitment/analytics?from=&to=&requisition_id=&department_id=&format=`

* Who: `recruitment:read` gets company scope; a hiring manager gets their own requisitions only.
* The range is at most two years, filtered on application date.
* Every figure is derived from stored records: funnel by stage events, sources, time to hire and
  time to fill (median and average), hires by department, offers, interviews per hire, open
  requisitions and their age, and the top rejection reasons.
* `format` returns CSV, XLSX or PDF.

## 10. Grievances (no plan gate)

The prefix is `/grievances`.

| Method and path | Who | Notes |
|---|---|---|
| `GET /categories` | `grievances:submit` or handlers | List categories |
| `POST /categories` | `grievances:manage` | Body: `{name, description?, sla_days, sensitive, status}` |
| `PUT /categories/{id}` | `grievances:manage` | Same body |
| `POST /cases` | `grievances:submit` | Body: `{category_id, subject 5–200, description 20–10000, respondent_employee_id?, confidential, priority}`. Sensitive categories force `confidential` |
| `GET /mine` | Complainant | Own cases only |
| `GET /cases?status=&category_id=&priority=&assigned_to_me=&overdue=` | Handlers | Confidential cases need `grievances:confidential` or being the assignee; the respondent never sees the case |
| `GET /cases/{id}` | Complainant view or handler view | The complainant view hides internal messages and events and masks handler names. 404 for anyone else |
| `PATCH /cases/{id}` | Handlers | Priority; confidentiality needs `grievances:confidential`; 409 when unmarking a sensitive case |
| `POST /cases/{id}/transition` | Handlers | Body: `{action: acknowledge\|investigate\|resolve\|close\|reject, note?, version?}`. Resolve and reject need a note |
| `POST /cases/{id}/assign` | Handlers | Only confidential holders can take confidential cases; never the respondent |
| `POST /cases/{id}/messages` | Complainant or handlers | Body: `{body, internal}`. `internal` is for handlers only |
| `POST /cases/{id}/withdraw` | Complainant | Withdraw an open case |
| `POST /cases/{id}/reopen` | Complainant | Resolved cases only; body: `{reason}` |
| `GET /report` | Handlers | Counts only; `includes_confidential` |
| `GET /handlers?confidential=` | Handlers | Assignable handlers |
