# Phase 18 — Final closure

Date: 13 December 2026.

* **Scope:** the ten incomplete HRMS features.
* **Not done:** nothing was deployed, and Phase 19 has not been started.

## Outcome

| Status | Count | Features |
|---|---|---|
| COMPLETE | 9 | Configurable leave year, leave accrual rules, compensation revision cycle, timesheet approval, billable hours, continuous feedback, 1:1s, recruitment analytics, grievance management |
| PARTIAL | 0 | — |
| BLOCKED | 1 | Statutory payroll validation, production use. The validation workflow and the gate are complete and tested. Enabling production statutory calculation needs a qualified compliance expert to record validations, and none has |
| NOT STARTED | 0 | — |

The per-layer matrix is in `docs/phase18-feature-matrix.md`.

## Evidence (all executed on 13 December 2026, local Docker stack)

| Suite | Result |
|---|---|
| Backend, full suite | 1423 passed, 3 failed (16 min 49 s). The 3 failures were analysed, fixed, and their files re-run: `tests/test_auth.py` + `tests/test_phase17_org.py` 21/21 passed. The full suite was not re-run after the fix. |
| Backend, Phase 18 + regression files | 138 passed |
| Lint and types | `ruff`: clean. `mypy app`: no issues (305 files). `tsc -b`: clean |
| Vitest | 231/231 (39 files), including 24 Phase 18 tests |
| Frontend build | OK |
| E2E | 78/78 passed (5.4 min); Phase 18 spec 8/8 |
| Migration 0040 | Round trip upgrade → downgrade → upgrade OK on a scratch database. RLS on 23/23 new tables. Dev DB upgraded 0039 → 0040 (upgrade only, data intact) |

## Security

* **Findings fixed during the phase:**
  * a respondent who was also a grievance handler could see the case;
  * a partly built category row could be inserted on autoflush;
  * money values were serialised as floats.
* **Open:** grievance, feedback and note texts are protected by RLS and RBAC but not field-encrypted
  (same posture as other HR records).

Details are in `docs/phase18-security-review.md`.

## External dependencies

* **Compliance expert approval** for statutory rules (feature 3). Production statutory calculation
  stays disabled until then. No statutory rates were invented.
* **Plan add-ons.** Timesheets need the Projects add-on, and recruitment analytics needs the
  Recruitment add-on, as the existing modules do. Grievances are not plan-gated.
* **Live integrations from earlier phases** (payments, SMS, e-mail provider, AI provider) remain
  blocked as before; Phase 18 adds no new external integration.

## Remaining work

1. A qualified compliance expert enters worked examples from authoritative sources, runs them,
   records validations, and then enables production statutory calculation through the gate.
2. Staging deployment and verification, which needs separate approval.
3. A load test of the new endpoints and of a full accrual run that credits every employee at
   10k–50k scale.
4. Optional: field-level encryption for grievance and 1:1 note text, if the deployment's
   encryption at rest is not considered enough.
5. Clean-up of E2E records in the dev database, if wanted: the `ETS18` project, and cancelled or
   withdrawn E2E cycles, meetings and grievances.

## Production readiness

**Not claimed.** The phase is engineering-complete and locally verified, with the statutory block
above. Nothing has been verified on staging, load-tested at scale, penetration-tested or deployed.
