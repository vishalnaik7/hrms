"""Small load test for authentication and tenant-scoped paginated reads.

    python scripts/loadtest.py --scenario reads --concurrency 20 --duration 30
    python scripts/loadtest.py --scenario auth --concurrency 10 --duration 30

Requests carry the tenant's Host header (default acme.localhost), exactly as a browser
on the company address would, so tenant resolution is part of every measured request.

Scenarios:
- reads: one sign-in as the seeded Company Admin, then a mix of directory searches,
  filtered pages, record reads, the company user list (paginated) and dashboards.
- reports: custom-report previews on the Employees source, including the cross-source
  measures (per-employee correlated subqueries) grouped by department (Phase 9).
- enterprise: Phase 11 — the unified enterprise dashboard with random department and date
  filters (most requests miss the 60 s cache), Phase 11 report-library previews (payroll summary,
  workflow runs, employee directory), the integrations overview and AI governance.
- operations: Phase 15 — the operations dashboard with random 30-92 day windows and departments,
  audit-log searches by category and text, the company-wide integration delivery log and the
  notification settings. The general API limit (API_RATE_LIMIT_PER_MINUTE, default 1200 per
  token) applies to one shared token: raise it or set 0 on the server under test, or the run
  measures 429 answers.
- hr-ops: Phase 16 — day-to-day HR operations as the Company Admin: attendance records over a
  random 7-31 day window (paged, sometimes per department), today's attendance, pending leave
  requests, leave balances, the team leave calendar, payroll periods and runs, and payslips.
- multitenant: Phase 16 — clients spread over several companies at once (--tenants), each
  company with its own sign-in, mixing directory reads and hr-ops requests. Shows whether one
  company's load (e.g. 50,000 employees) slows the others; per-tenant latency is reported.
- auth:  each client repeatedly signs in, reads /auth/me and refreshes the session.
  Argon2 hashing is deliberately slow, so this measures the CPU cost of sign-ins.

Results depend entirely on the hardware, deployment and data; use them to compare
changes or size infrastructure, not as a capacity promise.
"""

import argparse
import asyncio
import random
import statistics
import time
from collections import Counter

import httpx

TERMS = ["sharma", "priya", "rao", "acm00", "kumar", "an", "eng", "iyer", "mehta", "das"]
SORTS = ["name", "employee_code", "date_of_joining", "status"]
XHR = {"X-Requested-With": "XMLHttpRequest"}


class Stats:
    def __init__(self) -> None:
        self.latencies: dict[str, list[float]] = {}
        self.statuses: Counter[int] = Counter()

    def add(self, name: str, started: float, status: int) -> None:
        self.latencies.setdefault(name, []).append((time.perf_counter() - started) * 1000)
        self.statuses[status] += 1

    def report(self, elapsed: float, concurrency: int) -> None:
        total = sum(self.statuses.values())
        rate = total / elapsed
        print(f"\n{total} requests in {elapsed:.1f}s with {concurrency} concurrent clients -> {rate:.0f} req/s")
        print(f"status codes: {dict(self.statuses)}\n")
        print(f"{'endpoint':<16}{'count':>7}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}")
        all_ms: list[float] = []
        for name, values in sorted(self.latencies.items()):
            all_ms.extend(values)
            q = statistics.quantiles(values, n=100) if len(values) > 1 else values * 99
            print(f"{name:<16}{len(values):>7}{statistics.median(values):>9.1f}{q[94]:>9.1f}{q[98]:>9.1f}")
        if len(all_ms) > 1:
            q = statistics.quantiles(all_ms, n=100)
            print(f"{'all':<16}{len(all_ms):>7}{statistics.median(all_ms):>9.1f}{q[94]:>9.1f}{q[98]:>9.1f}")


