# Feature Gap Analysis — ConnectHiveCRM vs Keka and Darwinbox

Date: 13 December 2026. Based on `competitor-feature-audit.md` (183 features). Competitor
evidence comes only from official public pages. **NOT FOUND** never means the competitor lacks
the feature.

Complexity scale: **Small** (one service/screen, no new integration) · **Medium** (several
screens or a new engine piece) · **Large** (a new module or external integration) · **Very
Large** (a new platform or app). These are relative sizes, not time estimates.

## A. Already complete in ConnectHiveCRM (96)

The full list, with evidence, is in `connecthivecrm-current-capabilities.md` §3.

| Category | Complete |
|---|---|
| Core HR | 11 of 12 |
| Analytics and reporting | 10 of 10 |
| Workflow | 9 of 10 |
| SaaS administration | 11 of 16 |

The deepest areas are tenant isolation, audit and privacy governance, and the workflow engine.

## B. Partial — needs improvement (37)

| Area | Partial feature | What is missing |
|---|---|---|
| Core HR | Bulk employee operations | Bulk field edits, bulk status changes, bulk letters |
| Attendance | Selfie attendance | Face matching (deliberately not built; see H) |
| Attendance | Timesheets | Submission/approval cycle, payroll and billing feed |
| Attendance | Workforce scheduling | Rule- or demand-based scheduling |
| Leave | Accrual rules | Configurable leave year (e.g. April–March), tenure and pro-rata rules |
| Payroll | PF, ESI, PT, gratuity | Compliance validation; PT for other states; validated ECR/challan files |
| Payroll | Bonus | Bonus plans; Payment of Bonus Act calculation |
| Payroll | F&F settlement | Tax exemptions and perquisites; compliance sign-off |
| Payroll | Compensation revisions | Revision cycles, merit matrix, budgets, letters |
| Payroll | Payroll integrations | Accounting and bank connectors |
| Recruitment | Screening | Scoring or ranking (only with a fairness review; see H) |
| Recruitment | Interview scheduling | Calendar availability; candidate self-scheduling |
| Recruitment | Candidate communication | Templates, e-mail log |
| Recruitment | Recruitment analytics | Time-to-hire, source effectiveness, conversion |
| Onboarding | Induction | Induction programme and sessions |
| Offboarding | Exit interviews | Interview scheduling and record (surveys exist) |
| Performance | Continuous feedback | Anytime feedback |
| Performance | 360 | Reviewer rules, weights, verified anonymity |
| Performance | Competency management | Competency library and ratings |
| Performance | Promotion workflows | Promotion process and letters |
| Learning | LMS | Content hosting and player |
| Learning | Video | Video hosting |
| Learning | Classroom | Sessions and attendance |
| Engagement | Social feed | General posts and groups (only the recognition wall exists) |
| Engagement | Mobile experience | Native apps (PWA only) |
| Expenses | Expense policies | Grade/location policies, budgets |
| Assets | Maintenance | Schedules, vendors, costs |
| Assets | Inventory | Consumables and stock |
| Projects | Timesheets | Approval, billing |
| Projects | Resource planning | Capacity planning |
| Workflow | Integration automation | Vendor connectors (Slack is blocked) |
| SaaS | Usage metering | Enforce storage/API limits |
| SaaS | API integrations | Third-party API keys/OAuth clients, published API reference |
| SaaS | Enterprise security | MFA, certifications, external pentest |

## C. Missing compared with Keka (27 verified on keka.com)

* **Time:** roster planning, shift rotation, biometric integration.
* **Recruitment:** job-board posting, career portal.
* **Talent:**
  * career paths and IDP;
  * succession;
  * 9-box;
  * learning paths;
  * learning quizzes;
  * 1:1 meetings.
* **Service:** helpdesk.
* **Projects:** billable hours, project cost, utilisation.
* **AI:** AI learning assistant, natural-language analytics, MCP server.
* **Security and platform:** MFA, native mobile apps.
* **Documents and onboarding:** HR letter generation, background verification.
* **Rewards and expenses:** reward points, receipt OCR, mileage.
* **Finance:** GL journal export, bank/WPS salary file.

