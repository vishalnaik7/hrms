"""Phase 19 batch 3 routes: learning paths, course assessments, course content, the HR helpdesk
and HR letters. Learning routes need the learning feature; letters need employee documents. The
helpdesk is part of the core product. Permissions and visibility are enforced in the services."""

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from pydantic import BaseModel, Field

from app.api.deps import DB, Auth, require_feature
from app.billing.features import EMPLOYEE_DOCUMENTS, LEARNING
from app.core.http import file_response
from app.models.enablement import LETTER_KINDS, LETTER_STATUSES, TICKET_PRIORITIES, TICKET_STATUSES
from app.services import (
    assessment_service,
    course_content_service,
    helpdesk_service,
    learning_path_service,
    letter_service,
)

PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]
Priority = Literal[TICKET_PRIORITIES]  # type: ignore[valid-type]
TicketStatus = Literal[TICKET_STATUSES]  # type: ignore[valid-type]
LetterKind = Literal[LETTER_KINDS]  # type: ignore[valid-type]
LetterStatus = Literal[LETTER_STATUSES]  # type: ignore[valid-type]

learning = APIRouter(prefix="/learning", tags=["learning"], dependencies=[Depends(require_feature(LEARNING))])
helpdesk = APIRouter(prefix="/helpdesk", tags=["helpdesk"])
letters = APIRouter(prefix="/letters", tags=["letters"], dependencies=[Depends(require_feature(EMPLOYEE_DOCUMENTS))])


# --- Learning paths -----------------------------------------------------------------------------


