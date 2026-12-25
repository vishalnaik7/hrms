# Phase 20, Batch 1: Implementation report (Enterprise security hardening)

Authorised scope: two P0 modules only, Platform console MFA and Encryption key rotation. Batch 2 was not started. Nothing was deployed. Date: 2026-12-14.

Details: `phase20-batch1-platform-mfa.md`, `phase20-batch1-encryption-key-rotation.md`, `phase20-batch1-security-review.md`, `phase20-batch1-test-report.md`.

## Result

| Module | Status | Acceptance criteria |
|---|---|---|
| 1. Platform console MFA | Implemented, tested locally | Enrol and verify ✔; recovery codes work once ✔; invalid attempts rate-limited ✔; sensitive operations refuse without a recent factor ✔ (20 routes); reset writes an immutable audit row ✔; company MFA unchanged ✔ |
| 2. Encryption key rotation | Implemented, tested locally. External KMS **not connected** | Existing ciphertext readable ✔; new data uses the active key ✔; old records re-encrypt safely ✔; interrupted rotation resumes ✔; invalid ciphertext detected ✔; retirement blocked while depended on ✔; no plaintext leakage ✔ |

## Migrations

- `0045`: platform MFA (5 columns on `platform_memberships`, `refresh_tokens.mfa_at`, 2 tables, permission `platform:security:manage`).
- `0046`: `encryption_keys`, `encryption_rotation_runs`, `encryption_rotation_failures`.
- `0047`: RLS on `encryption_rotation_failures`.

Each was round-trip tested on a scratch database with 0 model/DB drift. The dev DB was upgraded 0044 → 0047 (RLS tables 289 → 290). No existing migration was edited, and no employee or company record was changed or removed.

## Endpoints

- Changed: `POST /auth/login` returns a challenge on the platform host. `/auth/mfa/verify`, `/auth/mfa/setup` and `/auth/mfa/setup/confirm` serve both consoles, dispatched by host.
- New:
  - `GET /platform/me/mfa`;
  - `POST /platform/me/mfa/step-up`, `/recovery-codes`, `/replace`, `/replace/confirm`;
  - `GET /platform/security/mfa`, `POST /platform/security/mfa/{id}/reset`;
  - `GET /platform/security/encryption`, `POST …/verify`, `POST …/rotations`, `GET …/rotations/{id}`, `POST …/rotations/{id}/cancel`, `POST …/rotations/{id}/rollback`, `POST …/keys/{id}/retire`.
- Step-up added to 15 existing routes (company status, plans, subscriptions, refunds, tax rates, feature switches) plus 5 new ones.
- New CLI: `python -m app.scripts.platform_mfa_reset` (break-glass). New worker job: `encryption_rotation`.

## Files

**Backend: created**
- `app/models/platform_security.py`
- `app/services/platform_mfa_service.py`, `app/services/encryption_rotation_service.py`
- `app/api/v1/platform_security.py`
- `app/schemas/encryption.py`
- `app/scripts/platform_mfa_reset.py`
- `migrations/versions/20261214_0045_phase20_platform_mfa.py`, `20261214_0046_phase20_encryption_key_rotation.py`, `20261214_0047_phase20_rotation_failures_rls.py`
- `tests/test_phase20_platform_mfa.py`, `tests/test_phase20_encryption_rotation.py`

**Backend: modified**
- `app/core/secrets.py`: rewritten with versioned AES-256-GCM. The public API is unchanged.
- `app/core/config.py`: key settings and validation.
- `app/core/permissions.py`, `app/core/context.py`, `app/core/security.py`, `app/core/errors.py`
- `app/services/auth_service.py`
- `app/api/deps.py`
- `app/api/v1/mfa.py`, `app/api/v1/platform.py`, `app/api/v1/billing.py`, `app/api/v1/operations.py`
- `app/schemas/mfa.py`
- `app/models/rbac.py`, `app/models/__init__.py`
- `app/main.py`, `app/scripts/worker.py`
- `tests/conftest.py`, `tests/test_platform.py`
- `.env.example`

**Frontend: created**
- `src/api/platformSecurity.ts`
- `src/features/platform-owner/SecurityPages.tsx`, `StepUpPrompt.tsx`, `SecurityPages.test.tsx`
- `e2e/platformMfa.ts`, `e2e/phase20.spec.ts`

**Frontend: modified**
- `src/api/client.ts` (step-up retry)
- `src/utils/permissions.ts`
- `src/routes/router.tsx`
- `src/features/platform-owner/PlatformPages.tsx` (nav and prompt)
- `src/features/account/AccountPage.tsx`
- `src/features/phase19/MfaSignIn.tsx`, `src/features/auth/LoginPage.tsx` (console wording)
- `e2e/helpers.ts`
- `e2e/phase15.spec.ts`, `phase17.spec.ts`, `phase18.spec.ts`, `phase19.spec.ts`, `phase19-enablement.spec.ts`, `phase19-finance.spec.ts`, `phase19-talent.spec.ts` (platform API sign-in through the second factor)

**Other**
- `.gitignore` (`frontend/e2e/.auth/`)
- `infra/env/README.md` (key settings and rotation runbook)
- `docs/architecture.md`
- the 5 `docs/phase20-batch1-*.md` files

## Security improvements

- The platform console can no longer be used with a password alone. Every platform session carries a verified second factor and is checked live on each request.
- Sensitive platform actions need a factor verified in the last 10 minutes.
- Lost-factor recovery runs through an audited administrator reset (reason required, never yourself) or the shell-only, audited break-glass reset. There is no bypass.
- Encrypted data now carries its key id. Keys can be rotated without losing data: resumable, idempotent, compare-and-swap, verified, audited. Keys are retired only when nothing depends on them.
- Five findings were fixed during the batch (F1 to F5 in the security review). The most serious was F1: from the platform's RLS scope, usage counts missed company rows, which could have allowed retiring a key still in use.

## Tests

| Suite | Result |
|---|---|
| Backend, final full run | 1560 passed, 0 failed, 7 skipped (ClamAV not running) |
| Vitest | 280 passed, 1 failed: the known TD-12 timing test, untouched and to be investigated separately |
| tsc, build, ruff, mypy | clean |
| E2E | Phase 20: 3/3. Platform regression (9 specs): 37 passed, 1 skipped (no approved demo payroll run) |

## Limitations and remaining production dependencies

1. **External KMS is not connected.** Production must mount keys from a secret manager through `NAME_FILE`, with escrow, backup of retired keys and access control owned by operations.
2. Recovery codes use SHA-256, not a slow hash; the step-up window includes sign-in; there is no row binding in the encryption associated data; retired keys decrypt until removed from configuration. See the security review.
3. No penetration test or independent cryptography review. Not validated on staging.
4. After deployment, every platform administrator must enrol at the next sign-in, and existing platform sessions end.
5. The dev database has no encrypted business values, so a rotation was exercised only in tests, not on real data volumes. A timed rotation on a production-sized copy is still needed.
6. Vitest TD-12 remains open.

**ConnectHiveCRM is not production-ready on the basis of these local results.** Batch 2 needs explicit approval.
