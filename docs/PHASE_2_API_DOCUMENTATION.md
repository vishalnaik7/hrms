# Phase 2: API

Date: **7 December 2026**. Base path `/api/v1`. All endpoints are tenant APIs. They need a bearer token for the company's host and the `payroll.payroll_processing` feature. `/payroll/tax/*` also needs `payroll.tax_management`. Permission checks are made in the services, and every write is audited. Errors use the existing envelope `{"error": {"code", "message", "details"}}`. The interactive schema is at `/docs` (OpenAPI), where these appear under the tags *statutory compliance*, *statutory payroll*, *income tax* and *tax declarations*.

## New permissions

| Permission | Purpose | Default roles |
|---|---|---|
| `payroll:statutory:read` | Statutory profiles (masked), dashboard, registers, exports | Payroll admin, Finance, Company admin |
| `payroll:statutory:manage` | Edit profiles, reveal identifiers, export full identifiers | Payroll admin, Company admin |
| `payroll:compliance:manage` | Author and submit rule versions, import templates | Payroll admin, Company admin |
| `payroll:compliance:approve` | Approve, reject, end or retire rule versions | Finance, Company admin |
| `tax:declarations:review` | Review declarations and proofs, view projections | Payroll admin, Company admin |
| `tax:declare:self` | Own declaration and proofs | Every employee (self-service) |

## `/payroll/compliance`: rule versions

Router-level access requires any of `payroll:statutory:read`, `payroll:compliance:manage` or `payroll:compliance:approve`.

| Method and path | Permission | Notes |
|---|---|---|
| `GET /payroll/compliance/rules?kind=&status=` | read / manage / approve | All versions of the company |
| `GET /payroll/compliance/rules/{id}` | same | |
| `GET /payroll/compliance/templates` | manage or approve | Verified templates with sources and unconfirmed points |
| `POST /payroll/compliance/templates/{key}/import` | manage | Creates a **draft** version. `201` |
| `POST /payroll/compliance/rules` | manage | Body: `kind`, `jurisdiction`, `name`, `effective_from` (not for income tax), `effective_until`, `financial_year` (income tax, e.g. `2026-27`), `params`, `sources` [{`title`, `url` (https), `reference`, `verified_on`}], `unconfirmed` [text]. `422` when the parameters are invalid |
| `PATCH /payroll/compliance/rules/{id}` | manage | Draft or rejected only (`409 rule_locked`). Optional `version` for optimistic locking (`409 stale_version`) |
| `POST /payroll/compliance/rules/{id}/submit` | manage | Needs at least one source (`422`) |
| `POST /payroll/compliance/rules/{id}/decision` | approve | `{approve, note}`. `403 self_approval` for the creator or submitter, `409 not_submitted`, `409 rule_overlap`, and `422` when rejecting without a reason |
| `POST /payroll/compliance/rules/{id}/end` | approve | `{effective_until}` or `{retire: true}`. `409 rule_in_use` when approved payroll used it after the cut |

## `/payroll/statutory`: profiles, dashboard and registers

| Method and path | Permission | Notes |
|---|---|---|
| `GET /payroll/statutory/profiles?q=&missing=pan\|uan\|profile&page=&page_size=` | statutory:read | Paged. PAN, UAN and ESI numbers masked (`••••1234`) |
| `GET /payroll/statutory/profiles/me` | any employee | Own profile, masked |
| `GET /payroll/statutory/profiles/{employee_id}` | statutory:read, or self | Masked |
| `PUT /payroll/statutory/profiles/{employee_id}` | statutory:manage | Fields: `pan`, `uan`, `esi_number` (a value replaces the stored one, `""` clears it, and an omitted field is kept), `pf_status` auto/member/excluded, `eps` auto/yes/no, `pf_on_actual_wages`, `vpf_percent` 0–88, `pf_joined_on`, `previous_pf_member`, `previous_pf_exit_date`, `esi_status` auto/covered/exempt, `esi_disability`, `work_state`, `pt_exempt` + `pt_exempt_reason` (required when exempt), `lwf_exempt`, `tax_regime`, `metro_city`, `version`. Format checks: PAN `AAAAA9999A`, UAN 12 digits, ESI 10–17 digits |
| `POST /payroll/statutory/profiles/{employee_id}/reveal` | statutory:manage | `{identifier: pan\|uan\|esi_number, reason (≥5 chars)}` → `{identifier, value}`. Audited with the reason, never the value |
| `GET /payroll/statutory/summary?period_id=` | statutory:read | Totals by kind (and by state for PT and LWF), the PF admin charge with the establishment minimum, compliance issues, and run status. Figures come from the locked run if there is one, otherwise from the latest calculated run, marked as a draft |
| `GET /payroll/statutory/{pf\|esi\|professional-tax\|lwf\|tds}?period_id=&page=&page_size=` | statutory:read | On-screen register (masked), paged |
| `GET /payroll/statutory/{report}/export?period_id=&format=csv\|xlsx\|pdf&full_identifiers=` | statutory:read; `full_identifiers=true` needs statutory:manage | Preparation data. The title and last row say "not an official filing format". Audited (`statutory.report_exported`, with the row count and whether full identifiers were included) |

