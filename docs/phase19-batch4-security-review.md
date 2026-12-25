# Phase 19 Batch 4 — Security review

This review covers:
- two-step verification (TOTP);
- bank salary files;
- GL journal export;
- receipt scans;
- mileage.

Each control is checked by an automated test unless the table says otherwise. Test files are in `backend/tests/`.

## Two-step verification

| Risk | Control | Test |
|---|---|---|
| MFA secret disclosed from the database | The secret is encrypted with Fernet (`app.core.secrets`). A pending secret is also encrypted and expires after 15 minutes. | `test_enrolment_stores_only_encrypted_secret_and_hashed_codes` |
| Recovery codes disclosed from the database | Only SHA-256 hashes are stored, salted with the user id. Codes are shown once and are single use. Regenerating replaces the whole set. | the same test, plus `test_disable_and_regenerate_need_password_and_code` |
| Code replay | The last accepted time step is stored in `users.mfa_last_step`. That step and every older step are refused. | `test_login_needs_second_factor_rejects_invalid_and_replayed_codes` |
| Brute force | Each challenge allows 5 attempts. Each user has 10 attempts per 15 minutes and each IP 60 per hour (Redis windows). Password failures keep the existing rate limit and lockout. | `test_challenge_attempts_are_limited_and_bound_to_the_company` |
| A session issued before the second factor | Login returns only a short-lived, single-use challenge token, stored as a hash. The refresh cookie is set only after the second factor. | `..._rejects_invalid_and_replayed_codes` (asserts no `set-cookie`) |
| Cross-tenant challenge use | The challenge row is tenant-scoped (RLS) and must match the host's tenant. | `..._bound_to_the_company` |
| Disabling MFA with a stolen session | Disabling needs the password plus a current TOTP or recovery code. It is refused while the company policy requires MFA for the user. | `test_disable_and_regenerate_need_password_and_code`, `test_policy_forces_enrolment_at_sign_in_and_blocks_disabling` |
| Old sessions surviving a change | Enabling and disabling revoke every refresh token and issue a fresh session for the current browser. An admin reset revokes all sessions. | `test_enrolment_...` (one live session), `test_admin_reset_rules` |
| Admin reset abuse | Requires `security:manage` and a reason (audited). An admin cannot reset their own MFA. The target must be in the admin's company. Refused if the person also belongs to another company or the platform console. | `test_admin_reset_rules` |
| QR code injection | The SVG is produced by the server (segno) from a fixed URI. The UI renders it as an `<img>` data URL, so it cannot run script. | review only |
| Algorithm correctness | RFC 6238 SHA-1 test vector. | `test_totp_matches_rfc6238_vector` |

**Coverage and audit**
- Coverage is limited to company sign-in: passwords and mobile OTP.
- SSO users rely on their identity provider's MFA.
- The platform console is not covered. Both of these limitations are documented in the code and the UI.
- Audit events: `auth.mfa_challenge`, `auth.mfa_failed`, `auth.login` (with the `mfa` factor), `mfa.enabled`, `mfa.disabled`, `mfa.recovery_code_used`, `mfa.recovery_codes_regenerated`, `mfa.policy_changed`, `mfa.admin_reset`.

## Bank salary files

| Risk | Control | Test |
|---|---|---|
| Paying from an unapproved payroll run | Only runs with status `approved`, `payment_processing` or `paid` can be prepared, and the status is checked again at approval. | `test_bank_file_needs_approved_run` |
| One person both creating and releasing a payment file | The maker needs `payroll:process` and the checker needs `payroll:approve`. The preparer cannot approve. The file is generated only on approval. | `test_maker_checker_generation_masking_and_duplicates` |
| Duplicate payment | A partial unique index allows one active file line per payroll item. Items already paid are excluded. Cancelling or rejecting releases the items. | same test |
| Paying an unverified or changed account | Only `verified` accounts are included. At approval the account is checked again: status, last 4 digits and routing code. Any change refuses approval. | `test_unverified_accounts_are_excluded_and_changes_block_approval` |
| Account numbers exposed | Screens and API lists show the last 4 digits only. Full numbers exist only in the generated file, which is stored Fernet-encrypted (the test checks the raw bytes in storage). Each download is audited and checked against the stored SHA-256. | same tests |
| File tampering or corruption | After generation, the file is re-parsed and checked against the approved lines (row count, account numbers, routing codes, amounts, total). The SHA-256 is checked again on every download. | `..._generation_masking_and_duplicates` |
| Formula injection | Cells are written through `safe_cell`. | review |
| Silent change to payroll | The service never writes payroll tables. The test asserts `payment_status` is still `unpaid`. | same test |
| Real money moved | Nothing is sent to a bank. The UI and documentation say so. | — |

