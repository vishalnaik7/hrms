"""Background worker: bulk user imports, payroll calculation, report generation, invitation
expiry, task and rule reminders, attendance finalisation, leave accrual, retention clean-up and
billing jobs, workflow events and runs, malware scans of pending files.

    python -m app.scripts.worker                  # run forever (docker compose "worker")
    python -m app.scripts.worker --once           # one pass of everything, then exit

Imports are polled every ``--poll`` seconds (default 5) so a confirmed import starts
quickly; periodic work (billing pass, invitation expiry, recovery of imports left
"processing" by a crashed worker) runs every ``--periodic`` seconds (default 300).
Several workers can run at once: imports are claimed with SKIP LOCKED and the billing
pass takes an advisory lock.
"""

import argparse
import json
import logging
import signal
import threading
import time
from dataclasses import asdict

from app.billing.jobs import run_due
from app.core.logging import configure_logging
from app.db import rls
from app.scripts.worker_health import beat
from app.services import (
    arrears_service,
    ats_service,
    attendance_service,
    audit_integrity_service,
    biometric_service,
    checklist_service,
    comp_off_service,
    digest_service,
    domain_service,
    encryption_rotation_service,
    file_service,
    grievance_service,
    helpdesk_service,
    hiring_service,
    import_service,
    integration_service,
    invitation_service,
    knowledge_service,
    leave_service,
    notification_service,
    one_on_one_service,
    ops_service,
    org_admin_service,
    payroll_service,
    preboarding_service,
    project_service,
    push_service,
    recruitment_service,
    reminder_service,
    report_library_service,
    screening_service,
    sso_service,
    survey_service,
    verification_service,
    workflow_service,
)

log = logging.getLogger("worker")


@ops_service.tracked("periodic")
def periodic() -> dict:
    with rls.system_session("worker") as db:
        report: dict = {"billing": asdict(run_due(db))}
    with rls.system_session("worker") as db:
        report["invitations_expired"] = invitation_service.expire_invitations(db)
        report["task_reminders"] = checklist_service.send_due_reminders(db)
        report["imports_recovered"] = import_service.recover_stuck(db)
    with rls.system_session("worker") as db:
        # Once per tenant and company-local day (later passes return 0).
        report["attendance_days_finalized"] = attendance_service.finalize_yesterday_all(db)
        report["leave_ledger_rows"] = leave_service.run_jobs(db)
    with rls.system_session("worker") as db:
        # Strength plan (Phase 7): reminder rules, scheduled reports, retention.
        report["rule_reminders"] = reminder_service.run(db)
        report["reports_scheduled"] = report_library_service.schedule_due(db)
        report["report_files_expired"] = report_library_service.expire_files(db)
        report["survey_responses_purged"] = survey_service.purge_expired(db)
        report["attendance_verification_erased"] = verification_service.apply_retention(db)
        report["sso_states_purged"] = sso_service.purge_states(db)
    with rls.system_session("worker") as db:
        # Growth plan (Phase 8): date-based workflow events, approval expiry, pre-boarding reminders.
        report["workflow_events_raised"] = workflow_service.raise_scheduled_events(db)
        report["workflow_approvals_expired"] = workflow_service.expire_approvals(db)
        # Phase 14: one reminder per pending workflow approval due within a day.
        report["workflow_approval_reminders"] = workflow_service.send_approval_reminders(db)
        report["preboarding_reminders"] = preboarding_service.run_reminders(db)
    with rls.system_session("worker") as db:
        # Phase 9: daily/weekly e-mail summaries (once per person and period).
        report["notification_digests"] = digest_service.send_due(db)
    with rls.system_session("worker") as db:
        report["notification_emails"] = notification_service.send_pending_emails(db)
    with rls.system_session("worker") as db:
        report["notification_pushes"] = push_service.send_pending(db)
    with rls.system_session("worker") as db:
        report["custom_domains"] = domain_service.run_checks(db)
    with rls.system_session("worker") as db:
        # Phase 10: candidate data retention (only companies that set a period).
        report["candidates_anonymized"] = recruitment_service.apply_retention(db)
        report["interview_reminders"] = hiring_service.send_reminders(db)
        report["offers_expired"] = hiring_service.expire_offers(db)
        report["task_notices"] = project_service.send_due_notices(db)
        # Phase 18: one reminder per 1:1 meeting within a day.
        report["one_on_one_reminders"] = one_on_one_service.send_reminders(db)
        # Phase 18: overdue grievance cases are escalated once per level.
        report["grievances_escalated"] = grievance_service.escalate_overdue(db)
    with rls.system_session("worker: audit integrity") as db:
        # Phase 15: seal audit rows older than an hour, then apply companies' retention periods.
        report["audit_seals"] = audit_integrity_service.seal_all(db)
        report["audit_rows_purged"] = audit_integrity_service.apply_retention(db)
    with rls.system_session("worker") as db:
        report["ops_purged"] = ops_service.purge_old(db)
    with rls.system_session("worker: org changes") as db:
        # Phase 17: dated transfers whose effective date has come (re-validated; failures recorded).
        report["org_changes"] = org_admin_service.apply_due(db)
    with rls.system_session("worker: comp-off expiry") as db:
        # Phase 19: comp-off credits past their validity (FIFO against usage; idempotent).
        report["comp_off_days_expired"] = comp_off_service.run_expiry(db)
    with rls.system_session("worker: helpdesk") as db:
        # Phase 19: one notice per ticket past its target; resolved tickets close after 7 days.
        report["helpdesk_breaches_notified"] = helpdesk_service.notify_breaches(db)
        report["helpdesk_tickets_closed"] = helpdesk_service.auto_close(db)
    ops_service.flush()
    return report