class PathIn(BaseModel):
    title: str = Field(min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    sequential: bool = True
    status: Literal["draft", "published", "archived"] | None = None


class StepIn(BaseModel):
    course_id: uuid.UUID
    required: bool = True


class StepsIn(BaseModel):
    steps: list[StepIn] = Field(max_length=50)


class AssignIn(BaseModel):
    employee_ids: list[uuid.UUID] = Field(default_factory=list, max_length=1000)
    due_date: date | None = None


@learning.get("/paths")
def list_paths(db: DB, ctx: Auth):
    return learning_path_service.list_paths(db, ctx)


@learning.post("/paths", status_code=status.HTTP_201_CREATED)
def create_path(body: PathIn, db: DB, ctx: Auth):
    return learning_path_service.save_path(db, ctx, None, body.model_dump())


@learning.put("/paths/{path_id}")
def update_path(path_id: uuid.UUID, body: PathIn, db: DB, ctx: Auth):
    return learning_path_service.save_path(db, ctx, path_id, body.model_dump())


@learning.put("/paths/{path_id}/steps")
def set_path_steps(path_id: uuid.UUID, body: StepsIn, db: DB, ctx: Auth):
    return learning_path_service.set_steps(db, ctx, path_id, [s.model_dump() for s in body.steps])


@learning.post("/paths/{path_id}/assignments", status_code=status.HTTP_201_CREATED)
def assign_path(path_id: uuid.UUID, body: AssignIn, db: DB, ctx: Auth):
    return learning_path_service.assign(db, ctx, path_id, body.model_dump())


@learning.get("/paths/{path_id}/report")
def path_report(path_id: uuid.UUID, db: DB, ctx: Auth):
    return learning_path_service.report(db, ctx, path_id)


@learning.get("/my-paths")
def my_paths(db: DB, ctx: Auth, employee_id: uuid.UUID | None = None):
    return learning_path_service.my_paths(db, ctx, employee_id)


@learning.post("/path-assignments/{assignment_id}/steps/{step_id}/start")
def start_path_step(assignment_id: uuid.UUID, step_id: uuid.UUID, db: DB, ctx: Auth):
    return learning_path_service.start_step(db, ctx, assignment_id, step_id)


@learning.post("/path-assignments/{assignment_id}/cancel")
def cancel_path_assignment(assignment_id: uuid.UUID, db: DB, ctx: Auth):
    return learning_path_service.cancel(db, ctx, assignment_id)


# --- Assessments --------------------------------------------------------------------------------


class OptionIn(BaseModel):
    id: str | None = Field(default=None, max_length=20)
    text: str = Field(min_length=1, max_length=300)


class QuestionIn(BaseModel):
    kind: Literal["single", "multiple", "true_false"]
    prompt: str = Field(min_length=3, max_length=1000)
    options: list[OptionIn] = Field(default_factory=list, max_length=8)
    correct: list[str] = Field(min_length=1, max_length=8)
    points: int = Field(default=1, ge=1, le=10)
    explanation: str | None = Field(default=None, max_length=1000)


class AssessmentIn(BaseModel):
    title: str = Field(min_length=2, max_length=150)
    instructions: str | None = Field(default=None, max_length=2000)
    pass_mark: int = Field(ge=1, le=100)
    max_attempts: int = Field(default=3, ge=1, le=10)
    time_limit_minutes: int | None = Field(default=None, ge=1, le=240)
    required_for_completion: bool = True
    questions: list[QuestionIn] | None = Field(default=None, max_length=100)
    status: Literal["draft", "published", "archived"] | None = None


class SubmitIn(BaseModel):
    answers: dict[str, list[str]] = Field(max_length=100)


@learning.get("/courses/{course_id}/assessment")
def get_assessment(course_id: uuid.UUID, db: DB, ctx: Auth):
    return assessment_service.get_for_manager(db, ctx, course_id)


@learning.put("/courses/{course_id}/assessment")
def save_assessment(course_id: uuid.UUID, body: AssessmentIn, db: DB, ctx: Auth):
    data: dict[str, Any] = body.model_dump()
    if body.questions is not None:
        data["questions"] = [q.model_dump() for q in body.questions]
    return assessment_service.save(db, ctx, course_id, data)


@learning.get("/courses/{course_id}/assessment/results")
def assessment_results(course_id: uuid.UUID, db: DB, ctx: Auth):
    return assessment_service.results(db, ctx, course_id)


@learning.get("/courses/{course_id}/assessment/me")
def my_assessment(course_id: uuid.UUID, db: DB, ctx: Auth):
    return assessment_service.my_status(db, ctx, course_id)


@learning.post("/courses/{course_id}/assessment/attempts", status_code=status.HTTP_201_CREATED)
def start_attempt(course_id: uuid.UUID, db: DB, ctx: Auth):
    return assessment_service.start(db, ctx, course_id)


@learning.post("/courses/{course_id}/assessment/attempts/{attempt_id}/submit")
def submit_attempt(course_id: uuid.UUID, attempt_id: uuid.UUID, body: SubmitIn, db: DB, ctx: Auth):
    return assessment_service.submit(db, ctx, course_id, attempt_id, body.answers)


# --- Course content -----------------------------------------------------------------------------


class ModuleIn(BaseModel):
    kind: Literal["link", "video_link", "text"]
    title: str = Field(min_length=2, max_length=200)
    url: str | None = Field(default=None, max_length=1000)
    body: str | None = Field(default=None, max_length=20000)
    duration_minutes: int | None = Field(default=None, ge=1, le=1440)
    required: bool = True


class ModulePatch(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=200)
    url: str | None = Field(default=None, max_length=1000)
    body: str | None = Field(default=None, max_length=20000)
    duration_minutes: int | None = Field(default=None, ge=1, le=1440)
    required: bool | None = None
    status: Literal["active", "archived"] | None = None
    position: int | None = Field(default=None, ge=1, le=500)


@learning.get("/courses/{course_id}/modules")
def list_modules(course_id: uuid.UUID, db: DB, ctx: Auth):
    return course_content_service.list_modules(db, ctx, course_id)


@learning.post("/courses/{course_id}/modules", status_code=status.HTTP_201_CREATED)
def add_module(course_id: uuid.UUID, body: ModuleIn, db: DB, ctx: Auth):
    return course_content_service.add_module(db, ctx, course_id, body.model_dump())


@learning.post("/courses/{course_id}/modules/upload", status_code=status.HTTP_201_CREATED)
async def upload_module(
    course_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form(min_length=2, max_length=200)],
    required: Annotated[bool, Form()] = True,
    duration_minutes: Annotated[int | None, Form(ge=1, le=1440)] = None,
):
    data = await file.read(course_content_service.MAX_FILE + 1)
    return course_content_service.upload_module(
        db,
        ctx,
        course_id,
        title=title,
        required=required,
        duration_minutes=duration_minutes,
        data=data,
        filename=file.filename,
    )


@learning.patch("/courses/{course_id}/modules/{module_id}")
def update_module(course_id: uuid.UUID, module_id: uuid.UUID, body: ModulePatch, db: DB, ctx: Auth):
    return course_content_service.update_module(db, ctx, course_id, module_id, body.model_dump(exclude_unset=True))


@learning.get("/courses/{course_id}/modules/{module_id}/file")
def download_module(course_id: uuid.UUID, module_id: uuid.UUID, db: DB, ctx: Auth):
    data, f = course_content_service.download(db, ctx, course_id, module_id)
    return file_response(data, f.content_type, f.original_name or "module")


