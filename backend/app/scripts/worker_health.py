"""Phase 16: worker liveness for container healthchecks.

The worker loop calls :func:`beat` at the start and end of every iteration, which touches a heartbeat
file. The healthcheck runs this module, which exits 0 only when the heartbeat is recent:

    python -m app.scripts.worker_health          # exit 0 healthy, 1 stale or missing

``WORKER_HEARTBEAT_FILE`` sets the file (default: the system temp directory). ``WORKER_HEARTBEAT_MAX_AGE``
sets the allowed age in seconds (default 900). One iteration may legitimately take minutes, for
example a large payroll calculation or the periodic pass, so the limit is generous. A hung or
deadlocked worker still turns the container "unhealthy" and lets the orchestrator restart it.
Work is claimed with SKIP LOCKED and is idempotent, so a restart never duplicates work.
"""

import os
import sys
import tempfile
import time
from pathlib import Path


def _path() -> Path:
    return Path(os.environ.get("WORKER_HEARTBEAT_FILE") or Path(tempfile.gettempdir()) / "hrms-worker-heartbeat")


def beat() -> None:
    try:
        path = _path()
        path.write_text(str(int(time.time())), encoding="ascii")
    except OSError:
        # A read-only or full temp directory must never stop the worker; the healthcheck reports it.
        pass


def age_seconds() -> float | None:
    try:
        return max(0.0, time.time() - _path().stat().st_mtime)
    except OSError:
        return None


def main() -> int:
    max_age = float(os.environ.get("WORKER_HEARTBEAT_MAX_AGE", "900"))
    age = age_seconds()
    if age is None:
        print("worker heartbeat missing", file=sys.stderr)
        return 1
    if age > max_age:
        print(f"worker heartbeat stale: {age:.0f}s > {max_age:.0f}s", file=sys.stderr)
        return 1
    print(f"worker heartbeat ok: {age:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
