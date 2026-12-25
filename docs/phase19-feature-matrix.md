# Phase 19 — Feature matrix

This matrix covers all 20 modules. A status is given only on evidence from tests run on the local stack; nothing has been deployed to staging or production.

**Status meanings**
- **COMPLETE:** built and tested end to end, with no live third-party dependency outstanding.
- **PARTIAL:** the built-in path is complete and tested, but a named live integration is BLOCKED.
- **BLOCKED:** cannot be done without something outside this installation.

| # | Module | Batch | Status | Evidence | Live integration / limit |
|---|---|---|---|---|---|
| 1 | Roster planning | 1 | COMPLETE | migration 0041; `test_phase19_rosters`; E2E roster journey | Planning rules are company rules, not statutory limits |
| 2 | Shift rotation | 1 | COMPLETE | migration 0041; roster tests (rotation generation); roster page tab | — |
| 3 | Biometric integration | 1 | **PARTIAL** | `test_phase19_biometric`; E2E signed ingestion | Signed generic push is live. **ZKTeco, eSSL and Matrix COSEC: BLOCKED** (no vendor docs, hardware or sandbox) |
| 4 | Compensatory off | 1 | COMPLETE | `test_phase19_comp_off`; E2E | — |
| 5 | Career portal | 1 | COMPLETE | `test_phase19_careers`; E2E public listing, apply, status | — |
| 6 | Job board integration | 2 | **PARTIAL** | `test_phase19_job_boards`; E2E feed | XML/JSON feed is live. **LinkedIn, Indeed, Naukri and Monster: BLOCKED** (no agreements or credentials) |
| 7 | ATS integrations | 2 | **PARTIAL** | `test_phase19_ats`; E2E signed import | Generic signed webhook is live. **Greenhouse, Lever, Workable and Zoho Recruit: BLOCKED** |
| 8 | Succession planning | 2 | COMPLETE | `test_phase19_succession`; E2E | No automatic promotion decisions |
| 9 | 9-box talent grid | 2 | COMPLETE | `test_phase19_talent`; E2E | Uses only authorised ratings and assessments; nothing fabricated |
| 10 | Career paths | 2 | COMPLETE | `test_phase19_career_paths`; E2E | — |
| 11 | Learning paths | 3 | COMPLETE | `test_phase19_learning_paths`; E2E | — |
| 12 | Assessments | 3 | COMPLETE | `test_phase19_assessments`; E2E graded assessment | — |
| 13 | Course content | 3 | COMPLETE | `test_phase19_course_content` | External video links only. No video hosting, and none is claimed |
| 14 | HR helpdesk | 3 | COMPLETE | `test_phase19_helpdesk`; E2E confidential ticket | — |
| 15 | HR letters | 3 | COMPLETE | `test_phase19_letters`; E2E approved sensitive letter | Sensitive letters need a second person's approval |
| 16 | Two-step verification (TOTP) | 4 | COMPLETE (company sign-in) | migration 0044; `test_phase19_mfa` 7/7; E2E enrol, replay refused, sign in | Platform console not covered; SSO relies on the identity provider's MFA |
| 17 | Bank salary file | 4 | COMPLETE (file generation) | `test_phase19_payroll_exports`; E2E **skipped** (no approved demo run) | No bank transfer, by design. Generic delimited layouts are not validated against a specific bank's specification |
| 18 | GL journal export | 4 | COMPLETE (CSV export) | `test_phase19_payroll_exports` (GL tests) | No accounting system is connected; import into a specific product is untested |
| 19 | Expense OCR | 4 | **PARTIAL** | `test_phase19_expense_extras`; E2E photo receipt unverified | Local PDF text extraction works. **Live image OCR: BLOCKED** (no provider or credentials) |
| 20 | Mileage | 4 | COMPLETE | `test_phase19_expense_extras`; E2E page | No location tracking. Distance is entered by the employee |

**Totals:** 16 COMPLETE, 4 PARTIAL (live vendor integrations BLOCKED), 0 NOT STARTED.

**Cross-cutting results**
- Migrations: 0041–0044.
- Dev DB: at `0044`, with 289 RLS tables, 178 permissions, and 153 tenants and 60143 employees unchanged.
- Backend: full suite 1506 passed, 7 skipped (ClamAV), 0 failed.
- Frontend: vitest 268/268.
- E2E: Phase 19 specs as recorded in `phase19-batch4-test-report.md`.
