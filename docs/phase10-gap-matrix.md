# Phase 10 — Requirements gap matrix (Recruitment, Project Management, AI)

Audit of the repository on 2026-10-30. Status reflects code and executed tests, not documentation
claims. Updated as Phase 10 closes items.

Legend: **IT** implemented and tested · **P** partially implemented · **M** missing · **B** blocked
(provider credentials / infrastructure / approval) · **NA** not applicable.

## Audit findings

1. **No version control.** The working directory is not a Git repository (`git status`: "not a git
   repository"), so there is no diff history to protect. All Phase 10 changes are additive; existing
   files are only edited where integration requires it.
2. **Phase 9 evidence (prerequisites verified, 2026-10-30):** backend 1,006 passed; Playwright on the
   live Docker stack 55/55; migrations `0011`–`0022` round-trip on the test DB; RLS active with the
   restricted `hrms_app` role; MinIO storage; ClamAV scanning enforced; SSRF-safe outbound client.
   Phase 9 items still blocked (live payment/SMS/IdP/DNS/push, e-signature provider, statutory
   payroll) remain blocked and are not assumed by Phase 10.
3. **Module keys already exist** in the feature catalogue and plans, marked *not implemented*
   (shown as "coming soon"): `recruitment.candidate_management`, `recruitment.ai_resume_screening`,
   `projects.project_management` (+ `resource_planning`, `revenue_forecasting`), `ai.hr_assistant`,
   `ai.policy_assistant`, `ai.document_processing`. Recruitment and Project Management are sold as
   **separate add-on products** (Recruitment Pro/Advanced, PM Basic/Pro/Advanced);
   `ai.policy_assistant` is in Strength+, `ai.hr_assistant` / `ai.document_processing` in
   Growth/Enterprise. Entitlement checks deny unimplemented keys (`FEATURE_NOT_IMPLEMENTED`), so a key
   is switched on only when its module is delivered.
4. **No recruitment, project or AI code exists** (no models, routes or UI). Pre-boarding (Phase 8)
   already provides the candidate → employee joining transition and is the hiring handoff target.
5. **No AI infrastructure is installed:** no LangChain/LangGraph, no LLM or embedding SDK, no model
   credentials. The PostgreSQL image is `pgvector/pgvector:pg17`, but the extension is not used.
6. **No calendar provider** is integrated (no Google/Microsoft adapters).
7. Reusable: tenant + RLS, RBAC (`require`, `Perm`), entitlements (`require_feature`), stored files
   with ClamAV scan lifecycle, notifications + digests, audit log, workflow engine (events,
   approvals), report builder, pre-boarding, SSRF-safe HTTP client, worker loop.

## Decisions taken (safe defaults; change requires approval)

| Topic | Decision | Reason |
|---|---|---|
| AI orchestration | No LangChain/LangGraph added. A small provider-adapter interface with `AI_PROVIDER=none` default; an Anthropic Messages API adapter over `httpx` | the prompt allows existing frameworks only; none is installed |
| AI credentials | None available → AI generation shows **setup required**; never fabricated answers | no credentials supplied |
| Policy retrieval | PostgreSQL full-text search over tenant-scoped chunks (no data leaves the system); embeddings/pgvector reranking only when an embedding provider is configured | works without external providers; honest citations |
| Resume parsing | Deterministic extraction (PDF via `pypdf`, DOCX via `defusedxml`), recruiter review required; AI-assisted extraction only with a configured provider and `recruitment.ai_resume_screening` | no provider; avoids invented qualifications |
| Calendar | Manual scheduling + downloadable `.ics`; status "no calendar provider" | no provider |
| Offers e-signature | Offer acceptance recorded manually; no e-signature claim (Phase 9: provider blocked) | honesty |
| Time tracking | Task time entries visible to the person, project managers and authorized roles only; no activity monitoring | §17 |

## Matrix

| # | Requirement | Status (audit) | Plan |
|---|---|---|---|
| A1 | Job requisitions: CRUD, approval, publish/pause/close/archive, salary visibility, history | M | Increment 2 |
| A2 | Candidates: profile, documents (scanned), consent, notes (restricted), duplicates + merge, retention | M | Increment 2 |
| A3 | Application pipeline: configurable stages, transitions history, rejection reasons, kanban, bulk ops | M | Increment 2 |
| A4 | Resume parsing pipeline (scan → extract → sections → review) | M | Increment 3 |
| A5 | JD matching with evidence, no automatic decisions, no protected attributes | M | Increment 3 |
| A6 | Interview scheduling (rounds, panel, time zones, manual/unconfigured calendar) | M / B (calendar) | Increment 4 |
| A7 | Structured interview feedback with permissions and revision history | M | Increment 4 |
| A8 | Offers: approval, versions, expiry, acceptance; onboarding handoff via pre-boarding | M | Increment 4 |
| A9 | Recruitment reports and dashboard | M | Increment 10 |
| B1 | Projects: lifecycle, members/roles, milestones, archive, activity, budget restricted | M | Increment 5 |
| B2 | Tasks: statuses, dependencies (no cycles), subtasks, labels, comments, effort, attachments | M | Increment 5 |
| B3 | Views: list, kanban, calendar, timeline, My Tasks, workload (server-side pagination) | M | Increments 5, 9 |
| B4 | Collaboration: comments, mentions, notifications, reminders, overdue, activity feed | M | Increment 6 |
| B5 | Time entries and workload (no surveillance) | M | Increment 6 |
| B6 | Project reports (no payroll/confidential joins) | M | Increment 10 |
| C1 | Role-aware AI access (auth → tenant → RBAC → entitlement → scoped retrieval → redaction → audit) | M | Increment 7 |
| C2 | Policy RAG (versions, citations, insufficient evidence, injection resistance, evaluations) | M / B (LLM) | Increment 7 |
| C3 | Tool registry (typed, allowlisted, re-checked permissions, idempotent, audited) | M | Increment 8 |
| C4 | Human approval classes (read / draft / approval-required) | M | Increment 8 |
| C5 | Quality, cost, reliability (budgets, rate limits, usage metrics, prompt versions, evals) | M | Increments 7–8 |
| D1 | Entitlements: switch module keys to implemented, backend enforcement, action permissions | P (keys exist) | Increment 2 onward |
| D2 | Frontend navigation and screens for all modules | M | Increment 9 |
| D3 | Tests (recruitment, projects, AI, regression, migrations, Docker) | M | each increment |
| D4 | Documentation and Known Limitations | M | Increment 11 |

Phase 10 progress is recorded below this line per increment.

### Increment 2 — Recruitment core (2026-10-30)

- Migration `0023`: 9 recruitment tables with RLS; 11 Phase 10 permissions and role grants (frozen
  catalogue); `recruitment.candidate_management` marked implemented (sold as the Recruitment add-on).
- A1 **IT**: requisitions with state machine (draft → pending approval → approved/rejected →
  published ⇄ paused → closed → archived), maker-checker approval, rejection reason, append-only
  history, salary fields only with `recruitment:salary`, edits only in draft/rejected.
- A2 **IT** (core): candidates with configurable duplicate matching (e-mail / phone digits),
  forced create, audited merge (refused on same-requisition clash), anonymization (identity, notes and
  documents erased), retention job (no default period), scanned documents with authorized, audited
  downloads, private notes with `recruitment:notes`.
- A3 **IT** (backend): configurable stages (never deleted; one active terminal stage per kind),
  applications only to open requisitions, optimistic versioning, no manual "Hired", reasons required
  for reject/withdraw, all-or-nothing bulk moves, stage history, per-stage counts for the kanban.
- Hiring managers see only their requisitions/applications, with candidate contact hidden.
- Fix found on the way: custom roles were capped at 100 permissions (now 200) — the catalogue has
  more than 100 company permissions after this phase.
- Tests: `test_recruitment.py` 15 passed; RLS, anonymous-access, permission and role tests passed.

### Increments 3–4 — Screening, interviews, feedback, offers (2026-10-30)

- A4 **IT**: deterministic resume parsing (`integrations/resume_parser.py`): PDF (`pypdf`, 30 pages,
  200k chars) and DOCX (`defusedxml`, `word/document.xml` only); images → *unsupported* (no OCR);
  only files that passed the malware scan are parsed (worker); every value has a source excerpt;
  experience years only when stated; recruiter applies chosen values (audited). Hostile input tested:
  XML entity bomb, corrupted PDF/DOCX, prompt-injection text (changes nothing).
- A5 **IT**: matching shows matched / unverified (resume text only) / missing skills with excerpts and
  stated experience; explicit notice that it is not a decision; no personal attributes; never moves
  an application. AI-assisted screening (`recruitment.ai_resume_screening`) is **not enabled** (no AI
  provider configured).
- A6 **IT / B**: interviews (rounds, panel of active users, IANA time zones, UTC storage, reschedule,
  cancel/complete/no-show, in-app notifications, one reminder ~24 h ahead, `.ics` download).
  `calendar_status = no_provider` — **no calendar provider** (Google/Microsoft) integrated; nothing
  claims an invitation was delivered.
- A7 **IT**: structured feedback (criteria from the interview, ratings 1–5 with evidence, strengths,
  concerns, recommendation), drafts, submission, revision history; panelists cannot see others'
  feedback before submitting their own; `recruitment:notes` holders and the hiring manager see all.
- A8 **IT**: versioned offers (new version supersedes), maker-checker approval, "sent" and the
  candidate's answer recorded by a recruiter (`esignature: not_used`), expiry job, acceptance marks
  the application hired, handoff creates a **pre-boarding record** (needs `preboarding:manage`), no
  employee or login is created. Known limitation: pre-boarding's create commits internally, so two
  simultaneous handoff clicks could create two pre-boarding records (pre-boarding flags duplicates).
- Migration `0024` (6 tables, RLS). Tests: `test_screening.py` 7, `test_hiring.py` 6,
  `test_recruitment.py` 15 — 37 passed together with pre-boarding tests.

### Increments 5–6 — Projects, tasks, collaboration (2026-10-30)

- Migration `0025` (10 tables, RLS); `projects.project_management` marked implemented (PM add-on).
- B1 **IT**: projects with key, department, dates, priority, status, budget (only with
  `projects:budget`), time tracking switch, archive/restore (owner), members with roles
  (owner/manager/member/viewer, at least one owner, active company users only), milestones with
  progress, activity feed. Visibility: members or `projects:read:all`.
- B2 **IT**: tasks with per-project sequential numbers (`WEB-12`, project row lock), configurable
  statuses with categories and allowed transitions, optimistic versions, subtasks (one level),
  labels, estimates, assignee must be a member, dependencies within the project with cycle detection
  under a project lock, "done" blocked by unfinished dependencies, comments, scanned attachments.
- B3 **P**: server-side paginated and filtered task lists (mine, project, status/category, assignee,
  milestone, label, text, due range, overdue; sorts for board/list/due/priority) — board, calendar
  and timeline screens come with the frontend increment.
- B4 **IT**: notifications for assignment, member added, status change, mention (members only;
  others ignored), milestone completed, due tomorrow and overdue (worker, once per day / weekly);
  titles carry only the task reference.
- B5 **IT**: self-logged time entries only when the project tracks time; members see only their own
  time; owners/managers see all and the workload view (explicitly not a productivity measure).
- B6 **IT** (per project): status summary, overdue count, milestone progress, completions per week,
  estimate vs logged (owners/managers only). No payroll or HR data joined.
- Tests: `test_projects.py` 11 passed; RLS / anonymous-access / logging regression 13 passed.

### Increment 7 — AI policy assistant (2026-10-30)

- Migration `0026` (5 tables, RLS); `ai.policy_assistant` and `ai.hr_assistant` marked implemented
  (Strength+ / Growth+ plans as already catalogued).
- C1 **IT**: checks in code before any data is read or sent — entitlement (route), permission
  `ai:assistant:use`, per-user and per-company daily limits, retrieval scoped to the company, the
  document audience (everyone or chosen roles) and effective date; the model decides nothing about
  access.
- C2 **IT (retrieval) / B (live generation)**: knowledge documents from pasted text, scanned PDF/DOCX
  uploads (worker extracts after a clean scan) and published company policies; versions replace and
  archive older ones; PostgreSQL full-text retrieval with OR-matching and a 50 % term-coverage rule
  (otherwise *insufficient evidence*); generation only when the platform configured a provider
  **and** the company opted in — otherwise the matching passages are shown with *setup required*;
  sources passed as delimited untrusted data; citations validated (unknown ones removed, uncited
  answers withheld); refusals and outages fall back to passages. Provider: official `anthropic` SDK
  (`claude-opus-5-5` by default, configurable), bounded timeout/retries, server-side refusal
  fallbacks. **No API key was available — live generation is not verified.**
- C5 **P**: request log per question (outcome, tokens, latency, prompt version; never the text),
  feedback (helpful / not helpful), company usage report (`ai:usage:read`), retrieval evaluation.
- Retrieval evaluation (8 fixture questions over 3 policies): first run recall@3 = 0.25 (all-terms
  query) → fixed → **recall@1 = 1.00, recall@3 = 1.00**. Small fixture set; not a claim about real
  company documents.
- Tests: `test_assistant.py` 14 passed (fake provider).

### Increment 8 — Assistant tools and human approval (2026-10-30)

- C3 **IT**: allowlist of six tools (`my_leave_balance`, `my_attendance_summary`, `search_policies`,
  `summarize_project` — read; `draft_task` — draft; `draft_leave_request` — approval), filtered by
  permission and plan (`ai.hr_assistant` + the tool's module); typed Pydantic schemas with
  `extra="forbid"` (a self-service tool cannot be pointed at another employee); no SQL, shell, HTTP
  or file tools; unknown and forbidden tools look the same (404).
- C4 **IT**: read tools run at once; draft/approval tools create proposals that only the same user
  can confirm, within 30 minutes; permissions and plan are re-checked at execution; confirmation is
  idempotent; a confirmed leave request is submitted **pending** for the manager (the normal
  approval still decides). Free-text arguments are redacted in the stored call and the audit log.
- Model-driven chat: when generation is enabled, the model receives only the user's available tools
  (strict schemas, `tool_choice: auto`) and may propose one call per turn, which goes through the
  same registry; without a provider: *setup required*. No AI action hires, rejects, terminates,
  promotes or changes pay.
- Tests: `test_assistant_tools.py` 8 passed (fake model).

### Increments 9–11 — Screens, verification, documentation (2026-10-30)

- D2 **IT**: screens and navigation (gated by plan and permission): Recruitment (requisitions,
  pipeline board per stage with paged cards, application panel with skills evidence/offers/history,
  candidates with scanned uploads, extraction review and private notes, interview feedback, `.ics`),
  Projects (cards, board per status, list with filters, milestones, members, report and activity,
  My tasks, task page with comments), HR assistant (policy questions with sources, actions with
  confirmation, chat when a provider is enabled) and Assistant knowledge (documents, import of
  published policies, company opt-in, usage).
- D1 **IT**: module keys switched to implemented only when delivered; backend enforcement on every
  route; action-level permissions; remaining keys stay "coming soon".
- Fixes found during verification: custom-role permission cap (100 → 200); a Phase 1 refresh-reuse
  test that silently sent the valid cookie (two cookies in the test jar) — reuse detection itself was
  fine; 33 mypy errors in new code (typed row helper `app/db/rows.py`).

## Phase 10 closing summary

| Check | Command | Result |
|---|---|---|
| Backend tests | `pytest tests -o addopts=""` (test DB rebuilt from migrations) | **1,067 passed**, exit 0 |
| Migrations | `alembic downgrade 0022` → `upgrade head` on `hrms_test` | 0023–0026 down and up cleanly |
| Backend types / lint | `mypy app` (in Docker) · `ruff check app tests` | no issues (226 files) · clean |
| Frontend | `tsc -b` · `vitest run` · `npm run build` | clean · 30 files / 161 passed · ok (main 551 kB) |
| E2E on live Docker stack | `playwright test --workers=2` | **56 passed** (incl. assistant: cited passage, no generated text) |

**Blocked / incomplete (not claimed):** live AI generation and model tool proposals (no API key);
calendar and e-signature providers; AI resume screening, resource planning, revenue forecasting, AI
document processing (not implemented); adding project members from the UI, project calendar/timeline
views and a public careers page; concurrent double hand-over to pre-boarding can create two records;
Phase 10 endpoints not load-tested at 50,000 employees; retrieval quality measured only on an
8-question fixture set.