## D. Missing compared with Darwinbox (25 verified on darwinbox.com)

* **Time:** roster planning, biometric integration.
* **Recruitment:** job-board posting, career portal.
* **Talent:**
  * career paths and IDP;
  * succession;
  * 9-box;
  * learning paths;
  * 1:1 meetings.
* **Service:** helpdesk.
* **Travel:** travel booking.
* **AI:** AI learning assistant, natural-language analytics, predictive analytics, MCP server.
* **Identity and platform:** SCIM, native apps, multi-language UI.
* **Documents:** HR letters.
* **Rewards and expenses:** reward points, OCR, mileage.
* **Finance and pay:** GL export, compensation planning and benchmarking, multi-country payroll.

## E. Missing compared with both (19)

1. Roster planning
2. Biometric device integration
3. Job posting to job boards
4. Career portal
5. Career development (paths, IDP)
6. Succession planning
7. Talent assessments (9-box)
8. Learning paths
9. Employee helpdesk (tickets)
10. AI learning assistant
11. Natural-language analytics
12. Native mobile apps
13. HR letter generation
14. Reward points and redemption
15. Expense receipt OCR
16. Mileage tracking
17. Accounting / GL journal export
18. AI agent connectivity (MCP server)
19. 1:1 meetings

## F. Blocked by external infrastructure or credentials (13)

| Feature | Needs |
|---|---|
| HR policy assistant, AI employee support, interview assistance, AI workforce insights, AI workflow assistance, AI recruitment assistance, HR chatbot (7) | An AI provider key and a company opt-in |
| E-signatures | A real e-signature provider account |
| Single sign-on | A real IdP (OIDC/SAML) test tenant |
| Billing | Razorpay test keys and a webhook tunnel, then live-mode approval |
| Data residency | Production hosting |
| Income-tax calculation, TDS | An approved income-tax rule set (compliance; see G) |

Also blocked, but outside the feature count: SMTP, SMS, Slack, S3, Sentry, and staging.

## G. Needs legal, compliance or vendor validation

* **Payroll rules and filings:**
  * income-tax and TDS rules for each year;
  * PF and ESI templates (unconfirmed facts listed in the templates);
  * PT for states other than Maharashtra;
  * LWF;
  * gratuity template;
  * F&F tax exemptions;
  * ECR, ESI challan and Form 16/24Q file formats.
* **Bonus** under the Payment of Bonus Act.
* **Biometric data and face matching:** consent and DPDP Act obligations.
* **AI screening or ranking of candidates:** bias, fairness and explainability review.
* **Background verification:** vendor contract and consent.
* **Diversity reporting:** legal basis and consent.
* **Competitor claims:** every NOT FOUND item in the competitor docs needs a vendor demo
  before it is used in sales material.

## H. Not recommended (or only with explicit approval)

| Feature | Reason |
|---|---|
| Automatic candidate rejection or AI-only ranking | Conflicts with the human-decision rule; legal and bias risk |
| Face matching on attendance selfies | Biometric data processing; deliberately excluded so far. Revisit only with a legal basis and opt-in. |
| Continuous location tracking | Privacy-intrusive; geofence at punch is enough for most customers |
| Individual "flight-risk" scores shown to managers | Misuse risk. Aggregate predictive analytics are safer. |
| Automatic tenant or employee data deletion | Irreversible. Keep the designed, approved procedure. |
| Multi-country payroll now | Very Large, and each country needs compliance validation. Defer until the India statutory rules are signed off. |
| Native travel booking engine | Needs vendor partnerships. Integrate with a partner instead of building. |

## Missing-feature profiles (all 37)

