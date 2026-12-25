# Phases 1–19 — Consolidated feature matrix

**Audit date:** 2026-12-14. **Basis:** read-only inspection of source code, migrations, API routers, frontend routes, the `features` catalogue in the dev database, and the tests run during this audit (see [master-project-health-audit.md §8](master-project-health-audit.md#8-tests-executed-during-this-audit)). Earlier phase documents were used only as pointers; where they disagree with code, code wins.

## Status definitions

| Status | Meaning |
|---|---|
| **COMPLETE** | Backend service + API + migration-backed tables + UI screen + automated tests exist, and the feature needs no external provider to work. |
| **PARTIAL** | The built-in path is COMPLETE, but a named part is missing in code, or a named live provider is BLOCKED. |
| **BLOCKED** | Code exists, but production use needs something outside the repository (provider credentials, legal or compliance sign-off). |
| **MISSING** | No implementation in code. |
| **UNVERIFIED** | Code exists, but it could not be exercised end to end in this environment, and no automated test covers the live path. |

"Tests" names the backend test file(s) in `backend/tests/`; E2E specs are in `frontend/e2e/`.

## 1. Platform, tenancy, identity

| Feature | Phase | Code evidence | Tests | Status | Notes |
|---|---|---|---|---|---|
| Multi-tenant host resolution | 1, 9 | `app/tenancy/resolver.py`, `hostnames.py` | `test_tenancy`, `test_hostnames` | COMPLETE | |
| PostgreSQL row-level security | 9 | `app/db/rls.py`; 289 RLS tables in dev DB | `test_rls`, `test_tenant_isolation` | COMPLETE | All 282 tables with `tenant_id` have RLS (verified by query) |
| Password auth, refresh rotation, reuse detection | 1 | `auth_service.refresh` (family revoke) | `test_auth`, `test_phase1_security` | COMPLETE | |
| RBAC, custom roles | 1, 7 | `core/permissions.py` (790 lines), `role_service` | `test_permissions`, `test_roles`, `test_roles_strength` | COMPLETE | |
| Company MFA (TOTP) | 19 | `mfa_service` | `test_phase19_mfa` | COMPLETE | Company sign-in only |
| Platform-console MFA | — | not implemented (`mfa_service.gate` skips the platform host) | — | **MISSING** | P1 in roadmap |
| SSO OIDC / SAML | 7, 9 | `integrations/oidc.py`, `saml.py`, `sso_service` | `test_sso_otp`, `test_saml` | UNVERIFIED | No real IdP has been tested against |
| Mobile OTP sign-in | 7 | `otp_service` | `test_sso_otp` | BLOCKED (live SMS) | Console adapter only |
| Custom domains | 9 | `domain_service` | `test_domains` | UNVERIFIED | DNS/TLS not exercised |
| Registration, invitations, imports | 1–6 | `registration_service`, `invitation_service`, `import_service` | `test_registration`, `test_invitations`, `test_imports` | COMPLETE | |
| Machine-to-machine API credentials (API keys, service accounts) | — | none: the developer guide authenticates with user login only | — | **MISSING** | Breaks scripted integrations once MFA is required |
| SCIM user provisioning | — | none | — | **MISSING** | |

## 2. Core HR, employee lifecycle

| Feature | Phase | Code evidence | Tests | Status | Notes |
|---|---|---|---|---|---|
| Employee records, directory, profiles | 1–6 | `employee_service`, `people_service` | `test_employees`, `test_employee_profiles`, `test_people` | COMPLETE | |
| Org structure, departments, locations, teams, org chart | 1, 17 | `org_service`, `org_admin_service` | `test_org_structure`, `test_phase17_org` | COMPLETE | |
| Org change requests | 17 | `org_admin_service` | `test_phase17_org` | COMPLETE | |
| Onboarding, checklists | 1–6 | `checklist_service` | `test_checklists` | COMPLETE | |
| Pre-boarding with candidate portal | 8 | `preboarding_service` | `test_preboarding` | COMPLETE | |
| Offboarding, exit, clearance | 3 | `exit_service` | `test_phase3_settlement` | COMPLETE | |
| Documents, policies, acknowledgements | 1–6 | `document_service` | `test_documents` | COMPLETE | |
| Employee timeline | 7 | `timeline_service` | `test_timeline` | COMPLETE | |
| Assets | 7 | `asset_service` | `test_assets` | COMPLETE | |
| E-signature | 7, 9 | `integrations/esignature.py` (simulated adapter only; refused in production) | `test_esignature` | **BLOCKED** | No real provider adapter |
| Background verification (BGV) | — | none | — | **MISSING** | |
| Benefits / insurance administration | — | none | — | **MISSING** | |

## 3. Time, attendance, leave, scheduling

| Feature | Phase | Code evidence | Tests | Status | Notes |
|---|---|---|---|---|---|
| Attendance, punches, corrections | 1–6 | `attendance_service` | `test_attendance`, `test_time_concurrency` | COMPLETE | |
| Selfie and geofence clock-in checks | 7 | `api/v1/verification.py` | `test_verification` | COMPLETE | |
| Overtime | 6 | `overtime_service` | `test_overtime_expenses` | COMPLETE | |
| Leave, accrual, year-end | 1, 18 | `leave_service`, `leave_year_service` | `test_leave`, `test_phase18_leave` | COMPLETE | |
| Holidays, work calendars | 1–6 | `schedule_service` | `test_attendance` | COMPLETE | |
| Roster planning | 19 | `roster_service` | `test_phase19_rosters`, E2E `phase19` | COMPLETE | |
| Shift rotation | 19 | `roster_service` (rotation) | `test_phase19_rosters` | COMPLETE | |
| Shift swap between employees | — | none | — | **MISSING** | |
| Biometric devices | 19 | `integrations/biometric.py` | `test_phase19_biometric` | PARTIAL | Generic signed push live; ZKTeco/eSSL/Matrix BLOCKED |
| Comp-off | 19 | `comp_off_service` | `test_phase19_comp_off` | COMPLETE | |
| Timesheets, billable hours | 18 | `timesheet_service` | `test_phase18_timesheets` | COMPLETE | |

## 4. Payroll, finance, compliance

| Feature | Phase | Code evidence | Tests | Status | Notes |
|---|---|---|---|---|---|
| Payroll runs, stages, payslip PDF | 9 | `payroll_service`, `payroll_engine`, `payslip_pdf` | `test_payroll` | COMPLETE | |
| Indian statutory engines (PF, ESI, PT, TDS) | 2, 18 | `app/statutory/*`, `statutory_*_service` | `test_statutory_engines`, `test_statutory_payroll`, `test_phase18_statutory_validation` | **BLOCKED** | Production use needs compliance-expert approval; no income-tax/LWF rules are shipped |
| Statutory reports (Form 16 / 24Q preparation) | 2 | `statutory_reports_service` | `test_statutory_payroll` | PARTIAL | Preparation data only, not official upload formats |
| Tax declarations and proofs | 9, 2 | `tax_service` | `test_self_service` | COMPLETE | |
| Loans, advances | 3 | `loan_service` | `test_phase3_loans` | COMPLETE | |
| Arrears | 3 | `arrears_service` | `test_phase3_engines` | COMPLETE | |
| Full and final settlement, leave encashment | 3 | `fnf_service`, `encashment_service` | `test_phase3_settlement` | COMPLETE | |
| Gratuity | 3 | `fnf_service` with a gratuity rule set | `test_phase3_engines` | **BLOCKED** | Template PENDING VALIDATION; calculation unavailable until a second person approves |
| Compensation cycles, revision letters | 18 | `compensation_service` | `test_phase18_compensation` | COMPLETE | |
| Bank salary file | 19 | `bank_file_service` | `test_phase19_payroll_exports` | COMPLETE | File generation works without any provider. External gaps: not validated against any bank's spec; E2E skipped (no approved demo run) |
| GL journal export | 19 | `gl_journal_service` | `test_phase19_payroll_exports` | COMPLETE | CSV export. External gap: import into an accounting product unverified |
| Expenses | 6 | `expense_service` | `test_overtime_expenses` | COMPLETE | |
| Expense OCR | 19 | `receipt_ocr_service` | `test_phase19_expense_extras` | PARTIAL | PDF text extraction local; live image OCR BLOCKED |
| Mileage | 19 | `mileage_service` | `test_phase19_expense_extras` | COMPLETE | |
| Travel desk | 7 | `travel_service` | `test_travel` | COMPLETE | |
| Multi-country payroll | — | India statutory only (`app/statutory`) | — | **MISSING** | |

## 5. Talent

| Feature | Phase | Code evidence | Tests | Status | Notes |
|---|---|---|---|---|---|
| Recruitment, ATS pipeline, interviews, offers | 10 | `recruitment_service`, `hiring_service` | `test_recruitment`, `test_hiring` | COMPLETE | Add-on |
| Resume parsing | 10 | `integrations/resume_parser.py` | `test_screening` | COMPLETE | Local parsing |
| AI resume screening | — | catalogue `recruitment.ai_resume_screening` implemented=false | — | **MISSING** | Sold in "Recruitment Advanced" as "Coming soon" |
| Career portal | 19 | `careers_service` | `test_phase19_careers` | COMPLETE | |
| Job boards | 19 | `integrations/job_boards.py` | `test_phase19_job_boards` | PARTIAL | XML/JSON feed live; LinkedIn/Indeed/Naukri/Monster BLOCKED |
| ATS vendor integrations | 19 | `integrations/ats.py` | `test_phase19_ats` | PARTIAL | Generic webhook live; Greenhouse/Lever/Workable/Zoho BLOCKED |
| Recruitment analytics | 18 | `recruitment_analytics_service` | `test_phase18_recruitment_analytics` | COMPLETE | |
| Employee referral programme | — | none | — | **MISSING** | |
| Goals | 14 | `performance_service` | `test_performance` | PARTIAL | No goal approval workflow; status is only active/completed |
| Reviews, calibration, PIP | 14 | `performance_service` | `test_performance` | COMPLETE | |
| Continuous feedback, 1:1s | 18 | `feedback_service`, `one_on_one_service` | `test_phase18_feedback` | COMPLETE | |
| Succession, 9-box, career paths | 19 | `succession_service`, `talent_service`, `career_path_service` | `test_phase19_succession`, `test_phase19_talent`, `test_phase19_career_paths` | COMPLETE | |
| Learning, courses, certificates | 14 | `learning_service` | `test_learning_engagement` | COMPLETE | |
| Learning paths, assessments, content | 19 | `learning_path_service`, `assessment_service`, `course_content_service` | `test_phase19_*` | COMPLETE | External video links only |

## 6. Employee experience, service delivery

| Feature | Phase | Code evidence | Tests | Status | Notes |
|---|---|---|---|---|---|
| ESS, MSS (approvals inbox) | 1–6 | `ess_service`, `approval_service` | `test_self_service` | COMPLETE | |
| Announcements, polls, recognition | 1–6 | `announcement_service`, `poll_service`, `recognition_service` | `test_experience` | COMPLETE | |
| Surveys, pulse, exit surveys, engagement | 7, 14 | `survey_service`, `engagement_service` | `test_surveys`, `test_learning_engagement` | COMPLETE | |
| Grievances | 18 | `grievance_service` | `test_phase18_grievances` | COMPLETE | |
| HR helpdesk | 19 | `helpdesk_service` | `test_phase19_helpdesk` | COMPLETE | |
| HR letters | 19 | `letter_service` | `test_phase19_letters` | COMPLETE | |
| Notifications: in-app | 11 | `notification_service` | `test_notification_center` | COMPLETE | |
| Notifications: e-mail (SMTP) | 9 | `integrations/email` | `test_notifications_reports` | BLOCKED (live) | Mailpit locally |
| Notifications: SMS (Twilio) | 9 | `integrations/sms.py` | `test_twilio` (mock) | BLOCKED (live) | |
| Notifications: web push | 9 | `integrations/webpush.py` | `test_push` | BLOCKED (live) | No VAPID keys |
| Mobile experience | 9 | PWA: `public/manifest.webmanifest`, `sw.js`, offline page | — | PARTIAL | No native app; no PWA test |
| Internationalisation (UI languages) | — | none (no i18n library) | — | **MISSING** | English only |

## 7. Analytics, automation, AI, integrations

| Feature | Phase | Code evidence | Tests | Status | Notes |
|---|---|---|---|---|---|
| Dashboards, enterprise dashboard | 11 | `dashboard_service`, `enterprise_dashboard_service` | `test_enterprise_dashboard` | COMPLETE | |
| People analytics, attrition | 7, 17 | `analytics_service` | `test_analytics`, `test_phase17_analytics` | COMPLETE | |
| Report library, custom report builder, exports | 8, 11 | `report_library_service`, `report_builder_service` | `test_report_builder`, `test_reports_phase11` | COMPLETE | |
| Headcount planning | 8 | `headcount_service` | `test_headcount` | COMPLETE | |
| Workflow automation (branching, parallel, SLA) | 8, 11 | `workflow_service` | `test_workflows`, `test_workflow_*` | COMPLETE | |
| Projects | 10 | `project_service` | `test_projects` | COMPLETE | Add-on |
| Project resource planning, revenue forecasting | — | catalogue implemented=false | — | **MISSING** | Sold in PM plans as "Coming soon" |
| AI assistant, policy RAG, allowlisted tools | 10, 14, 15 | `assistant_service`, `assistant_tools` | `test_assistant*`, `test_ai_governance` | BLOCKED (live) | `AI_PROVIDER=none`; no API key |
| AI document processing | — | catalogue implemented=false | — | **MISSING** | |
| Integration framework (webhooks, Slack, inbound) | 11, 15 | `integration_service`, `integrations/hub.py` | `test_integrations`, `test_phase15_integrations`, `test_webhooks` | PARTIAL | Signed webhooks work; vendor connectors BLOCKED |
| Governance: audit seals, privacy requests, legal holds | 15, 17 | `audit_integrity_service`, `governance_service` | `test_phase15_operations`, `test_phase17_governance` | COMPLETE | |

## 8. SaaS business

| Feature | Phase | Code evidence | Tests | Status | Notes |
|---|---|---|---|---|---|
| Plans, entitlements, overrides | 5, 15 | `app/billing/*` | `test_plans`, `test_entitlements`, `test_subscriptions` | COMPLETE | |
| Invoices, GST/tax | 9 | `billing/tax.py` | `test_tax_invoices` | BLOCKED | No validated tax rules ship |
| Razorpay checkout, webhooks, refunds | 9, 12, 13 | `billing/providers/razorpay.py` | `test_razorpay`, `test_razorpay_orders` (mock transport) | **BLOCKED** | Live test-mode verification never done (Phase 13) |
| Platform console: tenants, flags, incidents, usage | 15, 17 | `platform_service`, `platform_controls_service`, `tenant_admin_service` | `test_platform`, `test_phase15_operations` | COMPLETE | No MFA (see §1) |

## Totals

These counts cover the 92 rows above. A row is one capability as listed, not one phase deliverable. They were counted mechanically from the tables.

| Status | Count |
|---|---|
| COMPLETE | 60 |
| PARTIAL | 8 |
| BLOCKED | 10 |
| UNVERIFIED | 2 |
| MISSING | 12 |

**MISSING rows:**
- platform-console MFA;
- API keys / service accounts;
- SCIM;
- background verification;
- benefits;
- shift swap;
- multi-country payroll;
- AI resume screening;
- PM resource planning and forecasting;
- AI document processing;
- referral programme;
- i18n.

The AI and PM items are honestly labelled "Coming soon" in the UI.

**Phase 19 consistency:** the Phase 19 status (16 COMPLETE, 4 PARTIAL) is kept. Bank file and GL journal are COMPLETE as built. Their external validation (a real bank specification, import into an accounting product) and the bank-file E2E are tracked as gaps in [phase20-recommendation-roadmap.md](phase20-recommendation-roadmap.md), not as module status.
