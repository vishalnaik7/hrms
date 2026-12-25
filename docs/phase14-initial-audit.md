# Phase 14 initial audit and agreed scope

Audited on **1 Nov 2026** from the code, migrations (head 0031), plan catalogue and the Phase 1–13
documents. Status words: **Exists** (working, tested), **Partial**, **Missing**, **Blocked**.

## Requested areas vs. what exists

| Area | Requirement | Before Phase 14 | Decision |
|---|---|---|---|
| Performance | Goals/OKRs, cycles, self + manager assessments, 360 feedback, competencies, ratings and calibration, PIPs, history | **Missing.** Plan features `performance.goal_management` and `performance.performance_reviews` exist in Growth and Enterprise but are `implemented=False`; no tables, services or pages | **Build** (new module) |
| Learning | Course catalogue, enrolment, assignments, completion, certificates, history, skills gap, manager dashboard | **Missing** (no feature, tables or pages) | **Build**; new feature `learning.training_management`, mapped to Growth and Enterprise |
| Engagement | Engagement surveys | **Exists** (Phase 7: pulse, engagement, exit surveys; anonymous mode stores no respondent link; results only above the company's minimum group size) | Reuse |
| | Anonymous feedback with privacy safeguards | **Exists** via anonymous surveys | Reuse; documented |
| | Satisfaction analytics, engagement trends | **Partial** (per-survey results only) | **Build** trend across surveys with the same safeguards |
| | Recognition and rewards history | **Exists** (Phase 6 recognition feed, categories, moderation); no monetary rewards | Reuse; rewards out of scope |
| | Action plans for low engagement | **Missing** | **Build** |
| Analytics | Headcount, departments, attrition, recruitment, attendance/leave, payroll cost | **Exists** (people analytics Phase 7, enterprise dashboard Phase 11, report library with CSV/XLSX/PDF) | Reuse |
| | Performance distribution, training completion, engagement | **Missing** | **Build** as dashboard sections and report-library reports |
| Workflow | Multi-level, conditional routing, escalation, history, retry, audit | **Exists** (Phases 8, 9, 11) | Reuse |
| | Delegation | **Missing** | **Build** (approval delegation with date range) |
| | Approval reminders for workflow approvals | **Partial** (reminders cover leave/attendance/overtime/expense/travel, not workflow approvals) | **Build** |
| | SLA tracking | **Partial** (due dates, escalation; no SLA metrics) | **Build** SLA report |
| AI | Policy Q&A (RAG), handbook search, leave/attendance guidance, self-service tools, usage/cost tracking, fallback | **Exists** (Phases 10–11: tenant-isolated retrieval with audience checks, citations, tools with confirmation, governance) | Reuse |
| | Report summarisation, job descriptions, interview questions | **Missing** | **Build** as draft-only generators with validated JSON output and a non-AI fallback; live generation **Blocked** (no AI provider key, as in Phase 10) |
| Security | Tenant isolation, RBAC, audit, RLS role | **Exists** platform-wide | Apply to every new table and route |

## Duplicates avoided

- No new survey, poll, recognition or announcement engine.
- No second workflow engine or approval inbox: delegation and reminders extend the existing workflow
  approvals.
- Analytics extend the enterprise dashboard and report library instead of a new reporting stack.
- AI drafts reuse the provider integration, governance switches, quotas and request log.

## Phase 13 boundary

Razorpay live verification remains **Blocked** (no rotated test credentials, no HTTPS tunnel). Phase
14 does not touch billing behaviour; see `phase13-final-closure.md`.
