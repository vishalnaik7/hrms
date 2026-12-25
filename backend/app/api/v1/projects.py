"""Projects and tasks API (Phase 10, feature ``projects.project_management``)."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from pydantic import BaseModel, Field, field_validator

from app.api.deps import DB, Auth, require_feature
from app.billing.features import PROJECTS
from app.services import project_service as svc
from app.services.workflow_service import company_today

router = APIRouter(prefix="/projects", tags=["projects"], dependencies=[Depends(require_feature(PROJECTS))])
tasks = APIRouter(prefix="/tasks", tags=["projects"], dependencies=[Depends(require_feature(PROJECTS))])
Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]


class Paged(BaseModel):
    items: list[Any]
    total: int
    page: int
    page_size: int


class ProjectIn(BaseModel):
    key: str = Field(min_length=2, max_length=10, pattern=r"^[A-Z][A-Z0-9]*$")
    name: str = Field(min_length=2, max_length=150)
    description: str = Field(default="", max_length=10000)
    department_id: uuid.UUID | None = None
    start_date: date | None = None
    target_date: date | None = None
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    status: Literal["planning", "active", "on_hold", "completed", "cancelled"] = "planning"
    budget_amount: Decimal | None = Field(default=None, ge=0)
    budget_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    track_time: bool = False
    # Phase 18: client for billable-hours reports and the default billable flag of new time.
    client_name: str | None = Field(default=None, max_length=150)
    billable_default: bool = False


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=10000)
    start_date: date | None = None
    target_date: date | None = None
    priority: Literal["low", "normal", "high", "urgent"] | None = None
    status: Literal["planning", "active", "on_hold", "completed", "cancelled"] | None = None
    budget_amount: Decimal | None = Field(default=None, ge=0)
    budget_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    track_time: bool | None = None
    client_name: str | None = Field(default=None, max_length=150)
    billable_default: bool | None = None


class MemberIn(BaseModel):
    user_id: uuid.UUID
    role: Literal["owner", "manager", "member", "viewer"] | None = None  # None removes


class StatusIn(BaseModel):
    key: str = Field(min_length=2, max_length=30, pattern=r"^[a-z0-9_]+$")
    label: str = Field(min_length=1, max_length=60)
    category: Literal["todo", "in_progress", "done"]
    allowed_from: list[str] = Field(default_factory=list, max_length=20)


class StatusesIn(BaseModel):
    items: list[StatusIn] = Field(min_length=2, max_length=15)


class MilestoneIn(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    due_date: date | None = None
    status: Literal["open", "completed"] = "open"


@router.get("", response_model=Paged)
def list_projects(
    db: DB,
    ctx: Auth,
    q: Annotated[str | None, Query(max_length=100)] = None,
    status: str | None = None,
    archived: bool = False,
    page: Page = 1,
    page_size: PageSize = 25,
):
    return svc.list_projects(
        db,
        ctx,
        q=q,
        status=status,
        archived=archived,
        page=page,
        page_size=page_size,
        today=company_today(db, ctx.tenant_id),
    )


@router.post("", status_code=201)
def create_project(body: ProjectIn, db: DB, ctx: Auth) -> dict:
    return svc.create_project(db, ctx, body.model_dump())


@router.get("/{pid}")
def get_project(pid: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.get_project(db, ctx, pid, company_today(db, ctx.tenant_id))


@router.patch("/{pid}")
def update_project(pid: uuid.UUID, body: ProjectPatch, db: DB, ctx: Auth) -> dict:
    return svc.update_project(db, ctx, pid, body.model_dump(exclude_unset=True))


@router.post("/{pid}/archive")
def archive(pid: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.set_archived(db, ctx, pid, True)


@router.post("/{pid}/restore")
def restore(pid: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.set_archived(db, ctx, pid, False)


@router.put("/{pid}/members")
def set_member(pid: uuid.UUID, body: MemberIn, db: DB, ctx: Auth) -> list[dict]:
    return svc.set_member(db, ctx, pid, body.user_id, body.role)


@router.put("/{pid}/statuses")
def save_statuses(pid: uuid.UUID, body: StatusesIn, db: DB, ctx: Auth) -> list[dict]:
    return svc.save_statuses(db, ctx, pid, [s.model_dump() for s in body.items])


@router.post("/{pid}/milestones", status_code=201)
def add_milestone(pid: uuid.UUID, body: MilestoneIn, db: DB, ctx: Auth) -> list[dict]:
    return svc.save_milestone(db, ctx, pid, body.model_dump())


@router.patch("/{pid}/milestones/{mid}")
def update_milestone(pid: uuid.UUID, mid: uuid.UUID, body: MilestoneIn, db: DB, ctx: Auth) -> list[dict]:
    return svc.save_milestone(db, ctx, pid, body.model_dump(), mid)


@router.get("/{pid}/activity")
def project_activity(pid: uuid.UUID, db: DB, ctx: Auth) -> list[dict]:
    return svc.activity(db, ctx, pid)


@router.get("/{pid}/workload")
def workload(pid: uuid.UUID, db: DB, ctx: Auth) -> list[dict]:
    return svc.workload(db, ctx, pid, company_today(db, ctx.tenant_id))


@router.get("/{pid}/report")
def report(pid: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.report(db, ctx, pid, company_today(db, ctx.tenant_id))


# --- Tasks ---------------------------------------------------------------------------------


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=20000)
    milestone_id: uuid.UUID | None = None
    parent_id: uuid.UUID | None = None
    assignee_id: uuid.UUID | None = None
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    status_id: uuid.UUID | None = None
    start_date: date | None = None
    due_date: date | None = None
    labels: list[str] = Field(default_factory=list, max_length=10)
    estimate_hours: Decimal | None = Field(default=None, ge=0, le=10000)
    position: int = 0

    @field_validator("labels")
    @classmethod
    def _labels(cls, v: list[str]) -> list[str]:
        out = [x.strip()[:30] for x in v if x.strip()]
        return list(dict.fromkeys(out))


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=20000)
    milestone_id: uuid.UUID | None = None
    parent_id: uuid.UUID | None = None
    assignee_id: uuid.UUID | None = None
    priority: Literal["low", "normal", "high", "urgent"] | None = None
    status_id: uuid.UUID | None = None
    start_date: date | None = None
    due_date: date | None = None
    labels: list[str] | None = Field(default=None, max_length=10)
    estimate_hours: Decimal | None = Field(default=None, ge=0, le=10000)
    position: int | None = None
    version: int | None = None


class DependencyIn(BaseModel):
    depends_on_id: uuid.UUID


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=10000)


class TimeIn(BaseModel):
    minutes: int = Field(ge=1, le=1440)
    work_date: date
    note: str | None = Field(default=None, max_length=300)
    billable: bool | None = None  # Phase 18; None = the project's default


@router.post("/{pid}/tasks", status_code=201)
def create_task(pid: uuid.UUID, body: TaskIn, db: DB, ctx: Auth) -> dict:
    return svc.create_task(db, ctx, pid, body.model_dump())


@tasks.get("", response_model=Paged)
def list_tasks(
    db: DB,
    ctx: Auth,
    project_id: uuid.UUID | None = None,
    mine: bool = False,
    status_id: uuid.UUID | None = None,
    category: Literal["todo", "in_progress", "done"] | None = None,
    assignee_id: uuid.UUID | None = None,
    milestone_id: uuid.UUID | None = None,
    label: Annotated[str | None, Query(max_length=30)] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    due_from: date | None = None,
    due_to: date | None = None,
    overdue: bool = False,
    sort: Literal["due", "priority", "position", "updated"] = "due",
    page: Page = 1,
    page_size: PageSize = 50,
):
    return svc.list_tasks(
        db,
        ctx,
        project_id=project_id,
        mine=mine,
        status_id=status_id,
        category=category,
        assignee_id=assignee_id,
        milestone_id=milestone_id,
        label=label,
        q=q,
        due_from=due_from,
        due_to=due_to,
        overdue=overdue,
        sort=sort,
        page=page,
        page_size=page_size,
        today=company_today(db, ctx.tenant_id),
    )


@tasks.get("/{tid}")
def get_task(tid: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.get_task(db, ctx, tid)


@tasks.patch("/{tid}")
def update_task(tid: uuid.UUID, body: TaskPatch, db: DB, ctx: Auth) -> dict:
    data = body.model_dump(exclude_unset=True)
    version = data.pop("version", None)
    return svc.update_task(db, ctx, tid, data, version)


@tasks.delete("/{tid}", status_code=204)
def delete_task(tid: uuid.UUID, db: DB, ctx: Auth) -> Response:
    svc.delete_task(db, ctx, tid)
    return Response(status_code=204)


@tasks.post("/{tid}/dependencies")
def add_dependency(tid: uuid.UUID, body: DependencyIn, db: DB, ctx: Auth) -> dict:
    return svc.add_dependency(db, ctx, tid, body.depends_on_id)


@tasks.delete("/{tid}/dependencies/{dep}")
def remove_dependency(tid: uuid.UUID, dep: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.remove_dependency(db, ctx, tid, dep)


@tasks.get("/{tid}/comments")
def comments(tid: uuid.UUID, db: DB, ctx: Auth) -> list[dict]:
    return svc.comments(db, ctx, tid)


@tasks.post("/{tid}/comments", status_code=201)
def add_comment(tid: uuid.UUID, body: CommentIn, db: DB, ctx: Auth) -> list[dict]:
    return svc.add_comment(db, ctx, tid, body.body)


@tasks.post("/{tid}/attachments", status_code=201)
async def add_attachment(tid: uuid.UUID, db: DB, ctx: Auth, file: UploadFile = File(...)) -> dict:
    return svc.add_attachment(db, ctx, tid, await file.read(svc.MAX_ATTACHMENT + 1), file.filename)


@tasks.get("/{tid}/attachments/{aid}")
def download_attachment(tid: uuid.UUID, aid: uuid.UUID, db: DB, ctx: Auth) -> Response:
    data, f = svc.read_attachment(db, ctx, tid, aid)
    return Response(
        content=data,
        media_type=f.content_type,
        headers={
            "Content-Disposition": "attachment",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@tasks.get("/{tid}/time")
def time_entries(tid: uuid.UUID, db: DB, ctx: Auth) -> list[dict]:
    return svc.time_entries(db, ctx, tid)


@tasks.post("/{tid}/time", status_code=201)
def log_time(tid: uuid.UUID, body: TimeIn, db: DB, ctx: Auth) -> dict:
    return svc.log_time(
        db, ctx, tid, body.minutes, body.work_date, body.note, company_today(db, ctx.tenant_id), billable=body.billable
    )
