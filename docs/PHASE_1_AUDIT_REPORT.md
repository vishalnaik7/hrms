# Phase 1 audit report: production readiness and Phase 14 closure

Audited on **6 December 2026** against the source code, not the earlier documents. Database head
before this phase: **0032**; after: **0033** (indexes only). Status words used here:

- **Verified**: the full path from API to service to database to response to audit log was read
  in code and exercised by an automated test that passes.
- **Fixed**: a defect was found, corrected and covered by a new test that fails on the old code.
- **Partial**: works, but part of the requirement is missing.
- **Missing**: not implemented.
- **Blocked**: the code exists, but verifying it needs credentials or infrastructure that were not
  available.

Companion documents: [PHASE_1_TEST_REPORT.md](PHASE_1_TEST_REPORT.md),
[PHASE_1_INTEGRATION_REPORT.md](PHASE_1_INTEGRATION_REPORT.md),
[PHASE_1_CLOSEOUT_REPORT.md](PHASE_1_CLOSEOUT_REPORT.md).

## 1. Existing architecture

| Layer | What exists (counted from the code) |
|---|---|
| Shape | Modular monolith: one FastAPI app and one PostgreSQL database; workers run the same image |
| Backend | 44 API router modules (`app/api/v1`), 67 service modules, 24 model modules, 33 migrations |
| Frontend | React + TypeScript SPA (Vite, TanStack Query), feature folders, lazy routes guarded by permission and plan feature |
| Multi-tenancy | Tenant chosen from the `Host` header; 182 tables carry `tenant_id`; 185 of 199 tables have row-level security; the API and workers log in as the restricted role `hrms_app` (no superuser, no BYPASSRLS) |
| Authorisation | RBAC with system and custom roles, deny by default; per-record relationship checks (self / reporting line / HR); plan entitlements checked in services |
| Auth | JWT access + refresh tokens (Argon2id passwords), OIDC and SAML SSO, mobile OTP |
| Storage | S3-compatible object storage (MinIO in development), ClamAV scanning, fail-closed uploads |
| Jobs | One worker process: workflow event outbox, reminders, billing pass, imports, digests (SKIP LOCKED / advisory locks so it can scale out) |
| Integrations | Razorpay (orders + Checkout, webhooks, refunds), Twilio SMS, Anthropic AI (opt-in), e-signature adapter (simulated only), DNS TXT domain verification, outbound webhooks, Slack |
| Deployment | Docker Compose: db, redis, mailpit, minio, clamav, migrate, backend, worker, frontend (nginx) |

## 2. Phase 14 verification matrix