## GL journal export

| Risk | Control | Test |
|---|---|---|
| Unbalanced journal | Debits must equal credits exactly. Each employee's earnings minus deductions must equal net pay. Each line must be strictly one-sided (database check). | `test_gl_journal_balanced_split_and_duplicate_protected`, `test_gl_journal_with_deductions_balances` |
| Guessed accounts | Any unmapped payroll line refuses the export and nothing is written. | `test_gl_journal_balanced_split_and_duplicate_protected` |
| Double posting | A partial unique index allows one `exported` journal per run. Voiding needs a reason and is audited. | same |
| Unapproved payroll | Refused. | `test_gl_refuses_unapproved_and_unmapped` |
| Tampering | A SHA-256 of the CSV is stored and checked on download. | review |
| Authority | `payroll:configure` for mappings and `payroll:process` for export and void. Another company's journal returns 404. | same tests |

## Receipt scans

| Risk | Control | Test |
|---|---|---|
| OCR output trusted blindly | Values read from a receipt are shown as "unverified". Only `confirmed` scans become expense items. The employee's corrections are recorded and shown to the approver. | `test_pdf_receipt_is_read_but_unverified_until_confirmed` |
| Automatic approval | A scan creates an item on a draft claim, which goes through the normal workflow. The test asserts the claim stays in draft and is not approved on submission. | same |
| Fake integration | Images return `ocr_unavailable` and nothing is read. A configured provider name without an adapter is refused rather than simulated. | `test_image_receipts_have_no_live_ocr` |
| Duplicate claims | Duplicates are flagged when the file has the same SHA-256 or the same merchant, date and amount (including existing expense items). The flag is shown to the approver. | `test_duplicates_are_flagged_and_scans_are_private` |
| Privacy | Scans are visible only to the uploading employee. Managers, HR and other companies get 404. Approvers see only the flags for claims they can already view. | same |
| Malicious files | Uploads go through the expense receipt path: content sniffing, size limit and the malware scan hook. | existing receipt tests, plus these |

## Mileage

| Risk | Control | Test |
|---|---|---|
| Inflated amounts | The amount is computed by the server: distance × the rate in force on the trip date, frozen on the trip. A client-sent amount is ignored. | `test_mileage_amount_is_computed_by_the_server` |
| Rate manipulation | Only `expenses:manage` can manage rates. Rates cannot overlap, and they are ended rather than edited. | same |
| Unsupported long trips | An evidence threshold blocks submission until evidence is attached. There is also a per-trip distance limit, plus checks for future dates and identical start and end. | `test_mileage_evidence_rule_and_manager_approval` |
| Location surveillance | Nothing is collected beyond what the employee types. There is no GPS. The UI states this. | review |
| Cross-tenant / unauthorised | Trips need the employee's own draft claim. Viewing follows the claim's access rules. The report needs `expenses:read:all`. | same |

## Tenant isolation

- The 11 new company tables have the `rls_tenant` policy. The migration round trip verified the count: RLS tables went 278 → 289.
- `user_mfa_recovery_codes` is account-level, like `users`, so it has no RLS. It holds hashes only and is reached only through the signed-in user's own id.

## Residual risks

- **Platform console sign-in** has no TOTP yet.
- **Policy changes and existing sessions:** a policy change applies at the next sign-in. Existing sessions are not ended, though the admin can revoke sessions.
- **Bank file layouts** are configured by the company. They have not been checked against any real bank's specification.
- **PDF text extraction** is pattern-based. Its confidence scores are heuristic, which is why confirmation is mandatory.
