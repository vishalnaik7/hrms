"""Phase 16: sample container CPU / memory and PostgreSQL connections during a load test.

    python scripts/sample_resources.py --duration 40 --interval 3 \\
        --containers connecthive-hrms-backend-1,connecthive-hrms-db-1,connecthive-hrms-worker-1

Uses ``docker stats --no-stream`` and ``psql`` inside the database container, so it needs the
Docker CLI. Prints peak and mean CPU % (100 % = one core) and memory per container, plus peak and
mean database connections (all states, and active ones). Run it next to scripts/loadtest.py and
start both together.
"""

import argparse
import json
import statistics
import subprocess
import time


def _mem_mib(text: str) -> float:
    value = text.split("/")[0].strip()
    units = {"KiB": 1 / 1024, "MiB": 1, "GiB": 1024, "B": 1 / 1024 / 1024, "kB": 1 / 1024, "MB": 1, "GB": 1024}
    for unit in sorted(units, key=len, reverse=True):
        if value.endswith(unit):
            return float(value[: -len(unit)]) * units[unit]
    return 0.0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--containers", required=True)
    parser.add_argument("--db-container", default="connecthive-hrms-db-1")
    parser.add_argument("--duration", type=float, default=40)
    parser.add_argument("--interval", type=float, default=3)
    args = parser.parse_args()
    names = [c.strip() for c in args.containers.split(",") if c.strip()]
    cpu: dict[str, list[float]] = {n: [] for n in names}
    mem: dict[str, list[float]] = {n: [] for n in names}
    conns: list[int] = []
    active: list[int] = []
    deadline = time.time() + args.duration
    while time.time() < deadline:
        out = subprocess.run(  # noqa: S603 - fixed docker CLI arguments
            ["docker", "stats", "--no-stream", "--format", "{{json .}}", *names],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        for line in out.splitlines():
            row = json.loads(line)
            name = row.get("Name")
            if name in cpu:
                cpu[name].append(float(row["CPUPerc"].rstrip("%") or 0))
                mem[name].append(_mem_mib(row["MemUsage"]))
        q = subprocess.run(  # noqa: S603 - fixed docker CLI arguments
            [  # noqa: S607
                "docker",
                "exec",
                args.db_container,
                "psql",
                "-U",
                "hrms",
                "-d",
                "hrms",
                "-XAtc",
                "SELECT count(*), count(*) FILTER (WHERE state = 'active') FROM pg_stat_activity "
                "WHERE datname = 'hrms'",
            ],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        if "|" in q:
            total, act = q.split("|")
            conns.append(int(total))
            active.append(int(act))
        time.sleep(args.interval)
    print(f"{'container':<34}{'cpu max %':>10}{'cpu avg %':>10}{'mem max MiB':>13}{'samples':>9}")
    for n in names:
        if cpu[n]:
            print(f"{n:<34}{max(cpu[n]):>10.0f}{statistics.mean(cpu[n]):>10.0f}{max(mem[n]):>13.0f}{len(cpu[n]):>9}")
    if conns:
        print(
            f"db connections: max {max(conns)}, mean {statistics.mean(conns):.0f}; "
            f"active max {max(active)}, mean {statistics.mean(active):.1f}"
        )


if __name__ == "__main__":
    main()