async def reads(client: httpx.AsyncClient, email: str, password: str, concurrency: int, duration: float) -> None:
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    r.raise_for_status()
    auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
    departments = [d["id"] for d in (await client.get("/api/v1/org/departments", headers=auth)).json()]
    sample = (await client.get("/api/v1/employees", params={"page_size": 100}, headers=auth)).json()["items"]
    ids = [e["id"] for e in sample]
    stats = Stats()
    deadline = time.perf_counter() + duration

    def pick() -> tuple[str, str, dict]:
        roll = random.random()
        if roll < 0.40:
            return "search", "/api/v1/employees", {"q": random.choice(TERMS), "sort": random.choice(SORTS)}
        if roll < 0.65:
            params = {"department_id": random.choice(departments), "page": random.randint(1, 20)}
            return "filter+page", "/api/v1/employees", params
        if roll < 0.85:
            return "get-by-id", f"/api/v1/employees/{random.choice(ids)}", {}
        if roll < 0.95:
            return "company-users", "/api/v1/company/users", {"page": 1, "page_size": 25}
        return "dashboard", "/api/v1/dashboard/company", {}

    async def worker() -> None:
        while time.perf_counter() < deadline:
            name, path, params = pick()
            started = time.perf_counter()
            resp = await client.get(path, params=params, headers=auth)
            stats.add(name, started, resp.status_code)

    started = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(concurrency)))
    stats.report(time.perf_counter() - started, concurrency)


REPORTS = [
    (
        "report-detail",
        {
            "source": "employees",
            "fields": ["employee_code", "employee_name", "department"],
            "sort": [{"key": "employee_code", "direction": "asc"}],
        },
    ),
    (
        "report-grouped",
        {"source": "employees", "group_by": [{"field": "department"}], "aggregations": [{"fn": "count"}]},
    ),
    (
        "report-xsource",
        {
            "source": "employees",
            "group_by": [{"field": "department"}],
            "aggregations": [{"fn": "sum", "field": "leave_days_this_year"}, {"fn": "sum", "field": "assets_held"}],
        },
    ),
]


async def reports(client: httpx.AsyncClient, email: str, password: str, concurrency: int, duration: float) -> None:
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    r.raise_for_status()
    auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
    stats = Stats()
    deadline = time.perf_counter() + duration

    async def worker() -> None:
        while time.perf_counter() < deadline:
            name, body = random.choice(REPORTS)
            started = time.perf_counter()
            resp = await client.post("/api/v1/report-builder/preview", json=body, headers=auth)
            stats.add(name, started, resp.status_code)

    started = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(concurrency)))
    stats.report(time.perf_counter() - started, concurrency)


async def enterprise(client: httpx.AsyncClient, email: str, password: str, concurrency: int, duration: float) -> None:
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    r.raise_for_status()
    auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
    departments = [d["id"] for d in (await client.get("/api/v1/org/departments", headers=auth)).json()]
    stats = Stats()
    deadline = time.perf_counter() + duration

    def pick() -> tuple[str, str, str, dict]:
        roll = random.random()
        if roll < 0.55:
            # A random end date in the last 300 days and a random department: mostly cache misses.
            end = time.strftime("%Y-%m-%d", time.gmtime(time.time() - random.randint(0, 300) * 86400))
            params = {"end": end}
            if random.random() < 0.5:
                params["department_id"] = random.choice(departments)
            return "ent-dashboard", "GET", "/api/v1/enterprise-dashboard", params
        if roll < 0.70:
            return "rpt-payroll", "POST", "/api/v1/reports/library/preview", {"report_key": "payroll_summary"}
        if roll < 0.80:
            return "rpt-workflows", "POST", "/api/v1/reports/library/preview", {"report_key": "workflow_runs"}
        if roll < 0.88:
            return "rpt-directory", "POST", "/api/v1/reports/library/preview", {"report_key": "employee_directory"}
        if roll < 0.94:
            return "integrations", "GET", "/api/v1/integrations", {}
        return "ai-governance", "GET", "/api/v1/assistant/governance", {}

    async def worker() -> None:
        while time.perf_counter() < deadline:
            name, method, path, params = pick()
            started = time.perf_counter()
            if method == "GET":
                resp = await client.get(path, params=params, headers=auth)
            else:
                resp = await client.post(path, json=params, headers=auth)
            stats.add(name, started, resp.status_code)

    started = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(concurrency)))
    stats.report(time.perf_counter() - started, concurrency)