@learning.post("/courses/{course_id}/modules/{module_id}/done")
def module_done(course_id: uuid.UUID, module_id: uuid.UUID, db: DB, ctx: Auth):
    return course_content_service.mark_done(db, ctx, course_id, module_id)


# --- Helpdesk -----------------------------------------------------------------------------------


class CategoryIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    confidential: bool = False
    first_response_hours: int = Field(ge=1, le=720)
    resolution_hours: int = Field(ge=1, le=2160)
    active: bool = True


class TicketIn(BaseModel):
    category_id: uuid.UUID
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=10000)
    priority: Priority = "normal"


class ReplyIn(BaseModel):
    body: str = Field(min_length=1, max_length=10000)
    internal: bool = False


class AssignTicketIn(BaseModel):
    user_id: uuid.UUID | None = None


class TransitionIn(BaseModel):
    to: TicketStatus
    note: str | None = Field(default=None, max_length=5000)
    satisfaction: int | None = Field(default=None, ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)


class TicketPatch(BaseModel):
    priority: Priority | None = None
    category_id: uuid.UUID | None = None


@helpdesk.get("/categories")
def list_categories(db: DB, ctx: Auth, include_inactive: bool = False):
    return helpdesk_service.list_categories(db, ctx, include_inactive)


@helpdesk.post("/categories", status_code=status.HTTP_201_CREATED)
def create_category(body: CategoryIn, db: DB, ctx: Auth):
    return helpdesk_service.save_category(db, ctx, None, body.model_dump())


@helpdesk.put("/categories/{category_id}")
def update_category(category_id: uuid.UUID, body: CategoryIn, db: DB, ctx: Auth):
    return helpdesk_service.save_category(db, ctx, category_id, body.model_dump())


@helpdesk.post("/tickets", status_code=status.HTTP_201_CREATED)
def create_ticket(body: TicketIn, db: DB, ctx: Auth):
    return helpdesk_service.create(db, ctx, body.model_dump())


@helpdesk.get("/tickets/mine")
def my_tickets(db: DB, ctx: Auth, page: PageNo = 1, page_size: PageSize = 25):
    return helpdesk_service.my_tickets(db, ctx, page, page_size)


@helpdesk.get("/queue")
def ticket_queue(
    db: DB,
    ctx: Auth,
    status_: Annotated[TicketStatus | None, Query(alias="status")] = None,
    category_id: uuid.UUID | None = None,
    mine: bool = False,
    breached: bool = False,
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: PageNo = 1,
    page_size: PageSize = 25,
):
    return helpdesk_service.queue(
        db,
        ctx,
        status=status_,
        category_id=category_id,
        mine=mine,
        breached=breached,
        q=q,
        page=page,
        page_size=page_size,
    )


@helpdesk.get("/report")
def helpdesk_report(db: DB, ctx: Auth):
    return helpdesk_service.report(db, ctx)


@helpdesk.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: uuid.UUID, db: DB, ctx: Auth):
    return helpdesk_service.get(db, ctx, ticket_id)


@helpdesk.patch("/tickets/{ticket_id}")
def update_ticket(ticket_id: uuid.UUID, body: TicketPatch, db: DB, ctx: Auth):
    return helpdesk_service.update(db, ctx, ticket_id, body.model_dump(exclude_none=True))


@helpdesk.post("/tickets/{ticket_id}/messages", status_code=status.HTTP_201_CREATED)
def reply_ticket(ticket_id: uuid.UUID, body: ReplyIn, db: DB, ctx: Auth):
    return helpdesk_service.reply(db, ctx, ticket_id, body.body, body.internal)


@helpdesk.post("/tickets/{ticket_id}/attachments", status_code=status.HTTP_201_CREATED)
async def attach_ticket(
    ticket_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    file: Annotated[UploadFile, File()],
    internal: Annotated[bool, Form()] = False,
):
    data = await file.read(helpdesk_service.MAX_ATTACHMENT + 1)
    return helpdesk_service.attach(db, ctx, ticket_id, data, file.filename, internal)


@helpdesk.get("/tickets/{ticket_id}/messages/{message_id}/file")
def download_attachment(ticket_id: uuid.UUID, message_id: int, db: DB, ctx: Auth):
    data, f = helpdesk_service.download(db, ctx, ticket_id, message_id)
    return file_response(data, f.content_type, f.original_name or "attachment")


