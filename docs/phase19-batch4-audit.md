# Phase 19, Batch 4: audit

Date: 2026-12-13.
Scope: the five remaining Phase 19 modules.

| # | Module |
|---|---|
| 16 | MFA (TOTP) |
| 17 | Bank salary file |
| 18 | GL journal export |
| 19 | Expense OCR |
| 20 | Mileage tracking |

## Starting point

- **Migration head:** `0043` (`20261213_0043_phase19_enablement.py`).
- **Development database `hrms`:** at 0043, with 153 tenants, 60,143 employees, 278 RLS tables and 178 permissions.
- **Batches 1–3, last verified the same day before Batch 4 started:**
  - Batch 3 backend tests: 17/17.
  - Related regression set (auth, RLS, tenant isolation, permissions, documents, learning, performance, grievances, all Phase 19): 211/211.
  - Vitest: 259/259. tsc: clean.
  - E2E: `phase19.spec.ts` 4/4 (Batch 1), `phase19-talent.spec.ts` 3/3 (Batch 2), `phase19-enablement.spec.ts` 3/3 (Batch 3).
- **Initial audit (`docs/phase19-initial-audit.md`):** all five modules are *Absent*.
  - OCR of images and map-calculated distances have no provider.
  - The QR encoder was left to be decided at implementation.

## What exists and will be reused

| Area | Existing code | How Batch 4 uses it |
|---|---|---|
| Sign-in | `auth_service.login` (password, Redis failure counters, account lock, audit); `otp_service.verify_login` (SMS sign-in); `sso_service._issue_login` (OIDC/SAML); `auth_service.issue_session` | MFA is checked after the first factor of password and SMS sign-in, before any session is issued. SSO is left to the identity provider (see limits). |
| Secrets | `app/core/secrets.encrypt/decrypt` (Fernet, key derived from the app secret) | Encrypts TOTP secrets and generated bank files. |
| Hashing / tokens | `hash_token`, argon2 for passwords | Hashes recovery codes and MFA challenge tokens; only hashes are stored. |
| Rate limiting | `incr_window` / `read_window` (Redis) | Counters for MFA verification and enrolment. |
| Company auth settings | `tenant_auth_settings` (per company; holds the OTP setting) | Gains the MFA enforcement policy. |
| Payroll | `payroll_runs` lifecycle (draft → … → approved → payment_processing → paid), with maker-checker approval by a different user; `payroll_run_items` (lines with code/kind/amount, `employer_contributions`, `payment_status`); `record_payment`. ConnectHiveCRM moves no money. | The bank file and GL journal read only approved, locked runs and never change them. Payments are still recorded with the existing `record_payment`. |
| Bank details | `bank_accounts` (encrypted number, last 4, `verified` status, routing code) | The bank file uses only *verified* accounts. Output shows last 4 only. |
| Org dimensions | `employees.department_id`, `employees.cost_center_id` (Phase 17 `cost_centers`) | Department and cost-centre dimensions on journal lines. |
| Expenses | Claims and items, `receipt_file_id`, the receipt upload path (type check, malware scan, storage), draft → submitted → approved by a manager → reimbursed | OCR receipts and mileage trips become normal claim items. Approval is unchanged and is never automatic. |
| Files | `file_service.scan_upload`, storage adapter, `StoredFile` | Receipt and evidence uploads, and generated files. |
| PDF text | `pypdf` (already used by the résumé parser) | Real text-layer extraction from digital PDF receipts. |

No MFA, bank file, GL journal, OCR or mileage code exists; a search for `totp`, `mfa`, `journal`, `ocr` and `mileage` found nothing. Nothing is duplicated.

## Decisions

### 1. MFA

- **TOTP:** RFC 6238 (SHA-1, 6 digits, 30-second step, ±1 step), implemented with the standard library.
- **Replay:** the last accepted time step is stored per user, so a code cannot be used twice.
- **QR code:** rendered as SVG on the server with **segno 1.6.6** (pure Python, BSD-3 licence, no dependencies), added to `requirements.txt`. The page also shows the key for manual entry.
- **Secret storage:**
  - The secret is a property of the user account, like the password, so it lives on `users` and is Fernet-encrypted.
  - A pending secret is kept separately until confirmed with a valid code.
- **Recovery codes:**
  - Ten single-use codes, stored as SHA-256 hashes in `user_mfa_recovery_codes` (global per user, like `password_reset_tokens`).
  - Shown once.
  - Regenerating them needs a current TOTP code and replaces all of them.
- **Login challenge:** after a correct password (or SMS code) for a user with MFA, or under a policy that requires it, the API returns `mfa_required` and a short-lived, single-use challenge token instead of a session.
  - Only the hash of the token is stored, in `mfa_challenges`, which has a tenant and RLS.
  - A challenge allows 5 attempts and expires after 5 minutes.
  - When the policy requires MFA and the user has not enrolled, the challenge is a *setup* challenge: the user enrols, then gets a session.
