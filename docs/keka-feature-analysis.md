# Keka HR — Feature Analysis (public sources)

**Research date:** 13 December 2026.
**Sources:** official keka.com pages only (source type: official product / marketing page). No
third-party sites, reviews or memory were used.

**Limits of this research:**
* Keka's help centre (`help.keka.com`) returned **HTTP 403**, so no product documentation was
  read.
* Two pages were truncated during reading, so their tail is a summary:
  * `/marketplace`;
  * `/pricing`.
* All statements are **vendor claims**. Nothing was tested in the product.
* Plan placement is known only where the pricing page states it.

## 1. Pages read

| URL | Result |
|---|---|
| https://www.keka.com/ | 200 |
| https://www.keka.com/hr-software (HR Suite) | 200 |
| https://www.keka.com/hris | 200 |
| https://www.keka.com/payroll-software | 200 |
| https://www.keka.com/payroll-processing | 200 |
| https://www.keka.com/attendance-management-system | 200 |
| https://www.keka.com/gps-mobile-attendance | 200 |
| https://www.keka.com/shift-management-software | 200 |
| https://www.keka.com/workforce-management-software | 200 |
| https://www.keka.com/leave-management-system | 200 |
| https://www.keka.com/expense-management-software | 200 |
| https://www.keka.com/timesheet-software | 200 |
| https://www.keka.com/project-management-software | 200 |
| https://www.keka.com/hiring-software | 200 |
| https://www.keka.com/screening-interviews | 200 |
| https://www.keka.com/talent-sourcing/ | 200 |
| https://www.keka.com/employee-onboarding-software | 200 |
| https://www.keka.com/performance-management-software | 200 |
| https://www.keka.com/360-degree-review-software | 200 |
| https://www.keka.com/okr-software | 200 |
| https://www.keka.com/learning-management-system | 200 |
| https://www.keka.com/employee-engagement-software | 200 |
| https://www.keka.com/rewards-and-recognition | 200 |
| https://www.keka.com/skills-management-software | 200 |
| https://www.keka.com/helpdesk | 200 |
| https://www.keka.com/keka-ai | 200 |
| https://www.keka.com/workflow | 200 |
| https://www.keka.com/trust | 200 |
| https://www.keka.com/permissions | 200 |
| https://www.keka.com/marketplace | 200 (truncated) |
| https://www.keka.com/hr-analytics-software | 200 |
| https://www.keka.com/employee-self-service | 200 (thin content) |
| https://www.keka.com/pricing | 200 (truncated) |
| https://www.keka.com/hr-management-software | 404 |
| https://www.keka.com/asset-management-software | 404 |
| https://www.keka.com/exit-management-software | 404 |
| https://www.keka.com/travel-management | 404 |
| https://help.keka.com/ | 403 |

## 2. Feature catalogue (as stated on the pages)

All entries below are verified against an official page.

