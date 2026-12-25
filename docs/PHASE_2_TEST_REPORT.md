# Phase 2: test report

Date: **7 December 2026**. All runs were made on the development machine against the local Docker stack (PostgreSQL 17, Redis, MinIO, ClamAV, Mailpit). Test database: `hrms_test`, rebuilt from the migrations for each run.

## 1. Summary

| Suite | Result | Notes |
|---|---|---|
| Backend pytest (full) | **1,277 passed, 0 failed** (5 min 22 s) | Up from 1,202 after Phase 1. 75 new tests, plus 3 existing tests updated (§4) |
| Backend pytest after the final type-only fixes | **127 passed** | Statutory engines, integration, volume, payroll, people, overtime and expenses |
| mypy (`app`, run in Docker) | **No issues in 259 source files** | 11 Phase 2 type errors were fixed |
| ruff check (`app`, `tests`, `migrations`) | **All checks passed** | Phase 2 files formatted. One older file (`tests/test_workflow_branching.py`) was already unformatted and was not touched |
| Frontend `tsc -b` | **Pass** | |
| Frontend vitest | **181 passed (35 files)** | 6 new tests in `features/statutory/statutory.test.tsx`. The affected suites were run again after the last UI change: 8/8 |
| Frontend production build | **Pass** | |
| Playwright E2E (full, desktop + mobile) | **59/59 passed** | Against the rebuilt stack with migration 0034 applied |
| Playwright E2E, new `statutory.spec.ts` | **2/2 passed** | Read-only, so the demo data is not changed |
| Migration 0034 | Upgrade, downgrade and upgrade pass on a scratch database. Model-vs-schema comparison: **0 differences**. Dev database upgraded 0033 → 0034 (no downgrade) | |
| Volume | **2,000 employees in 18.0 s (≈111/s)** in calculated mode | §3 |

## 2. New tests

### `tests/test_statutory_engines.py` (57 tests): pure calculators

| Class | Tests | What they prove |
|---|---|---|
| `TestPFOfficialExamples` | 8 | EPFO FAQ Q7 scenarios A, B and C (split September 2026, paise) and the Q13 full-month table (rupee): exact match |
| `TestPFRules` | 11 | Automatic membership by ceiling; excluded; joining mid-month; EPS at and before 58; VPF; mid-month revision; missing rule for part of a month is an error; slicing by versions; invalid parameters refused; every template validates |
| `TestESI` | 9 | Rates; rounding up; ceiling; disability ceiling; coverage decided at the start of the contribution period; overtime; low daily wage exemption; joining and exit; contribution periods |
| `TestProfessionalTax` | 13 | Maharashtra schedule (9 cases including February and women); year total ₹2,500; annual cap; gender required; half-yearly state |
| `TestLWF` | 3 | Months, wage conditions, percentage with cap (fixture) |
| `TestIncomeTax` | 13 | Slabs and cess; rebate and marginal relief; standard deduction; old-regime caps and HRA; new regime ignores old deductions; senior slabs; surcharge with and without relief; previous employer; monthly TDS averaging; FY helpers; slab validation (all on a labelled fixture, not law) |

### `tests/test_statutory_payroll.py` (17 tests): through the API

| Class | Tests |
|---|---|
| `TestRules` | Four eyes (Finance cannot author, Payroll admin cannot approve), rejection needs a reason, approved versions are immutable, overlap refused; invalid parameters, missing sources and PT without a state refused; access for employee, manager and HR admin (403) and another company (404) |
| `TestCalculatedRun` | A missing tax rule is an error, never a guess; automatic PF above the ceiling is explained; a full month with exact PF/EPS/EDLI/admin, PT and TDS; employer contributions kept out of net; contribution rows; LWF warning acknowledged; approval without the external declaration; payslip statutory summary; `rule_in_use` on retire; dashboard totals, PF admin minimum ₹500, `uan_missing`; register; CSV export labelled and audited; annual TDS; a profile change after calculation gives `inputs_changed`, and recalculation removes PF; the mode cannot change while a run is open |
| `TestProfiles` | Encrypted at rest (raw column checked), masked output, format validation, own profile masked, manager 403, Finance cannot reveal, reveal audited without the value; cross-tenant 404 |
| `TestDeclarationsAndProofs` | Proof upload; rejection needs a reason; double review refused; approved amount limited to the verified proof (₹60,000 of ₹1,00,000 declared); upload refused after approval; projection unavailable without a rule, then available with the selected regime; proofs private (manager and other company 404, manager list empty, employee and manager cannot review, manager cannot see the projection); a proof for an undeclared item is refused |
| `TestReportAccess` | Summary, export and annual TDS give 403 for employee, manager and HR executive; full identifiers need the manage permission |