@helpdesk.get("/tickets/{ticket_id}/assignable")
def assignable(ticket_id: uuid.UUID, db: DB, ctx: Auth):
    return helpdesk_service.assignable(db, ctx, ticket_id)


@helpdesk.post("/tickets/{ticket_id}/assign")
def assign_ticket(ticket_id: uuid.UUID, body: AssignTicketIn, db: DB, ctx: Auth):
    return helpdesk_service.assign(db, ctx, ticket_id, body.user_id)


@helpdesk.post("/tickets/{ticket_id}/transition")
def transition_ticket(ticket_id: uuid.UUID, body: TransitionIn, db: DB, ctx: Auth):
    return helpdesk_service.transition(
        db, ctx, ticket_id, body.to, body.note, {"satisfaction": body.satisfaction, "comment": body.comment}
    )


# --- HR letters ---------------------------------------------------------------------------------


class TemplateIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    kind: LetterKind
    subject: str = Field(min_length=2, max_length=200)
    body: str = Field(min_length=10, max_length=20000)
    sensitive: bool = False
    employee_requestable: bool = False
    status: Literal["active", "archived"] | None = None


class LetterRequestIn(BaseModel):
    template_id: uuid.UUID
    purpose: str | None = Field(default=None, max_length=300)
    addressee: str | None = Field(default=None, max_length=200)


class PrepareIn(BaseModel):
    letter_id: uuid.UUID | None = None
    template_id: uuid.UUID | None = None
    employee_id: uuid.UUID | None = None
    purpose: str | None = Field(default=None, max_length=300)
    addressee: str | None = Field(default=None, max_length=200)


class DecideIn(BaseModel):
    approve: bool
    comment: str | None = Field(default=None, max_length=1000)


class CancelIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


@letters.get("/fields")
def letter_fields(ctx: Auth):
    return letter_service.fields()


@letters.get("/templates")
def list_templates(db: DB, ctx: Auth):
    return letter_service.list_templates(db, ctx)


@letters.post("/templates", status_code=status.HTTP_201_CREATED)
def create_template(body: TemplateIn, db: DB, ctx: Auth):
    return letter_service.save_template(db, ctx, None, body.model_dump())


@letters.put("/templates/{template_id}")
def update_template(template_id: uuid.UUID, body: TemplateIn, db: DB, ctx: Auth):
    return letter_service.save_template(db, ctx, template_id, body.model_dump())


@letters.get("")
def list_letters(
    db: DB,
    ctx: Auth,
    scope: Literal["mine", "all"] = "mine",
    status_: Annotated[LetterStatus | None, Query(alias="status")] = None,
    page: PageNo = 1,
    page_size: PageSize = 25,
):
    return letter_service.list_letters(db, ctx, scope=scope, status=status_, page=page, page_size=page_size)


@letters.post("/requests", status_code=status.HTTP_201_CREATED)
def request_letter(body: LetterRequestIn, db: DB, ctx: Auth):
    return letter_service.request(db, ctx, body.model_dump())


@letters.post("/prepare", status_code=status.HTTP_201_CREATED)
def prepare_letter(body: PrepareIn, db: DB, ctx: Auth):
    if body.letter_id is None and (body.template_id is None or body.employee_id is None):
        from app.core.errors import ValidationFailedError  # noqa: PLC0415

        raise ValidationFailedError("Choose a template and an employee, or a pending request")
    data = body.model_dump()
    if body.letter_id is not None:
        data.pop("template_id")
    return letter_service.prepare(db, ctx, data)


@letters.get("/{letter_id}")
def get_letter(letter_id: uuid.UUID, db: DB, ctx: Auth):
    return letter_service.get(db, ctx, letter_id)


@letters.post("/{letter_id}/decision")
def decide_letter(letter_id: uuid.UUID, body: DecideIn, db: DB, ctx: Auth):
    return letter_service.decide(db, ctx, letter_id, body.approve, body.comment)


@letters.post("/{letter_id}/issue")
def issue_letter(letter_id: uuid.UUID, db: DB, ctx: Auth):
    return letter_service.issue(db, ctx, letter_id)


@letters.post("/{letter_id}/cancel")
def cancel_letter(letter_id: uuid.UUID, body: CancelIn, db: DB, ctx: Auth):
    return letter_service.cancel(db, ctx, letter_id, body.reason)


@letters.get("/{letter_id}/pdf")
def download_letter(letter_id: uuid.UUID, db: DB, ctx: Auth):
    data, f = letter_service.download(db, ctx, letter_id)
    return file_response(data, "application/pdf", f.original_name or "letter.pdf")