| Feature | What it does | Why HR teams need it | Offered by (verified) | Business value | Complexity | Dependencies | Priority |
|---|---|---|---|---|---|---|---|
| Roster planning | Plan who works which shift over weeks | Shift-based operations (BPO, retail, plants) | Keka, Darwinbox | High in shift-heavy sectors | Large | Shift module (exists) | P1 |
| Shift rotation | Rotating shift patterns per employee or team | 24x7 coverage without manual edits | Keka | High (same sectors) | Medium | Roster planning | P1 |
| Biometric device integration | Pull punches from biometric, RFID and face devices | Most Indian factories and offices use devices | Keka, Darwinbox | High | Large | Device vendor SDKs or a device-push API; consent | P1 |
| Compensatory off | Earn leave for working on off days or holidays | Common Indian policy | Not found publicly | High (frequent RFP item) | Medium | Overtime/attendance + leave ledger (both exist) | P0 |
| Job posting to job boards | Publish requisitions to Naukri, LinkedIn, etc. | Reach candidates without copy-paste | Keka, Darwinbox | High | Large | Career portal; board partner APIs | P1 |
| Career portal | Public, branded job list and application form | Inbound applications into the ATS | Keka, Darwinbox | High | Medium | Recruitment (exists); spam and malware controls (exist) | P0 |
| ATS integrations | Connectors to external ATS | Customers keeping another ATS | Not found publicly | Low–Medium | Medium | Integration hub (exists) | P3 |
| Career development (paths, IDP) | Role paths and individual development plans | Retention and growth conversations | Keka, Darwinbox | Medium | Medium | Skills and designations (exist) | P2 |
| Succession planning | Successors and readiness for critical roles | Leadership continuity | Keka, Darwinbox | Medium (enterprise) | Medium | 9-box, career paths | P2 |
| Talent assessments (9-box) | Plot performance against potential | Talent reviews | Keka, Darwinbox | Medium | Small–Medium | Reviews and calibration (exist) | P2 |
| Learning paths | Ordered course sequences | Structured onboarding and upskilling | Keka, Darwinbox | Medium | Small–Medium | Courses (exist) | P2 |
| Learning assessments / quizzes | Tests inside courses | Prove completion and compliance | Keka | Medium | Medium | LMS content | P2 |
| AI tutor | Conversational learning help | Differentiator | Not found publicly | Low now | Large | AI provider | P3 |
| Grievances | Confidential complaints with an investigation workflow | POSH and labour obligations | Not found publicly | Medium | Medium | Helpdesk (confidential category) | P1 |
| Employee helpdesk (tickets) | HR/IT/finance tickets with routing and SLAs | Replaces e-mail and WhatsApp HR queries | Keka, Darwinbox | High | Medium | Workflow SLA engine (exists) | P0 |
| Travel booking integrations | Book flights and hotels from requests | Travel-heavy companies | Darwinbox | Medium | Large | Travel partner contracts | P3 |
| Billable hours | Mark time billable or non-billable | Services firms bill clients | Keka | Medium–High (services segment) | Medium | Timesheet approval | P1 |
| Project cost analysis | Cost and budget vs actuals per project | Project profitability | Keka | Medium | Medium | Cost rates, billable hours | P2 |
| Utilisation analytics | Billable utilisation per person and team | Resource decisions | Keka | Medium | Small–Medium | Billable hours | P2 |
| AI learning assistant | Recommend learning from skill gaps (AI) | Personalised upskilling | Keka, Darwinbox | Low–Medium | Medium | AI provider; skills gap (exists) | P3 |
| Natural-language analytics | Ask questions of people data in plain language | Faster insight for leaders | Keka, Darwinbox | Medium | Large | AI provider; permission-safe query layer | P3 |
| Predictive analytics | Attrition and other forecasts (aggregate) | Plan ahead | Darwinbox | Medium | Large | Data history; governance (see H) | P3 |
| Multi-factor authentication | Second factor at sign-in (TOTP/WebAuthn) | Security baseline in RFPs | Keka | **Critical** for enterprise sales | Medium | Auth service (exists) | P0 |
| SCIM user provisioning | IdP creates and removes users automatically | Enterprise IT automation | Darwinbox | Medium (enterprise) | Medium | SSO (blocked on IdP test) | P2 |
| Native mobile apps | iOS/Android apps | Field and blue-collar workforce; store presence | Keka, Darwinbox | High | Very Large | Stable mobile API; push (exists) | P1 (first harden the PWA) |
| HR letter generation | Offer, appointment, relieving and experience letters from templates | Daily HR task | Keka, Darwinbox | High | Medium | Template engine, PDF (payslip PDF exists), e-sign | P0 |
| Background verification | Trigger and track BGV with vendors | Regulated hiring | Keka | Medium | Large | Vendor contracts, consent | P2 |
| Reward points and redemption | Points budgets and gift catalogue | Engagement programmes | Keka, Darwinbox | Medium | Large | Reward vendor; recognition (exists) | P2 |
| Expense receipt OCR | Read amount and date from receipts | Faster, more accurate claims | Keka, Darwinbox | Medium | Medium | OCR service (provider) | P2 |
| Mileage tracking | Distance-based claims | Field teams | Keka, Darwinbox | Medium | Medium | Maps/GPS provider; expense rates | P2 |
| Accounting / GL journal export | Payroll and expense journals with GL codes | Finance close | Keka, Darwinbox | High | Medium | Cost centres (exist), GL mapping | P0 |
| Bank / salary disbursement file | Bank upload files for salary payment | Every payroll customer pays by bank file | Keka | **Critical** for payroll | Medium | Bank format specs per bank | P0 |
| Compensation planning and benchmarking | Merit cycles, budgets, market data | Annual appraisal and increment cycle | Darwinbox | Medium–High | Large | Comp revisions; benchmark data source | P2 |
| AI agent connectivity (MCP server) | Expose HR actions to external AI assistants safely | Emerging enterprise ask | Keka, Darwinbox | Low–Medium now | Medium | AI governance (exists); permissions | P3 |
| Multi-country payroll | Payroll outside India | International customers | Darwinbox | Situational | Very Large | Per-country compliance | P3 (deferred; see H) |
| Multi-language UI | Translated interface | Regional workforce | Darwinbox | Medium (India blue-collar) | Large | i18n framework | P2 |
| 1:1 meetings | Manager–employee check-in agendas and notes | Continuous performance | Keka, Darwinbox | Medium | Small–Medium | Goals and feedback (exist) | P1 |