Register columns:
- **PF**: code, name, UAN, gross, EPF/EPS/EDLI wages, EE share, VPF, EPS, ER EPF, EDLI, admin, NCP days.
- **ESI**: code, name, ESI number, contribution period, payable days, wages, EE, ER.
- **PT**: code, name, state, wages, slab, amount.
- **LWF**: code, name, state, wages, EE, ER.
- **TDS**: code, name, PAN, regime, taxable this month, projected annual salary, annual tax, TDS.

## `/payroll/tax`: proofs, projections and annual TDS

| Method and path | Permission | Notes |
|---|---|---|
| `POST /payroll/tax/proofs` (multipart: `file`, `financial_year`, `item_id`, `amount`, `note`) | tax:declare:self (own declaration) | PDF or image ≤ 5 MB, checked by content and virus-scanned. The item must be declared, and the declaration must not be approved (`409 declaration_locked`). `201` |
| `GET /payroll/tax/proofs?declaration_id=&status=&mine=` | reviewer: all; others: own only | Up to 500, newest first |
| `GET /payroll/tax/proofs/{id}/file` | owner or reviewer | `404` for anyone else. Refused until the scan passes. A reviewer opening the file is audited |
| `POST /payroll/tax/proofs/{id}/review` | tax:declarations:review | `{approve, reason}`. Not one's own (`403 self_approval`). Only pending proofs (`409 reviewed`). Approval waits for a clean scan (`409 file_not_clean`). A reason is needed to reject |
| `GET /payroll/tax/calculations/me?financial_year=` | the employee | Estimate under each regime, as declared and as approved. `available: false` with a reason when the year has no approved rule |
| `GET /payroll/tax/calculations/{employee_id}?financial_year=` | reviewer, statutory:read, or self | `403` for managers |
| `GET /payroll/tax/annual?financial_year=&quarter=&format=&full_identifiers=` | statutory:read | Per-employee TDS from **approved** payroll: months, taxable salary, TDS, latest regime and annual tax. With `quarter` (1 = Apr–Jun) it is the 24Q quarter. Without `format` it returns JSON, otherwise a file (audited) |

## `/tax-declarations` (Phase 9, extended additively)

Existing clients keep working: no field was removed and `POST /{id}/review` still accepts `{approve, comment}`.

| Change | Detail |
|---|---|
| Items | `section` (e.g. `80C`, pattern `^[A-Z0-9_]{2,20}$`) and `proof_required` |
| `PUT /tax-declarations/mine` | Optional `regime` (old/new); `rent` [{`from`, `to` (YYYY-MM), `monthly_rent`, `metro`, `landlord_name`, `landlord_pan`, `address`}] where the landlord PAN is stored encrypted and returned masked; `home_loan` {`annual_interest`, `lender`, `self_occupied`}; `previous_employer` {`employer_name`, `salary`, `tds`, `pf`, `pt`}. Omitted blocks keep their saved values. Refused while the declaration is submitted, under review or approved |
| Output | Lines gain `section`, `proof_required` and `approved_amount`. The declaration gains `approved_total`, `regime`, `rent` (masked), `home_loan`, `previous_employer` and `employee_name` |
| Statuses | `draft`, `submitted`, `under_review`, `approved`, `rejected`, `resubmission_required` |
| `POST /tax-declarations/{id}/decision` | `{action: start_review\|approve\|reject\|request_resubmission, comment, approved_amounts: {item_id: amount}}`. Needs tax:declarations:review or payroll:process, and not on one's own declaration. When approving, an item without an entered amount is accepted as declared, except an item that needs proof, which is limited to the sum of its **approved** proofs (0 if none) |

## `/payroll` (existing, extended)

| Change | Detail |
|---|---|
| `PUT /payroll/settings` | `statutory_mode` (`external` default / `calculated`). `calculated` needs the tax-management feature and INR. The mode cannot change while a run is open (`409`). Also `employer_tan`, `employer_pan`, `pf_establishment_code`, `esi_employer_code`, `default_work_state` |
| Components | `statutory_bases` [pf, esi, pt, lwf, hra, basic_da] |
| Adjustments | `statutory_bases` and `taxable` (expense reimbursements are not taxable) |
| `GET /payroll/items/{id}` | Adds `employer_contributions` [{code, name, amount}] and `statutory` (breakdown per kind) |
| Runs | `statutory_mode` is `calculated` or `external` on approval. In calculated mode, `approval_blockers` no longer includes the external declaration |
| Payslips | `content.employer_contributions` and `content.statutory` (pf, esi, pt, lwf, state, employer_total, tds {financial_year, regime, legal_framework, projected_salary, annual_tax}). The statutory note matches the mode |

## Message codes on run items

| Code | Level | Meaning |
|---|---|---|
| `pf_rule_missing` | error | No approved PF version covers every day of the period |
| `esi_rule_missing` | error | No approved ESI version for the period |
| `tax_rule_missing` | error | No approved income-tax rule for the financial year |
| `pt_gender_needed` | error | The state's PT slabs depend on gender and none is recorded as male or female |
| `pt_no_state` / `pt_rule_missing` | warning | No work state, or no approved PT rule for the state |
| `lwf_rule_missing` | warning | No approved LWF rule for the state in a month when LWF may be due |
| `vpf_not_member` | warning | VPF set for a non-member |
| `pf_not_member_above_ceiling` | info | Automatic PF status and wages above the ceiling, so no PF is deducted |
| `tds_without_declaration` | info | No approved declaration, so TDS uses no declared deductions |