@ops_service.tracked("imports")
def imports() -> int:
    with rls.system_session("worker") as db:
        return import_service.process_pending(db)


@ops_service.tracked("payroll_runs")
def payroll_runs() -> int:
    with rls.system_session("worker") as db:
        return payroll_service.process_pending_runs(db)


@ops_service.tracked("arrear_batches")
def arrear_batches() -> int:
    with rls.system_session("worker") as db:
        return arrears_service.process_batches(db)


@ops_service.tracked("report_runs")
def report_runs() -> int:
    with rls.system_session("worker") as db:
        return report_library_service.process_runs(db)


@ops_service.tracked("resume_parsing")
def resume_parsing() -> dict[str, int]:
    with rls.system_session("worker") as db:
        report = screening_service.parse_pending(db)
    with rls.system_session("worker") as db:
        report.update({f"knowledge_{k}": v for k, v in knowledge_service.process_pending(db).items()})
    return report


@ops_service.tracked("file_scans")
def file_scans() -> dict[str, int]:
    with rls.system_session("worker: malware scans") as db:
        return file_service.scan_pending(db)


@ops_service.tracked("workflows")
def workflows() -> tuple[int, int]:
    with rls.system_session("worker") as db:
        created = workflow_service.dispatch_events(db)
        return created, workflow_service.run_executions(db)


@ops_service.tracked("integrations")
def integrations() -> dict[str, int]:
    with rls.system_session("worker: integrations") as db:
        return integration_service.deliver_pending(db)


@ops_service.tracked("biometric_events")
def biometric_events() -> dict[str, int]:
    with rls.system_session("worker: biometric") as db:
        return biometric_service.process_pending(db)


@ops_service.tracked("encryption_rotation")
def encryption_rotation() -> int:
    """Phase 20: batches of an open key rotation (a few seconds per pass; resumes after restarts)."""
    with rls.system_session("worker: encryption rotation") as db:
        return encryption_rotation_service.process_pending(db, time_budget=10.0)


@ops_service.tracked("ats_inbound_events")
def ats_events() -> dict[str, int]:
    with rls.system_session("worker: ats inbound") as db:
        return ats_service.process_pending(db)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--once", action="store_true", help="run one pass of everything and exit")
    parser.add_argument("--poll", type=int, default=5, help="seconds between import polls")
    parser.add_argument("--periodic", type=int, default=300, help="seconds between periodic passes")
    args = parser.parse_args()
    configure_logging("INFO")
    # Graceful shutdown (Phase 9): SIGTERM/SIGINT (container stop, deploy, scale-down) lets the
    # current pass finish and then exits; the wait between polls is interruptible.
    stopping = threading.Event()

    def _stop(signum: int, _frame: object) -> None:
        log.info("shutdown requested; finishing the current pass", extra={"signal": signum})
        stopping.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    next_periodic = 0.0
    while not stopping.is_set():
        # Phase 16: liveness for the container healthcheck (python -m app.scripts.worker_health).
        beat()
        now = time.monotonic()
        if now >= next_periodic:
            try:
                report = periodic()
                log.info("periodic pass finished", extra={"report": json.dumps(report, default=str)})
            except Exception:
                log.exception("periodic pass failed")
            next_periodic = now + args.periodic
        try:
            processed = imports()
            if processed:
                log.info("imports processed", extra={"count": processed})
        except Exception:
            log.exception("import processing failed")
        try:
            runs = payroll_runs()
            if runs:
                log.info("payroll runs calculated", extra={"count": runs})
        except Exception:
            log.exception("payroll processing failed")
        try:
            arrears = arrear_batches()
            if arrears:
                log.info("arrears calculated", extra={"count": arrears})
        except Exception:
            log.exception("arrears batch processing failed")
        try:
            generated = report_runs()
            if generated:
                log.info("reports generated", extra={"count": generated})
        except Exception:
            log.exception("report generation failed")
        try:
            parsed = resume_parsing()
            if any(parsed.values()):
                log.info("resumes parsed", extra={"report": json.dumps(parsed)})
        except Exception:
            log.exception("resume parsing failed")
        try:
            scanned = file_scans()
            if any(scanned.values()):
                log.info("file scans", extra={"report": json.dumps(scanned)})
        except Exception:
            log.exception("file scanning failed")
        try:
            created, ran = workflows()
            if created or ran:
                log.info("workflow runs", extra={"events_dispatched": created, "runs_executed": ran})
        except Exception:
            log.exception("workflow processing failed")
        try:
            delivered = integrations()
            if any(delivered.values()):
                log.info("integration deliveries", extra={"report": json.dumps(delivered)})
        except Exception:
            log.exception("integration delivery failed")
        try:
            punches = biometric_events()
            if any(punches.values()):
                log.info("biometric events", extra={"report": json.dumps(punches)})
        except Exception:
            log.exception("biometric event processing failed")
        try:
            imported = ats_events()
            if any(imported.values()):
                log.info("ats inbound events", extra={"report": json.dumps(imported)})
        except Exception:
            log.exception("ats inbound processing failed")
        try:
            batches = encryption_rotation()
            if batches:
                log.info("encryption rotation batches", extra={"count": batches})
        except Exception:
            log.exception("encryption rotation failed")
        beat()
        if args.once:
            return
        stopping.wait(args.poll)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