### `tests/test_statutory_volume.py` (1 test)
2,000 employees inserted in bulk with mixed salaries (₹10,000–₹64,000 basic, half male and half female), PF, ESI and Maharashtra PT templates approved, and a fixture tax rule. Processed by the worker in batches of 200. The test asserts:
- 0 errors;
- a TDS row for every employee;
- PF, ESI and PT rows present;
- gross − deductions = net for every item.

### Frontend `src/features/statutory/statutory.test.tsx` (6 tests)
- Compliance approver approves a rule and sees the "no income-tax rule" warning, and is not offered authoring.
- Template import creates a draft.
- Profiles are masked; reveal asks for a reason, and stored identifiers are never placed in inputs.
- Dashboard totals, the PF admin minimum, issues and the preparation-data label.
- Proof cannot be verified before the scan passes, and rejection sends the reason.
- The tax estimate explains that it is unavailable without a rule.

### E2E `e2e/statutory.spec.ts` (2 tests)
- The payroll admin sees compliance rules, the specialist warning, verified templates and masked profiles.
- The employee gets 403 on compliance, profiles and annual TDS, has no menu entry, and the estimate says no approved rule exists.

## 3. Performance

| Measure | Value |
|---|---|
| Employees | 2,000 (one company) |
| Mode | calculated (PF, ESI, PT, TDS) |
| Path | worker (`process_pending_runs`), batches of 200 |
| Time | **18.0 s** (≈111 employees/s) |
| Memory | Per-run rule context, plus per-batch data. Nothing loads the whole company |

This is a sanity check on a development laptop with the test database, not a capacity claim. Load testing at production volume (for example 5 lakh employees across tenants) was not performed.

## 4. Existing tests changed (expectations that Phase 2 deliberately changes)

| Test | Before | After | Why |
|---|---|---|---|
| `test_auth.py::test_me_includes_linked_employee` | Employee permission list | Adds `tax:declare:self` | New self-service permission |
| `test_entitlements.py::test_unimplemented_features_are_reported_as_coming_soon` | Used `payroll.tax_management` as the "not implemented" example | Uses `ai.document_processing`; asserts tax management is allowed | The feature was implemented in Phase 2 |
| `test_plans.py::test_feature_matrix_lists_registry_with_plans` | `tax_management.implemented is False` | `True`; `projects.resource_planning` is still `False` | Same |

No other existing test was changed. All 59 earlier E2E tests pass unchanged.

## 5. Defects found and fixed during testing

| Defect | Fix |
|---|---|
| `calc_version` `2026.10-1+st2026.12-1` exceeded `String(20)` | `STATUTORY_VERSION` shortened to `26.12-1`. No migration was needed |
| Reports selected `Employee.full_name`, which is a Python property, not a column | SQL expression `coalesce(display_name, first_name ‖ ' ' ‖ last_name)` |
| CSV exports lost the "preparation data" label (CSV has no title) | A note row is added at the end of every export. It is excluded from the audited row count |
| Automatic PF above the ceiling gave no explanation | Info message `pf_not_member_above_ceiling` |
| Template sources have `description`, not `title`, so the UI showed blank links | The UI shows the title, then the description, then the URL |
| 11 mypy errors (types only) | Annotations; no behaviour change |

## 6. Not tested

- Live government portals (EPFO, ESIC, TRACES, state PT): there is no integration.
- Official file-format validation (ECR text file, FVU for 24Q, Form 16 PDF): the schemas were not available.
- Load testing at production scale, and a penetration test.
