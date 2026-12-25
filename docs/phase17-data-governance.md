# Phase 17 — Data Governance

All features below are tenant-scoped (RLS plus explicit `tenant_id` filters), permission-gated
and audited. **Nothing is deleted automatically.**

## 1. Data classification registry

* `GET /privacy/classification` requires `audit:read` or `privacy:manage`.
* It is a machine-readable list of the HR data the product holds. Each entry has:
  * area and field;
  * class: `public` / `internal` / `confidential` / `restricted`;
  * who can access it, and notes.
* Examples: bank account and statutory IDs are restricted (masked, reveal audited);
  compensation is restricted (payroll permissions); attendance selfies and locations are
  restricted (retention period).
* The registry is code (`governance_service.CLASSIFICATION`), reviewed with each release. It
  describes the controls that are already enforced elsewhere. It does not create them.

## 2. Employee data access history

* `GET /privacy/employees/{id}/access-history` requires `audit:read`.
* It lists audit entries about one employee (resource = the employee, or metadata names them):
  * who: the actor's e-mail;
  * what: the action, e.g. sensitive field revealed, profile updated, export;
  * when; and the request id.
* **Values are never returned.** It answers "who looked at or changed my record", not "what
  the record says".

## 3. Privacy requests

* Endpoints: `/privacy/requests` (`privacy:manage`).
* Request types: access, correction, erasure, export, restriction or objection.
* A request concerns an employee, or a named person who is not an employee.
* References run `PRQ-000001…` per company. The due date defaults to received + 30 days; it can
  be set, but never before the received date.
* Status: received → in_progress → completed | rejected. Closing needs a written outcome.
* An overdue flag is shown when it is past due and still open.
* **The request is a tracking record.** Carrying it out (correcting data, producing an export)
  is done by a person in the relevant module, then recorded here. The product does not erase
  data automatically.
* **Erasure cannot be completed while a legal hold is active** (`409 legal_hold`).
* The assignee must be a member of the same company.

## 4. Legal hold

* Endpoints: `/privacy/legal-holds` (`privacy:manage`).
* Placing a hold needs a matter and a reason. Releasing it needs a reason. Both are audited.
* While a hold is active:
  * retention jobs skip the employee: attendance selfie and location purges use
    `governance_service.not_held`;
  * erasure requests cannot be completed;
  * the employee row cannot be deleted (`ON DELETE RESTRICT`).
* Released holds are kept, never deleted, so the history stays complete.

## 5. Retention

* Existing retention jobs were reviewed:
  * attendance verification media follows its retention period;
  * the audit log is retained and sealed (Phase 15).
* Phase 17 adds the legal-hold exception to the verification purge. It is tested in two places:
  * `test_phase17_governance.py`: the `not_held` SQL condition excludes a held employee;
  * `test_verification.py::test_retention_skips_employees_under_legal_hold_until_released`:
    the photo and coordinates survive a purge 200 days later while the hold is active, and are
    erased by the next purge after the hold is released.

## 6. Tenant export and deletion

The procedure is designed only (see `phase17-tenant-administration.md` §6). It is not
implemented.

## 7. UI

* `/admin/privacy` is shown to `privacy:manage` and/or `audit:read`, with a section per
  permission:
  * record a request;
  * the open requests, with the outcome field;
  * legal holds, with an inline release reason;
  * the access-history lookup;
  * the classification table.
* An auditor sees only the access history and the classification (covered by a vitest).
