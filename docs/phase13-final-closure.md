# Phase 13 final closure

## Status: **NOT COMPLETE — blocked**

Phase 13's completion criterion is a real Razorpay TEST-mode order, Checkout payment, backend
verification, webhook delivery and subscription activation. None could be run: rotated test
credentials are not configured in this environment and no HTTPS tunnel or test deployment is
available (details: `phase13-razorpay-live-test-report.md`). Live mode was not enabled.

## What was done

1. **Audit** of the Phase 12 code and environment (`phase13-security-review.md`).
2. **Fix:** a race between Razorpay auto-capture and our capture call could show a failed payment
   to a customer whose payment succeeded; the backend now re-reads Razorpay's status. Two regression
   tests: auto-capture won the race → succeeded and activated; genuine capture failure → payment stays
   pending (or a provider error if Razorpay is unreachable) and nothing is activated.
3. **Live-check tool:** `python -m app.scripts.razorpay_live_check` for the real order check
   (test mode only, prints no secrets). Moved into the `app` package so it ships in the Docker image;
   verified inside the container (refusal path only).
4. **Regression run** (results below).

## Regression results (1 Nov 2026, actual)

| Check | Command | Result |
|---|---|---|
| Backend full suite (final run, includes all Phase 13 tests) | `pytest tests -o addopts="" -q -p no:cacheprovider -rfEs` | **1136 passed, 0 failed, 0 skipped, 0 errors; exit code 0** (11 min 11 s). An earlier run without the last test: 1135 passed (18 min 47 s). |
| Billing, Razorpay, webhook and tenant-isolation suites, run separately | `pytest tests/test_razorpay.py tests/test_razorpay_orders.py tests/test_webhooks.py tests/test_billing_security.py tests/test_billing_units.py tests/test_subscriptions.py tests/test_tax_invoices.py tests/test_tenant_isolation.py` | **135 passed, exit code 0** — includes invalid checkout and webhook signatures, duplicate webhooks, duplicate verification, amount mismatch, cross-tenant access, capture race and genuine capture failure |
| Alembic | `alembic heads` / `current` / `check` (test DB) and `alembic_version` (dev DB) | head **0031**; test DB and dev DB at 0031; "No new upgrade operations detected" |
| Ruff | `ruff check app tests` | All checks passed (exit 0) |
| Ruff format | `ruff format --check app tests` | 319 files formatted; **1 file would be reformatted: `tests/test_workflow_branching.py`** — not touched in Phase 12/13; left unchanged as an unrelated pre-existing finding |
| Mypy | in Docker, `mypy app` | Success: no issues found in 236 source files (exit 0) |
| TypeScript | `npx tsc -b` | exit 0 |
| Production build | `npm run build` | exit 0 |
| Vitest | `npx vitest run` | 32 files, 165 tests passed (frontend unchanged since) |
| Playwright billing + tenant access + SaaS (simulator mode, live Docker stack) | `npx playwright test e2e/billing.spec.ts e2e/access.spec.ts e2e/saas.spec.ts --workers=1` | **First attempt: 15 failed** — the API returned 502 through nginx because the backend container had been recreated (new IP) while the long-running frontend/nginx container still pointed at the old one. After `docker compose restart frontend`: **15 passed, 0 failed**. No code change was involved. |
| Live-check script in the image | `docker compose exec backend python -m app.scripts.razorpay_live_check` | Present in the rebuilt image (`app/scripts/razorpay_live_check.py`); refuses to run without test-mode configuration: exit code 2 |

Operational note found during the run: after recreating the backend container, restart `frontend`
too (nginx resolves the backend address when it starts).

## How to finish Phase 13 (authorized developer)

1. In the Razorpay Dashboard (**Test Mode**) **regenerate** the API key secret (the earlier one is
   compromised) and set a new webhook secret. Do not paste them into chat.
2. Create `.env` in the repository root (git-ignored) with `BILLING_PROVIDER=razorpay`,
   `RAZORPAY_MODE=test`, `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`.
3. `docker compose up -d --build backend worker frontend`, then
   `docker compose exec backend python -m app.scripts.razorpay_live_check` → all checks `ok`.
4. Start an approved HTTPS tunnel to `http://localhost:8080`; in Razorpay add the webhook
   `https://<tunnel>/api/v1/webhooks/billing/razorpay` with the new secret and the events listed in
   `phase12-razorpay-setup.md`.
5. Then ask the assistant to continue Phase 13: it will drive Checkout in a browser with Razorpay's
   documented test methods (success, failure, cancel, retry), verify backend records, observe the real
   webhooks (valid, duplicate redelivery from the dashboard, invalid signature), run a test refund and
   record the evidence in `phase13-razorpay-live-test-report.md`.

## Known limitations carried forward

- Renewals are paid through checkout (no off-session charges); unpaid renewal → past due after
  `RENEWAL_PAYMENT_DAYS`. Razorpay Subscriptions need separate approval.
- No GST rates are configured.
- The Checkout CSP allow-list is unverified against the real modal until the live run.

Phase 14 will not be started without explicit approval.

## Files changed in Phase 13

- `backend/app/billing/billing_service.py` — capture-race handling in `verify_checkout`
- `backend/app/scripts/razorpay_live_check.py` — new
- `backend/tests/test_razorpay_orders.py` — two new tests
- `docs/phase13-razorpay-live-test-report.md`, `docs/phase13-security-review.md`,
  `docs/phase13-final-closure.md` — new
