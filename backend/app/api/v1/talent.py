"""Phase 19 batch 2 routes: job boards and the public job feed, ATS connections and their signed
inbound endpoint, succession planning, the 9-box talent grid and career paths."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status
from pydantic import BaseModel, Field

from app.api.deps import DB, Auth, require_feature
from app.billing import entitlements
from app.billing.features import PERF_REVIEWS, RECRUITMENT
from app.core.errors import EntitlementDeniedError, PayloadTooLargeError
from app.services import ats_service, career_path_service, job_board_service, succession_service, talent_service
from app.tenancy.resolver import TenantHost

PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]
MAX_BODY = 256 * 1024
Level = Literal["low", "medium", "high"]

# --- Job boards ---------------------------------------------------------------------------------

job_boards = APIRouter(
    prefix="/recruitment/job-boards", tags=["job-boards"], dependencies=[Depends(require_feature(RECRUITMENT))]
)
job_feeds = APIRouter(prefix="/job-feeds", tags=["job-boards"])


class ChannelIn(BaseModel):
    provider: str = Field(max_length=30)
    name: str = Field(min_length=2, max_length=80)
    auto_post: bool = False


class ChannelPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    status: Literal["active", "disabled"] | None = None
    auto_post: bool | None = None


class PostIn(BaseModel):
    channel_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)


@job_boards.get("/providers")
def job_board_providers(ctx: Auth):
    return job_board_service.providers()


@job_boards.get("/channels")
def list_channels(db: DB, ctx: Auth):
    return job_board_service.list_channels(db, ctx)


@job_boards.post("/channels", status_code=status.HTTP_201_CREATED)
def create_channel(body: ChannelIn, db: DB, ctx: Auth):
    return job_board_service.create_channel(db, ctx, body.model_dump())


@job_boards.patch("/channels/{channel_id}")
def update_channel(channel_id: uuid.UUID, body: ChannelPatch, db: DB, ctx: Auth):
    return job_board_service.update_channel(db, ctx, channel_id, body.model_dump())


@job_boards.post("/channels/{channel_id}/rotate-token")
def rotate_token(channel_id: uuid.UUID, db: DB, ctx: Auth):
    return job_board_service.rotate_token(db, ctx, channel_id)


@job_boards.get("/requisitions/{requisition_id}/postings")
def postings(requisition_id: uuid.UUID, db: DB, ctx: Auth):
    return job_board_service.postings_for(db, ctx, requisition_id)


@job_boards.post("/requisitions/{requisition_id}/postings")
def post_job(requisition_id: uuid.UUID, body: PostIn, db: DB, ctx: Auth):
    return job_board_service.post(db, ctx, requisition_id, body.channel_ids)


@job_boards.delete("/requisitions/{requisition_id}/postings/{channel_id}")
def unpost_job(requisition_id: uuid.UUID, channel_id: uuid.UUID, db: DB, ctx: Auth):
    return job_board_service.unpost(db, ctx, requisition_id, channel_id)


def _tenant(host: TenantHost) -> uuid.UUID:
    assert host.tenant_id is not None
    return host.tenant_id


@job_feeds.get("/{token}.xml")
def feed_xml(token: Annotated[str, Path(max_length=64)], db: DB, host: TenantHost):
    return Response(
        job_board_service.feed_xml(db, _tenant(host), token),
        media_type="application/xml",
        headers={"Cache-Control": "public, max-age=300", "X-Robots-Tag": "noindex"},
    )


@job_feeds.get("/{token}.json")
def feed_json(token: Annotated[str, Path(max_length=64)], db: DB, host: TenantHost):
    return job_board_service.feed_json(db, _tenant(host), token)


# --- ATS connections ----------------------------------------------------------------------------

ats = APIRouter(prefix="/recruitment/ats", tags=["ats"], dependencies=[Depends(require_feature(RECRUITMENT))])
ats_inbound = APIRouter(prefix="/ats", tags=["ats-inbound"])


class AtsIn(BaseModel):
    provider: str = Field(max_length=30)
    name: str = Field(min_length=2, max_length=80)
    source_label: str | None = Field(default=None, max_length=40)


class AtsPatch(BaseModel):
    status: Literal["active", "disabled"] | None = None
    source_label: str | None = Field(default=None, max_length=40)


class MappingIn(BaseModel):
    external_job_id: str = Field(min_length=1, max_length=120)
    requisition_id: uuid.UUID


class AtsRetryIn(BaseModel):
    event_ids: list[int] | None = Field(default=None, max_length=500)


@ats.get("/providers")
def ats_providers(ctx: Auth):
    return ats_service.providers()


@ats.get("/connections")
def ats_connections(db: DB, ctx: Auth):
    return ats_service.list_connections(db, ctx)


@ats.post("/connections", status_code=status.HTTP_201_CREATED)
def ats_create(body: AtsIn, db: DB, ctx: Auth):
    return ats_service.create_connection(db, ctx, body.model_dump())


@ats.patch("/connections/{connection_id}")
def ats_update(connection_id: uuid.UUID, body: AtsPatch, db: DB, ctx: Auth):
    return ats_service.update_connection(db, ctx, connection_id, body.model_dump(exclude_unset=True))


@ats.post("/connections/{connection_id}/rotate-secret")
def ats_rotate(connection_id: uuid.UUID, db: DB, ctx: Auth):
    return ats_service.rotate_secret(db, ctx, connection_id)


@ats.get("/connections/{connection_id}/mappings")
def ats_mappings(connection_id: uuid.UUID, db: DB, ctx: Auth):
    return ats_service.list_mappings(db, ctx, connection_id)


@ats.post("/connections/{connection_id}/mappings", status_code=status.HTTP_201_CREATED)
def ats_add_mapping(connection_id: uuid.UUID, body: MappingIn, db: DB, ctx: Auth):
    return ats_service.add_mapping(db, ctx, connection_id, body.external_job_id.strip(), body.requisition_id)


@ats.delete("/connections/{connection_id}/mappings/{mapping_id}", status_code=status.HTTP_204_NO_CONTENT)
def ats_remove_mapping(connection_id: uuid.UUID, mapping_id: uuid.UUID, db: DB, ctx: Auth):
    ats_service.remove_mapping(db, ctx, connection_id, mapping_id)


@ats.get("/connections/{connection_id}/events")
def ats_events(
    connection_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    status_: Annotated[str | None, Query(alias="status", max_length=10)] = None,
    page: PageNo = 1,
    page_size: PageSize = 50,
):
    return ats_service.list_events(db, ctx, connection_id, status=status_, page=page, page_size=page_size)


@ats.post("/connections/{connection_id}/events/retry")
def ats_retry(connection_id: uuid.UUID, body: AtsRetryIn, db: DB, ctx: Auth):
    return ats_service.retry(db, ctx, connection_id, body.event_ids)


@ats_inbound.post("/inbound/{connection_id}")
async def ats_receive(connection_id: uuid.UUID, request: Request, db: DB, host: TenantHost):
    body = await request.body()
    if len(body) > MAX_BODY:
        raise PayloadTooLargeError("The request body is too large")
    tenant_id = _tenant(host)
    if not entitlements.allowed(db, tenant_id, RECRUITMENT):
        raise EntitlementDeniedError("Recruitment is not available on this company's plan")
    headers = {k.lower(): v for k, v in request.headers.items()}
    return ats_service.receive(db, tenant_id, connection_id, headers, body)


# --- Succession planning ------------------------------------------------------------------------

succession = APIRouter(prefix="/succession", tags=["succession"], dependencies=[Depends(require_feature(PERF_REVIEWS))])


class RoleIn(BaseModel):
    title: str = Field(min_length=2, max_length=150)
    designation_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    incumbent_employee_id: uuid.UUID | None = None
    criticality: Level
    vacancy_risk: Level
    notes: str | None = Field(default=None, max_length=4000)
    status: Literal["active", "archived"] | None = None


Readiness = Literal["ready_now", "one_to_two_years", "three_plus_years"]


class NominationIn(BaseModel):
    employee_id: uuid.UUID
    readiness: Readiness
    rationale: str = Field(min_length=10, max_length=4000)
    development_plan: str | None = Field(default=None, max_length=4000)


class NominationPatch(BaseModel):
    readiness: Readiness | None = None
    development_plan: str | None = Field(default=None, max_length=4000)


class DecisionIn(BaseModel):
    approve: bool
    comment: str | None = Field(default=None, max_length=1000)


class ReasonIn(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)


@succession.get("/roles")
def roles(
    db: DB, ctx: Auth, status_: Annotated[Literal["active", "archived"] | None, Query(alias="status")] = "active"
):
    return succession_service.list_roles(db, ctx, status=status_)


@succession.post("/roles", status_code=status.HTTP_201_CREATED)
def create_role(body: RoleIn, db: DB, ctx: Auth):
    return succession_service.save_role(db, ctx, None, body.model_dump())


@succession.get("/roles/{role_id}")
def get_role(role_id: uuid.UUID, db: DB, ctx: Auth):
    return succession_service.get_role(db, ctx, role_id)


@succession.put("/roles/{role_id}")
def update_role(role_id: uuid.UUID, body: RoleIn, db: DB, ctx: Auth):
    return succession_service.save_role(db, ctx, role_id, body.model_dump())


@succession.post("/roles/{role_id}/nominations", status_code=status.HTTP_201_CREATED)
def nominate(role_id: uuid.UUID, body: NominationIn, db: DB, ctx: Auth):
    return succession_service.nominate(db, ctx, role_id, body.model_dump())


@succession.patch("/nominations/{nomination_id}")
def update_nomination(nomination_id: uuid.UUID, body: NominationPatch, db: DB, ctx: Auth):
    return succession_service.update_nomination(db, ctx, nomination_id, body.model_dump(exclude_unset=True))


@succession.post("/nominations/{nomination_id}/decide")
def decide_nomination(nomination_id: uuid.UUID, body: DecisionIn, db: DB, ctx: Auth):
    return succession_service.decide(db, ctx, nomination_id, body.approve, body.comment)


@succession.post("/nominations/{nomination_id}/withdraw")
def withdraw_nomination(nomination_id: uuid.UUID, body: ReasonIn, db: DB, ctx: Auth):
    return succession_service.withdraw(db, ctx, nomination_id, body.reason)


# --- 9-box --------------------------------------------------------------------------------------

talent = APIRouter(prefix="/talent", tags=["talent"], dependencies=[Depends(require_feature(PERF_REVIEWS))])


class AssessmentIn(BaseModel):
    potential: int = Field(ge=1, le=3)
    rationale: str = Field(min_length=10, max_length=4000)
    submit: bool = False
    version: int | None = None


class CalibrationIn(BaseModel):
    potential: int = Field(ge=1, le=3)
    note: str = Field(min_length=5, max_length=1000)


@talent.get("/cycles")
def talent_cycles(db: DB, ctx: Auth):
    return talent_service.cycles(db, ctx)


@talent.get("/cycles/{cycle_id}/grid")
def talent_grid(cycle_id: uuid.UUID, db: DB, ctx: Auth, department_id: uuid.UUID | None = None):
    return talent_service.grid(db, ctx, cycle_id, department_id)


@talent.get("/cycles/{cycle_id}/assessments/{employee_id}")
def get_assessment(cycle_id: uuid.UUID, employee_id: uuid.UUID, db: DB, ctx: Auth):
    return talent_service.get_assessment(db, ctx, cycle_id, employee_id)


@talent.put("/cycles/{cycle_id}/assessments/{employee_id}")
def save_assessment(cycle_id: uuid.UUID, employee_id: uuid.UUID, body: AssessmentIn, db: DB, ctx: Auth):
    return talent_service.assess(db, ctx, cycle_id, employee_id, body.model_dump())


@talent.post("/cycles/{cycle_id}/assessments/{employee_id}/calibrate")
def calibrate(cycle_id: uuid.UUID, employee_id: uuid.UUID, body: CalibrationIn, db: DB, ctx: Auth):
    return talent_service.calibrate(db, ctx, cycle_id, employee_id, body.potential, body.note)


# --- Career paths -------------------------------------------------------------------------------

career_paths = APIRouter(
    prefix="/career-paths", tags=["career-paths"], dependencies=[Depends(require_feature(PERF_REVIEWS))]
)


class PathIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=4000)
    status: Literal["active", "archived"] | None = None


class StepIn(BaseModel):
    from_designation_id: uuid.UUID
    to_designation_id: uuid.UUID
    min_months_in_role: int = Field(default=0, ge=0, le=240)
    min_rating: int | None = Field(default=None, ge=1, le=5)
    expectations: str | None = Field(default=None, max_length=4000)


class InterestIn(BaseModel):
    step_id: uuid.UUID
    note: str | None = Field(default=None, max_length=1000)


class ResponseIn(BaseModel):
    response: str = Field(min_length=2, max_length=1000)


@career_paths.get("")
def list_paths(db: DB, ctx: Auth):
    return career_path_service.list_paths(db, ctx)


@career_paths.post("", status_code=status.HTTP_201_CREATED)
def create_path(body: PathIn, db: DB, ctx: Auth):
    return career_path_service.save_path(db, ctx, None, body.model_dump())


@career_paths.get("/me")
def my_next_steps(db: DB, ctx: Auth, employee_id: uuid.UUID | None = None):
    return career_path_service.next_steps(db, ctx, employee_id)


@career_paths.get("/interests")
def interests(db: DB, ctx: Auth, status_: Annotated[str | None, Query(alias="status", max_length=10)] = None):
    return career_path_service.list_interests(db, ctx, status_)


@career_paths.post("/interests", status_code=status.HTTP_201_CREATED)
def express_interest(body: InterestIn, db: DB, ctx: Auth):
    return career_path_service.express_interest(db, ctx, body.step_id, body.note)


@career_paths.post("/interests/{interest_id}/withdraw")
def withdraw_interest(interest_id: uuid.UUID, db: DB, ctx: Auth):
    return career_path_service.withdraw_interest(db, ctx, interest_id)


@career_paths.post("/interests/{interest_id}/respond")
def respond_interest(interest_id: uuid.UUID, body: ResponseIn, db: DB, ctx: Auth):
    return career_path_service.respond(db, ctx, interest_id, body.response)


@career_paths.put("/{path_id}")
def update_path(path_id: uuid.UUID, body: PathIn, db: DB, ctx: Auth):
    return career_path_service.save_path(db, ctx, path_id, body.model_dump())


@career_paths.post("/{path_id}/steps")
def add_step(path_id: uuid.UUID, body: StepIn, db: DB, ctx: Auth):
    return career_path_service.add_step(db, ctx, path_id, body.model_dump())


@career_paths.delete("/{path_id}/steps/{step_id}")
def remove_step(path_id: uuid.UUID, step_id: uuid.UUID, db: DB, ctx: Auth):
    return career_path_service.remove_step(db, ctx, path_id, step_id)
