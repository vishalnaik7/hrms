"""Recruitment API (Phase 10, feature ``recruitment.candidate_management``). Access rules live in
``app.services.recruitment_service``."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, EmailStr, Field, field_validator

from app.api.deps import DB, Auth, require_feature
from app.billing.features import RECRUITMENT
from app.core.http import file_response
from app.services import hiring_service, recruitment_analytics_service, report_exports, screening_service
from app.services import recruitment_service as svc

router = APIRouter(prefix="/recruitment", tags=["recruitment"], dependencies=[Depends(require_feature(RECRUITMENT))])
Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]


class Paged(BaseModel):
    items: list[Any]
    total: int
    page: int
    page_size: int


# --- Settings / stages ---------------------------------------------------------------------


class SettingsIn(BaseModel):
    match_on_email: bool = True
    match_on_phone: bool = True
    retention_days: int | None = Field(default=None, ge=30, le=3650)


class StageIn(BaseModel):
    key: str = Field(min_length=2, max_length=40, pattern=r"^[a-z0-9_]+$")
    label: str = Field(min_length=2, max_length=80)
    kind: Literal["active", "hired", "rejected", "withdrawn"] = "active"
    active: bool = True


class StagesIn(BaseModel):
    items: list[StageIn] = Field(min_length=4, max_length=20)


@router.get("/settings", response_model=SettingsIn)
def get_settings_(db: DB, ctx: Auth):
    return svc.settings_out(db, ctx)


@router.put("/settings", response_model=SettingsIn)
def put_settings(body: SettingsIn, db: DB, ctx: Auth):
    return svc.save_settings(db, ctx, body.model_dump())


@router.get("/stages")
def stages(db: DB, ctx: Auth) -> list[dict]:
    return svc.list_stages(db, ctx)


@router.put("/stages")
def save_stages(body: StagesIn, db: DB, ctx: Auth) -> list[dict]:
    return svc.save_stages(db, ctx, [s.model_dump() for s in body.items])


# --- Requisitions --------------------------------------------------------------------------


class RequisitionIn(BaseModel):
    title: str = Field(min_length=3, max_length=150)
    description: str = Field(default="", max_length=20000)
    department_id: uuid.UUID | None = None
    hiring_manager_id: uuid.UUID | None = None
    employment_type: Literal["full_time", "part_time", "contract", "intern"] = "full_time"
    workplace: Literal["onsite", "hybrid", "remote"] = "onsite"
    location: str | None = Field(default=None, max_length=120)
    skills: list[str] = Field(default_factory=list, max_length=50)
    min_experience_years: Decimal | None = Field(default=None, ge=0, le=60)
    vacancies: int = Field(default=1, ge=1, le=999)
    salary_min: Decimal | None = Field(default=None, ge=0)
    salary_max: Decimal | None = Field(default=None, ge=0)
    salary_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    salary_public: bool = False
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    deadline: date | None = None

    @field_validator("skills")
    @classmethod
    def _skills(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for s in v:
            s = s.strip()
            if not s or len(s) > 60:
                raise ValueError("Skills are 1–60 characters")
            if s.lower() not in [x.lower() for x in out]:
                out.append(s)
        return out


class RequisitionPatch(RequisitionIn):
    title: str | None = Field(default=None, min_length=3, max_length=150)  # type: ignore[assignment]


class ActionIn(BaseModel):
    comment: str | None = Field(default=None, max_length=500)


@router.get("/analytics")
def analytics(
    db: DB,
    ctx: Auth,
    date_from: Annotated[date, Query(alias="from")],
    date_to: Annotated[date, Query(alias="to")],
    requisition_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    format: Literal["csv", "xlsx", "pdf"] | None = None,
):
    """Phase 18: funnel, sources, time to hire / fill, offers, interviews and requisition ageing,
    from recorded data only (``recruitment:read``; hiring managers see their requisitions)."""
    if format is None:
        return recruitment_analytics_service.analytics(
            db, ctx, date_from=date_from, date_to=date_to, requisition_id=requisition_id, department_id=department_id
        )
    cols, rows = recruitment_analytics_service.export_rows(
        db, ctx, date_from=date_from, date_to=date_to, requisition_id=requisition_id, department_id=department_id
    )
    data, _ = report_exports.write(format, "Recruitment analytics", cols, rows, 5000)
    return file_response(data, report_exports.CONTENT_TYPES[format], f"recruitment-analytics.{format}")


@router.get("/requisitions", response_model=Paged)
def list_requisitions(
    db: DB,
    ctx: Auth,
    status: str | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: Page = 1,
    page_size: PageSize = 25,
):
    return svc.list_requisitions(db, ctx, status=status, q=q, page=page, page_size=page_size)


@router.post("/requisitions", status_code=201)
def create_requisition(body: RequisitionIn, db: DB, ctx: Auth) -> dict:
    return svc.create_requisition(db, ctx, body.model_dump())


@router.get("/requisitions/{rid}")
def get_requisition(rid: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.get_requisition(db, ctx, rid)


@router.patch("/requisitions/{rid}")
def update_requisition(rid: uuid.UUID, body: RequisitionPatch, db: DB, ctx: Auth) -> dict:
    return svc.update_requisition(db, ctx, rid, body.model_dump(exclude_unset=True))


@router.get("/requisitions/{rid}/history")
def requisition_history(rid: uuid.UUID, db: DB, ctx: Auth) -> list[dict]:
    return svc.requisition_history(db, ctx, rid)


@router.get("/requisitions/{rid}/pipeline")
def pipeline(rid: uuid.UUID, db: DB, ctx: Auth) -> list[dict]:
    return svc.pipeline(db, ctx, rid)


@router.post("/requisitions/{rid}/{action}")
def requisition_action(
    rid: uuid.UUID,
    action: Literal["submit", "approve", "reject", "publish", "pause", "close", "archive"],
    body: ActionIn,
    db: DB,
    ctx: Auth,
) -> dict:
    return svc.transition(db, ctx, rid, action, body.comment)


# --- Candidates ----------------------------------------------------------------------------


class EducationIn(BaseModel):
    institution: str = Field(max_length=200)
    qualification: str | None = Field(default=None, max_length=200)
    year: int | None = Field(default=None, ge=1950, le=2100)


class WorkIn(BaseModel):
    employer: str = Field(max_length=200)
    title: str | None = Field(default=None, max_length=200)
    start: str | None = Field(default=None, max_length=20)
    end: str | None = Field(default=None, max_length=20)


class CandidateIn(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(default="", max_length=100)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=32, pattern=r"^[0-9+()\- ]*$")
    location: str | None = Field(default=None, max_length=120)
    source: str = Field(default="manual", max_length=40)
    skills: list[str] = Field(default_factory=list, max_length=100)
    experience_years: Decimal | None = Field(default=None, ge=0, le=60)
    education: list[EducationIn] = Field(default_factory=list, max_length=20)
    work_history: list[WorkIn] = Field(default_factory=list, max_length=30)
    certifications: list[str] = Field(default_factory=list, max_length=50)
    consent_at: datetime | None = None
    consent_source: str | None = Field(default=None, max_length=60)


class CandidatePatch(CandidateIn):
    first_name: str | None = Field(default=None, min_length=1, max_length=100)  # type: ignore[assignment]


class MergeIn(BaseModel):
    into_id: uuid.UUID


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


def _cand_data(body: BaseModel, *, exclude_unset: bool = False) -> dict:
    data = body.model_dump(exclude_unset=exclude_unset)
    for k in ("education", "work_history"):
        if k in data:
            data[k] = [dict(x) for x in data[k]]
    return data


@router.get("/candidates", response_model=Paged)
def list_candidates(
    db: DB,
    ctx: Auth,
    q: Annotated[str | None, Query(max_length=100)] = None,
    skill: Annotated[str | None, Query(max_length=60)] = None,
    page: Page = 1,
    page_size: PageSize = 25,
):
    return svc.list_candidates(db, ctx, q=q, skill=skill, page=page, page_size=page_size)


@router.post("/candidates", status_code=201)
def create_candidate(body: CandidateIn, db: DB, ctx: Auth, force: bool = False) -> dict:
    """409 ``possible_duplicate`` lists matching candidates; send ``force=true`` to create anyway."""
    return svc.create_candidate(db, ctx, _cand_data(body), force=force)


@router.get("/candidates/{cid}")
def get_candidate(cid: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.get_candidate(db, ctx, cid)


@router.patch("/candidates/{cid}")
def update_candidate(cid: uuid.UUID, body: CandidatePatch, db: DB, ctx: Auth) -> dict:
    return svc.update_candidate(db, ctx, cid, _cand_data(body, exclude_unset=True))


@router.delete("/candidates/{cid}", status_code=204)
def anonymize_candidate(cid: uuid.UUID, db: DB, ctx: Auth) -> Response:
    """Erase personal data and documents (aggregate pipeline history is kept without identity)."""
    svc.anonymize_candidate(db, ctx, cid)
    return Response(status_code=204)


@router.post("/candidates/{cid}/merge")
def merge(cid: uuid.UUID, body: MergeIn, db: DB, ctx: Auth) -> dict:
    return svc.merge_candidates(db, ctx, cid, body.into_id)


@router.post("/candidates/{cid}/documents", status_code=201)
async def upload_document(
    cid: uuid.UUID,
    db: DB,
    ctx: Auth,
    file: UploadFile = File(...),
    kind: Annotated[Literal["resume", "other"], Form()] = "resume",
) -> dict:
    data = await file.read(svc.MAX_DOC_BYTES + 1)
    return svc.add_document(db, ctx, cid, data, file.filename, kind)


@router.get("/candidates/{cid}/documents/{doc_id}")
def download_document(cid: uuid.UUID, doc_id: uuid.UUID, db: DB, ctx: Auth) -> Response:
    data, f = svc.read_document(db, ctx, cid, doc_id)
    ext = "".join(ch for ch in (f.original_name or "file").rsplit(".", 1)[-1][:8] if ch.isalnum()) or "bin"
    return Response(
        content=data,
        media_type=f.content_type,
        headers={
            "Content-Disposition": f'attachment; filename="candidate-document.{ext}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.get("/candidates/{cid}/notes")
def notes(cid: uuid.UUID, db: DB, ctx: Auth) -> list[dict]:
    return svc.list_notes(db, ctx, cid)


@router.post("/candidates/{cid}/notes", status_code=201)
def add_note(cid: uuid.UUID, body: NoteIn, db: DB, ctx: Auth) -> list[dict]:
    return svc.add_note(db, ctx, cid, body.body)


# --- Applications --------------------------------------------------------------------------


class ApplicationIn(BaseModel):
    candidate_id: uuid.UUID
    requisition_id: uuid.UUID


class MoveIn(BaseModel):
    stage_id: uuid.UUID
    comment: str | None = Field(default=None, max_length=1000)
    version: int | None = None


class CloseIn(BaseModel):
    reason: str = Field(min_length=2, max_length=300)


class BulkMoveIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    stage_id: uuid.UUID
    comment: str | None = Field(default=None, max_length=1000)


@router.get("/applications", response_model=Paged)
def list_applications(
    db: DB,
    ctx: Auth,
    requisition_id: uuid.UUID | None = None,
    stage_id: uuid.UUID | None = None,
    status: str | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: Page = 1,
    page_size: PageSize = 25,
):
    return svc.list_applications(
        db, ctx, requisition_id=requisition_id, stage_id=stage_id, status=status, q=q, page=page, page_size=page_size
    )


@router.post("/applications", status_code=201)
def add_application(body: ApplicationIn, db: DB, ctx: Auth) -> dict:
    return svc.add_application(db, ctx, body.candidate_id, body.requisition_id)


@router.post("/applications/bulk-move")
def bulk_move(body: BulkMoveIn, db: DB, ctx: Auth) -> dict:
    return svc.bulk_move(db, ctx, body.ids, body.stage_id, body.comment)


@router.post("/applications/{aid}/move")
def move(aid: uuid.UUID, body: MoveIn, db: DB, ctx: Auth) -> dict:
    return svc.move(db, ctx, aid, body.stage_id, comment=body.comment, version=body.version)


@router.post("/applications/{aid}/reject")
def reject(aid: uuid.UUID, body: CloseIn, db: DB, ctx: Auth) -> dict:
    return svc.close(db, ctx, aid, "rejected", body.reason)


@router.post("/applications/{aid}/withdraw")
def withdraw(aid: uuid.UUID, body: CloseIn, db: DB, ctx: Auth) -> dict:
    return svc.close(db, ctx, aid, "withdrawn", body.reason)


@router.get("/applications/{aid}/history")
def application_history(aid: uuid.UUID, db: DB, ctx: Auth) -> list[dict]:
    return svc.application_history(db, ctx, aid)


# --- Resume parsing and matching -------------------------------------------------------------


class ApplyParsedIn(BaseModel):
    skills: list[str] = Field(default_factory=list, max_length=100)
    experience_years: Decimal | None = Field(default=None, ge=0, le=60)
    education: list[str] = Field(default_factory=list, max_length=20)
    certifications: list[str] = Field(default_factory=list, max_length=50)
    # True when the recruiter typed corrections that are not literally in the parse result.
    recruiter_entered: bool = False


@router.get("/candidates/{cid}/documents/{doc_id}/parsed")
def parsed(cid: uuid.UUID, doc_id: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return screening_service.parsed_result(db, ctx, cid, doc_id)


@router.post("/candidates/{cid}/documents/{doc_id}/reparse")
def reparse(cid: uuid.UUID, doc_id: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return screening_service.reparse(db, ctx, cid, doc_id)


@router.post("/candidates/{cid}/documents/{doc_id}/apply")
def apply_parsed(cid: uuid.UUID, doc_id: uuid.UUID, body: ApplyParsedIn, db: DB, ctx: Auth) -> dict:
    return screening_service.apply_parsed(db, ctx, cid, doc_id, body.model_dump())


@router.get("/applications/{aid}/match")
def match(aid: uuid.UUID, db: DB, ctx: Auth) -> dict:
    """Skill and experience evidence for a human review (never a decision)."""
    return screening_service.match(db, ctx, aid)


# --- Interviews, feedback, offers -----------------------------------------------------------


class InterviewIn(BaseModel):
    title: str = Field(min_length=3, max_length=150)
    starts_at: datetime
    ends_at: datetime
    timezone: str = Field(min_length=2, max_length=64)
    location: str | None = Field(default=None, max_length=200)
    meeting_link: str | None = Field(default=None, max_length=500, pattern=r"^https://")
    competencies: list[str] = Field(default_factory=list, max_length=12)
    panel: list[uuid.UUID] = Field(min_length=1, max_length=10)


class RescheduleIn(BaseModel):
    starts_at: datetime
    ends_at: datetime
    timezone: str = Field(min_length=2, max_length=64)


class RatingIn(BaseModel):
    criterion: str = Field(min_length=1, max_length=80)
    rating: int = Field(ge=1, le=5)
    evidence: str | None = Field(default=None, max_length=2000)


class FeedbackIn(BaseModel):
    ratings: list[RatingIn] = Field(default_factory=list, max_length=20)
    strengths: str | None = Field(default=None, max_length=5000)
    concerns: str | None = Field(default=None, max_length=5000)
    recommendation: Literal["strong_yes", "yes", "undecided", "no", "strong_no"] = "undecided"
    submit: bool = False


class OfferIn(BaseModel):
    job_title: str = Field(min_length=2, max_length=150)
    salary_amount: Decimal | None = Field(default=None, ge=0)
    salary_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    start_date: date | None = None
    expires_on: date | None = None
    terms: str = Field(default="", max_length=20000)


class ResponseIn(BaseModel):
    accepted: bool
    note: str | None = Field(default=None, max_length=500)
    responded_on: date | None = None


class HandoffIn(BaseModel):
    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    personal_email: EmailStr | None = None
    department_id: uuid.UUID | None = None
    manager_employee_id: uuid.UUID | None = None
    planned_joining_date: date | None = None


@router.get("/interviews")
def list_interviews(db: DB, ctx: Auth, application_id: uuid.UUID | None = None, mine: bool = False) -> list[dict]:
    return hiring_service.list_interviews(db, ctx, application_id=application_id, mine=mine)


@router.post("/applications/{aid}/interviews", status_code=201)
def schedule(aid: uuid.UUID, body: InterviewIn, db: DB, ctx: Auth) -> dict:
    return hiring_service.schedule(db, ctx, aid, body.model_dump())


@router.get("/interviews/{iid}")
def get_interview(iid: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return hiring_service.get_interview(db, ctx, iid)


@router.post("/interviews/{iid}/reschedule")
def reschedule(iid: uuid.UUID, body: RescheduleIn, db: DB, ctx: Auth) -> dict:
    return hiring_service.reschedule(db, ctx, iid, body.model_dump())


@router.post("/interviews/{iid}/status")
def interview_status(
    iid: uuid.UUID, db: DB, ctx: Auth, status: Annotated[Literal["completed", "cancelled", "no_show"], Query()]
) -> dict:
    return hiring_service.set_status(db, ctx, iid, status)


@router.get("/interviews/{iid}/calendar.ics")
def interview_ics(iid: uuid.UUID, db: DB, ctx: Auth) -> Response:
    """Add to a calendar manually; no calendar provider is configured, so nothing is sent."""
    return Response(
        hiring_service.ics(db, ctx, iid),
        media_type="text/calendar",
        headers={"Content-Disposition": 'attachment; filename="interview.ics"', "Cache-Control": "private, no-store"},
    )


@router.get("/interviews/{iid}/feedback")
def list_feedback(iid: uuid.UUID, db: DB, ctx: Auth) -> list[dict]:
    return hiring_service.list_feedback(db, ctx, iid)


@router.put("/interviews/{iid}/feedback")
def save_feedback(iid: uuid.UUID, body: FeedbackIn, db: DB, ctx: Auth) -> dict:
    data = body.model_dump()
    submit = data.pop("submit")
    return hiring_service.save_feedback(db, ctx, iid, data, submit=submit)


@router.get("/feedback/{fid}/revisions")
def feedback_revisions(fid: uuid.UUID, db: DB, ctx: Auth) -> list[dict]:
    return hiring_service.feedback_revisions(db, ctx, fid)


@router.get("/applications/{aid}/offers")
def list_offers(aid: uuid.UUID, db: DB, ctx: Auth) -> list[dict]:
    return hiring_service.list_offers(db, ctx, aid)


@router.post("/applications/{aid}/offers", status_code=201)
def create_offer(aid: uuid.UUID, body: OfferIn, db: DB, ctx: Auth) -> dict:
    return hiring_service.create_offer(db, ctx, aid, body.model_dump())


@router.get("/offers/{oid}/history")
def offer_history(oid: uuid.UUID, db: DB, ctx: Auth) -> list[dict]:
    return hiring_service.offer_history(db, ctx, oid)


@router.post("/offers/{oid}/response")
def offer_response(oid: uuid.UUID, body: ResponseIn, db: DB, ctx: Auth) -> dict:
    return hiring_service.record_response(db, ctx, oid, body.accepted, body.note, body.responded_on)


@router.post("/offers/{oid}/handoff")
def handoff(oid: uuid.UUID, body: HandoffIn, db: DB, ctx: Auth) -> dict:
    return hiring_service.handoff(db, ctx, oid, body.model_dump())


@router.post("/offers/{oid}/{action}")
def offer_action(
    oid: uuid.UUID,
    action: Literal["submit", "approve", "reject", "mark-sent", "withdraw"],
    body: ActionIn,
    db: DB,
    ctx: Auth,
) -> dict:
    return hiring_service.offer_action(db, ctx, oid, action, body.comment)
