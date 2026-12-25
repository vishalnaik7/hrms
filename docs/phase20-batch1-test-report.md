# Phase 20, Batch 1: Test report

Date: 2026-12-14. Machine: local Windows development machine with the Docker stack (Postgres 17 on port 5434, frontend on 8081). Nothing was run against staging or production.

## Summary

| Suite | Result | Baseline (end of Phase 19) |
|---|---|---|
| Backend, full (`pytest tests`), final code | **1560 passed, 0 failed, 7 skipped** (9 min 41 s) | 1506 passed, 7 skipped |
| Backend, full, first run (before migration 0047) | 1558 passed, **2 failed**, 7 skipped. Both failures: `encryption_rotation_failures` had no RLS (finding F5). Fixed with 0047, then the whole suite was re-run (row above). | |
| Frontend Vitest, full | **280 passed, 1 failed** (281) | 267 of 268 |
| TypeScript (`tsc -b --noEmit`) | clean | clean |
| Production build (`npm run build`) | succeeds (pre-existing chunk-size and dynamic-import warnings only) | |
| Ruff (check and format) | clean | |
| mypy (`app`, 348 files) | clean | |
| E2E `phase20.spec.ts` | **3 of 3 passed**, run twice; the second run was on the final stack (0047) | new |
| E2E regression: the 9 specs that use the platform owner (saas, billing, phase15, phase17, phase18, phase19, phase19-enablement, phase19-finance, phase19-talent) | **37 passed, 1 skipped**. Run on the stack at 0046, before 0047 and the `_issue` guard; the backend tests cover both. | |

### Skips (all pre-existing, none new)

- Backend, 7 skips: `tests/test_scanning.py`. They need the ClamAV container, which was not running.
- E2E, 1 skip: `phase19-finance.spec.ts:137` (bank salary file maker and approver flow). The demo data has no approved payroll run; this is the same as Phase 19.

### The Vitest failure (not hidden, skipped or weakened)

`src/features/phase19-finance.test.tsx > BankFilesPage > shows only masked accounts and does not let the maker approve` fails with `Unable to find role="button" and name /BSF-00001/`. This is the known **TD-12** timing failure from the Phase 19 baseline. It fails only in the full parallel run and passes on its own. No Batch 1 file touches that page or test. As instructed, it was not changed; it needs a separate investigation (the likely cause is the default 1-second `findBy*` timeout on a cold import under load).

Vitest also fails in every file when started from a Bash shell whose working directory has a lowercase drive letter ("Vitest failed to find the runner"; a known environment issue). All Vitest results above were run from PowerShell.

## New tests

### Backend: `tests/test_phase20_platform_mfa.py` (24 tests)

These tests cover:
- A password alone gives a challenge (stored hashed) and no tokens.
- Verify gives a session marked with the factor, which can refresh.
- Replay: no code reuse, and single-use challenges.
- Enrolment at first sign-in: encrypted secret, 10 hashed recovery codes, audit row; company MFA state untouched.
- A recovery code works once (the audit count of remaining codes is correct).
- 5 attempts per challenge.
- Failure limits per administrator and per IP, counting failures only.
- Platform and company challenges are refused on the wrong host; company MFA still works; company password sign-in is unchanged.
- Tokens are refused without the factor claim, without a live session, or for an unenrolled membership.
- Platform refresh tokens from before Phase 20 end their session.
- Step-up: 403 `mfa_step_up_required`, a wrong code is refused, step-up continues the same session; feature-switch and reset routes are covered.
- Status never returns the secret; nothing leaks into logs.
- Moving to a new authenticator: the old factor works until the new one is confirmed; no secret in logs or audit.
- An unreadable secret fails closed.
- Admin reset: reason, not self, 404, factor cleared, sessions ended, new enrolment forced, immutable audit row (the app role cannot UPDATE or DELETE it).
- Reset needs `platform:security:manage`.
- Break-glass reset.

### Backend: `tests/test_phase20_encryption_rotation.py` (30 tests)

These tests cover:
- New values use the active key; legacy Fernet, derived `k0` and older keys stay readable; random nonces.
- Tampering is detected in 6 ways: changed body, moved key id, unknown key, truncated, plain text, broken Fernet. No plaintext or key appears in logs.
- An invalid key configuration never starts (7 cases), with no key material in errors; the KMS provider is refused.
- Fingerprints do not reveal keys.
- Every `*_encrypted` column is registered.
- End-to-end rotation across 2 companies and every kind of location (columns, JSONB rent, stored bank file):
  - each row keeps its own value;
  - the other JSON is preserved;
  - the new file object is in place and the old object deleted;
  - no plaintext or key appears in logs, API output or audit.
- A second run re-encrypts nothing.
- A run interrupted mid-batch resumes, with each value re-encrypted exactly once.
- A value changed meanwhile is never overwritten (compare-and-swap conflict).
- Undecryptable values are recorded (with company) and left unchanged; the integrity report gives counts only.
- One run at a time; cancel.
- A run stops if the active key changes.
- Rollback.
- Retirement is blocked while a key is in use, active or during a run; a retired key cannot become active; changed key material stops rotation.
- Step-up and permission checks; company admins are refused on both hosts.
- Regression for finding F1: usage counts include company rows even from platform scope.

### Frontend: `src/features/platform-owner/SecurityPages.test.tsx` (13 tests)

These tests cover:
- The API client's step-up retry (success, cancel, other 403 errors, only one retry).
- The `StepUpPrompt` flow, including a wrong code and cancel.
- The platform MFA account card: no turn-off; new recovery codes; move to a new authenticator.
- Admin reset with a reason, never yourself.
- The encryption card: keys without material, retire disabled while in use, start with a reason, a problem blocks rotation, running and cancel, rollback offer, integrity report.

### E2E: `e2e/phase20.spec.ts` (3 tests)

These tests cover:
- A password alone gives no session or cookie, and a platform challenge is refused on a company host.
- The status API with a real factor session, and a forged token refused.
- The UI: sign-in with a computed TOTP, the Security page (administrators, keys, integrity check), and the Account page (mandatory MFA).

E2E helpers now complete the console's second factor for every spec. On the first run the seeded owner is enrolled through the real flow, and its secret is kept in `frontend/e2e/.auth/` (gitignored). Sign-ins are serialised across workers so no TOTP step is reused.

## Migrations

| Check | Result |
|---|---|
| 0045 round trip on a scratch DB (0044 → 0045 → 0044 → 0045) | RLS tables 289 throughout, permissions 178 ↔ 179, drift 0 |
| 0046 round trip (0045 ↔ 0046) | 3 tables added and removed, RLS 289, drift 0 |
| 0047 round trip (0046 ↔ 0047) | RLS tables 289 ↔ 290, drift 0 |
| Dev DB `hrms` upgrade 0044 → 0046 → 0047 (no downgrade) | Tenants, employees, users, memberships, audit rows and bank accounts unchanged by the migrations. Tenants and users grew only from companies the E2E registered. |
