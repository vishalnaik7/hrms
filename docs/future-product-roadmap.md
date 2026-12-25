# Future Product Roadmap — Competitor Parity (proposal for review)

Date: 13 December 2026 · Status: **PROPOSAL. Nothing here is approved or started.**
This roadmap comes from `feature-gap-analysis.md`. It gives no dates and no effort estimates.
The complexity column is relative size only:

* **S**: Small
* **M**: Medium
* **L**: Large
* **VL**: Very Large

"Suggested phase" is a grouping label, not a commitment. Each phase needs the product owner's
approval before planning starts.

Status codes: P = PARTIAL · M = MISSING · B = BLOCKED. Competitor: K = Keka, D = Darwinbox
(verified on public pages); "—" = not found publicly.

## P0 — Critical before positioning as a payroll/HR suite for Indian SMEs and mid-market

| # | Feature | Status | Competitor | Business value | Cx | Dependencies | Suggested phase |
|---|---|---|---|---|---|---|---|
| 1 | Statutory compliance validation: PF/ESI/gratuity sign-off, PT for more states, LWF | P | K, D | Payroll cannot be sold without it | L | Payroll consultant/legal review (external) | 18-A |
| 2 | Income-tax and TDS rule set (old/new regime, declarations, proofs, Form 16/24Q) | B | K, D | Core payroll expectation | VL | Item 1; approved tax rules | 18-A / 19 |
| 3 | Bank salary disbursement file | M | K | Every payroll customer needs it | M | Bank format specs | 18-B |
| 4 | Accounting / GL journal export | M | K, D | Finance close | M | Cost centres (exist); GL mapping | 18-B |
| 5 | Multi-factor authentication (TOTP; WebAuthn later) | M | K | Enterprise security checklists | M | Auth service | 18-B |
| 6 | HR letter generation (templates → PDF → e-sign) | M | K, D | Daily HR task | M | PDF pipeline (exists); e-sign live (blocked) | 18-C |
| 7 | Compensatory off | M | — | Common Indian policy | M | Leave ledger, attendance (exist) | 18-C |
| 8 | Career portal + job application intake | M | K, D | Inbound hiring | M | Recruitment, upload scanning (exist) | 18-C |
| 9 | Employee helpdesk / ticketing (confidential category reusable for grievances) | M | K, D | Replaces ad-hoc HR queries | M | Workflow SLA engine (exists) | 18-C |
| 10 | Turn on live integrations: SMTP, SMS, e-sign, IdP (SSO), Razorpay, S3, Sentry, staging | B | K, D | Production readiness | M | Credentials and accounts (owner action) | Ops track (parallel) |

Order: 10 runs in parallel throughout; 1 → 2; 3 and 4 together; 5; then 6–9.

## P1 — High business value

| # | Feature | Status | Competitor | Business value | Cx | Dependencies | Suggested phase |
|---|---|---|---|---|---|---|---|
| 11 | Roster planning + shift rotation | M | K, D / K | Shift-heavy sectors | L | Shift module (exists) | 19 |
| 12 | Biometric device integration (punch import/push API) | M | K, D | Factories and offices | L | Device vendor; consent (legal) | 19 |
| 13 | Timesheet approval cycle + billable hours | P/M | K | Services firms | M | Timesheets (partial) | 19 |
| 14 | Configurable leave year, tenure and pro-rata accruals | P | K, D | Indian fiscal-year policies | M | Leave engine | 19 |
| 15 | Continuous feedback + 1:1 meetings | P/M | K, D | Performance culture | S–M | Goals and reviews (exist) | 20 |
| 16 | Compensation revision cycle (merit budgets, letters) | P | K, D | Appraisal season | L | Item 6 (letters) | 20 |
| 17 | Job-board posting | M | K, D | Candidate reach | L | Item 8; partner APIs | 20 |
| 18 | Recruitment analytics + candidate communication templates | P | K, D | Hiring efficiency | M | Recruitment | 20 |
| 19 | Grievance management | M | — | POSH and labour obligations | M | Item 9 | 20 |
| 20 | Native mobile apps (after PWA hardening and offline punch) | P/M | K, D | Field workforce | VL | Stable mobile API | 21 |

## P2 — Enterprise capabilities

| # | Feature | Status | Competitor | Cx | Dependencies | Suggested phase |
|---|---|---|---|---|---|---|
| 21 | 9-box, succession, career paths/IDP | M | K, D | M | Reviews, calibration, skills (exist) | 21 |
| 22 | Learning paths, quizzes, classroom sessions, content hosting | P/M | K, D | M–L | LMS; object storage (S3 blocked) | 21 |
| 23 | SCIM provisioning | M | D | M | SSO live | 22 |
| 24 | Public API keys / OAuth clients + published API reference | P | K, D | M | API gateway policies | 22 |
| 25 | Multi-language UI | M | D | L | i18n framework | 22 |
| 26 | Expense OCR, mileage, grade/location policies | P/M | K, D | M | OCR/maps providers | 22 |
| 27 | Reward points and redemption | M | K, D | L | Reward vendor | 22 |
| 28 | Project cost, utilisation, resource planning | P/M | K | M | Item 13 | 22 |
| 29 | Asset maintenance + inventory | P | K, D | M | Assets (exist) | 23 |
| 30 | Background verification integration | M | K | L | Vendor + consent | 23 |
| 31 | Induction programmes, exit interviews, general social feed | P | K, D | S–M | Existing modules | 23 |
| 32 | Data residency choice, security certifications, external pentest | B/P | K, D | L | Hosting; auditors | Ops/compliance track |
| 33 | Compensation planning and benchmarking | M | D | L | Item 16; market data source | 23 |

## P3 — Advanced differentiators (all need an AI provider and governance review)

| # | Feature | Status | Competitor | Cx | Dependencies |
|---|---|---|---|---|---|
| 34 | Enable the existing AI assistants (policy Q&A, HR chatbot, workforce insights, workflow help) | B | K, D | M | AI provider key, opt-in, AI governance (exists) |
| 35 | Natural-language analytics (permission-safe) | M | K, D | L | Item 34 |
| 36 | Aggregate predictive analytics (attrition) | M | D | L | Data history; see H rules |
| 37 | AI learning assistant / tutor | M | K, D | M | Items 22, 34 |
| 38 | MCP server for external AI agents | M | K, D | M | Item 24; permissions |
| 39 | AI candidate screening support (assistive only, never auto-reject) | B/P | K, D | L | Fairness review (legal) |
| 40 | Travel booking via partner | M | D | L | Partner contract |
| 41 | Multi-country payroll | M | D | VL | Deferred until India payroll is validated |

## Not on the roadmap (see gap analysis H)

The following are excluded unless the product owner explicitly approves them:

* automatic AI rejection of candidates;
* face matching;
* continuous location tracking;
* individual flight-risk scores;
* automatic data deletion.

## Decisions needed from the product owner

1. Target segment for the next phase. Payroll-first (P0 items 1–4) or HR-ops-first (items 5–9)
   changes the order.
2. Engage a payroll compliance consultant for items 1–2.
3. Provide or arrange the credentials for item 10.
4. Decide on native apps vs PWA-first (item 20).
