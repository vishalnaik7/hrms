# Phase 11 deployment guide

Phase 11 deploys like the earlier phases: build the images, run migrations once, roll the API and
worker. There is no new service to run.

## 1. Before you deploy

- **Back up the database.** Migrations `0027`–`0030` are additive (new columns with defaults, new
  tables, wider status checks), but take the usual backup first.
- **New Python dependency:** `openpyxl` (in `backend/requirements.txt`). Rebuild the backend, worker
  and migrate images — an old image cannot produce Excel exports.
- **New settings** (all have safe defaults; set only to change behaviour):

| Variable | Default | Purpose |
|---|---|---|
| `ENTERPRISE_DASHBOARD_CACHE_SECONDS` | `60` | How long one company/permission/filter combination of the enterprise dashboard is cached in Redis. |
| `INTEGRATION_MAX_ATTEMPTS` | `6` | Delivery attempts (1, 2, 4 … minutes apart, at most an hour) before an outbound integration delivery is marked failed. |

- Outbound integrations use the existing `safe_http` rules: `OUTBOUND_ALLOW_PRIVATE_NETWORKS` must stay
  `false` in production (the settings validator already refuses it).
- `SECRETS_ENCRYPTION_KEY` now also protects integration secrets. Rotating it makes stored secrets
  unreadable (connections then fail until secrets are re-entered or rotated).

## 2. Deploy

```bash
docker compose build migrate backend worker frontend
docker compose run --rm migrate          # alembic upgrade head -> 0030
docker compose up -d backend worker frontend
```

The migrate step prints `Running upgrade 0026 -> 0027 … 0029 -> 0030`. Migration `0030` also syncs
the RBAC catalogue (adds `integrations:manage`; company admins receive it automatically because they
hold every company permission). Custom roles do not receive it unless an administrator adds it.

## 3. Verify

1. `GET /api/v1/health/ready` → `200`.
2. Worker log shows the periodic pass and, when integrations exist, `integration deliveries`.
3. Sign in as a company admin:
   - **Enterprise dashboard** (`/enterprise-dashboard`) loads with sections; unavailable sections say why.
   - **Administration → Integrations** lists installation integrations with their configured state.
   - **Workflows → Templates** lists the templates; creating one makes a draft.
   - **Assistant knowledge** shows the governance card (requires `ai:usage:read`).
   - **Report library** offers CSV / Excel / PDF.
4. Optional: `python scripts/loadtest.py --scenario enterprise --host <company host> …` against a staging
   copy (see `docs/phase11-testing-report.md` for reference numbers and their caveats).

## 4. Rollback

- Application rollback: redeploy the previous images. The Phase 10 code ignores the new columns and
  tables, **except** that it cannot handle workflow runs in `paused`/`cancelled` status or approvals in
  `escalated`/`cancelled` status — resume or let such runs finish before rolling back.
- Schema rollback (only if required): `alembic downgrade 0026`. Migration `0027` refuses to downgrade
  while paused/cancelled runs or parallel/escalated approvals exist (it never deletes them).
  `0030`'s downgrade drops integration connections and their delivery log and removes the
  `integrations:manage` permission; `0028` drops AI governance settings and history; `0029` drops the
  report format column (existing runs become CSV-only). Export anything you need first.

## 5. Operating notes

- **Integrations:** a connection becomes `ok` only after a successful test or delivery. Failing
  connections notify their creator at most once a day. Failed deliveries can be retried from the
  connection's delivery log. Inbound endpoints accept at most 120 deliveries per minute each.
- **Live third-party verification is not part of Phase 11:** no partner endpoint, Slack workspace or
  external sender was available, so adapters were verified against mocked HTTP and the live stack's
  own inbound endpoint only. Test each production connection with **Send test** after configuring it.
- **Notification delivery:** Administration → Integrations → *Notification delivery* shows per-channel
  counts and copies pending for over an hour (usually a stopped worker or a mail outage). *Retry failed
  e-mails* re-queues failed copies of the last 7 days once the cause is fixed.
- **AI governance:** prices are whatever the administrator enters; cost figures are estimates. The
  provider and model remain environment settings (`AI_PROVIDER`, `AI_MODEL`, `ANTHROPIC_API_KEY`).
- **Workflows:** paused runs stay paused indefinitely — check the run history for `paused` runs.
