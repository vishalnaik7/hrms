# 50,000-employee load test (Phase 9)

Measured on **30 Oct 2026** against the Docker Compose stack. These are reference numbers for one
machine, not a capacity promise: production hardware, network, data shape and traffic mix differ.

## Setup

| Item | Value |
|---|---|
| Data | Separate company `loadtest` with **50,001 employees** (`python -m app.scripts.seed --loadtest-company 50000`, 10.3 s), next to Acme (10,045) and Globex (31) in the same database |
| API | `backend` container, uvicorn with `WEB_CONCURRENCY=4`, behind the nginx `frontend` container (port 8080); connects as the restricted `hrms_app` role with row-level security on |
| Database / others | PostgreSQL 17, Redis, MinIO, ClamAV, worker, all in the same Docker Desktop VM (16 CPUs, 8 GB) on one Windows laptop |
| Load generator | `backend/scripts/loadtest.py` on the same laptop (so it competes for CPU) |
| Host header | `loadtest.localhost` — tenant resolution is part of every request |

## Results (all requests answered 200)

```bash
cd backend
python scripts/loadtest.py --base-url http://localhost:8080 --host loadtest.localhost --email admin@loadtest.example.com --scenario reads   --concurrency 10 --duration 30
python scripts/loadtest.py ... --scenario reads   --concurrency 20 --duration 30
python scripts/loadtest.py ... --scenario reports --concurrency 5  --duration 30
python scripts/loadtest.py ... --scenario auth    --concurrency 5  --duration 20
```

| Scenario | Clients | Requests | Throughput | p50 | p95 | p99 |
|---|---|---|---|---|---|---|
| reads (directory search, filtered pages, record reads, user list, dashboard) | 10 | 3,476 | 115 req/s | 76 ms | 168 ms | 241 ms |
| reads | 20 | 4,290 | 142 req/s | 130 ms | 264 ms | 373 ms |
| reports (custom report previews) | 5 | 760 | 25 req/s | 71 ms | 533 ms | 596 ms |
| auth (login + me + refresh) | 5 | 1,176 | 58 req/s | 51 ms | 213 ms | 260 ms |

Per endpoint, worst cases: employee **search** at 20 clients p50 185 ms / p95 295 ms; **cross-source
report** (sum of leave days and assets held per department over 50k employees) p50 453 ms / p95 578 ms
/ p99 838 ms; login p50 174 ms (Argon2 is deliberately expensive).

## Reading the numbers

- Paginated reads scale with page size, not company size (indexes lead with `tenant_id`; search uses
  a trigram index). Going from 10 to 20 clients raised throughput ~23 % and latency ~70 %: the single
  machine (API, database and load generator together) is the limit, not a query.
- Cross-source measures are correlated subqueries per employee; they are the most expensive
  report path and grow with company size. At 50k they stay under a second at p99 here.
- **Not measured:** write-heavy workloads (bulk import of 50k, payroll run for 50k, attendance
  punches at shift change), worker throughput, multiple API containers, a separate database host,
  and long-duration soak. Run those on production-like infrastructure before go-live.

## Phase 11 (30 Oct 2026, same laptop, same 50,001-employee company)

**Read this first:** during this session the machine was much slower than during the Phase 9
measurement. The unchanged Phase 9 `reads` scenario at 20 clients gave **37 req/s, p95 1,565 ms**
(Phase 9: 142 req/s, p95 264 ms). Compare Phase 11 numbers with that same-session baseline, not
with the Phase 9 table.

`--scenario enterprise`: 55 % enterprise dashboard with a random end date and, half the time, a random
department (mostly cache misses), 15 % payroll-summary preview, 10 % workflow-runs preview, 8 %
employee-directory preview, 6 % integrations overview, 6 % AI governance.

| Run | Clients | Requests | Throughput | p50 | p95 | p99 | Errors |
|---|---|---|---|---|---|---|---|
| Before optimisation | 10 | 889 | 29 req/s | 240 ms | 988 ms | 1,181 ms | 0 |
| Before optimisation | 20 | — | — | — | — | — | a request exceeded the 30 s client timeout; run aborted |
| After optimisation | 10 | 1,371 | 45 req/s | 176 ms | 555 ms | 1,189 ms | 0 |
| After optimisation | 20 | 638 | 20 req/s | 493 ms | 3,240 ms | 4,339 ms | 0 |

Enterprise dashboard endpoint alone, after optimisation: 10 clients p50 223 ms / p95 715 ms;
20 clients p50 622 ms / p95 3,551 ms.

**What changed:** profiling one uncached dashboard request from the host showed ~2.0 s, most of it in
~60 small queries for plan checks (each `entitlements.allowed` call loads tenant, subscription and
overrides). The service now loads entitlements once per request and checks features in memory, and
skips the employee sub-select when the whole company is in view. The same profile then took
~150 ms (section timings: workforce 68 ms, attendance/leave 41 ms, approvals 27 ms, the rest < 10 ms;
these include host→Docker round trips).

**Reading the 20-client numbers:** the same-session `reads` baseline degraded just as much at 20
clients, so the laptop (CPU shared by the load generator, four API workers, PostgreSQL and the other
containers) is the limit here; the result is not evidence about production capacity in either
direction. Remaining candidates for tuning under higher concurrency: one `UNION ALL` for the pending
approvals counts, and a covering index for attendance-by-status over a date range.

**Workflow volume** (`tests/test_workflow_volume.py`, test database, single worker loop from the
host): 300 `leave.approved` events dispatched and run to completion in 11.7 s (~26 runs/s), each run
exactly once with one notification each. Steps commit individually, so round-trip latency dominates.