| Area | Requirement | Result | Evidence / notes |
|---|---|---|---|
| **A. Performance** | Employee goal creation | Verified | `POST /goals`; audit `performance.goal_created` |
| | Manager goal assignment | **Fixed** | The API supported it but no screen did; the read-all permission could also assign goals to anyone (now read-only). Team goals tab now has "Assign a goal" (reporting line only) |
| | Goal alignment | Verified | `parent_goal_id` checked inside the company, not to itself |
| | OKRs, key results, progress tracking | Verified | Progress computed from key results; manual progress refused on OKRs |
| | Goal status | Verified | active / completed / cancelled, reopen; optimistic version check |
| | Goal approval | **Missing** | No approval step for goals exists (not in the agreed Phase 14 scope); needs a status and migration. Proposed for the next phase |
| | Performance history | Verified | Reviews list by employee across cycles; review event history |
| **B. Reviews** | Cycle creation and period | Verified | Draft → active → calibration → closed; only drafts editable |
| | Self, manager assessment | Verified | Only the employee / the direct manager; competencies must all be rated |
| | 360 feedback | Verified | Names hidden; results only with ≥ 3 answers; comments sorted so order reveals nothing |
| | Submission, approval, ratings, calibration | Verified | Final rating by `performance:manage`; a change from the manager's rating needs a reason; nobody calibrates their own review |
| | PIP management | Verified + **Fixed** | Lifecycle verified; read-all users could write check-ins (fixed); plan detail endpoint skipped the plan-feature check (fixed) |
| | Review history | Verified | `performance_review_events` |
| **C. Learning** | Catalogue, course creation | Verified | `learning:manage`; drafts invisible to employees |
| | Enrolment, assignment | Verified | Self, manager (reporting line), HR (anyone, department); one open attempt per course |
| | Progress, completion, certificates | Verified + **Fixed** | Certificate expiry clamped every date to the 28th (31 Mar + 1 month gave 28 Apr); now calendar months |
| | Skills gap | Verified + **Fixed** | Duplicate skills in requirements caused a 500; skill endpoints had no plan check (now performance reviews **or** learning) |
| | Learning reports | Verified | Team/company dashboard, report-library entries |
| **D. Engagement** | Survey data, anonymous handling | Verified | Anonymous responses store no user, employee or invitation (database check constraint) |
| | Trend dashboard | Verified | Hidden below the survey's minimum group size |
| | Department-level analytics | **Fixed (was missing)** | New `GET /engagement/surveys/{id}/departments`: named responses only, minimum group size, complementary suppression; card on the Engagement page |
| | Action plan creation and tracking | Verified + **Fixed** | Ticking an action never saved: the page sent the whole plan (id, timestamps) and the API rejects unknown fields. The service docstring claimed owners can tick their own actions; they cannot (docstring corrected) |
| **E. Delegation & SLA** | Delegation, dates, permissions | Verified + **Fixed** | Users without `users:read` were told to "ask an administrator", but no administrator path exists; new colleague search (name only, 2+ letters) |
| | Approval reminders | Verified + **Fixed** | Delegates were not reminded; now they are |
| | SLA tracking, escalation | Verified | `GET /workflows/sla`; escalation from Phase 11 |
| | Delegation audit history | Verified | `workflow.delegation_created/revoked`, `on_behalf_of` on decisions |
| | Decision on an older approval | **Fixed** | The decision response was looked up in the decider's newest 200 approvals; older ones answered HTTP 500 |
| **F. AI drafts** | JD, interview questions, report summary | Verified (template path) | Live generation **Blocked**: no AI key |
| | Fallback without credentials | Verified | Clearly labelled template, never presented as AI output; app stays operational |
| | Errors, usage tracking | Verified | Provider errors → template; refusals and invalid JSON not shown; each call logged with outcome/tokens/latency, never the text |

## 3. Bugs found and fixed

| # | Severity | Module | Defect (before) | Fix | Test |
|---|---|---|---|---|---|
| 1 | High (authorisation) | Performance | `performance:read:all` (meant to be read-only, e.g. an auditor role) could create and edit anyone's goals, request 360 feedback and write PIP check-ins | `_require_writer`: self, reporting line or `performance:manage` | `test_read_all_is_read_only_for_goals`, `test_read_all_cannot_request_feedback_or_write_plan_checkins` |
| 2 | Medium (crash) | Workflow approvals | Deciding an approval older than the decider's newest 200 raised `StopIteration` → 500 (decision was saved, response failed) | Look the decided approval up by id | `test_deciding_an_old_approval_does_not_fail` |
| 3 | Medium (crash) | Skills | Duplicate skill in designation requirements → unique-constraint 500 | 422 validation | `test_duplicate_skill_requirements_are_a_validation_error` |
| 4 | Medium (broken feature) | Engagement UI | Ticking an action plan item always failed silently (422, no error toast) | Send only accepted fields; error toast | `phase1.test.tsx` |
| 5 | Medium (dead end) | Delegation UI | Users without `users:read` could not delegate at all | Colleague search endpoint + picker | `test_delegate_is_reminded_and_candidates_search`, `phase1.test.tsx` |
| 6 | Low (data) | Learning | Certificate expiry clamped to day 28 | Calendar-month arithmetic | `test_certificate_expiry_uses_calendar_months` |
| 7 | Low | Delegation | Delegates got no reminder | Reminder includes active delegates | same as 5 |
| 8 | Low (plan gating) | Performance | Plan detail, acknowledge and skill endpoints did not check the plan feature | Feature checks added | covered by existing gating tests + new tests |
| 9 | Low (performance) | Performance | Goal and PIP lists ran 1–3 queries per row (N+1; up to 500 goals / 200 plans) | Batched queries | `test_goal_list_keeps_each_goals_key_results`, plan list assertions |
| 10 | Low (consistency) | Performance/Learning | Another company's employee id returned an empty list instead of 404 (no data exposed) | 404 like every other read | `test_other_company_cannot_reach_records_through_the_api` |
| 11 | Low (UI) | Performance/Learning/Delegation | Several tabs showed "No …" when the API failed (feedback inbox, plans, cycles, calibration, courses, delegations, action plans); several actions had no error message | Error states and error toasts | `phase1.test.tsx` |
| 12 | Test defect | Recruitment | Two hiring tests used fixed dates (offer expiry 20 Nov 2026) and started failing once the date passed; the service was right | Dates relative to today | `test_hiring.py` |
| 13 | Typing | Phase 14 services | 16 mypy errors (mypy was clean before Phase 14) | Typed result tuples | `mypy app`: no issues |

