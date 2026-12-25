# Phase 2: Indian statutory payroll and compliance engine — close-out

Date: **7 December 2026**.

> **Status of the phase: engineering complete; statutory configuration Awaiting Compliance Approval.**
> The product is **not** production-compliant. It may be called so only after a **qualified Indian payroll compliance specialist** has reviewed and approved the rule data and the open points in `PHASE_2_COMPLIANCE_VALIDATION.md` §4. Income-tax rules are not shipped at all, so TDS cannot be calculated until the specialist enters and approves them.

## 1. What was built

Phase 2 extends the existing payroll. It is not a separate application, and the existing payroll architecture was not rewritten.

- **The existing flow is unchanged by default.** `statutory_mode = external` is the default, so payroll works as before. A company opts in to `calculated` mode.
- **Rates are data, not code.** Rates live in `statutory_rule_sets`. Each version is effective-dated, cites its sources and needs four-eyes approval. Templates are imported only as drafts.
- **Missing rules are never guessed.** A missing PF, ESI or TDS rule stops the run with an error. A missing PT or LWF rule raises a warning that the processor must acknowledge.
- **Employer contributions are kept separate.** They are stored in `employer_contributions` and `statutory_contributions` and are never taken from net pay.
- **Identifiers are protected.** They are encrypted, masked, revealed only with RBAC and audit, never logged, and isolated per tenant.
- **Proofs are approved only by a reviewer.** Approval needs a clean malware scan. The approved amount follows the reviewer's decision, not the presence of a file.

Details: `PHASE_2_PAYROLL_ARCHITECTURE.md`, `PHASE_2_STATUTORY_RULES.md`, `PHASE_2_API_DOCUMENTATION.md`, `PHASE_2_DATABASE_SCHEMA.md`, `PHASE_2_SECURITY_AUDIT.md`, `PHASE_2_COMPLIANCE_VALIDATION.md`, `PHASE_2_TEST_REPORT.md`. The pre-work audit is in `PHASE_2_EXISTING_PAYROLL_AUDIT.md`.

## 2. Feature classification

| # | Feature | Status | Evidence / reason |
|---|---|---|---|
| 1 | Audit of the existing payroll | **Complete** | `PHASE_2_EXISTING_PAYROLL_AUDIT.md` |
| 2 | Rule store: versions, effective dates, sources, four-eyes approval, overlap and in-use protection | **Complete** | `TestRules`; migration 0034 |
| 3 | EPF / EPS / EDLI / admin calculator (ceiling, membership, EPS age 58, VPF, mid-month slices) | **Complete** (engineering) | 19 engine tests; EPFO FAQ Q7 and Q13 vectors match exactly |
| 3a | PF rule data (templates) | **Awaiting Compliance Approval** | Imported as drafts; open points 2–4 and 10 |
| 4 | ESI calculator (ceiling, disability, contribution period, low daily wage) | **Complete** (engineering) | 9 engine tests |
| 4a | ESI rule data | **Awaiting Compliance Approval** | Rounding up is unconfirmed (open point 5) |
| 5 | Professional Tax calculator (monthly, February, gender slabs, annual cap, half-yearly) | **Complete** (engineering) | 13 engine tests |
| 5a | Maharashtra PT data | **Awaiting Compliance Approval** | mahagst schedule matched |
| 5b | PT data for other states | **Blocked** | No verified official source. The specialist must enter it |
| 6 | LWF calculator | **Complete** (engineering) | 3 engine tests, fixture only |
| 6a | LWF rule data (all states) | **Blocked** | No verified source |
| 7 | Income-tax / TDS calculator (both regimes, rebate, marginal relief, surcharge, cess, HRA, previous employer, monthly averaging) | **Complete** (engineering) | 13 engine tests on a labelled fixture |
| 7a | Income-tax rule data (FY 2025-26, tax year 2026-27 under the Income-tax Act, 2025) | **Blocked** and **Awaiting Compliance Approval** | Official sites unreachable during the work. No slab or limit was invented. Runs without a rule stop with `tax_rule_missing` |
| 7b | Mid-year go-live: import of opening YTD salary and TDS | **Not Started** | TDS is understated for a company that starts mid-year (open point 9) |
| 8 | Statutory payroll in the run: wage bases from component tags, contribution rows, fingerprint, mode lock, payslip summary | **Complete** | `TestCalculatedRun`; 2,000-employee volume test |
| 9 | Employee statutory profiles (PAN/UAN/ESI encrypted, masked, audited reveal) | **Complete** | `TestProfiles` |
| 10 | Tax declarations: regime, sections, rent, home loan, previous employer, review decision with approved amounts | **Complete** | `TestDeclarationsAndProofs`; Phase 9 tests still pass |
| 11 | Investment proofs: upload, scan, review, reject with reason, history, no automatic approval | **Complete** | `TestDeclarationsAndProofs` |
| 12 | Employee tax projection (declared vs approved, both regimes) | **Complete** (engineering) | Returns "unavailable" until an income-tax rule is approved |
| 13 | Statutory dashboard, issues, registers (PF, ESI, PT, LWF, TDS) | **Complete** | `TestCalculatedRun`, vitest |
| 14 | Exports CSV / XLSX / PDF, masked by default, full identifiers audited | **Complete** | Labelled as *preparation data* |
| 15 | Annual and quarterly TDS summary (locked runs) | **Complete** (preparation data) | `TestCalculatedRun` |
| 16 | Official filing files: ECR text, ESI return, Form 24Q / FVU, Form 16 | **Not Started** | Official schemas were not available or validated. Exports are not filing formats |
| 17 | Government portal integration (EPFO, ESIC, TRACES, state PT) | **Blocked** | Needs authorised credentials, validated schemas and end-to-end verification |
| 18 | Frontend: statutory compliance pages, profiles, rules, proofs, declarations, settings, employer contributions | **Complete** | vitest 181/181; E2E 61/61 |
| 19 | RBAC: 6 new permissions, system roles, employee self-declare | **Complete** | `TestReportAccess`, `test_auth.py` |
| 20 | Security review of the Phase 2 code | **Complete** (internal) | `PHASE_2_SECURITY_AUDIT.md`. No high-severity finding |
| 20a | Penetration test / external review | **Not Started** | |
| 21 | Performance | **Partially Implemented** | 2,000 employees in 18 s. No production-scale load test |
| 22 | Production compliance sign-off | **Awaiting Compliance Approval** | Specialist review required |

