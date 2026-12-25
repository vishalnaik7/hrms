# Phase 1 close-out report

Date: **6 December 2026**. Scope: production readiness, closing out Phase 14, and checking the integrations.
**Nothing was deployed.** No production data was touched, and no historical migration was changed.

Supporting documents:
- [PHASE_1_AUDIT_REPORT.md](PHASE_1_AUDIT_REPORT.md): findings and bugs
- [PHASE_1_TEST_REPORT.md](PHASE_1_TEST_REPORT.md): every test run and its counts
- [PHASE_1_INTEGRATION_REPORT.md](PHASE_1_INTEGRATION_REPORT.md): each provider, and what is needed to close it

## 1. Completed

| Area | Result |
|---|---|
| Phase 14 verification | Performance, reviews, PIP, learning, engagement, delegation and SLA, and AI drafts were traced from the API through the service, the database, the response and the audit log. The results are in the audit report §2 |
| Bugs fixed | 13 (audit report §3). One was a high-severity authorisation bug: the read-only permission `performance:read:all` allowed writes. Each code fix has a test that fails on the old code |
| Security tests | `test_phase1_security.py` covers 10 groups of cases: cross-tenant API probes, a token used on another tenant's host, RLS without application filters (11 tables), approval decisions by non-approvers, admin endpoints called by an employee, manager scope, audit entries, and anonymous survey identity. `test_phase1_hardening.py` covers the regressions behind each fix |
| Department engagement analytics | New endpoint and screen card. They use named responses only, the survey's minimum group size, and complementary suppression |
| Delegation for every user | A colleague search, so delegating no longer needs `users:read`. Active delegates now receive approval reminders |
| Frontend honesty | Phase 14 tabs now show an error state when the API fails, instead of an empty "No …" message. Actions that fail now show an error message. The design system was not changed |
| Database | Migration 0033 adds 13 foreign-key indexes (`CONCURRENTLY IF NOT EXISTS`). A fresh install, a downgrade/upgrade round trip and a model-vs-schema comparison all pass, with 0 differences. The comparison is now a permanent test |
| Production configuration | When `ENVIRONMENT=production`, start-up refuses the development database passwords, and refuses `*`, localhost or `http://` CORS origins. The compose file now restarts services, has a frontend health check, and lets the host ports be overridden |
| End-to-end tests | The full Playwright suite passes: 59/59, desktop and mobile. The compose file now builds e-mail links for the host port it actually uses |
| Static checks | mypy reports no issues (16 Phase 14 errors were fixed). ruff is clean on the changed files. `tsc` and the production build pass |

## 2. Partial or missing (documented, not built)

- **Goal approval:** there is no approval step for goals. It needs a status, a migration and UI.
- **Engagement action owners** cannot tick off their own actions. Only `engagement:manage` can.
- **Course assignment** picker shows only the first 25 courses.
- **No frontend lint** (ESLint) and **no error tracking service** (for example Sentry).
- **Date-dependent tests:** 22 other tests use fixed calendar dates. They pass today, but they may start failing once those dates pass, like the two hiring tests did.
- **Test coverage:** not measured in this phase.

## 3. Blocked (need the user's credentials or decisions)

| Item | Needed |
|---|---|
| Razorpay test-mode payment from start to finish | Test key id and secret, a webhook secret, and an HTTPS tunnel |
| Real SMS and OTP | A Twilio account SID, auth token and sender |
| Live AI responses | An Anthropic API key, and a company that opts in |
| Real e-signature | A choice of provider, and sandbox credentials |
| GST on invoices | GST components validated by a tax professional |
| Custom domains in production | A real domain, DNS access and TLS |

The code for all six is complete or abstracted, and 174 tests with mocks or simulators pass. **None of the six was verified live, and none is reported as live.**

## 4. Production-readiness assessment

**Not yet production-ready.**

The core HRMS flows are tested, isolated per tenant and audited. The application code has no open defect that we know of.

Before production, five things are still needed:
1. The integrations listed in §3 have to be closed.
2. Real production secrets have to be in place. Start-up already refuses the development values.
3. TLS and backups have to be set up and tested with a restore.
4. Error tracking has to be added.
5. The Playwright end-to-end suite has to keep passing on the release build. It passed here: 59/59.

Production deployment still needs explicit approval.

## 5. Recommended next phase

1. **Close the credentials.** Run the Razorpay test mode with real test keys (the Phase 12/13 checklist), Twilio, and the AI key. This is mostly configuration and live verification.
2. **Fill the small gaps.** Goal approval, owners ticking their own engagement actions, a course picker with search, ESLint and Sentry, and replacing the fixed dates in tests.
3. **Then the next module.** Statutory payroll (PF/ESI/PT/TDS) is the main gap against Keka and Darwinbox. It needs validated statutory rules, and it should not be built on rates we invent.
