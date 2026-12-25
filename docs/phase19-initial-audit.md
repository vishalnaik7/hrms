# Phase 19: initial audit

Date: 2026-12-13. Audit before any Phase 19 code change.

## 1. Starting state

| Item | Evidence |
|---|---|
| Alembic head (code) | `backend/migrations/versions/20261213_0040_phase18_features.py` (revision `0040`) |
| Dev database `hrms` | `alembic_version = 0040`; 153 tenants, 60,143 employees, 239 tables with RLS enabled |
| Phase 17 closure | `docs/phase17-final-closure.md`: engineering complete and locally verified; not staging verified |
| Phase 18 closure | `docs/phase18-final-closure.md`: 9 COMPLETE, 1 BLOCKED (statutory production enablement needs compliance-expert approval) |
| Deployment | Nothing deployed to staging or production |
| Phase 18 regression after fixes | Run at the start of Phase 19; see section 5 |

Sources read: `phase17-final-closure.md`, `phase18-final-closure.md`, `competitor-feature-audit.md`,
`feature-gap-analysis.md`, `future-product-roadmap.md`.

## 2. Gap-list confirmation

All 20 Phase 19 modules appear in `docs/feature-gap-analysis.md` as gaps against Keka/Darwinbox:

* **Lines 65–80:**
  * roster planning, shift rotation, biometric integration;
  * job-board posting, career portal;
  * career paths, succession, 9-box;
  * learning paths, learning quizzes;
  * helpdesk, MFA, HR letter generation, receipt OCR, mileage;
  * GL journal export, bank/WPS salary file.
* **Lines 169–199:** the prioritised table, with ATS integrations at P3, and MFA, career portal, helpdesk, HR letters and GL export at P0.

## 3. Module-by-module code verification

The method was a keyword and model search over `backend/app` (models, services, routers) and `frontend/src`, followed by reading the closest existing model or service.

| # | Module | Existing code found | Verdict | Reuse |
|---|---|---|---|---|
| 1 | Roster planning | `shift_templates`, `shift_assignments` (date ranges per employee/team), `schedule_service.Resolver` and `schedule_range` | **Partial base, module absent.** Nothing for per-day rosters, availability, conflicts, roster approval or history. | Shift templates, resolver, work calendars and holidays |
| 2 | Shift rotation | None (`rotation` only matches secret rotation in `integration_service`) | Absent | Shift templates; roster entries as output |
| 3 | Biometric integration | None. `verification` (selfie/geofence) is unrelated; `attendance_service` has punches. | Absent | Attendance punch pipeline; `core/secrets` (Fernet) for device keys; integration hub HMAC verification |
| 4 | Compensatory off | None (`comp.?off`/`compensatory`: no match) | Absent | Leave types/balances/ledger, attendance days, holidays/work calendar, overtime approvals |
| 5 | Job board integration | None (no Naukri/LinkedIn/Indeed code) | Absent | Requisitions, candidates, applications, integration credentials encryption |
| 6 | Career portal | None. `job_requisitions` has `published_at` and `salary_public`, but there is no public endpoint. | Absent (data fields only) | Requisitions, candidates, applications, resume upload + file scanning, `integrations/files.py` type detection |
| 7 | ATS integrations | None. `import_service` has CSV imports only. | Absent | Same as 5, plus the inbound webhook signature helper `integrations/hub.verify_inbound` |
| 8 | Succession planning | None | Absent | Designations, departments, performance reviews (read-only input) |
| 9 | 9-box matrix | None (`potential`: no match). Reviews and calibration exist. | Absent | Performance reviews and calibration (assessments stay manual; nothing auto-classified) |
| 10 | Career paths | None | Absent | Designations, course `skills`, employee skills where present |
| 11 | Learning paths | `courses`, `course_enrolments` (Phase 14) | **Partial base, module absent.** No paths, sequencing or prerequisites. | Courses, enrolments, certificates |
| 12 | Learning assessments | None. `assessment` matches only performance and AI. Enrolment has a `score` column. | Absent | Enrolment score and certificate fields |
| 13 | Learning content mgmt | Courses carry an external `url` only; no content modules or files. | Absent | Storage abstraction `integrations/storage.py` (local/S3/fallback), file scanning |
| 14 | Employee helpdesk | None (`helpdesk`/`ticket`: no match). Grievances (Phase 18) are a separate confidential module. | Absent | Workflow SLA patterns, notifications, Phase 18 grievance access pattern for confidential tickets |
| 15 | HR letter generation | Only Phase 18 compensation revision letters (single purpose). `esignature_service` and `payslip_pdf` (fpdf2) exist. | Absent as a general module | fpdf2 PDF rendering, document storage and signed download links, e-signature |
| 16 | MFA | None (`mfa`/`totp`/`2fa`: no match). Login, refresh families, rate limits, SMS OTP for login, OIDC/SAML SSO exist. | Absent | `auth_service` login/issue, Redis rate limiter, `core/secrets` encryption, argon2 hashing |
| 17 | Bank salary file | `bank_accounts` (encrypted number + last4 + verification status), payroll runs. The `disbursement` match is the loan module only. | Absent | Payroll runs/payslips, bank accounts, `core/secrets` |
| 18 | GL journal export | `cost_centers` (Phase 17). The `ledger` matches are the leave ledger only. | Absent | Payroll runs and components, departments, cost centres |
| 19 | Expense OCR | Expense items carry `receipt_file_id`; there is no extraction. `resume_parser` reads text from PDFs. | Absent | Expense claims/items, stored files, pypdf text extraction |
| 20 | Mileage tracking | None (`mileage`: no match; `distance` is geofence verification only) | Absent | Expense categories/claims (mileage claims flow into the existing approval) |

