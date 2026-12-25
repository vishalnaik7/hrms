"""Onboarding/offboarding templates, generation, progress dashboards and overdue reports
(Strength plan: ``strength.advanced_onboarding``)."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import DB, Auth, require_feature
from app.api.v1.attendance import csv_response
from app.billing.features import ONBOARDING_TEMPLATES
from app.schemas.common import Page
from app.schemas.templates import (
    ActivityItem,
    GenerateRequest,
    GenerateResult,
    OnboardingDashboard,
    OverdueTaskRow,
    TemplateCreate,
    TemplateDetail,
    TemplateMatch,
    TemplateSummary,
    TemplateUpdate,
    VersionCreate,
)
from app.services import template_service as svc

KindName = Literal["onboarding", "offboarding"]
TemplateKindName = Literal["onboarding", "offboarding", "preboarding"]

feature = [Depends(require_feature(ONBOARDING_TEMPLATES))]
write = [Depends(require_feature(ONBOARDING_TEMPLATES, write=True))]

templates = APIRouter(prefix="/checklist-templates", tags=["templates"], dependencies=feature)


@templates.get("", response_model=list[TemplateSummary])
def list_templates(db: DB, ctx: Auth, kind: TemplateKindName = "onboarding", include_archived: bool = False):
    return svc.list_templates(db, ctx, kind, include_archived=include_archived)


@templates.post("", response_model=TemplateDetail, status_code=status.HTTP_201_CREATED, dependencies=write)
def create_template(body: TemplateCreate, db: DB, ctx: Auth):
    return svc.create_template(db, ctx, body)


@templates.get("/match", response_model=TemplateMatch)
def match(db: DB, ctx: Auth, employee_id: uuid.UUID, kind: KindName = "onboarding"):
    return TemplateMatch(template=svc.match_for_employee(db, ctx, kind, employee_id))


@templates.get("/{template_id}", response_model=TemplateDetail)
def get_template(template_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_template(db, ctx, template_id)


@templates.put("/{template_id}", response_model=TemplateDetail, dependencies=write)
def update_template(template_id: uuid.UUID, body: TemplateUpdate, db: DB, ctx: Auth):
    return svc.update_template(db, ctx, template_id, body)


@templates.post("/{template_id}/versions", response_model=TemplateDetail, dependencies=write)
def create_version(template_id: uuid.UUID, body: VersionCreate, db: DB, ctx: Auth):
    return svc.create_version(db, ctx, template_id, body)


def _kind_router(kind: KindName) -> APIRouter:
    """Static paths under /onboarding and /offboarding; included before the checklist routers
    so they are not taken for record ids."""
    router = APIRouter(prefix=f"/{kind}", tags=[kind], dependencies=feature)

    @router.get("/dashboard", response_model=OnboardingDashboard)
    def dashboard(db: DB, ctx: Auth):
        return svc.dashboard(db, ctx, kind)

    @router.get("/overdue-tasks", response_model=Page[OverdueTaskRow])
    def overdue(
        db: DB, ctx: Auth, page: Annotated[int, Query(ge=1)] = 1, page_size: Annotated[int, Query(ge=1, le=100)] = 25
    ):
        return svc.overdue_tasks(db, ctx, kind, page=page, page_size=page_size)

    @router.get("/overdue-tasks.csv")
    def overdue_csv(db: DB, ctx: Auth):
        return csv_response(f"{kind}-overdue-tasks.csv", svc.overdue_csv(db, ctx, kind))

    @router.post("/{record_id}/generate-tasks", response_model=GenerateResult, dependencies=write)
    def generate(record_id: uuid.UUID, body: GenerateRequest, db: DB, ctx: Auth):
        return svc.generate(db, ctx, kind, record_id, body.template_id)

    @router.get("/{record_id}/activity", response_model=list[ActivityItem])
    def activity(record_id: uuid.UUID, db: DB, ctx: Auth):
        return svc.activity(db, ctx, kind, record_id)

    return router


onboarding_extra = _kind_router("onboarding")
offboarding_extra = _kind_router("offboarding")
