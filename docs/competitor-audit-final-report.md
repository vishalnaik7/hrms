# Competitor Audit — Final Report (ConnectHiveCRM vs Keka and Darwinbox)

Audit date: 13 December 2026 · Competitor research: 12–13 December 2026 (official public pages only)
Status: **audit and documentation only. No code, schema or migration was changed, nothing was
deployed, and Phase 18 has not started.**

## 1. Executive summary

ConnectHiveCRM has a broad, well-tested HR core. It is strongest in:

* multi-tenant isolation;
* governance (audit, privacy, legal hold, AI governance);
* the workflow engine;
* analytics and reporting.

It is **not equivalent** to Keka or Darwinbox. The main differences:

* **Payroll is not compliance-validated.** No income-tax or TDS, PT for Maharashtra only, no
  bank or GL files.
* **Several common modules are missing:**
  * helpdesk;
  * HR letters;
  * career portal;
  * roster and biometric integration;
  * succession and 9-box;
  * learning paths;
  * MFA;
  * native apps.
* **All live AI and vendor integrations are blocked** on credentials or infrastructure.

## 2. Totals (183 unique features)

| ConnectHiveCRM status | All 183 | Core list A–O (167) | Category P extras (16) |
|---|---:|---:|---:|
| COMPLETE | 96 | 96 | 0 |
| PARTIAL | 37 | 37 | 0 |
| MISSING | 37 | 22 | 15 |
| BLOCKED | 13 | 12 | 1 |
| UNVERIFIED | 0 | 0 | 0 |
| NOT APPLICABLE | 0 | 0 | 0 |

How features were counted:

* Duplicates were merged: holiday calendars, F&F, reimbursements, recruitment analytics,
  learning analytics, and AI recruitment.
* Placeholders, mocks, simulated providers, deterministic "AI" and bare tables were not counted
  as complete.

## 3. Competitor coverage (public evidence only)

| | VERIFIED | NOT FOUND IN PUBLIC SOURCES | UNVERIFIED (vendor demo required) |
|---|---:|---:|---:|
| Keka | 144 | 39 | 0 |
| Darwinbox | 129 | 47 | 7 (LMS pages returned 404) |

How to read these numbers:

* NOT FOUND does not mean the competitor lacks the feature.
* Keka's help centre (403) could not be read.
* Many Darwinbox product pages returned 404.

ConnectHiveCRM gaps against features verified for **both** competitors:

| Status | Count |
|---|---:|
| Missing | 19 |
| Partial | 22 |
| Blocked | 10 |

## 4. Coverage by category

| Category | Complete | Partial | Missing | Blocked |
|---|---:|---:|---:|---:|
| Core HR | 11 | 1 | 0 | 0 |
| Attendance and workforce | 6 | 3 | 3 | 0 |
| Leave | 6 | 1 | 1 | 0 |
| Payroll and compensation | 6 | 8 | 0 | 2 |
| Recruitment | 5 | 4 | 3 | 1 |
| Onboarding and offboarding | 6 | 2 | 0 | 1 |
| Performance and talent | 5 | 4 | 3 | 0 |
| Learning | 5 | 3 | 3 | 0 |
| Engagement | 6 | 2 | 2 | 1 |
| Expense, travel and assets | 6 | 3 | 1 | 0 |
| Projects and time | 2 | 2 | 3 | 0 |
| Workflow | 9 | 1 | 0 | 0 |
| Analytics | 10 | 0 | 0 | 0 |
| AI | 2 | 0 | 3 | 5 |
| SaaS and enterprise admin | 11 | 3 | 0 | 2 |
| Additional capabilities (P) | 0 | 0 | 15 | 1 |

## 5. Top 20 gaps

| # | Gap | Status | Keka | Darwinbox | Priority |
|---|---|---|---|---|---|
| 1 | Income-tax and TDS calculation, Form 16/24Q | BLOCKED (compliance) | Verified | Verified | P0 |
| 2 | Statutory validation: PF/ESI/gratuity sign-off, multi-state PT, LWF, filing files | PARTIAL | Verified | Verified | P0 |
| 3 | Bank salary disbursement file | MISSING | Verified | Not found | P0 |
| 4 | Accounting / GL journal export | MISSING | Verified | Verified | P0 |
| 5 | Multi-factor authentication | MISSING | Verified | Not found | P0 |
| 6 | HR letter generation | MISSING | Verified | Verified | P0 |
| 7 | Employee helpdesk / ticketing | MISSING | Verified | Verified | P0 |
| 8 | Career portal | MISSING | Verified | Verified | P0 |
| 9 | Compensatory off | MISSING | Not found | Not found | P0 (common Indian requirement) |
| 10 | Live SSO, e-signature, billing and AI providers | BLOCKED | Verified | Verified | P0 (ops) |
| 11 | Roster planning + shift rotation | MISSING | Verified | Verified / Not found | P1 |
| 12 | Biometric device integration | MISSING | Verified | Verified | P1 |
| 13 | Native mobile apps | MISSING (PWA only) | Verified | Verified | P1 |
| 14 | Timesheet approval + billable hours | PARTIAL / MISSING | Verified | Not found | P1 |
| 15 | Job-board posting | MISSING | Verified | Verified | P1 |
| 16 | Configurable leave year and accrual rules | PARTIAL | Verified | Verified | P1 |
| 17 | Compensation revision cycle | PARTIAL | Verified | Verified | P1 |
| 18 | Continuous feedback + 1:1 meetings | PARTIAL / MISSING | Verified | Verified | P1 |
| 19 | 9-box, succession, career paths/IDP | MISSING | Verified | Verified | P2 |
| 20 | Learning paths, assessments, content hosting | MISSING / PARTIAL | Verified | Verified / Unverified | P2 |

## 6. Where ConnectHiveCRM is comparable or stronger (from code evidence)

These are not competitive claims. A competitor's equivalent was not tested.

* Database-enforced tenant isolation (Postgres RLS), with tests.
* Audit log, privacy and DSAR tooling, legal hold, retention, and AI governance with opt-in.
* Workflow engine: branching, SLA, versioning and insights.
* Validated report builder, scheduled reports and metric definitions.
* Four-eyes approval of statutory rules, with versioning.

## 7. What could not be verified

* UI and UX quality, accessibility, real-device mobile behaviour (manual review required).
* Live external providers:
  * SMTP;
  * SMS;
  * Slack;
  * e-signature;
  * Razorpay;
  * IdP/SSO;
  * S3;
  * Sentry;
  * AI.
* Staging and production behaviour; performance at production scale.
* Legal correctness of statutory calculations.
* Competitor capabilities behind logins, help centres (Keka 403) and missing pages (many
  Darwinbox 404s). These need vendor demos.

## 8. Documents

| Document | Contents |
|---|---|
| `docs/competitor-feature-audit.md` | Master matrix (183 rows) |
| `docs/connecthivecrm-current-capabilities.md` | Inventory and verified capabilities |
| `docs/keka-feature-analysis.md` | Keka public-evidence catalogue |
| `docs/darwinbox-feature-analysis.md` | Darwinbox public-evidence catalogue |
| `docs/feature-gap-analysis.md` | Lists A–H, missing-feature profiles, UX maturity |
| `docs/future-product-roadmap.md` | P0–P3 proposal (no dates) |
| `docs/feature-audit-evidence.md` | Method, inventory, per-feature evidence, sources |
| `docs/competitor-audit-final-report.md` | This report |

## 9. Next step

Stop here. The product owner should review these documents and decide on:

* the target segment;
* engaging a compliance consultant;
* provisioning credentials;
* native apps vs PWA.

Phase 18 planning should start only after that explicit approval.
