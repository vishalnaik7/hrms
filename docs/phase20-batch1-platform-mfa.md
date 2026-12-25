# Phase 20, Batch 1, Module 1: Platform console two-step verification

Status: implemented and tested locally (2026-12-14). Not deployed. Migration `0045`. (Module 2 adds 0046 and 0047.)

## What changed

The platform console (`admin.<domain>`) now always needs a second factor. A correct password never gives a platform session; it opens a short challenge. Company sign-in and company two-step verification (Phase 19) are unchanged.

| Area | Behaviour |
|---|---|
| Sign-in | Password, then a challenge (`mfa_required`, kind `verify`, or `setup` if the administrator has not enrolled). Tokens are issued only by `/auth/mfa/verify` or `/auth/mfa/setup/confirm` on the platform host. |
| Enrolment | Mandatory, at the first sign-in after this release: QR code plus the key, confirmed with a code. 10 single-use recovery codes are shown once. There is no "turn off". |
| Factor storage | TOTP secret encrypted (`app/core/secrets.py`, Module 2 format). Recovery codes stored as SHA-256 of `platform:<membership id>:<code>` (never comparable with company codes). Challenge tokens stored as hashes, 5 minutes, 5 attempts, single use. |
| Replay | The time step of each accepted code is recorded; the same or an older step is refused. |
| Brute force | Failures only are counted: 10 per administrator per 15 minutes, and 60 per IP per hour. Over the limit, even a correct code gets 429 with `Retry-After`. Each failure is audited (`platform.mfa_failed`). |
| Session | Platform access tokens carry `mfa` (time of the last verified factor) and `sid` (the refresh-token family). Every platform request checks that the membership is still enrolled and that the session is still live, so a revoked session or a reset stops its access tokens at once (not after 15 minutes). Refresh keeps the original factor time. Platform refresh tokens from before this release (no factor time) end their session and require a new sign-in. |
| Step-up | 20 sensitive platform routes need a factor verified in the last 10 minutes, otherwise 403 `mfa_step_up_required`. These are: company activation; plan publish, archive and features; the subscription actions (change plan, cancel, reactivate, suspend, unsuspend, overrides, refunds); tax rates; feature switches; MFA reset; and encryption rotation, cancel, rollback and retire. The console's API client shows a code dialog and retries once. `POST /platform/me/mfa/step-up` continues the same session with a new token. |
| Defence in depth | `auth_service._issue` and `issue_session` refuse to mint a platform token without a factor time; `get_platform_auth` refuses tokens without the claims. |
| Self-service | `/platform/me/mfa`: status (never the secret), new recovery codes, and move to a new authenticator. Each needs the password and a current code. The old factor keeps working until the new one is confirmed. |
| Admin reset | `POST /platform/security/mfa/{membership}/reset` (`platform:security:manage` plus step-up). It needs a reason of at least 10 characters, and never applies to your own factor (409 `mfa_self_reset`). It removes the factor and recovery codes, ends every platform session of that person, and writes an audit row (`platform.mfa_reset`, `by: administrator`, reason). The person must enrol again at the next sign-in. |
| Emergency access | `python -m app.scripts.platform_mfa_reset --email … --operator … --reason …`. It needs shell access to the server, and has the same effect as an admin reset. It is audited with `by: break_glass`, the operator and the reason. There is no password-only bypass. |
| Audit immutability | Audit rows are written in the same transaction. The application role cannot UPDATE or DELETE `audit_logs` (tested for the reset row). |

## Endpoints

| Method and path | Purpose | Access |
|---|---|---|
| `POST /auth/login` (platform host) | Password step: returns a challenge, never tokens | public |
| `POST /auth/mfa/verify` | Code or recovery code → session | challenge token |
| `POST /auth/mfa/setup`, `/setup/confirm` | Enrolment at sign-in | setup challenge token |
| `GET /platform/me/mfa` | Own status | platform session |
| `POST /platform/me/mfa/step-up` | Fresh factor for sensitive actions | platform session |
| `POST /platform/me/mfa/recovery-codes` | New recovery codes | password and code |
| `POST /platform/me/mfa/replace`, `/replace/confirm` | Move to a new authenticator | password and code, then a code from the new app |
| `GET /platform/security/mfa` | Administrators' enrolment | `platform:security:manage` |
| `POST /platform/security/mfa/{id}/reset` | Reset another administrator | `platform:security:manage` plus step-up |

The same `/auth/mfa/*` endpoints serve both consoles, dispatched by host. A platform challenge is refused on a company host, and a company challenge on the platform host.

## Data model (migration 0045)

- `platform_memberships`: `mfa_secret_encrypted`, `mfa_pending_secret_encrypted`, `mfa_pending_created_at`, `mfa_enabled_at`, `mfa_last_step`.
- `refresh_tokens.mfa_at`.
- `platform_mfa_recovery_codes` and `platform_mfa_challenges`. These are platform rows, so there is no RLS, like `platform_memberships`.
- New permission `platform:security:manage`, granted to the Platform Owner role.
- Downgrade removes only these. Round trip tested on a scratch database: RLS tables 289 → 289, model/DB drift 0.

## Frontend

- The console sign-in uses the existing second step. Its wording now says the console requires it.
- `StepUpPrompt` is mounted in the console layout. The API client, on 403 `mfa_step_up_required`, asks the prompt and retries once; a cancel returns the original error.
- The Account page shows the platform card: status, new recovery codes and move to a new authenticator. There is no turn-off.
- The Security page (nav "Security", needs `platform:security:manage`) shows administrators' enrolment and resets with a reason.

## Operational notes

- After deployment, existing platform sessions end at their next refresh. Every platform administrator enrols at the next sign-in, so tell them to have an authenticator app ready.
- E2E tests enrol the seeded owner through the real flow and keep the TOTP secret in `frontend/e2e/.auth/`, which is gitignored. If that file is lost, reset the owner with the break-glass command.
- Recovery codes have about 50 bits of entropy, the same as company codes. They are hashed with SHA-256, so they are rate-limited online but could be brute-forced offline from a stolen database; regenerating after a suspected leak is the mitigation.
