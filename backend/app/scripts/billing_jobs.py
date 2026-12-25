"""Run time-based billing work (trials, renewals, dunning, scheduled changes).

    python -m app.scripts.billing_jobs              # one pass
    python -m app.scripts.billing_jobs --loop 300   # every 5 minutes (docker compose worker)

Safe to run from several places at once: an advisory lock lets only one pass run.
"""

import argparse
import json
import logging
import time
from dataclasses import asdict

from app.billing.jobs import run_due
from app.core.logging import configure_logging
from app.db import rls

log = logging.getLogger("billing_jobs")


def run_once() -> dict:
    with rls.system_session("billing_jobs") as db:
        return asdict(run_due(db))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--loop", type=int, default=0, help="repeat every N seconds (0 = run once)")
    args = parser.parse_args()
    configure_logging("INFO")
    while True:
        report = run_once()
        log.info("billing pass finished", extra={"report": json.dumps(report, default=str)})
        print(json.dumps(report, default=str))
        if not args.loop:
            return
        time.sleep(args.loop)


if __name__ == "__main__":
    main()
