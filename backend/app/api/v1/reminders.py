"""Reminder rules (Strength plan: ``strength.advanced_notifications``)."""

from typing import Literal

from fastapi import APIRouter, Depends

from app.api.deps import DB, Auth, require, require_feature
from app.billing.features import REMINDER_RULES
from app.core.permissions import Perm
from app.schemas.reminders import ReminderRuleOut, ReminderRuleWrite
from app.services import reminder_service

router = APIRouter(
    prefix="/reminder-rules",
    tags=["reminders"],
    dependencies=[Depends(require_feature(REMINDER_RULES)), Depends(require(Perm.REMINDERS_MANAGE))],
)

Kind = Literal[
    "onboarding_task_due", "pending_approvals", "document_expiry", "asset_return_due", "survey_due", "travel_upcoming"
]


@router.get("", response_model=list[ReminderRuleOut])
def list_rules(db: DB, ctx: Auth):
    return reminder_service.list_rules(db, ctx)


@router.put(
    "/{kind}", response_model=ReminderRuleOut, dependencies=[Depends(require_feature(REMINDER_RULES, write=True))]
)
def save_rule(kind: Kind, body: ReminderRuleWrite, db: DB, ctx: Auth):
    return reminder_service.save_rule(db, ctx, kind, body)