## Product maturity and UX gap (section 7 of the brief)

UX quality cannot be judged from code. The items marked **manual review** need a person to
check them in a browser or on a phone.

| Area | What the code shows | Gap vs competitors | Needs manual review |
|---|---|---|---|
| HR admin experience | Broad admin pages; tables with filters, CSV import/export, approvals inbox | No bulk edit; no letter generation; several admin flows across separate pages | Yes: task flow and click count |
| Employee experience | Self-service dashboard, profile corrections, leave, payslips, timeline, polls, recognition | No helpdesk; no chatbot without AI | Yes |
| Manager experience | Team approvals, leave calendar, reviews, workload | No 1:1s; no team-pulse view beyond engagement scores | Yes |
| Mobile | Responsive + PWA + web push; E2E at 375 px | No native app, offline punch or biometric device features | **Yes, on real devices** |
| Dashboards | Company, enterprise and analytics dashboards with definitions | No custom dashboards, Power BI embedding or storyboards | Yes: visual quality |
| Navigation and usability | Permission-aware navigation; many modules | The navigation is long. Search and grouping need review. | Yes |
| Search | Employee search (trigram); module list filters | No global search across modules | Partly (no global search in code) |
| Notifications | In-app centre, digests, web push, preferences | E-mail/SMS live delivery blocked; no Teams/WhatsApp approvals | No |
| Report builder | Validated builder, sharing, schedules, CSV/XLSX/PDF | No charts in custom reports, no pivot | Yes |
| Bulk operations | Import, bulk org changes, bulk application moves | No general bulk actions | No |
| Automation | Strong engine (branching, SLA, versions, insights) | No AI flow generation; no simulator | No |
| Integrations | Signed webhooks, Slack/inbound adapters, calendar feed | No marketplace, vendor connectors, public API keys or SCIM | No |
| Enterprise administration | Platform console, plans, entitlements, usage, audit, privacy | No MFA; no certifications; no data-residency choice | No |
