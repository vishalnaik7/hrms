# Phase 19 Batch 4 — Test report

All results below are from runs on 2026-12-13 on the local stack: Postgres 17 (test DB `hrms_test`), Redis and MinIO, plus the rebuilt Docker images for E2E. Nothing was run on staging or production.

## Database migration 0044

| Check | Result |
|---|---|
| Scratch round trip 0043 → 0044 → 0043 → 0044 | RLS tables 278 → 289 → 278 → 289; permissions 178 throughout |
| Model vs database comparison after upgrade | 0 differences |
| Dev DB `hrms` upgrade | before `0043`, 153 tenants, 60143 employees, 278 RLS tables, 178 permissions; after `0044`, 153, 60143, 289, 178 |

## Backend (pytest)

| File | Tests | Passed | What it covers |
|---|---|---|---|
| `tests/test_phase19_mfa.py` | 7 | 7 | encrypted secret and hashed codes; login needs the second factor; invalid and replayed codes; recovery codes; attempt limits; cross-tenant challenge; required policy forces setup and blocks disabling; disable and regenerate need reauth; admin reset rules; RFC 6238 vector |
| `tests/test_phase19_payroll_exports.py` | 7 | 7 | approved run required; maker-checker; encrypted file; masking; duplicate lines; unverified accounts excluded; bank detail change blocks approval; payroll untouched; GL balance, split, duplicate, unmapped and unapproved, deductions |
| `tests/test_phase19_expense_extras.py` | 6 | 6 | PDF read but unverified until confirmed; no auto-approval; images have no live OCR; duplicate flags; scan privacy; server-computed mileage amount; evidence rule; manager approval |
| `tests/test_auth_required.py` | 2 | 2 | the new public `/auth/mfa/*` routes are allowlisted; every other route still needs auth |

**Other backend checks**

| Check | Result |
|---|---|
| Sign-in regression: `test_auth`, `test_billing_security`, `test_invitations`, `test_phase1_security`, `test_sso_otp` (plus `test_auth_required`) | 80 passed. `test_auth_required` failed in that run until the allowlist fix, then passed 2/2. |
| **Full backend suite** | **1506 passed, 7 skipped, 0 failed** (11 min 53 s). The skips are `test_scanning.py`, which needs a running ClamAV and is a pre-existing condition. |
| ruff check and ruff format | clean (470 files) |
| mypy `app` | clean (342 files) |

One combined run of the three new files stalled with no output for over 10 minutes and was stopped. Re-run with a faulthandler timeout, the same files passed 20/20 in 30 s, both individually and together. The stall could not be reproduced, and it is recorded rather than hidden.

## Frontend

| Check | Result |
|---|---|
| vitest | 268/268 (44 files). New: `phase19-mfa-login.test.tsx` (2), `phase19-finance.test.tsx` (7) |
| `tsc -b --noEmit` | clean |
| `npm run build` | OK. The main chunk is 599.28 kB, under the 600 kB warning. It was 605.9 kB before the MFA sign-in step was split into its own module. |

## E2E (Playwright, `e2e/phase19-finance.spec.ts`)

| Test | Result |
|---|---|
| Two-step verification: enrol in the browser, password alone refused, replayed code refused, fresh code signs in, clean-up | **passed** |
| Clean-up guard: demo employee left without MFA | **passed** |
| Bank salary file: maker prepares, a different approver generates, GL preview | **skipped**. The demo company has no approved payroll run. Approving one only for a test would permanently change demo payroll data, so it was not done. The flow is covered by backend tests. |
| Receipts and mileage: photo receipt stored unverified with "not read automatically", discard; mileage page states no location tracking | **passed** after a selector fix |

**What happened during the E2E runs**
1. **First run:** 1 passed, 1 skipped, 1 failed. The receipts test's heading selector matched two headings, which was a test bug. It was made exact.
2. **Second run, inside 15 minutes:** the MFA test's clean-up was refused by the per-user limit of 10 attempts per 15 minutes (successful attempts count too). The demo employee was left with MFA on. It was restored through the audited admin reset, and the clean-up now falls back to that route.
3. **Third run, after the window:** MFA passed and the clean-up guard passed. Receipts failed because "Close" matched the dialog backdrop's "Close dialog", another test bug that was made exact.
4. **Re-run of receipts and clean-up:** 2 passed.

## Regression E2E: Phase 19 Batches 1–3

`phase19.spec.ts`, `phase19-talent.spec.ts` and `phase19-enablement.spec.ts`: **9 of 10 passed** on the first run.

The helpdesk test failed in its `finally` clean-up step, a category update after the journey's assertions. Re-run alone, it passed. The error detail from the first run was overwritten by the re-run, so the cause is not known. It is recorded as an intermittent failure in clean-up.

## Not tested

- **Live OCR:** no provider exists, so this is BLOCKED.
- **A real bank's file specification:** not available.
- **Import into an accounting product:** not available.
- **Platform-console MFA:** not implemented.
- **Load and performance of the new endpoints.**