async def operations(client: httpx.AsyncClient, email: str, password: str, concurrency: int, duration: float) -> None:
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    r.raise_for_status()
    auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
    departments = [d["id"] for d in (await client.get("/api/v1/org/departments", headers=auth)).json()]
    categories = ["authentication", "access", "employees", "payroll", "approvals", "workflows", "exports"]
    stats = Stats()
    deadline = time.perf_counter() + duration

    def pick() -> tuple[str, str, dict]:
        roll = random.random()
        if roll < 0.45:
            days = random.randint(30, 92)
            end = time.time() - random.randint(0, 200) * 86400
            params = {
                "date_from": time.strftime("%Y-%m-%d", time.gmtime(end - days * 86400)),
                "date_to": time.strftime("%Y-%m-%d", time.gmtime(end)),
            }
            if departments and random.random() < 0.5:
                params["department_id"] = random.choice(departments)
            return "ops-overview", "/api/v1/operations/overview", params
        if roll < 0.70:
            return "audit-category", "/api/v1/audit-logs", {"category": random.choice(categories), "page_size": 25}
        if roll < 0.80:
            return (
                "audit-search",
                "/api/v1/audit-logs",
                {"q": random.choice(["login", "payroll", "role", "export"]), "page_size": 25},
            )
        if roll < 0.92:
            return "int-deliveries", "/api/v1/integrations/deliveries", {"page_size": 25}
        return "notif-settings", "/api/v1/notifications/company-settings", {}

    async def worker() -> None:
        while time.perf_counter() < deadline:
            name, path, params = pick()
            started = time.perf_counter()
            resp = await client.get(path, params=params, headers=auth)
            stats.add(name, started, resp.status_code)

    started = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(concurrency)))
    stats.report(time.perf_counter() - started, concurrency)


def _day(offset_days: int) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() - offset_days * 86400))


def hr_ops_pick(departments: list[str]) -> tuple[str, str, dict]:
    roll = random.random()
    if roll < 0.35:
        days = random.randint(7, 31)
        params: dict = {"start": _day(days), "end": _day(0), "page": random.randint(1, 10), "page_size": 50}
        if departments and random.random() < 0.4:
            params["department_id"] = random.choice(departments)
        return "att-records", "/api/v1/attendance/records", params
    if roll < 0.45:
        return "att-today", "/api/v1/attendance/today", {}
    if roll < 0.60:
        return "leave-pending", "/api/v1/leave/requests", {"status": "pending", "page_size": 25}
    if roll < 0.70:
        return "leave-balances", "/api/v1/leave/balances", {}
    if roll < 0.80:
        return "leave-calendar", "/api/v1/leave/calendar", {"start": _day(0), "end": _day(-30)}
    if roll < 0.88:
        return "payroll-runs", "/api/v1/payroll/runs", {"page_size": 25}
    if roll < 0.94:
        return "payroll-periods", "/api/v1/payroll/periods", {}
    return "payslips", "/api/v1/payslips", {}


async def hr_ops(client: httpx.AsyncClient, email: str, password: str, concurrency: int, duration: float) -> None:
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    r.raise_for_status()
    auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
    departments = [d["id"] for d in (await client.get("/api/v1/org/departments", headers=auth)).json()]
    stats = Stats()
    deadline = time.perf_counter() + duration

    async def worker() -> None:
        while time.perf_counter() < deadline:
            name, path, params = hr_ops_pick(departments)
            started = time.perf_counter()
            resp = await client.get(path, params=params, headers=auth)
            stats.add(name, started, resp.status_code)

    started = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(concurrency)))
    stats.report(time.perf_counter() - started, concurrency)