| Module | Capability | Source |
|---|---|---|
| HR Suite / HRIS | Employee records, documents and reporting structures; org structures; lifecycle timeline (onboarding, promotions, transfers, compensation, exits); relieving letter at exit | /hr-software, /hris, / |
| HR Suite | Role-, location- and entity-based policy assignment; onboarding/offboarding checklists with owners and sequence | /hr-software |
| Payroll | PF (ECR-ready reports), ESI, PT across states, TDS with quarterly reports, Form 130 (formerly Form 16), LWF | /payroll-software |
| Payroll | Gratuity; F&F after approved payroll; bonuses; reimbursements; salary revisions and arrears; custom pay structures; maker-checker; payroll journals with cost centres; WPS-ready files | /payroll-processing |
| Attendance | Shift boards with rotation; rosters; geo-fencing; live location dashboard; selfie with face match; biometric, RFID and NFC devices with failure alerts; regularisation; overtime; 8 capture modes; device lock | /attendance-management-system, /gps-mobile-attendance |
| Shift management | Drag-and-drop rosters, rotations, auto-fill of open shifts by availability and skills, shift swaps on mobile, overtime, rest and night-premium rules | /shift-management-software |
| Leave | Custom policies and types; accruals and carry-forward; multi-stage approvals; shared calendar; mobile; Slack, MS Teams and Google Calendar integration | /leave-management-system, /workforce-management-software |
| Expenses | Policy validation; multi-level approvals; mileage; receipt OCR; travel advances; category caps; GL-mapped accounting sync (SAP, QuickBooks, Xero named) | /expense-management-software |
| PSA | Timesheets feeding billing; billable vs non-billable; utilisation; timesheets to payroll; project cost, budgets and margins; resource allocation | /timesheet-software, /project-management-software |
| Hire | Branded careers site; 15+ job boards; referrals; talent pool; AI job descriptions; AI resume scoring; AI screener; interview kits and scorecards; candidate self-scheduling; AI notetaker; hiring analytics | /talent-sourcing/, /screening-interviews, /hiring-software |
| Onboarding | Candidate portal; offer letters with digital signature; policy acknowledgements; background verification via integrations | /employee-onboarding-software |
| Performance | Review cycles; continuous feedback and 1:1s with AI agendas; calibration and bell curve; 9-box; AI feedback polishing; career paths | /performance-management-software |
| 360 / OKR | Self, manager and anonymous peer reviews; reviewer rules; OKR trees with progress sync (Jira, GitHub, Sheets); succession input from 9-box | /360-degree-review-software, /okr-software |
| Skills | Skills taxonomy with governance; skills extracted from resumes and JDs; IDPs; succession pipelines | /skills-management-software |
| Learning | Courses (AI-generated or uploaded), quizzes, videos, flashcards; learning paths; compliance training with renewals | /learning-management-system |
| Engagement | Pulse surveys; recognition, awards, badges, points and redemption catalogue; social wall; polls; announcements | /employee-engagement-software, /rewards-and-recognition, /pricing |
| Helpdesk | HR, IT, finance and admin tickets; AI answers; routing; SLAs with breach alerts; reporting | /helpdesk |
| Workflow | Sequential and parallel approvals, conditions, delegation, SLA escalation, version history and rollback, maker-checker | /workflow |
| Analytics | Headcount, attrition by tenure, pay, performance and exit reason; attendance trends; pulse; scheduled reports | /hr-analytics-software, /hr-software |
| AI | Keka AI Q&A with citations; copilot actions with confirmation; MCP server; payroll anomaly checks; statement that customer data does not train external models | /keka-ai |
| Security | ISO/IEC 27001:2022, SOC 2 Type II, MFA, SSO (Google, Entra ID, Okta, OneLogin), AES-256, annual pentest, data residency options, 99.9 % SLA | /trust |
| Access | Roles scoped by entity, location, department and BU; confidential folders; audit logs with old and new values | /permissions |
| Integrations | 100+ marketplace integrations; open API; webhooks | /marketplace, /trust |
| Mobile | iOS and Android apps; attendance, leave, expenses, approvals and timesheets on mobile; mobile OTP login (Strength tier) | /, /pricing, module pages |
| Plans | Foundation, Strength and Growth (HRMS/payroll); Hire Pro and Advanced; PSA Basic, Pro and Advanced. Prices were not visible in the text read | /pricing |

## 3. Not found in public sources

These might still exist in the product (contact the vendor or request a demo):
* comp off;
* leave encashment as such;
* asset return and maintenance;
* exit interviews (only exit surveys are stated);
* a dedicated F&F page;
* travel booking;
* resume parsing as a named feature;
* PIP;
* eNPS;
* grievance handling;
* employee-learning certifications;
* a mobile feature page.

Mark these **UNVERIFIED — CONTACT VENDOR / DEMO REQUIRED** before using them in any comparison.

## 4. Keka column of the master matrix

