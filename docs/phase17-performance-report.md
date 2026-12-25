# Phase 17 — Performance Report

Date: 2026-12-12 · Tool: `backend/scripts/loadtest.py` (scenario `hr-ops`), plus
`EXPLAIN (ANALYZE, BUFFERS)` and a SQL A/B script.

## 1. Scope and caveats

* **Hardware.** One developer laptop: Windows 11, Docker Desktop VM with 16 vCPU and 8 GB RAM.
  Client, nginx, API, worker, Postgres and Redis all share the VM, so the load generator
  competes with the system under test.
* **Data.** The `loadtest` tenant (50,000 employees, about 500k daily attendance rows), in a DB
  of about 60k employees across 133 tenants.
* **Rate limits.** The API rate limit was set to 0 only during the runs, with a scratch compose
  override. **Defaults were restored afterwards**: `API_RATE_LIMIT_PER_MINUTE` is unset in the
  running backend.
* **Not a capacity claim.** These figures compare code versions on the same machine. **No claim
  is made about production capacity or about serving 50,000+ employees on production
  hardware**; that needs a staging environment that matches production, and none exists.

## 2. Target

Phase 16 named attendance records on the 50k tenant as the slowest common read: p50 364 ms and
p95 837 ms at 10 clients.

## 3. Query analysis

Request: 31-day range, page 10 (offset 450), Company Admin.

| Step | Finding | Change |
|---|---|---|
| Count | Joined `employees` for every row even without a department filter: 231 ms (owner) | Join only when a department filter is set. Index-only scan: 9 ms as the owner, about 45 ms as `hrms_app` under RLS. |
| Page | Sorting by date and name loaded about 50,000 full employee rows: 199k buffers, 126 ms | Deferred join: choose the 50 ids on a narrow projection, then load only those rows. `id` breaks ties, so pages are stable. |
| Index (0038) | `employees (id) INCLUDE (last_name, first_name)` gave 78 ms **as the table owner** | Added in 0038 |
| **Re-analysis as the app role** | Under RLS the employees policy also reads `tenant_id`, which 0038 did not carry. Every joined row went back to the heap: 155 ms. **The first analysis had run as the owner, which bypasses RLS.** | Migration **0039**: `employees (id) INCLUDE (tenant_id, last_name, first_name)` replaces the 0038 index. Index-only scan under RLS: **108–113 ms**. |

0038 is already applied and was not modified. 0039 builds the new index `CONCURRENTLY`, then
drops the old one. The migrations round-trip on `hrms_test` (0037 ↔ 0039), and `alembic check`
reports no drift.

## 4. SQL A/B, same session (4 clients, 20 s each, order alternated)

The old (Phase 16) SQL and the new SQL were run back to back with the same random mix:
* 7–31 day windows;
* pages 1–10;
* a department filter in 40 % of runs.

Run as the table owner:

| Round | Version | Throughput | p50 ms | p95 ms | p99 ms |
|---|---|---:|---:|---:|---:|
| 1 | old | 11.9/s | 328 | 646 | 707 |
| 1 | new | 24.4/s | 128 | 311 | 338 |
| 2 | new | 27.0/s | 122 | 274 | 337 |
| 2 | old | 10.6/s | 339 | 672 | 852 |

## 5. Endpoint load test: `hr-ops`, loadtest tenant, 30 s runs, 0 errors in every run

| Run | Clients | Scenario req/s | att-records p50 | p95 | p99 |
|---|---:|---:|---:|---:|---:|
| Phase 16 baseline (report) | 10 | 52 | 364 | 837 | 871 |
| Phase 17, 0038 only, run 1 | 10 | 47 | 447 | 713 | 849 |
| Phase 17, 0038 only, run 2 | 10 | 41 | 556 | 748 | 1,172 |
| Phase 17, 0038 only, run 3 | 10 | 44 | 459 | 702 | 933 |
| Phase 17 + 0039, single client | 1 | 13 | 169 | 211 | 622 |
| **Phase 17 + 0039, run 1** | 10 | 54 | 362 | 526 | 799 |
| **Phase 17 + 0039, run 2** | 10 | 67 | 328 | 420 | 567 |
| **Phase 17 + 0039, run 3** | 10 | 64 | 332 | 441 | 618 |

Reading the results honestly:
* With only 0038, the endpoint p50 was **worse** than the Phase 16 report. That led to the
  re-analysis under RLS and to 0039.
* With 0039 the improvement is:
  * p95 down by about 37–50 % (837 → 420–526 ms);
  * p99 down (871 → 567–799 ms);
  * scenario throughput up 4–29 %;
  * p50 about the same or slightly better (364 → 328–362 ms).
* At one client a request costs about 170 ms, close to the SQL time. At 10 clients the p50 is
  dominated by DB CPU contention on the shared VM.
* Run-to-run variance is ±15 %. Single runs should not be over-read.

## 6. Remaining limits

* The page query still sorts every row in the window (top-N heapsort), so its cost grows with
  range × employees. Keyset pagination would remove the offset cost, but it changes the API
  contract (a cursor instead of `page`). It was **not** done in Phase 17.
* The count stays exact (about 45 ms under RLS). An estimated count would be cheaper, but it
  was rejected because it would display a misleading total.
* Capacity on production hardware: **BLOCKED (no staging)**.