## 4. Missing functionality (not built in this phase)

- **Goal approval** (prompt item A): no approval step for goals; needs a status, migration and UI.
- **Engagement action owners** cannot tick their own actions (only `engagement:manage`).
- **Assigning courses** offers only the first 25 courses in the picker.
- **Frontend lint**: the project has no ESLint configuration; TypeScript strict mode is the only static check.
- **Error tracking service** (e.g. Sentry): none integrated; errors are logged with request ids.
- Modules out of scope for Phase 1 by instruction: statutory payroll, helpdesk, benefits, biometric devices.

## 5. Security findings

| Finding | Status |
|---|---|
| Read-all permission allowed writes in performance (bug 1) | Fixed |
| Cross-company access to employees, payroll runs/items, goals, reviews, plans, skills, courses, enrolments, action plans | None found: 16 write/read probes answer 403/404, lists are empty (`test_phase1_security.py`) |
| Row-level security without application filters | Verified for 11 Phase 14 and payroll tables with real rows of both companies, plus every tenant table (`test_rls.py`) |
| Workflow approvals by non-approvers (HR admin, company admin, finance, other company, the subject) | Refused; verified |
| Production settings accepted the development database passwords and localhost/`*`/http CORS origins | Fixed: refused at start-up when `ENVIRONMENT=production` |
| Secrets in the repository | None: no `.env` committed; credentials read from environment only; the compose file's defaults are development values that production start-up now refuses |
| Anonymous surveys | No respondent identity stored; department scores exclude anonymous answers and suppress small groups |

## 6. Integration findings (summary)

All six integrations have their code paths verified by mock/simulator-based tests (174 tests pass);
**none could be verified live**: no Razorpay, Twilio or AI credentials, no e-signature provider,
no validated GST rules, no public DNS/TLS. Details and manual steps:
[PHASE_1_INTEGRATION_REPORT.md](PHASE_1_INTEGRATION_REPORT.md).

## 7. Database audit

- Migrations 0001–0033 applied to an empty database, downgraded to 0003 and upgraded again, and
  0033 downgraded/upgraded on its own: all succeeded. 0003 is deliberately irreversible
  (documented: restore from backup).
- Models compared with the migrated schema (Alembic autogenerate compare): **0 differences**; now a
  permanent test (`test_models_match_the_migrated_schema`).
- Foreign keys: 264 FK columns are in no index. Most are low-volume lookups or are filtered together
  with `tenant_id` through composite indexes. Migration **0033** adds 13 indexes where a lookup or a
  parent delete would scan a growing table (Phase 14 tables, workflow approvals/executions by employee,
  survey responses by respondent, project tasks/activity/time entries, policy acknowledgements).
  Built `CONCURRENTLY IF NOT EXISTS` so it does not block writes on a live database.
- No historical migration was modified.
