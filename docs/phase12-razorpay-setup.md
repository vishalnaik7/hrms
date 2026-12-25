# Razorpay test-mode setup (Phase 12)

For an **authorized developer** running ConnectHiveCRM locally. Test mode only: this build refuses
live keys and `RAZORPAY_MODE=live`.

## Rules

- Keys live only in a git-ignored `.env` file (repository root, read by Docker Compose) or in the
  deployment's secret manager. Never in source code, `docker-compose.yml`, `.env.example`, docs,
  tickets, chat messages or the database.
- The **key secret** and **webhook secret** stay on the backend. The browser only ever receives the
  public key id (`rzp_test_…`) and an order id.
- If a secret was ever pasted somewhere it should not be (chat, ticket, commit), **regenerate it** in
  the Razorpay dashboard before use.

## 1. Get test credentials

1. Razorpay Dashboard → switch to **Test Mode**.
2. *Account & Settings → API Keys* → generate a key. Copy the key id (`rzp_test_…`) and key secret
   once.
3. *Account & Settings → Webhooks* → add a webhook (see step 4 for the URL), choose a webhook secret
   (a long random value), and select the events: `order.paid`, `payment.captured`, `payment.failed`,
   `payment.authorized`, `refund.processed`, `refund.failed`.
4. Payment capture: automatic capture is recommended; the backend also captures an `authorized`
   payment during verification.

## 2. Create the local `.env` (never committed)

In the repository root (next to `docker-compose.yml`; `.env` is in `.gitignore`):

```dotenv
BILLING_PROVIDER=razorpay
RAZORPAY_MODE=test
RAZORPAY_KEY_ID=<your rzp_test_ key id>
RAZORPAY_KEY_SECRET=<your test key secret>
RAZORPAY_WEBHOOK_SECRET=<your webhook secret>
```

Check that git ignores it: `git check-ignore .env` must print `.env`.

For running the backend outside Docker, put the same lines in `backend/.env` (also ignored).

## 3. Start and check

```bash
docker compose up -d --build backend worker frontend
docker compose logs backend | grep -i razorpay   # nothing printed = no configuration error
```

The settings validator stops the backend at start-up with a clear message when
`BILLING_PROVIDER=razorpay` and a value is missing, the key id is not `rzp_test_…`, or the mode is
not `test`. There is no silent fallback to the simulator.

## 4. Webhooks to a local machine

Razorpay must reach `POST <public https URL>/api/v1/webhooks/billing/razorpay`. A laptop is not
reachable from the internet, so use a tunnel you are allowed to use (for example a Cloudflare or
ngrok tunnel to `http://localhost:8080`) and give Razorpay the tunnel URL. Requests must carry the
company host only for browser traffic; the webhook endpoint is host-independent.

Without a tunnel, checkout still works end to end: the backend verifies each payment directly with
Razorpay. Webhooks then only arrive once a tunnel or a deployed environment exists.

## 5. Test payments

Use only Razorpay's documented **test** cards/UPI/netbanking from the Razorpay docs (test mode
never moves real money). Sign in as a company admin of a company on trial → *Administration →
Subscription* → choose a plan → *Continue to payment* → *Pay*.

## 6. Rotating or removing keys

Generate new keys in the dashboard, replace the values in `.env`, restart backend and worker. To go
back to the simulator, remove the lines or set `BILLING_PROVIDER=mock`.