- **Policy** (per company, `security:manage`): off/optional, required for administrators (users holding any admin-area permission), or required for everyone.
- **Session protection:**
  - Enabling or disabling MFA and regenerating codes revoke the user's other sessions.
  - Disabling MFA needs the password and a current code.
  - An administrator can reset another user's MFA, with a reason. It is audited and revokes that user's sessions.
- **Not covered:** SSO sign-ins rely on the identity provider's MFA. This is documented and not enforced here.

### 2. Bank salary file

- **Formats:** configurable delimited layouts with these settings:
  - column list from a fixed field set;
  - delimiter;
  - header row;
  - date format;
  - decimal places.
- A generic CSV layout is provided.
- **No bank-specific formats are invented.** A bank's own layout must be configured by the company from the bank's specification.
- **Maker-checker:**
  - A `payroll:process` holder prepares the file.
  - A `payroll:approve` holder who is not the preparer approves it.
  - Only then is the file generated, then re-parsed and checked (count, total, checksum), and stored Fernet-encrypted.
- **Duplicate payment prevention:**
  - A run item can be in only one active file (partial unique index).
  - Items already recorded as paid are excluded.
- **Exclusions:** items with an unverified bank account or a non-positive net are excluded and listed with the reason.
- **Masking:** account numbers are shown by their last 4 digits only.
- **Downloads:** each download is audited.
- **No money moves:** payments are still recorded with the existing payroll payment recording.

### 3. GL journal export

- **Mappings** (`payroll:configure`): line type (earning, deduction, employer expense, employer liability, net pay), with an optional component code, mapped to an account code and name.
- **Dimensions:** each mapping chooses whether lines split by department or cost centre.
- **Unmapped lines:** a line with no specific mapping and no default for its type is refused with the list of what is missing. Nothing is guessed.
- **Balance:** debits must equal credits to the paisa, otherwise nothing is generated.
- **Duplicates:** one active journal per run. Exporting again needs the earlier one voided, with a reason.
- **Payroll data:** runs and items are read only, never changed.
- **Output:** a formula-safe CSV.

### 4. Expense OCR

- **Extraction:**
  - Digital PDF receipts: the text layer is extracted for real with pypdf. Merchant, date, amount, currency and tax are parsed with per-field confidence scores.
  - Images: go through an OCR provider adapter. The only provider configured is `none`, so image OCR is **BLOCKED** and the employee types the values. No simulated extraction exists.
- **Verification:** OCR data stays *unverified* until the employee confirms or corrects it. Only a confirmed receipt can become a claim item, and the item records any corrections.
- **Approval:** stays with the manager. Nothing is approved automatically.
- **Duplicates:**
  - Same file (SHA-256) already uploaded: flagged.
  - Same merchant, date and amount as another confirmed receipt: flagged.

### 5. Mileage

- **Rates:** per vehicle type, with effective dates (`expenses:manage`).
- **Trips:** date, purpose, start and end place as text, distance typed in kilometres, optional round trip, vehicle type and registration, optional evidence file.
- **Amount:** distance × the rate in force on the trip date, computed by the server and stored as a snapshot.
- **Claims:** a trip becomes an item of a draft claim in the configured mileage category, so it goes through the existing manager approval.
- **Evidence:** required above a configured distance.
- **Reports:** per employee and month.
- **No tracking:** no GPS, no background location, no map-calculated distance.

## Permissions

No new permissions are added. Existing ones are reused:

- `security:manage`: MFA policy, and resetting another user's MFA (with a reason; audited).
- `payroll:process` / `payroll:approve`: bank file maker and checker.
- `payroll:configure`: bank formats and GL mappings.
- `payroll:process`: GL export.
- `expenses:*`: OCR and mileage; `expenses:manage` covers rates and settings.

## Migration plan (`0044`)

- **New tables, all with tenant RLS:**
  - `mfa_challenges`
  - `bank_file_formats`, `bank_salary_files`, `bank_salary_file_lines`
  - `gl_account_mappings`, `gl_journals`, `gl_journal_lines`
  - `receipt_scans`
  - `mileage_rates`, `mileage_settings`, `mileage_trips`
- **New global per-user table:** `user_mfa_recovery_codes` (same treatment as `password_reset_tokens`).
- **New columns (nullable or with defaults):**
  - `users`: MFA secret, pending secret, enabled time, last time step.
  - `tenant_auth_settings`: MFA policy.
  - `expense_items`: receipt scan link.
- No existing row is changed. The downgrade removes only what 0044 added.