**No module is already complete, so no replacement from the gap list needs to be proposed.** Modules 1 and 11 extend existing tables and are not duplicated.

## 4. Dependencies and external credentials

| Module | External dependency | Available? | Consequence |
|---|---|---|---|
| 3 Biometric | Physical devices, vendor SDK/cloud (ZKTeco, eSSL, Matrix…) | No | A generic signed push-API adapter can be built and tested end to end with HMAC-signed requests. **Vendor-specific live connectivity: BLOCKED.** |
| 5 Job boards | Naukri/LinkedIn/Indeed partner APIs and credentials | No | Adapter framework + credential storage + sync/retry pipeline. **Live posting: BLOCKED.** |
| 7 ATS | External ATS API credentials (Greenhouse, Lever…) | No | Generic signed-webhook + REST-pull adapter, idempotency, retry. **Live provider connectivity: BLOCKED.** |
| 13 Content storage | S3/CDN for production video | Local + S3 backends exist; no production bucket credentials | Files go through the existing storage abstraction. No video transcoding or streaming CDN (not faked). |
| 16 MFA QR code | A QR encoder | No QR library in backend or frontend | Decide at implementation time: a small pure-Python encoder or one vetted dependency |
| 17 Bank file | Bank-specific file specifications (each bank publishes its own) | No authoritative specs on hand | Configurable CSV/fixed-width layouts. **Bank-certified formats: BLOCKED until a bank confirms the spec.** No transfers are initiated. |
| 19 OCR | OCR engine/provider for images (cloud OCR or AI) | No provider credentials | Text-layer extraction from digital PDF receipts (pypdf, real extraction) + provider adapter. **Image OCR: BLOCKED.** |
| 20 Mileage | Maps/distance provider | No | Employee-entered distance with evidence (no tracking). No map-calculated distance. |

## 5. Baseline regression (pending Phase 18 rerun)

This is the Phase 18 full backend suite rerun after its two post-test fixes, which Phase 18 left pending. It was run before any Phase 19 code existed: pytest imports every module at collection, in the first seconds of the run.

```
TEST_DATABASE_URL=postgresql+psycopg://hrms:hrms@localhost:5434/hrms_test \
  .venv/Scripts/python -m pytest tests -o addopts="" -q -p no:cacheprovider
1426 passed, 71 warnings in 1112.32s (0:18:32)
```

**Existing failures before Phase 19: none.** The 71 warnings are pre-existing deprecation warnings, for example `datetime.utcfromtimestamp` in a dependency path.

## 6. Plan

Four batches as requested, one migration per batch (each reversible, RLS on every new tenant table),
one module at a time. New modules reuse existing plan features instead of adding new plan keys:

* **Shift management:** roster and rotation.
* **Time tracking:** biometric.
* **Leave management:** comp-off.
* **Recruitment candidate management:** career portal, job boards, ATS.
* **Performance reviews:** succession, 9-box, career paths.
* **Learning training management:** learning paths, assessments, content.
* **Employee documents:** HR letters.
* **Payroll processing:** bank file, GL.
* **Expense management:** OCR, mileage.
* **No plan gate:** helpdesk (core HR) and MFA (security baseline).
