"""Interviews, feedback, offers and the onboarding handoff (Phase 10).

Interviews: rounds with a panel of company users, stored in UTC with the organiser's time zone.
No calendar provider is integrated, so ``calendar_status`` is ``no_provider`` and the app offers a
downloadable ``.ics`` file; it never claims an invitation was sent or accepted. Panelists get an
in-app notification and a reminder about 24 hours before.

Feedback: each panelist writes their own (structured ratings with evidence, strengths, concerns,
recommendation). Before submitting their own, a panelist cannot see colleagues' feedback (no
anchoring); people with ``recruitment:notes`` and the hiring manager see all submitted feedback.
Changing submitted feedback keeps the previous version.

Offers: versioned; approval by ``recruitment:approve`` (never the creator); "sent" and the
candidate's answer are recorded by a recruiter — no e-signature is claimed. Acceptance marks the
application hired. The handoff creates a pre-boarding record (Phase 8) — it does not create an
employee or a login; joining happens through pre-boarding.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.db.rows import as_dict
from app.models import (
    Application,
    Candidate,
    FeedbackRevision,
    Interview,
    InterviewFeedback,
    InterviewPanelist,
    JobRequisition,
    MembershipStatus,
    Offer,
    OfferEvent,
    TenantMembership,
    User,
)
from app.services import audit_service, notification_service, recruitment_service, workflow_service

REMINDER_BEFORE = timedelta(hours=24)


def _now() -> datetime:
    return datetime.now(UTC)


def _need(ctx: AuthContext, perm: Perm) -> None:
    if not ctx.has(perm):
        raise PermissionDeniedError("You cannot do this in recruitment")


def _is_hm(db: Session, ctx: AuthContext, a: Application) -> bool:
    r = db.get(JobRequisition, a.requisition_id)
    return r is not None and ctx.employee_id is not None and r.hiring_manager_id == ctx.employee_id


# --- Interviews -----------------------------------------------------------------------------------


def _panel(db: Session, interview_id: uuid.UUID) -> list[uuid.UUID]:
    return list(db.scalars(select(InterviewPanelist.user_id).where(InterviewPanelist.interview_id == interview_id)))


def _interview(db: Session, ctx: AuthContext, iid: uuid.UUID, *, lock: bool = False) -> tuple[Interview, Application]:
    stmt = select(Interview).where(Interview.id == iid, Interview.tenant_id == ctx.tenant_id)
    i = db.scalar(stmt.with_for_update() if lock else stmt)
    if i is None:
        raise NotFoundError("Interview not found")
    a = db.get_one(Application, i.application_id)
    if not (ctx.has(Perm.RECRUITMENT_READ) or _is_hm(db, ctx, a) or ctx.user_id in _panel(db, i.id)):
        raise NotFoundError("Interview not found")
    return i, a


def _interview_out(db: Session, i: Interview) -> dict:
    names = as_dict(db.execute(select(User.id, User.full_name).where(User.id.in_(_panel(db, i.id)))).all())
    return {
        "id": i.id,
        "application_id": i.application_id,
        "round": i.round,
        "title": i.title,
        "starts_at": i.starts_at,
        "ends_at": i.ends_at,
        "timezone": i.timezone,
        "local_start": i.starts_at.astimezone(ZoneInfo(i.timezone)).isoformat(),
        "location": i.location,
        "meeting_link": i.meeting_link,
        "status": i.status,
        "calendar_status": i.calendar_status,
        "competencies": i.competencies or [],
        "panel": [{"user_id": uid, "name": n} for uid, n in names.items()],
    }


def _check_panel(db: Session, tenant_id: uuid.UUID, users: list[uuid.UUID]) -> None:
    if not users:
        raise ValidationFailedError("Add at least one interviewer")
    active = set(
        db.scalars(
            select(TenantMembership.user_id).where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.user_id.in_(users),
                TenantMembership.status == MembershipStatus.ACTIVE,
            )
        )
    )
    if active != set(users):
        raise ValidationFailedError("Interviewers must be active users of this company", details=[{"field": "panel"}])


def _check_time(starts_at: datetime, ends_at: datetime, tz: str) -> None:
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValidationFailedError("Unknown time zone", details=[{"field": "timezone"}]) from None
    if starts_at.tzinfo is None or ends_at.tzinfo is None:
        raise ValidationFailedError("Times must include a UTC offset")
    if ends_at <= starts_at or ends_at - starts_at > timedelta(hours=12):
        raise ValidationFailedError("The interview must end after it starts (at most 12 hours)")


def schedule(db: Session, ctx: AuthContext, aid: uuid.UUID, data: dict) -> dict:
    _need(ctx, Perm.RECRUITMENT_MANAGE)
    a = recruitment_service._app(db, ctx, aid, lock=True)
    if a.status != "active":
        raise ConflictError("Interviews can only be scheduled for active applications", code="not_active")
    _check_time(data["starts_at"], data["ends_at"], data["timezone"])
    panel = list(dict.fromkeys(data.pop("panel")))
    _check_panel(db, ctx.tenant_id, panel)
    rounds = db.scalar(select(func.count()).where(Interview.application_id == a.id)) or 0
    i = Interview(
        tenant_id=ctx.tenant_id,
        application_id=a.id,
        round=rounds + 1,
        created_by=ctx.user_id,
        calendar_status="no_provider",
        **data,
    )
    db.add(i)
    db.flush()
    for uid in panel:
        db.add(InterviewPanelist(interview_id=i.id, user_id=uid, tenant_id=ctx.tenant_id))
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=panel,
        type="recruitment.interview_scheduled",
        title=f"Interview scheduled: {i.title}",
        link=f"/recruitment/interviews/{i.id}",
        dedupe_key=f"interview:{i.id}:scheduled",
    )
    audit_service.record(
        db, ctx=ctx, action="recruitment.interview_scheduled", resource_type="interview", resource_id=i.id
    )
    db.commit()
    return _interview_out(db, i)


def reschedule(db: Session, ctx: AuthContext, iid: uuid.UUID, data: dict) -> dict:
    _need(ctx, Perm.RECRUITMENT_MANAGE)
    i, _a = _interview(db, ctx, iid, lock=True)
    if i.status != "scheduled":
        raise ConflictError("Only scheduled interviews can be changed", code="not_scheduled")
    _check_time(data["starts_at"], data["ends_at"], data["timezone"])
    i.starts_at, i.ends_at, i.timezone = data["starts_at"], data["ends_at"], data["timezone"]
    i.reminder_sent_at = None
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=_panel(db, i.id),
        type="recruitment.interview_rescheduled",
        title=f"Interview moved: {i.title}",
        link=f"/recruitment/interviews/{i.id}",
        dedupe_key=f"interview:{i.id}:moved:{int(i.starts_at.timestamp())}",
    )
    audit_service.record(
        db, ctx=ctx, action="recruitment.interview_rescheduled", resource_type="interview", resource_id=i.id
    )
    db.commit()
    return _interview_out(db, i)


def set_status(db: Session, ctx: AuthContext, iid: uuid.UUID, status: str) -> dict:
    _need(ctx, Perm.RECRUITMENT_MANAGE)
    i, _a = _interview(db, ctx, iid, lock=True)
    if i.status != "scheduled":
        raise ConflictError("Only scheduled interviews can be changed", code="not_scheduled")
    i.status = status
    if status == "cancelled":
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=_panel(db, i.id),
            type="recruitment.interview_cancelled",
            title=f"Interview cancelled: {i.title}",
            link=f"/recruitment/interviews/{i.id}",
            dedupe_key=f"interview:{i.id}:cancelled",
        )
    audit_service.record(
        db, ctx=ctx, action=f"recruitment.interview_{status}", resource_type="interview", resource_id=i.id
    )
    db.commit()
    return _interview_out(db, i)


def list_interviews(db: Session, ctx: AuthContext, *, application_id: uuid.UUID | None, mine: bool) -> list[dict]:
    stmt = select(Interview).where(Interview.tenant_id == ctx.tenant_id)
    if application_id:
        recruitment_service._app(db, ctx, application_id)
        stmt = stmt.where(Interview.application_id == application_id)
    elif mine or not ctx.has(Perm.RECRUITMENT_READ):
        stmt = stmt.where(
            Interview.id.in_(select(InterviewPanelist.interview_id).where(InterviewPanelist.user_id == ctx.user_id))
        )
    rows = db.scalars(stmt.order_by(Interview.starts_at).limit(200)).all()
    return [_interview_out(db, i) for i in rows]


def get_interview(db: Session, ctx: AuthContext, iid: uuid.UUID) -> dict:
    i, _a = _interview(db, ctx, iid)
    return _interview_out(db, i)


def ics(db: Session, ctx: AuthContext, iid: uuid.UUID) -> str:
    """An iCalendar file to add the interview manually (no provider sends anything)."""
    i, _a = _interview(db, ctx, iid)

    def fmt(dt: datetime) -> str:
        return dt.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

    def esc(text: str) -> str:
        return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ConnectHiveCRM//Recruitment//EN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{i.id}@connecthivecrm",
        f"DTSTAMP:{fmt(_now())}",
        f"DTSTART:{fmt(i.starts_at)}",
        f"DTEND:{fmt(i.ends_at)}",
        f"SUMMARY:{esc(i.title)}",
    ]
    if i.location:
        lines.append(f"LOCATION:{esc(i.location)}")
    if i.meeting_link:
        lines.append(f"URL:{esc(i.meeting_link)}")
    lines += ["STATUS:CANCELLED" if i.status == "cancelled" else "STATUS:CONFIRMED", "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(lines) + "\r\n"


def send_reminders(db: Session, *, now: datetime | None = None) -> int:
    """Worker (system scope): one in-app reminder per interview about 24 hours ahead."""
    now = now or _now()
    rows = db.scalars(
        select(Interview)
        .where(
            Interview.status == "scheduled",
            Interview.reminder_sent_at.is_(None),
            Interview.starts_at > now,
            Interview.starts_at <= now + REMINDER_BEFORE,
        )
        .with_for_update(skip_locked=True)
    ).all()
    for i in rows:
        notification_service.notify(
            db,
            tenant_id=i.tenant_id,
            user_ids=_panel(db, i.id),
            type="recruitment.interview_reminder",
            title=f"Interview tomorrow or soon: {i.title}",
            link=f"/recruitment/interviews/{i.id}",
            dedupe_key=f"interview:{i.id}:reminder:{int(i.starts_at.timestamp())}",
        )
        i.reminder_sent_at = now
    db.commit()
    return len(rows)


# --- Feedback -------------------------------------------------------------------------------------


def _fb_out(f: InterviewFeedback) -> dict:
    return {
        "id": f.id,
        "interview_id": f.interview_id,
        "interviewer_id": f.interviewer_id,
        "ratings": f.ratings or [],
        "strengths": f.strengths,
        "concerns": f.concerns,
        "recommendation": f.recommendation,
        "status": f.status,
        "submitted_at": f.submitted_at,
        "revision": f.revision,
    }


def save_feedback(db: Session, ctx: AuthContext, iid: uuid.UUID, data: dict, *, submit: bool) -> dict:
    i, _a = _interview(db, ctx, iid)
    if ctx.user_id not in _panel(db, i.id):
        raise PermissionDeniedError("Only the interview panel writes feedback")
    if i.status == "cancelled":
        raise ConflictError("The interview was cancelled", code="cancelled")
    allowed = set(i.competencies or [])
    for r in data["ratings"]:
        if allowed and r["criterion"] not in allowed:
            raise ValidationFailedError(f"Unknown criterion: {r['criterion']}")
    f = db.scalar(
        select(InterviewFeedback)
        .where(InterviewFeedback.interview_id == i.id, InterviewFeedback.interviewer_id == ctx.user_id)
        .with_for_update()
    )
    if f is None:
        f = InterviewFeedback(tenant_id=ctx.tenant_id, interview_id=i.id, interviewer_id=ctx.user_id)
        db.add(f)
    elif f.status == "submitted":
        db.add(
            FeedbackRevision(
                tenant_id=ctx.tenant_id,
                feedback_id=f.id,
                revision=f.revision,
                snapshot=jsonable_encoder({k: v for k, v in _fb_out(f).items() if k != "id"}),
                changed_by=ctx.user_id,
            )
        )
        f.revision += 1
    f.ratings, f.strengths, f.concerns, f.recommendation = (
        data["ratings"],
        data.get("strengths"),
        data.get("concerns"),
        data["recommendation"],
    )
    first_submit = submit and f.status != "submitted"
    if submit or f.status == "submitted":
        if submit and not f.ratings:
            raise ValidationFailedError("Rate at least one criterion before submitting")
        f.status, f.submitted_at = "submitted", _now()
    db.flush()
    if first_submit:
        req = db.get(JobRequisition, _a.requisition_id)
        # Only the recommendation travels to workflows; ratings and notes never do.
        workflow_service.publish_event(
            db,
            tenant_id=ctx.tenant_id,
            event_type="recruitment.feedback_submitted",
            subject_type="interview_feedback",
            subject_id=f.id,
            employee_id=None,
            payload={"department_id": req.department_id if req else None, "recommendation": f.recommendation},
            actor_user_id=ctx.user_id,
        )
    audit_service.record(
        db,
        ctx=ctx,
        action="recruitment.feedback_saved",
        resource_type="interview",
        resource_id=i.id,
        metadata={"status": f.status, "revision": f.revision},
    )
    db.commit()
    return _fb_out(f)


def list_feedback(db: Session, ctx: AuthContext, iid: uuid.UUID) -> list[dict]:
    i, a = _interview(db, ctx, iid)
    rows = list(db.scalars(select(InterviewFeedback).where(InterviewFeedback.interview_id == i.id)))
    privileged = ctx.has(Perm.RECRUITMENT_NOTES) or _is_hm(db, ctx, a)
    if privileged:
        return [_fb_out(f) for f in rows if f.status == "submitted" or f.interviewer_id == ctx.user_id]
    mine = next((f for f in rows if f.interviewer_id == ctx.user_id), None)
    if mine is None or mine.status != "submitted":
        return [_fb_out(mine)] if mine else []  # others stay hidden until one's own is submitted
    return [_fb_out(f) for f in rows if f.status == "submitted"]


def feedback_revisions(db: Session, ctx: AuthContext, feedback_id: uuid.UUID) -> list[dict]:
    _need(ctx, Perm.RECRUITMENT_NOTES)
    f = db.scalar(
        select(InterviewFeedback).where(
            InterviewFeedback.id == feedback_id, InterviewFeedback.tenant_id == ctx.tenant_id
        )
    )
    if f is None:
        raise NotFoundError("Feedback not found")
    rows = db.scalars(
        select(FeedbackRevision).where(FeedbackRevision.feedback_id == f.id).order_by(FeedbackRevision.revision)
    ).all()
    return [
        {"revision": r.revision, "snapshot": r.snapshot, "changed_by": r.changed_by, "at": r.created_at} for r in rows
    ]


# --- Offers ---------------------------------------------------------------------------------------


def _offer(db: Session, ctx: AuthContext, oid: uuid.UUID, *, lock: bool = False) -> tuple[Offer, Application]:
    stmt = select(Offer).where(Offer.id == oid, Offer.tenant_id == ctx.tenant_id)
    o = db.scalar(stmt.with_for_update() if lock else stmt)
    if o is None:
        raise NotFoundError("Offer not found")
    a = db.get_one(Application, o.application_id)
    if not (ctx.has(Perm.RECRUITMENT_READ) or _is_hm(db, ctx, a)):
        raise NotFoundError("Offer not found")
    return o, a


def _offer_out(ctx: AuthContext, o: Offer) -> dict:
    salary = ctx.has(Perm.RECRUITMENT_SALARY)
    return {
        "id": o.id,
        "application_id": o.application_id,
        "version": o.version,
        "job_title": o.job_title,
        "salary_amount": o.salary_amount if salary else None,
        "salary_currency": o.salary_currency if salary else None,
        "salary_visible": salary,
        "start_date": o.start_date,
        "expires_on": o.expires_on,
        "terms": o.terms,
        "status": o.status,
        "approved_at": o.approved_at,
        "sent_at": o.sent_at,
        "responded_at": o.responded_at,
        "response_note": o.response_note,
        "preboarding_record_id": o.preboarding_record_id,
        "esignature": "not_used",
    }


def _event(db: Session, ctx: AuthContext | None, o: Offer, to: str, comment: str | None = None) -> None:
    db.add(
        OfferEvent(
            tenant_id=o.tenant_id,
            offer_id=o.id,
            from_status=o.status,
            to_status=to,
            actor_id=ctx.user_id if ctx else None,
            comment=comment,
        )
    )
    o.status = to


def create_offer(db: Session, ctx: AuthContext, aid: uuid.UUID, data: dict) -> dict:
    _need(ctx, Perm.RECRUITMENT_MANAGE)
    if (data.get("salary_amount") is not None or data.get("salary_currency")) and not ctx.has(Perm.RECRUITMENT_SALARY):
        raise PermissionDeniedError("You cannot set offer amounts")
    a = recruitment_service._app(db, ctx, aid, lock=True)
    if a.status != "active":
        raise ConflictError("Offers can only be made on active applications", code="not_active")
    open_offer = db.scalar(
        select(Offer).where(
            Offer.application_id == a.id, Offer.status.in_(("draft", "pending_approval", "approved", "sent"))
        )
    )
    if open_offer is not None:
        _event(db, ctx, open_offer, "superseded", "Replaced by a new version")
    version = (db.scalar(select(func.max(Offer.version)).where(Offer.application_id == a.id)) or 0) + 1
    o = Offer(
        tenant_id=ctx.tenant_id, application_id=a.id, version=version, created_by=ctx.user_id, status="draft", **data
    )
    db.add(o)
    db.flush()
    db.add(
        OfferEvent(tenant_id=ctx.tenant_id, offer_id=o.id, from_status=None, to_status="draft", actor_id=ctx.user_id)
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="recruitment.offer_created",
        resource_type="offer",
        resource_id=o.id,
        metadata={"version": version},
    )
    db.commit()
    return _offer_out(ctx, o)


OFFER_ACTIONS: dict[str, tuple[tuple[str, ...], str, Perm]] = {
    "submit": (("draft", "rejected"), "pending_approval", Perm.RECRUITMENT_MANAGE),
    "approve": (("pending_approval",), "approved", Perm.RECRUITMENT_APPROVE),
    "reject": (("pending_approval",), "rejected", Perm.RECRUITMENT_APPROVE),
    "mark-sent": (("approved",), "sent", Perm.RECRUITMENT_MANAGE),
    "withdraw": (("draft", "pending_approval", "approved", "sent"), "withdrawn", Perm.RECRUITMENT_MANAGE),
}


def offer_action(db: Session, ctx: AuthContext, oid: uuid.UUID, action: str, comment: str | None) -> dict:
    sources, target, perm = OFFER_ACTIONS[action]
    _need(ctx, perm)
    o, _a = _offer(db, ctx, oid, lock=True)
    if o.status not in sources:
        raise ConflictError(f"A {o.status.replace('_', ' ')} offer cannot do this", code="invalid_transition")
    if action in ("approve", "reject") and o.created_by == ctx.user_id:
        raise PermissionDeniedError("You cannot approve an offer you created", code="self_approval")
    if action in ("reject", "withdraw") and not (comment and comment.strip()):
        raise ValidationFailedError("Give a reason")
    if action == "mark-sent" and o.expires_on and o.expires_on < _now().date():
        raise ConflictError("The offer has already expired; make a new version", code="expired")
    _event(db, ctx, o, target, comment)
    if action == "approve":
        o.approved_by, o.approved_at = ctx.user_id, _now()
    if action == "mark-sent":
        o.sent_at = _now()
    audit_service.record(
        db, ctx=ctx, action=f"recruitment.offer_{action.replace('-', '_')}", resource_type="offer", resource_id=o.id
    )
    db.commit()
    return _offer_out(ctx, o)


def record_response(
    db: Session, ctx: AuthContext, oid: uuid.UUID, accepted: bool, note: str | None, responded_on: date | None
) -> dict:
    """The recruiter records what the candidate answered (e.g. by e-mail or a signed letter
    outside the system). Acceptance marks the application hired."""
    _need(ctx, Perm.RECRUITMENT_MANAGE)
    o, a = _offer(db, ctx, oid, lock=True)
    if o.status != "sent":
        raise ConflictError("Only a sent offer can be answered", code="invalid_transition")
    if accepted and o.expires_on and (responded_on or _now().date()) > o.expires_on:
        raise ConflictError("The answer came after the offer expired", code="expired")
    _event(db, ctx, o, "accepted" if accepted else "declined", note)
    o.responded_at, o.response_note = _now(), note
    if accepted:
        a = db.scalar(select(Application).where(Application.id == a.id).with_for_update()) or a
        if a.status == "active":
            recruitment_service.mark_hired(db, ctx, a)
        req = db.get(JobRequisition, a.requisition_id)
        workflow_service.publish_event(
            db,
            tenant_id=ctx.tenant_id,
            event_type="recruitment.offer_accepted",
            subject_type="offer",
            subject_id=o.id,
            employee_id=None,
            payload={"department_id": req.department_id if req else None},
            actor_user_id=ctx.user_id,
        )
    audit_service.record(
        db,
        ctx=ctx,
        action=f"recruitment.offer_{'accepted' if accepted else 'declined'}",
        resource_type="offer",
        resource_id=o.id,
    )
    db.commit()
    return _offer_out(ctx, o)


def list_offers(db: Session, ctx: AuthContext, aid: uuid.UUID) -> list[dict]:
    recruitment_service._app(db, ctx, aid)
    rows = db.scalars(select(Offer).where(Offer.application_id == aid).order_by(Offer.version)).all()
    return [_offer_out(ctx, o) for o in rows]


def offer_history(db: Session, ctx: AuthContext, oid: uuid.UUID) -> list[dict]:
    _offer(db, ctx, oid)
    rows = db.scalars(select(OfferEvent).where(OfferEvent.offer_id == oid).order_by(OfferEvent.created_at)).all()
    return [
        {
            "from_status": e.from_status,
            "to_status": e.to_status,
            "actor_id": e.actor_id,
            "comment": e.comment,
            "at": e.created_at,
        }
        for e in rows
    ]


def expire_offers(db: Session, *, today: date | None = None) -> int:
    """Worker: sent offers past their expiry date become expired."""
    today = today or _now().date()
    rows = db.scalars(
        select(Offer)
        .where(Offer.status == "sent", Offer.expires_on.is_not(None), Offer.expires_on < today)
        .with_for_update(skip_locked=True)
    ).all()
    for o in rows:
        _event(db, None, o, "expired", "Expiry date passed")
    db.commit()
    return len(rows)


def handoff(db: Session, ctx: AuthContext, oid: uuid.UUID, data: dict) -> dict:
    """Create the pre-boarding record for an accepted offer (once). Needs ``preboarding:manage``.
    The employee and their login are created only when HR completes joining in pre-boarding."""
    from app.schemas.preboarding import RecordCreate
    from app.services import preboarding_service

    _need(ctx, Perm.RECRUITMENT_MANAGE)
    _need(ctx, Perm.PREBOARDING_MANAGE)
    o, a = _offer(db, ctx, oid, lock=True)
    if o.status != "accepted":
        raise ConflictError("Only an accepted offer can be handed over", code="not_accepted")
    if o.preboarding_record_id is not None:
        raise ConflictError("This offer was already handed over to pre-boarding", code="already_handed_over")
    c = db.get_one(Candidate, a.candidate_id)
    r = db.get_one(JobRequisition, a.requisition_id)
    email = data.get("personal_email") or c.email
    if not email:
        raise ValidationFailedError(
            "The candidate has no e-mail address; enter one", details=[{"field": "personal_email"}]
        )
    payload: dict[str, Any] = {
        "first_name": data.get("first_name") or c.first_name,
        "last_name": data.get("last_name") or c.last_name or c.first_name,
        "personal_email": email,
        "phone": c.phone,
        "department_id": data.get("department_id") or r.department_id,
        "manager_employee_id": data.get("manager_employee_id") or r.hiring_manager_id,
        "employment_type": r.employment_type
        if r.employment_type in ("full_time", "part_time", "contract", "intern")
        else "full_time",
        "planned_joining_date": data.get("planned_joining_date") or o.start_date,
    }
    if payload["planned_joining_date"] is None:
        raise ValidationFailedError("Enter the joining date", details=[{"field": "planned_joining_date"}])
    record = preboarding_service.create_record(
        db, ctx, RecordCreate(**{k: v for k, v in payload.items() if v is not None})
    )
    o = db.get_one(Offer, oid)
    o.preboarding_record_id = record.id
    audit_service.record(
        db,
        ctx=ctx,
        action="recruitment.handed_over",
        resource_type="offer",
        resource_id=o.id,
        metadata={"preboarding_record_id": str(record.id)},
    )
    db.commit()
    return _offer_out(ctx, o)