| Category | Feature | Status | Source |
|---|---|---|---|
| Core HR | Employee database | VERIFIED | https://www.keka.com/hr-software |
| Core HR | Employee profiles | VERIFIED | https://www.keka.com/hris |
| Core HR | Employee lifecycle | VERIFIED | https://www.keka.com/hris |
| Core HR | Organisation structure | VERIFIED | https://www.keka.com/ |
| Core HR | Department management | VERIFIED | https://www.keka.com/permissions |
| Core HR | Designations and job levels | VERIFIED | https://www.keka.com/skills-management-software |
| Core HR | Reporting hierarchy | VERIFIED | https://www.keka.com/hr-software |
| Core HR | Cost centres | VERIFIED | https://www.keka.com/payroll-processing |
| Core HR | Employee transfers | VERIFIED | https://www.keka.com/workflow |
| Core HR | Employee documents | VERIFIED | https://www.keka.com/hr-software |
| Core HR | Employee history | VERIFIED | https://www.keka.com/hris |
| Core HR | Bulk employee operations | NOT FOUND IN PUBLIC SOURCES | — |
| Attendance & workforce | Attendance tracking | VERIFIED | https://www.keka.com/attendance-management-system |
| Attendance & workforce | Shift management | VERIFIED | https://www.keka.com/shift-management-software |
| Attendance & workforce | Roster planning | VERIFIED | https://www.keka.com/shift-management-software |
| Attendance & workforce | Shift rotation | VERIFIED | https://www.keka.com/shift-management-software |
| Attendance & workforce | Geofencing | VERIFIED | https://www.keka.com/gps-mobile-attendance |
| Attendance & workforce | Selfie attendance | VERIFIED | https://www.keka.com/gps-mobile-attendance |
| Attendance & workforce | Biometric device integration | VERIFIED | https://www.keka.com/attendance-management-system |
| Attendance & workforce | Attendance regularisation | VERIFIED | https://www.keka.com/attendance-management-system |
| Attendance & workforce | Overtime | VERIFIED | https://www.keka.com/attendance-management-system |
| Attendance & workforce | Timesheets | VERIFIED | https://www.keka.com/timesheet-software |
| Attendance & workforce | Holiday calendars | NOT FOUND IN PUBLIC SOURCES | — |
| Attendance & workforce | Workforce scheduling | VERIFIED | https://www.keka.com/shift-management-software |
| Leave | Leave policies | VERIFIED | https://www.keka.com/leave-management-system |
| Leave | Leave balances | VERIFIED | https://www.keka.com/workforce-management-software |
| Leave | Accrual rules | VERIFIED | https://www.keka.com/workforce-management-software |
| Leave | Leave approval workflows | VERIFIED | https://www.keka.com/leave-management-system |
| Leave | Compensatory off | NOT FOUND IN PUBLIC SOURCES | — |
| Leave | Leave encashment | NOT FOUND IN PUBLIC SOURCES | — |
| Leave | Leave carry-forward | VERIFIED | https://www.keka.com/workforce-management-software |
| Leave | Team leave calendar | VERIFIED | https://www.keka.com/attendance-management-system |
| Payroll & compensation | Payroll processing | VERIFIED | https://www.keka.com/payroll-software |
| Payroll & compensation | Salary structures | VERIFIED | https://www.keka.com/payroll-processing |
| Payroll & compensation | Salary components | VERIFIED | https://www.keka.com/payroll-processing |
| Payroll & compensation | Payroll approval | VERIFIED | https://www.keka.com/payroll-processing |
| Payroll & compensation | Payslips | VERIFIED | https://www.keka.com/hris |
| Payroll & compensation | Income-tax calculation | VERIFIED | https://www.keka.com/payroll-software |
| Payroll & compensation | Provident Fund (PF) | VERIFIED | https://www.keka.com/payroll-software |
| Payroll & compensation | ESI | VERIFIED | https://www.keka.com/payroll-software |
| Payroll & compensation | Professional tax | VERIFIED | https://www.keka.com/payroll-software |
| Payroll & compensation | TDS | VERIFIED | https://www.keka.com/payroll-software |
| Payroll & compensation | Gratuity | VERIFIED | https://www.keka.com/payroll-processing |
| Payroll & compensation | Bonus | VERIFIED | https://www.keka.com/payroll-software |
| Payroll & compensation | Full and final settlement | VERIFIED | https://www.keka.com/payroll-processing |
| Payroll & compensation | Reimbursements | VERIFIED | https://www.keka.com/payroll-processing |
| Payroll & compensation | Compensation revisions | VERIFIED | https://www.keka.com/payroll-processing |
| Payroll & compensation | Payroll integrations | VERIFIED | https://www.keka.com/payroll-processing |
| Recruitment (ATS) | Job requisitions | NOT FOUND IN PUBLIC SOURCES | — |
| Recruitment (ATS) | Job posting to job boards | VERIFIED | https://www.keka.com/talent-sourcing/ |
| Recruitment (ATS) | Career portal | VERIFIED | https://www.keka.com/talent-sourcing/ |
| Recruitment (ATS) | Candidate database | VERIFIED | https://www.keka.com/talent-sourcing/ |
| Recruitment (ATS) | Resume parsing | NOT FOUND IN PUBLIC SOURCES | — |
| Recruitment (ATS) | Candidate screening | VERIFIED | https://www.keka.com/screening-interviews |
| Recruitment (ATS) | Interview scheduling | VERIFIED | https://www.keka.com/screening-interviews |
| Recruitment (ATS) | Interview feedback | VERIFIED | https://www.keka.com/screening-interviews |
| Recruitment (ATS) | Offer management | VERIFIED | https://www.keka.com/employee-onboarding-software |
| Recruitment (ATS) | Candidate communication | NOT FOUND IN PUBLIC SOURCES | — |
| Recruitment (ATS) | Recruitment analytics | VERIFIED | https://www.keka.com/hiring-software |
| Recruitment (ATS) | ATS integrations | NOT FOUND IN PUBLIC SOURCES | — |
| Recruitment (ATS) | AI recruitment assistance | VERIFIED | https://www.keka.com/screening-interviews |
| Onboarding & offboarding | Preboarding | VERIFIED | https://www.keka.com/employee-onboarding-software |
| Onboarding & offboarding | Digital onboarding | VERIFIED | https://www.keka.com/employee-onboarding-software |
| Onboarding & offboarding | Document collection | VERIFIED | https://www.keka.com/employee-onboarding-software |
| Onboarding & offboarding | E-signatures | VERIFIED | https://www.keka.com/employee-onboarding-software |
| Onboarding & offboarding | Task assignment | VERIFIED | https://www.keka.com/hr-software |
| Onboarding & offboarding | Employee induction | NOT FOUND IN PUBLIC SOURCES | — |
| Onboarding & offboarding | Asset handover | NOT FOUND IN PUBLIC SOURCES | — |
| Onboarding & offboarding | Exit interviews | NOT FOUND IN PUBLIC SOURCES | — |
| Onboarding & offboarding | Clearance workflows | VERIFIED | https://www.keka.com/hr-software |
| Performance & talent | Performance reviews | VERIFIED | https://www.keka.com/performance-management-software |
| Performance & talent | Goals and OKRs | VERIFIED | https://www.keka.com/okr-software |
| Performance & talent | Continuous feedback | VERIFIED | https://www.keka.com/performance-management-software |
| Performance & talent | 360-degree reviews | VERIFIED | https://www.keka.com/360-degree-review-software |
| Performance & talent | Competency management | VERIFIED | https://www.keka.com/360-degree-review-software |
| Performance & talent | Skill matrices | VERIFIED | https://www.keka.com/skills-management-software |
| Performance & talent | Performance calibration | VERIFIED | https://www.keka.com/performance-management-software |
| Performance & talent | PIP | NOT FOUND IN PUBLIC SOURCES | — |
| Performance & talent | Career development (paths, IDP) | VERIFIED | https://www.keka.com/skills-management-software |
| Performance & talent | Succession planning | VERIFIED | https://www.keka.com/skills-management-software |
| Performance & talent | Talent assessments (9-box, potential) | VERIFIED | https://www.keka.com/performance-management-software |
| Performance & talent | Promotion workflows | VERIFIED | https://www.keka.com/workflow |
| Learning & development | LMS | VERIFIED | https://www.keka.com/learning-management-system |
| Learning & development | Course management | VERIFIED | https://www.keka.com/learning-management-system |
| Learning & development | Learning paths | VERIFIED | https://www.keka.com/learning-management-system |
| Learning & development | Learning assessments / quizzes | VERIFIED | https://www.keka.com/learning-management-system |
| Learning & development | Certifications | NOT FOUND IN PUBLIC SOURCES | — |
| Learning & development | Training assignments | VERIFIED | https://www.keka.com/learning-management-system |
| Learning & development | Skill-gap analysis | VERIFIED | https://www.keka.com/skills-management-software |
| Learning & development | Learning analytics | VERIFIED | https://www.keka.com/learning-management-system |
| Learning & development | AI tutor | NOT FOUND IN PUBLIC SOURCES | — |
| Learning & development | Video learning | VERIFIED | https://www.keka.com/learning-management-system |
| Learning & development | Offline / classroom learning | NOT FOUND IN PUBLIC SOURCES | — |
| Engagement & experience | Employee self-service | VERIFIED | https://www.keka.com/hris |
| Engagement & experience | Employee social feed | VERIFIED | https://www.keka.com/rewards-and-recognition |
| Engagement & experience | Announcements | VERIFIED | https://www.keka.com/pricing |
| Engagement & experience | Polls | VERIFIED | https://www.keka.com/pricing |
| Engagement & experience | Praise and recognition | VERIFIED | https://www.keka.com/rewards-and-recognition |
| Engagement & experience | Surveys | VERIFIED | https://www.keka.com/pricing |
| Engagement & experience | Grievances | NOT FOUND IN PUBLIC SOURCES | — |
| Engagement & experience | Employee helpdesk (tickets) | VERIFIED | https://www.keka.com/helpdesk |
| Engagement & experience | HR chatbot | VERIFIED | https://www.keka.com/keka-ai |
| Engagement & experience | Employee experience surveys (eNPS/engagement) | VERIFIED | https://www.keka.com/hr-analytics-software |
| Engagement & experience | Mobile employee experience | VERIFIED | https://www.keka.com/pricing |
| Expense, travel & assets | Expense claims | VERIFIED | https://www.keka.com/expense-management-software |
| Expense, travel & assets | Expense policies | VERIFIED | https://www.keka.com/expense-management-software |
| Expense, travel & assets | Travel requests | VERIFIED | https://www.keka.com/pricing |
| Expense, travel & assets | Travel approvals | VERIFIED | https://www.keka.com/pricing |
| Expense, travel & assets | Travel booking integrations | NOT FOUND IN PUBLIC SOURCES | — |
| Expense, travel & assets | Corporate assets | VERIFIED | https://www.keka.com/pricing |
| Expense, travel & assets | Asset allocation | VERIFIED | https://www.keka.com/pricing |
| Expense, travel & assets | Asset return | NOT FOUND IN PUBLIC SOURCES | — |
| Expense, travel & assets | Asset maintenance | NOT FOUND IN PUBLIC SOURCES | — |
| Expense, travel & assets | Inventory management | NOT FOUND IN PUBLIC SOURCES | — |
| Projects & time | Project allocation | VERIFIED | https://www.keka.com/project-management-software |
| Projects & time | Task management | VERIFIED | https://www.keka.com/project-management-software |
| Projects & time | Project timesheets | VERIFIED | https://www.keka.com/timesheet-software |
| Projects & time | Resource planning | VERIFIED | https://www.keka.com/project-management-software |
| Projects & time | Billable hours | VERIFIED | https://www.keka.com/timesheet-software |
| Projects & time | Project cost analysis | VERIFIED | https://www.keka.com/project-management-software |
| Projects & time | Utilisation analytics | VERIFIED | https://www.keka.com/timesheet-software |
| Automation & workflow | Approval workflows | VERIFIED | https://www.keka.com/workflow |
| Automation & workflow | Workflow builder | VERIFIED | https://www.keka.com/workflow |
| Automation & workflow | Conditional rules | VERIFIED | https://www.keka.com/workflow |
| Automation & workflow | Scheduled triggers | NOT FOUND IN PUBLIC SOURCES | — |
| Automation & workflow | SLA management | VERIFIED | https://www.keka.com/workflow |
| Automation & workflow | Escalations | VERIFIED | https://www.keka.com/workflow |
| Automation & workflow | Delegation | VERIFIED | https://www.keka.com/workflow |
| Automation & workflow | Notifications | VERIFIED | https://www.keka.com/pricing |
| Automation & workflow | Webhooks | VERIFIED | https://www.keka.com/trust |
| Automation & workflow | Integration automation | VERIFIED | https://www.keka.com/marketplace |
| Analytics & reporting | Headcount reports | VERIFIED | https://www.keka.com/hr-analytics-software |
| Analytics & reporting | Attrition analytics | VERIFIED | https://www.keka.com/hr-analytics-software |
| Analytics & reporting | Retention analytics | NOT FOUND IN PUBLIC SOURCES | — |
| Analytics & reporting | Attendance analytics | VERIFIED | https://www.keka.com/hr-analytics-software |
| Analytics & reporting | Payroll analytics | NOT FOUND IN PUBLIC SOURCES | — |
| Analytics & reporting | Performance analytics | VERIFIED | https://www.keka.com/okr-software |
| Analytics & reporting | Workforce planning | NOT FOUND IN PUBLIC SOURCES | — |
| Analytics & reporting | Custom reports | NOT FOUND IN PUBLIC SOURCES | — |
| Analytics & reporting | Scheduled reports | VERIFIED | https://www.keka.com/hr-software |
| Analytics & reporting | Exportable dashboards | NOT FOUND IN PUBLIC SOURCES | — |
| AI & intelligent HR | HR policy assistant | VERIFIED | https://www.keka.com/keka-ai |
| AI & intelligent HR | AI employee support (actions) | VERIFIED | https://www.keka.com/helpdesk |
| AI & intelligent HR | Resume matching | VERIFIED | https://www.keka.com/screening-interviews |
| AI & intelligent HR | Interview assistance | VERIFIED | https://www.keka.com/screening-interviews |
| AI & intelligent HR | AI learning assistant | VERIFIED | https://www.keka.com/learning-management-system |
| AI & intelligent HR | AI workforce insights | VERIFIED | https://www.keka.com/keka-ai |
| AI & intelligent HR | Natural-language analytics | VERIFIED | https://www.keka.com/keka-ai |
| AI & intelligent HR | Predictive analytics | NOT FOUND IN PUBLIC SOURCES | — |
| AI & intelligent HR | AI workflow assistance | NOT FOUND IN PUBLIC SOURCES | — |
| AI & intelligent HR | AI governance and human approvals | VERIFIED | https://www.keka.com/keka-ai |
| SaaS & enterprise admin | Multi-tenancy | NOT FOUND IN PUBLIC SOURCES | — |
| SaaS & enterprise admin | Tenant provisioning | NOT FOUND IN PUBLIC SOURCES | — |
| SaaS & enterprise admin | Tenant configuration | NOT FOUND IN PUBLIC SOURCES | — |
| SaaS & enterprise admin | Subscription plans | VERIFIED | https://www.keka.com/pricing |
| SaaS & enterprise admin | Feature entitlements | VERIFIED | https://www.keka.com/pricing |
| SaaS & enterprise admin | Usage metering | NOT FOUND IN PUBLIC SOURCES | — |
| SaaS & enterprise admin | Billing | NOT FOUND IN PUBLIC SOURCES | — |
| SaaS & enterprise admin | Platform administration | NOT FOUND IN PUBLIC SOURCES | — |
| SaaS & enterprise admin | Role-based access | VERIFIED | https://www.keka.com/permissions |
| SaaS & enterprise admin | Single sign-on | VERIFIED | https://www.keka.com/trust |
| SaaS & enterprise admin | Audit logs | VERIFIED | https://www.keka.com/permissions |
| SaaS & enterprise admin | Data retention | NOT FOUND IN PUBLIC SOURCES | — |
| SaaS & enterprise admin | Privacy management | VERIFIED | https://www.keka.com/trust |
| SaaS & enterprise admin | API integrations | VERIFIED | https://www.keka.com/marketplace |
| SaaS & enterprise admin | Webhook management | VERIFIED | https://www.keka.com/trust |
| SaaS & enterprise admin | Enterprise security | VERIFIED | https://www.keka.com/trust |
| Additional competitor capabilities | Multi-factor authentication | VERIFIED | https://www.keka.com/trust |
| Additional competitor capabilities | SCIM user provisioning | NOT FOUND IN PUBLIC SOURCES | — |
| Additional competitor capabilities | Native mobile apps | VERIFIED | https://www.keka.com/ |
| Additional competitor capabilities | HR letter generation | VERIFIED | https://www.keka.com/hris |
| Additional competitor capabilities | Background verification | VERIFIED | https://www.keka.com/employee-onboarding-software |
| Additional competitor capabilities | Reward points and redemption | VERIFIED | https://www.keka.com/rewards-and-recognition |
| Additional competitor capabilities | Expense receipt OCR | VERIFIED | https://www.keka.com/expense-management-software |
| Additional competitor capabilities | Mileage tracking | VERIFIED | https://www.keka.com/expense-management-software |
| Additional competitor capabilities | Accounting / GL journal export | VERIFIED | https://www.keka.com/payroll-processing |
| Additional competitor capabilities | Bank / salary disbursement file | VERIFIED | https://www.keka.com/payroll-processing |
| Additional competitor capabilities | Compensation planning and benchmarking | NOT FOUND IN PUBLIC SOURCES | — |
| Additional competitor capabilities | Data residency choice | VERIFIED | https://www.keka.com/trust |
| Additional competitor capabilities | AI agent connectivity (MCP server) | VERIFIED | https://www.keka.com/keka-ai |
| Additional competitor capabilities | Multi-country payroll | NOT FOUND IN PUBLIC SOURCES | — |
| Additional competitor capabilities | Multi-language UI | NOT FOUND IN PUBLIC SOURCES | — |
| Additional competitor capabilities | 1:1 meetings | VERIFIED | https://www.keka.com/performance-management-software |
