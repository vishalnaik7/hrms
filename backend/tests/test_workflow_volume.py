"""Workflow volume (Phase 11, increment 10): 300 events for one company are dispatched and run to
completion, each exactly once, and the elapsed time is printed (run with -s to see it). A sanity
check of throughput on the test database, not a capacity claim."""

import time

from sqlalchemy import func, select

from app.models import Notification, WorkflowExecution
from app.services import workflow_service
from tests.test_workflows import create, notify_step

EVENTS = 300


def test_many_events_run_once_each(client, db, acme):
    from app.core.permissions import RoleCode as R  # noqa: PLC0415

    hr = str(acme.users[R.HR_ADMIN].id)
    create(
        client,
        acme,
        trigger="leave.approved",
        steps=[notify_step("user", "Leave approved", user_id=hr), {"type": "audit", "note": "Seen"}],
    )
    me = acme.employees["me"]
    for i in range(EVENTS):
        workflow_service.emit(
            db,
            tenant_id=acme.org.id,
            event_type="leave.approved",
            subject_type="leave_request",
            subject_id=f"bulk-{i}",
            employee_id=me.id,
        )
    db.commit()
    started = time.perf_counter()
    dispatched = ran = 0
    for _ in range(50):
        d = workflow_service.dispatch_events(db, limit=200)
        r = workflow_service.run_executions(db, limit=200)
        dispatched, ran = dispatched + d, ran + r
        if not d and not r:
            break
    elapsed = time.perf_counter() - started
    print(f"\n{EVENTS} events: dispatched {dispatched}, ran {ran} in {elapsed:.2f}s ({EVENTS / elapsed:.0f} runs/s)")
    assert dispatched == EVENTS
    statuses = dict(db.execute(select(WorkflowExecution.status, func.count()).group_by(WorkflowExecution.status)).all())
    assert statuses == {"succeeded": EVENTS}
    # Each run notified once (dedupe key per run and step).
    assert (
        db.scalar(select(func.count()).select_from(Notification).where(Notification.type == "workflow.notification"))
        == EVENTS
    )
