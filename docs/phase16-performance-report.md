# Phase 16 — Performance Report

Date: 2026-12-12 · Build: `16.0.0-rc1` images · Tool: `backend/scripts/loadtest.py`
(+ `backend/scripts/sample_resources.py` for CPU / memory / DB connections)

## 1. What this report is (and is not)

* All numbers come from **one developer laptop** (Windows 11, Docker Desktop VM with
  16 vCPU / 8 GB RAM). The client, API, worker, Postgres, Redis and nginx all share that VM,
  so the load generator competes with the system under test. A Trivy image scan also ran
  in parallel during part of the runs.
* The rate limiter was raised only for these runs (`API_RATE_LIMIT_PER_MINUTE=0`,
  `LOGIN_RATE_LIMIT=100000` via a scratch override file). The dev stack was set back to its
  default limits afterwards.
* The results show how the code behaves under concurrency. They are **not** capacity
  figures for production hardware. **No claim is made that production can serve 50,000+
  employees per tenant or N concurrent users.** That needs a test on staging hardware that
  matches production (see §6).
* What the "50k" data set is: the `loadtest` tenant holds **50,000 employees** with
  attendance, leave and payroll data. The tenant data sits in a DB that also holds about
  60k employees in total across 133 tenants.

## 2. Method

`loadtest.py` logs each virtual client in once, then sends requests in a closed loop for a
fixed time (30 s unless noted). It records the latency per endpoint and the status codes.
`sample_resources.py` takes `docker stats` and `pg_stat_activity` samples every few seconds
while a run is going.

Scenarios:

| Scenario | Requests it makes |
|---|---|
| `auth` | login, `/auth/me`, refresh |
| `reads` | employee search/sort, filter + pagination, employee by id, company users, company dashboard |
| `hr-ops` | attendance records and today; leave pending, balances and calendar; payroll periods and runs; payslips |
| `reports` | report-builder preview: a detail report, a grouped report, a cross-source (leave + assets) aggregation |
| `multitenant` | the `reads` mix spread across tenants `acme`, `globex` and `loadtest` at the same time |

## 3. Results (all runs: 0 errors, every response 200)

| Run | Tenant | Clients | Requests | Throughput | p50 ms | p95 ms | p99 ms |
|---|---|---:|---:|---:|---:|---:|---:|
| warm-up | loadtest | 10 | 1,558 | 103 req/s | 85 | 183 | 320 |
| auth-5 | acme | 5 | 1,038 | 51 req/s | 54.5 | 242 | 306 |
| reads-10 | loadtest (50k) | 10 | 3,297 | 110 req/s | 80.8 | 181.8 | 293 |
| reads-20 | loadtest (50k) | 20 | 2,978 | 99 req/s | 139.6 | 341.8 | 1,696 |
| hr-ops-10 | loadtest (50k) | 10 | 1,588 | 52 req/s | 70 | 734 | 871 |
| hr-ops-10 | acme | 10 | 2,636 | 87 req/s | 86 | 340 | 674 |
| reports-5 | loadtest (50k) | 5 | 702 | 23 req/s | 66 | 634 | 731 |
| multitenant-15 | 3 tenants | 15 | 4,924 | 123 req/s | 97 | 314 | 505 |

Endpoints worth noting:

* Login p50 is **204 ms**. This is expected: the password hash (Argon2/bcrypt) is costly
  on purpose.
* On the 50k tenant, `attendance records` has a p50 of **364 ms** and a p95 of **837 ms**.
  It is the slowest common read. The other `hr-ops` endpoints have a p50 of 42–72 ms.
* On acme, `leave balances` has a p50 of 286 ms.
* In the report builder, the detail report has a p50 of 26 ms and the grouped report
  60 ms. The cross-source aggregation over 50k employees has a p50 of **549 ms** and a
  p99 of 876 ms.
* Multi-tenant latency per company (p50 / p95 / p99, ms):
  * acme: 104 / 320 / 712
  * globex: 83 / 174 / 300
  * loadtest: 131 / 373 / 491

  No tenant was starved: all three tenants ran in the same run, and none had an error.
  Tenant isolation itself is covered by the RLS test suite, not by this load test.

## 4. Resources

| Run | Backend CPU avg / max | DB CPU avg / max | Backend memory max | DB connections max (active max) |
|---|---|---|---|---|
| reads-10 | 202 % / — | 329 % / — | 999 MiB | 25 (7) |
| reads-20 | 388 % / — | 629 % / — | — | 32 (—) |
| hr-ops-10 (50k) | — | 1,037 % avg | — | — (17) |
| multitenant-15 | 320 % / 392 % | 584 % / 789 % | 1,042 MiB | 32 (10) |

Here 100 % means one vCPU. The worker averaged about 10 % CPU and used up to 140 MiB.
nginx used under 10 % CPU and 18 MiB.

What the numbers show:

1. **Postgres is the bottleneck.** Going from 10 to 20 clients on reads **lowered** the
   throughput (110 → 99 req/s) and pushed p99 to 1.7 s, while DB CPU roughly doubled. More
   API workers will not help until the DB has more cores or the queries get cheaper.
2. The attendance-records query on a 50k-employee tenant drives DB CPU above 10 cores.
   This is the first query to tune before real large-tenant go-live: check its index
   coverage on `(tenant_id, work_date)` and the employee join, and cap the default date
   range.
3. The connection pool held: a maximum of 32 server connections for 4 uvicorn workers,
   with none refused. Postgres `max_connections` had plenty of headroom.

## 5. Background jobs and queues

The numbers below come from the existing volume tests, run against `hrms_test` on the
same laptop.

| Job | Volume | Time | Rate | Notes |
|---|---|---:|---:|---|
| Payroll run, statutory mode (`tests/test_statutory_volume.py`, `PAYROLL_VOLUME_EMPLOYEES=10000`) | 10,000 employees, calculated statutory mode | 177.2 s | 56 employees/s | Passed. 4 `db.slow` warnings during the run. Whole test including setup: 305 s. |
| Workflow engine (`tests/test_workflow_volume.py`) | 300 domain events → dispatch → 300 workflow executions | 24.3 s | 12 runs/s | Passed. All events dispatched and every execution ran. |

Projected from that rate (linear, **not measured**): a 50,000-employee statutory payroll
run would take about 15 minutes on this hardware, in one worker process. The run is a
background job with progress reporting, so this does not block the API. It should still be
measured on staging hardware before a large tenant goes live.

The production queue-health signals are exported live at `/health/metrics`:
`hrms_queue_depth`, `hrms_queue_oldest_age_seconds`, `hrms_worker_last_success_age_seconds`
and `hrms_worker_avg_duration_ms_1h`. Alert rules are in `infra/monitoring/alerts.yml`.
Queue depth was not sampled during the API load runs above. The API scenarios are
read-only, so they enqueue almost no background work.

## 6. Before any capacity claim

Each item below is required before quoting capacity numbers:

* Run `loadtest.py` from a **separate machine**, against **staging on production-sized
  hardware** with a managed Postgres. Use 15–30 minute runs, not 30 s.
* Include a soak test of at least 1 hour to show stable memory and connection counts.
* Tune and re-measure attendance records and leave balances on a 50k tenant, and
  agree p95 targets (suggested SLO: p95 < 500 ms for reads, < 2 s for reports).
* Size the Postgres instance from the DB CPU figures above. Consider a read replica for
  reports and analytics.
