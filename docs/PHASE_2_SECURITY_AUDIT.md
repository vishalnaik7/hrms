# Phase 2: security audit

Date: **7 December 2026**. Scope: everything added in Phase 2, which is statutory rules, employee statutory profiles, statutory payroll, declarations and proofs, reports and exports, and the new screens. Each control below was checked in the code. A control marked *tested* is covered by an automated test in `tests/test_statutory_payroll.py` (or another named file).

## 1. Sensitive identifiers

| Control | Implementation | Evidence |
|---|---|---|
| Encrypted at rest | PAN, UAN, ESI number (`employee_statutory_profiles.*_encrypted`) and the landlord PAN in rent declarations are Fernet-encrypted with `app.core.secrets`. Production start-up refuses the development key (Phase 1) | *tested*: the raw column does not contain the PAN |
| Masked in normal views | The API returns `••••` + the last 4 characters. The UI never puts a stored identifier into an input; a typed value replaces it | *tested* (API and vitest `StatutoryProfiles`) |
| Reveal is exceptional | `POST …/reveal` needs `payroll:statutory:manage` and a reason of at least 5 characters. It is audited (`statutory.identifier_revealed`) with the reason and the identifier type, **never the value** | *tested*: Finance (read only) gets 403; the audit metadata does not contain the value |
| Full identifiers in exports | Only with `payroll:statutory:manage` and an explicit `full_identifiers=true`. Audited with the flag and the row count | *tested*: Finance gets 403, Payroll admin gets 200 |
| Not in application logs | The new modules do not log at all. Validation errors name the field, never the value. The audit entry for a profile change lists **field names only** | Code review (`grep` for loggers in the new modules: none) and *tested* (audit metadata) |
| Format validation | PAN `AAAAA9999A`, UAN 12 digits, ESI 10–17 digits, TAN and employer PAN patterns | *tested* (invalid PAN gives 422) |

## 2. Access control (RBAC)

| Data | Who can see or change it | Evidence |
|---|---|---|
| Rule versions | Read: statutory read / compliance manage / compliance approve. Author: compliance manage. Approve: compliance approve, and **not** the creator or submitter | *tested*: employee, manager and HR admin get 403; Finance cannot author; Payroll admin cannot approve |
| Statutory profiles | Read: statutory read, or the employee themselves (masked). Change: statutory manage. **Managers get nothing** | *tested*: manager gets 403 on one profile and on the list |
| Registers, summary, exports, annual TDS | statutory read | *tested*: employee, manager and HR executive get 403 |
| Declarations of others | payroll read or tax review | Existing Phase 9 tests and the new decision tests |
| Proofs of others | tax review only. Anyone else gets **404**, so the proof's existence is not revealed. A manager listing proofs gets an empty list | *tested*: manager file download 404, list `[]`; employee and manager review 403 |
| Tax projection of another employee | tax review, statutory read, or self. Managers get 403 | *tested* |
| Self-review | A reviewer cannot decide their own declaration or proof (`self_approval`) | Code (`decide_declaration`, `review_proof`) |
| Run approval | Unchanged four-eyes rule (the processor cannot approve). Rule approval is a separate four-eyes step | Existing payroll tests plus the rule tests |

The new permissions are frozen in migration 0034's catalogue and assigned to system roles: Payroll admin, Finance and Company admin. Every employee gets only `tax:declare:self` (*tested* in `test_auth.py`).

## 3. Tenant isolation

- All four new tables have `tenant_id` and the standard RLS policy (`rls_tenant`). The application connects as the restricted `hrms_app` role.
- Every service query also filters on `ctx.tenant_id`. Objects from another tenant return **404**.
- *Tested*: another company cannot read a rule, read or write a profile, download a proof or review a proof (all 404), and its rule list is empty.

## 4. Files (investment proofs)

| Control | Implementation |
|---|---|
| Type and size | `file_service.store(accept="pdf_or_image", max_bytes=5 MB)` checks the type by content, not by the extension. The API also caps the bytes read |
| Malware | The existing ClamAV scan. A proof cannot be **approved** until its file is clean (`409 file_not_clean`). Files are never served before a clean scan (`ensure_servable`) |
| Download | `file_response`: `Content-Disposition: attachment`, `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`, `Content-Security-Policy: default-src 'none'; sandbox`. A reviewer opening a proof is audited (`tax_proof.viewed`) |
| Integrity | `tax_proofs.file_id` uses `ON DELETE RESTRICT`. Proof history is append-only JSON plus the audit log |
| No automatic approval | A proof is approved only by an explicit reviewer decision. Uploading a file changes nothing in the approved amounts (*tested*: the approved amount follows the reviewer's decision, not the file) |

## 5. Payroll integrity

| Risk | Control |
|---|---|
| Changed statutory inputs after calculation | 7 extra fingerprint sections, plus a mode check. Approval is refused with `inputs_changed` (*tested*: a profile change after calculation) |
| Rule changed under locked payroll | Approved versions cannot be edited. Ending or retiring a version is refused if approved payroll used it (*tested*: `rule_in_use`) |
| Overlapping approved rules | Refused when the rule is approved (`rule_overlap`, *tested*) |
| Silent use of outdated or absent rules | PF, ESI and TDS without an approved rule are **errors**. PT and LWF are **warnings** that must be acknowledged (*tested*: `tax_rule_missing`, `lwf_rule_missing`) |
| Employer contributions reducing take-home pay | Stored separately. For every item, gross − deductions = net (*tested* on 2,000 employees) |
| Mode switching mid-run | Refused while a run is open (*tested*) |

## 6. Exports

- Cells are passed through `safe_cell`, which neutralises leading `=`, `+`, `-` and `@`, to prevent CSV and Excel formula injection.
- Every export is labelled as preparation data in its title and its last row. A run that is not approved is labelled DRAFT.
- Exports are audited.

## 7. Findings and residual risks

| # | Finding | Severity | Status |
|---|---|---|---|
| 1 | An export with full identifiers decrypts all identifiers for the run in one query, held in memory for the request. This is acceptable for one company's run (≤ 100,000 rows cap), but a very large tenant should export in parts | Low | Open: documented |
| 2 | Excel and PDF exports are built in memory by `report_exports` (capped at 100,000 rows; PDF at 2,000 rows). CSV streams | Low | Open: documented |
| 3 | Payroll staff with `tax:declarations:review` see declaration and rent details, including the masked landlord PAN, for all employees. This is intended for reviewers, but companies should give the permission sparingly | Info | By design |
| 4 | The PT gender rule: an employee recorded as non-binary or undisclosed in a state with gender-based slabs is an **error** until the compliance approver decides | Info | By design (the engine refuses to guess) |
| 5 | No penetration test or external security review was carried out in this phase | Medium | Open |
| 6 | Government portal credentials are not stored and no portal is called. There is no integration, so there is no exposure | Info | Not applicable |

No high-severity issue was found in the Phase 2 code.
