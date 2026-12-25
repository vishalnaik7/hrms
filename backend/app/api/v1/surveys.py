"""Exit, pulse and engagement surveys (Strength plan: ``strength.exit_surveys``,
``strength.employee_pulse``, ``strength.employee_surveys``; each survey is checked against the
feature of its kind)."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import DB, Auth, require_any
from app.api.v1.attendance import csv_response
from app.billing import entitlements
from app.billing.features import EMPLOYEE_SURVEYS, EXIT_SURVEYS, PULSE_SURVEYS
from app.core.errors import EntitlementDeniedError
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.surveys import (
    AssignIn,
    IndividualResponse,
    InviteResult,
    MySurvey,
    ResponseIn,
    SurveyDetail,
    SurveyForm,
    SurveyKind,
    SurveyOut,
    SurveyResults,
    SurveyWrite,
)
from app.services import survey_service as svc


def any_survey_feature(ctx: Auth, db: DB) -> None:
    """The plan must include at least one survey kind; each operation then checks its kind."""
    decisions = [
        entitlements.check_entitlement(db, ctx.tenant_id, f) for f in (EXIT_SURVEYS, PULSE_SURVEYS, EMPLOYEE_SURVEYS)
    ]
    if not any(d.allowed for d in decisions):
        d = decisions[-1]
        raise EntitlementDeniedError(d.message or "Not available on your plan", details=d.as_details())


router = APIRouter(
    prefix="/surveys",
    tags=["surveys"],
    dependencies=[
        Depends(any_survey_feature),
        Depends(require_any(Perm.SURVEYS_RESPOND, Perm.SURVEYS_MANAGE, Perm.SURVEYS_RESPONSES_READ)),
    ],
)


@router.get("", response_model=Page[SurveyOut])
def list_surveys(
    db: DB,
    ctx: Auth,
    kind: SurveyKind | None = None,
    status: Annotated[Literal["draft", "open", "closed", "archived"] | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return svc.list_surveys(db, ctx, kind=kind, status=status, page=page, page_size=page_size)


@router.post("", response_model=SurveyDetail, status_code=status.HTTP_201_CREATED)
def create_survey(body: SurveyWrite, db: DB, ctx: Auth):
    return svc.create_survey(db, ctx, body)


@router.get("/mine", response_model=list[MySurvey])
def my_surveys(db: DB, ctx: Auth):
    return svc.my_surveys(db, ctx)


@router.get("/{survey_id}", response_model=SurveyDetail)
def get_survey(survey_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_survey(db, ctx, survey_id)


@router.put("/{survey_id}", response_model=SurveyDetail)
def update_survey(survey_id: uuid.UUID, body: SurveyWrite, db: DB, ctx: Auth):
    return svc.update_survey(db, ctx, survey_id, body)


@router.post("/{survey_id}/open", response_model=SurveyDetail)
def open_survey(survey_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.open_survey(db, ctx, survey_id)


@router.post("/{survey_id}/invite", response_model=InviteResult)
def invite_new(survey_id: uuid.UUID, db: DB, ctx: Auth):
    """Invite audience members who joined after the survey opened."""
    return svc.invite_new_members(db, ctx, survey_id)


@router.post("/{survey_id}/close", response_model=SurveyDetail)
def close_survey(survey_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.transition(db, ctx, survey_id, "close")


@router.post("/{survey_id}/archive", response_model=SurveyDetail)
def archive_survey(survey_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.transition(db, ctx, survey_id, "archive")


@router.post("/{survey_id}/assign", response_model=InviteResult, status_code=status.HTTP_201_CREATED)
def assign(survey_id: uuid.UUID, body: AssignIn, db: DB, ctx: Auth):
    """Invite the employee of an open offboarding to an exit survey."""
    return svc.assign_exit_survey(db, ctx, survey_id, body)


@router.get("/{survey_id}/form", response_model=SurveyForm)
def form(survey_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.form(db, ctx, survey_id)


@router.post("/{survey_id}/responses", response_model=MySurvey, status_code=status.HTTP_201_CREATED)
def respond(survey_id: uuid.UUID, body: ResponseIn, db: DB, ctx: Auth):
    return svc.respond(db, ctx, survey_id, body)


@router.get("/{survey_id}/results", response_model=SurveyResults)
def results(survey_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.results(db, ctx, survey_id)


@router.get("/{survey_id}/results.csv")
def results_csv(survey_id: uuid.UUID, db: DB, ctx: Auth):
    return csv_response("survey-results.csv", svc.results_rows(db, ctx, survey_id))


@router.get("/{survey_id}/responses", response_model=Page[IndividualResponse])
def responses(
    survey_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    """Individual answers of identifiable surveys (``surveys:responses:read``; audited)."""
    return svc.individual_responses(db, ctx, survey_id, page=page, page_size=page_size)


@router.get("/{survey_id}/responses.csv")
def responses_csv(survey_id: uuid.UUID, db: DB, ctx: Auth):
    return csv_response("survey-responses.csv", svc.individual_rows(db, ctx, survey_id))