async def multitenant(
    base_url: str, tenants: list[tuple[str, str]], password: str, concurrency: int, duration: float
) -> None:
    """Clients round-robin over companies; each company signs in once and gets its own token."""
    overall = Stats()
    per_tenant: dict[str, Stats] = {host: Stats() for host, _ in tenants}
    sessions: dict[str, tuple[httpx.AsyncClient, dict, list[str], list[str]]] = {}
    for host, email in tenants:
        c = httpx.AsyncClient(base_url=base_url, headers={"Host": host}, timeout=30)
        r = await c.post("/api/v1/auth/login", json={"email": email, "password": password})
        r.raise_for_status()
        auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
        departments = [d["id"] for d in (await c.get("/api/v1/org/departments", headers=auth)).json()]
        sample = (await c.get("/api/v1/employees", params={"page_size": 100}, headers=auth)).json()["items"]
        sessions[host] = (c, auth, departments, [e["id"] for e in sample])
    deadline = time.perf_counter() + duration

    def pick(departments: list[str], ids: list[str]) -> tuple[str, str, dict]:
        roll = random.random()
        if roll < 0.30:
            return "search", "/api/v1/employees", {"q": random.choice(TERMS), "sort": random.choice(SORTS)}
        if roll < 0.40 and ids:
            return "get-by-id", f"/api/v1/employees/{random.choice(ids)}", {}
        if roll < 0.45:
            return "dashboard", "/api/v1/dashboard/company", {}
        return hr_ops_pick(departments)

    async def worker(index: int) -> None:
        host = tenants[index % len(tenants)][0]
        c, auth, departments, ids = sessions[host]
        while time.perf_counter() < deadline:
            name, path, params = pick(departments, ids)
            started = time.perf_counter()
            resp = await c.get(path, params=params, headers=auth)
            overall.add(name, started, resp.status_code)
            per_tenant[host].add(name, started, resp.status_code)

    started = time.perf_counter()
    await asyncio.gather(*(worker(i) for i in range(concurrency)))
    elapsed = time.perf_counter() - started
    overall.report(elapsed, concurrency)
    print("\nper company:")
    print(f"{'host':<28}{'count':>7}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}  statuses")
    for host, st in per_tenant.items():
        values = [v for vs in st.latencies.values() for v in vs]
        if len(values) > 1:
            q = statistics.quantiles(values, n=100)
            p50 = statistics.median(values)
            print(f"{host:<28}{len(values):>7}{p50:>9.1f}{q[94]:>9.1f}{q[98]:>9.1f}  {dict(st.statuses)}")
    for c, *_ in sessions.values():
        await c.aclose()


async def auth_flow(base_url: str, host: str, email: str, password: str, concurrency: int, duration: float) -> None:
    stats = Stats()
    deadline = time.perf_counter() + duration

    async def worker() -> None:
        # Each worker has its own cookie jar, like a separate browser.
        async with httpx.AsyncClient(base_url=base_url, headers={"Host": host}, timeout=30) as c:
            while time.perf_counter() < deadline:
                started = time.perf_counter()
                r = await c.post("/api/v1/auth/login", json={"email": email, "password": password})
                stats.add("login", started, r.status_code)
                if r.status_code != 200:
                    continue
                auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
                started = time.perf_counter()
                stats.add("me", started, (await c.get("/api/v1/auth/me", headers=auth)).status_code)
                started = time.perf_counter()
                stats.add("refresh", started, (await c.post("/api/v1/auth/refresh", headers=XHR)).status_code)

    started = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(concurrency)))
    stats.report(time.perf_counter() - started, concurrency)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--host", default="acme.localhost", help="tenant hostname sent as the Host header")
    parser.add_argument(
        "--scenario",
        choices=["reads", "reports", "enterprise", "operations", "hr-ops", "multitenant", "auth"],
        default="reads",
    )
    parser.add_argument(
        "--tenants",
        default="acme.localhost=admin@acme.example.com,globex.localhost=admin@globex.example.com,"
        "loadtest.localhost=admin@loadtest.example.com",
        help="multitenant: comma-separated host=email pairs (same password)",
    )
    parser.add_argument("--email", default="admin@acme.example.com")
    parser.add_argument("--password", default="Welcome@2026")
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument("--duration", type=float, default=30)
    args = parser.parse_args()
    if args.scenario == "auth":
        asyncio.run(auth_flow(args.base_url, args.host, args.email, args.password, args.concurrency, args.duration))
    elif args.scenario == "multitenant":
        pairs = [tuple(item.split("=", 1)) for item in args.tenants.split(",") if "=" in item]
        asyncio.run(multitenant(args.base_url, pairs, args.password, args.concurrency, args.duration))  # type: ignore[arg-type]
    else:

        async def go() -> None:
            async with httpx.AsyncClient(base_url=args.base_url, headers={"Host": args.host}, timeout=30) as client:
                run = {"reports": reports, "enterprise": enterprise, "operations": operations, "hr-ops": hr_ops}.get(
                    args.scenario, reads
                )
                await run(client, args.email, args.password, args.concurrency, args.duration)

        asyncio.run(go())


if __name__ == "__main__":
    main()
