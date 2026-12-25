# Phase 17 — AI Governance

## 1. Summary

Phase 17 adds **no new AI feature**. These controls from earlier phases are reused unchanged:
* Phase 10: the assistant, tenant-scoped retrieval and the provider opt-in.
* Phase 11: governance settings, versioned configuration, quotas and monitoring.
* Phase 14: drafts with schema-validated output.
* Phase 15: the platform AI switch.

Live model calls are **BLOCKED (credentials)**:
* the installation has `AI_PROVIDER=none` and no API key;
* every AI surface returns its clearly labelled deterministic fallback.

## 2. Why nothing new

The phase prompt allows AI improvements only if they can be evaluated, and it forbids
fabricated evaluation results. Without a provider:
* no answer quality, refusal rate or latency can be measured;
* so no new AI feature was added, and **no evaluation results are claimed**.

The Phase 17 intelligence features do not use AI. They are deterministic and read-only:
* workflow insights: success rate, durations, failing steps and grouped errors;
* approval bottlenecks;
* version comparison.

## 3. Guardrails in force (verified by existing tests)

| Rule | Where enforced |
|---|---|
| AI never hires, rejects, approves leave or payroll, terminates, changes pay or decides performance | No tool exists for these actions (`assistant_tools` registry). Drafts are text a person copies; nothing is saved or sent from them. |
| AI does not silently change workflows | No assistant tool edits workflows. Workflow insights are read-only. Changes go through the editor and are published as a new version. |
| Permissions before data | Tools and retrieval run with the caller's permissions. Summaries use only sections the caller can open. |
| Company opt-in before any data leaves | `assistant_service.company_enabled`, plus the platform switch |
| Prompt-injection framing | User and document text is wrapped as untrusted data; output is schema-validated or refused |
| Quotas and logging | Daily request limit and monthly token quota. Each call is logged with outcome, tokens and latency, never the text. |
| Tool calls need confirmation | Proposed actions are confirmed or rejected by the user; each is audited |

## 4. What a live evaluation would need (when credentials exist)

* A provider key in the secret store, never in chat or the repository.
* One company opted in on a non-production environment.
* A fixed question set with expected citations per policy document. Measure:
  * citation accuracy;
  * refusal on out-of-scope questions;
  * injection resistance (documents with embedded instructions);
  * p95 latency and cost per 100 questions.
* Results recorded with the date, model and prompt version (the fingerprint from
  `ai_config_versions`).

Status: **not done; blocked**.
