# Phase 20, Batch 1: Security review

Scope: the platform console MFA (Module 1, migration 0045) and encryption key rotation (Module 2, migrations 0046 and 0047). Method: a code review of every changed path, plus the tests listed in `phase20-batch1-test-report.md`. No external penetration test or cryptography review has been done, and both are still required before production.

## Requirements check

| Requirement | Result | Evidence |
|---|---|---|
| Company sign-in MFA unchanged | Met | `mfa_service` is untouched. Phase 19 MFA tests pass, as does the cross-host test in both directions. |
| Platform MFA independently enforced | Met | Separate columns and tables, and a separate permission for resets. Company admins cannot reach any platform endpoint. |
| No MFA secrets in responses or logs | Met (with the enrolment exception below) | Status and admin listings have no secret fields. Tests check responses, logs (caplog) and audit metadata. |
| No password-only access to admin actions | Met | Login returns only a challenge. `_issue`, `issue_session` and `get_platform_auth` all refuse tokens without a factor. Step-up covers 20 sensitive routes. |
| No insecure bypass | Met | Emergency access is the shell-only break-glass script. It resets the factor (forcing a new enrolment) and never grants a session. |
| Never lose access to encrypted records | Met | Every old format stays readable. Keys are never deleted by the application. Retirement is blocked while values use the key. |
| Never overwrite the old key before verification | Met | Keys are additive in configuration. Changed material for a known id is detected and stops rotation. Each re-encrypted value is verified before it is written. |
| Never log plaintext or keys | Met | Log lines carry the reason, key id and run id only. Tests check logs, API responses and audit rows for plaintext and key material. |
| No hard-coded production keys | Met | Production still refuses the development `SECRETS_ENCRYPTION_KEY`. Explicit keys come only from the environment or mounted files. |
| External KMS support | **Not met (dependency)** | A provider switch exists. `kms` refuses to start instead of being faked. |
| No plaintext keys in PostgreSQL | Met | Only key ids and HMAC fingerprints are stored. |
| No repeated re-encryption | Met | Values already under the target are skipped. A second run re-encrypts 0. |
| No deletion of keys still in use | Met | Retirement checks usage in system scope, the active key and open runs. |
| Tenant isolation during rotation | Met | Each row is updated by its own primary key with its own value (compare-and-swap). Failures record the company id only. Test: each company's rows keep their own values. |
| Backward compatibility | Met | The `encrypt`, `decrypt` and `hint` API is unchanged, and the full backend suite passes (see the test report). |

## Findings fixed during the batch

| # | Severity | Finding | Fix |
|---|---|---|---|
| F1 | **High** | Usage counts run from a platform-console request saw 0 company rows (platform RLS scope). A key still used by company data could therefore have been **retired**. | `usage()` and the integrity scan run under `rls.elevated(...)`. Regression test `test_usage_counts_every_company_even_from_platform_scope`. |
| F2 | Medium | Configuring explicit keys would have dropped the derived key `k0`, making values written under it unreadable. | `k0` always stays in the keyring, decrypt-only, until retired and no longer used. |
| F3 | Low | The audit count of remaining recovery codes depended on the session's autoflush setting (autoflush is off, so the count was correct only by accident). | The used code is flushed explicitly before counting. Test asserts `remaining == 9`. |
| F5 | Medium | `encryption_rotation_failures` holds company ids but had no row-level security. The project-wide RLS guard tests caught it in the full run. | Migration 0047 enables the standard policy. Console reads go through a named elevation. Both guard tests pass. |
| F4 | Low (hardening) | `_issue` itself did not refuse a platform token without a factor time; only its callers did. | Guard added in `_issue`. |

## Residual risks and limits (accepted for this batch, to be tracked)

1. **The enrolment response contains the new TOTP secret.** This is necessary to show the QR code and key once, to the person enrolling. It is never returned afterwards, never logged, and stored only encrypted.
2. **Recovery codes** have about 50 bits of entropy and are hashed with SHA-256, the same design as company MFA. They resist online guessing (rate-limited) but not offline guessing after a database leak. A slow hash (Argon2) would be stronger.
3. **Step-up freshness window** is 10 minutes and includes the sign-in itself, so for 10 minutes after signing in no extra prompt appears. This is intended.
4. **Ciphertext swapping**: the associated data binds the key id, not the row or column, so database write access allows swapping two ciphertexts. This needs a format version with row binding (a future rotation).
5. **Retired keys still decrypt** until removed from configuration (the keyring is configuration-based). `legacy` and `k0` derive from `SECRETS_ENCRYPTION_KEY`, which stays required.
6. **No external KMS.** Key custody, escrow and dual control depend on the operator's secret manager.
7. **Single-region assumptions**: rate-limit counters live in Redis. If Redis is unavailable, the existing rate-limit behaviour of the platform applies (unchanged).
8. The rotation and MFA code has had **no independent review**: a third-party penetration test and a cryptography review are still needed.

## Abuse cases considered

- Guessing codes: blocked by per-administrator and per-IP failure limits, 5 attempts per challenge, replay protection and audit of every failure.
- Stolen access token after a reset or sign-out: stopped at the next request by the live-session check.
- Stolen refresh token from before this release: the session ends at refresh.
- A company administrator resetting a platform factor: impossible, because the tables and permission are separate and platform routes refuse company tokens.
- Self-reset to escape MFA: refused (409). Emergency reset needs shell access and is audited.
- Rotation racing application writes: compare-and-swap; a conflict leaves the application's newer value.
- Two workers on one run: `FOR UPDATE SKIP LOCKED` per batch.
- Tampered or foreign ciphertext: detected (`tampered`, `unknown_key`, `malformed`), left unchanged and reported, never "decrypted" into garbage.
- Retiring a key still in use, retiring the active key, or retiring during a run: refused.
- Re-activating a retired key, or reusing a key id with new material: detected, and every rotation stops.