## 3. Changes

### Migration
`migrations/versions/20261207_0034_statutory_payroll.py` (0033 → 0034). It adds:
- 4 tables;
- columns on 7 existing tables;
- 6 permissions;
- the `tax_management` feature flag.

Two backfills run, and neither deletes data:
- expense adjustments are set to `taxable = false`;
- lines of already-approved declarations get `approved_amount = amount`.

No earlier migration was changed. The upgrade → downgrade → upgrade round trip passes on a scratch database, and the model-vs-schema comparison finds 0 differences.

### Backend
- **New:**
  - `app/statutory/` (rules, pf, esi, pt, lwf, income_tax, templates)
  - `app/models/statutory.py`
  - `app/services/statutory_payroll.py`, `statutory_rules_service.py`, `statutory_profile_service.py`, `tax_service.py`, `statutory_reports_service.py`
  - `app/api/v1/statutory.py`
- **Extended:**
  - `app/models/payroll.py`, `app/models/people.py`
  - `app/services/payroll_service.py` (statutory step and fingerprint)
  - `app/api/v1/people.py` (declaration fields, decision endpoint)
  - `app/schemas/payroll.py`
  - the permission catalogue
  - `app/main.py`

### Frontend
- **New:** `src/api/statutory.ts`, `src/features/statutory/StatutoryPages.tsx` and its tests, `e2e/statutory.spec.ts`.
- **Extended:**
  - `PeoplePages.tsx` (declarations, proofs, tax estimate)
  - `PayrollPages.tsx` (statutory bases, settings, mode banner, employer contributions)
  - `api/people.ts`, `api/time.ts`, `types/time.ts`
  - `utils/permissions.ts`, `routes/router.tsx`, `layouts/AppLayout.tsx`

### APIs
- 21 new routes under `/api/v1/payroll/compliance`, `/payroll/statutory` and `/payroll/tax`.
- `POST /api/v1/tax-declarations/{id}/decision`.
- See `PHASE_2_API_DOCUMENTATION.md`.
- Declarations stay at their existing path `/tax-declarations`, not `/payroll/tax/declarations`, so existing clients are not broken.

## 4. Verification

| Check | Result |
|---|---|
| Backend pytest | 1,277 passed |
| mypy / ruff | clean |
| vitest / tsc / build | 181 passed / pass / pass |
| Playwright E2E | 59 existing + 2 new = 61 passed |
| Migration round trip and drift | pass / 0 differences |
| Volume | 2,000 employees, 18.0 s |

## 5. Remaining work (in priority order)

1. **Compliance specialist review.**
   - Approve the PF, ESI and Maharashtra PT drafts.
   - Enter and approve the income-tax rules for each financial year, LWF, and PT for other states.
   - Answer the 11 open points.
2. **Opening YTD import** (salary, TDS, previous employer) for companies that go live mid-year.
3. **Official filing formats.**
   - Build ECR, ESI, 24Q (FVU) and Form 16 against validated official schemas.
   - Call them filing formats only after validation.
4. **Portal integration.** Only with authorised credentials and verified end-to-end runs.
5. **Load test at production scale and an external penetration test.**
6. **Streamed or paged XLSX/PDF and full-identifier exports** for very large tenants.
7. **Not modelled yet:** the PF reduced 10 % rate for notified establishments, and the handling of PT gender slabs for employees not recorded as male or female (currently an error until decided).

No deployment was made. The development database was upgraded to 0034, and no existing payroll data was deleted.
