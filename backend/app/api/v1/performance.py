"""Performance management, learning and engagement APIs (Phase 14). Plan features are checked in
the services (goals, reviews and learning are separate features); permissions and the
employee/manager/HR relationship are checked per record."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import DB, Auth
from app.services import engagement_service, learning_service
from app.services import performance_service as svc

router = APIRouter(tags=["performance"])
Rating = Annotated[int, Field(ge=1, le=5)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KeyResultIn(_Strict):
    id: uuid.UUID | None = None
    title: str = Field(min_length=2, max_length=200)
    start_value: Decimal = Decimal(0)
    target_value: Decimal
    current_value: Decimal | None = None
    unit: str | None = Field(default=None, max_length=20)


class GoalCreate(_Strict):
    employee_id: uuid.UUID | None = None
    cycle_id: uuid.UUID | None = None
    parent_goal_id: uuid.UUID | None = None
    title: str = Field(min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    weight: int = Field(default=0, ge=0, le=100)
    due_date: date | None = None
    key_results: list[KeyResultIn] = Field(default_factory=list, max_length=10)


class GoalUpdate(_Strict):
    version: int | None = None
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    weight: int | None = Field(default=None, ge=0, le=100)
    due_date: date | None = None
    parent_goal_id: uuid.UUID | None = None
    progress: int | None = Field(default=None, ge=0, le=100)
    status: Literal["active", "completed", "cancelled"] | None = None
    key_results: list[KeyResultIn] | None = Field(default=None, max_length=10)


class Competency(_Strict):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{1,39}$")
    label: str = Field(min_length=2, max_length=80)


class CycleIn(_Strict):
    name: str = Field(min_length=3, max_length=120)
    kind: Literal["quarterly", "annual", "custom"]
    period_start: date
    period_end: date
    self_review_due: date | None = None
    manager_review_due: date | None = None
    competencies: list[Competency] = Field(default_factory=list, max_length=12)
    department_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)


class SelfIn(_Strict):
    summary: str = Field(min_length=10, max_length=8000)
    competencies: dict[str, Rating] = Field(default_factory=dict)


class ManagerIn(SelfIn):
    rating: Rating


class CalibrateIn(_Strict):
    final_rating: Rating
    note: str | None = Field(default=None, max_length=1000)


class FeedbackRequestIn(_Strict):
    user_ids: list[uuid.UUID] = Field(min_length=1, max_length=10)
    relationship: Literal["peer", "direct_report", "manager", "other"] = "peer"


class FeedbackIn(_Strict):
    ratings: dict[str, Rating] = Field(default_factory=dict)
    comments: str | None = Field(default=None, max_length=4000)


class Objective(_Strict):
    title: str = Field(min_length=3, max_length=200)
    measure: str = Field(min_length=3, max_length=500)


class PlanCreate(_Strict):
    employee_id: uuid.UUID
    review_id: uuid.UUID | None = None
    reason: str = Field(min_length=10, max_length=4000)
    objectives: list[Objective] = Field(min_length=1, max_length=10)
    start_date: date
    end_date: date


class PlanActionIn(_Strict):
    note: str | None = Field(default=None, max_length=4000)
    end_date: date | None = None
    objectives_met: list[bool] | None = Field(default=None, max_length=10)


class SkillLevel(_Strict):
    skill: str = Field(min_length=2, max_length=80)
    level: Rating


# --- Goals --------------------------------------------------------------------------------


@router.get("/goals")
def list_goals(
    db: DB,
    ctx: Auth,
    employee_id: uuid.UUID | None = None,
    cycle_id: uuid.UUID | None = None,
    scope: Literal["mine", "team", "all"] = "mine",
) -> list[dict]:
    return svc.list_goals(db, ctx, employee_id=employee_id, cycle_id=cycle_id, scope=scope)


@router.post("/goals", status_code=status.HTTP_201_CREATED)
def create_goal(body: GoalCreate, db: DB, ctx: Auth) -> dict:
    return svc.create_goal(db, ctx, body.model_dump())


@router.patch("/goals/{goal_id}")
def update_goal(goal_id: uuid.UUID, body: GoalUpdate, db: DB, ctx: Auth) -> dict:
    return svc.update_goal(db, ctx, goal_id, body.model_dump(exclude_unset=True))


# --- Cycles and reviews -------------------------------------------------------------------


@router.get("/performance/cycles")
def list_cycles(db: DB, ctx: Auth) -> list[dict]:
    return svc.list_cycles(db, ctx)


@router.post("/performance/cycles", status_code=status.HTTP_201_CREATED)
def create_cycle(body: CycleIn, db: DB, ctx: Auth) -> dict:
    return svc.save_cycle(db, ctx, body.model_dump())


@router.put("/performance/cycles/{cycle_id}")
def update_cycle(cycle_id: uuid.UUID, body: CycleIn, db: DB, ctx: Auth) -> dict:
    return svc.save_cycle(db, ctx, body.model_dump(), cycle_id)


@router.post("/performance/cycles/{cycle_id}/{action}")
def cycle_action(cycle_id: uuid.UUID, action: Literal["launch", "calibrate", "close"], db: DB, ctx: Auth) -> dict:
    return svc.cycle_action(db, ctx, cycle_id, action)


@router.get("/performance/cycles/{cycle_id}/calibration")
def calibration(cycle_id: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.calibration_view(db, ctx, cycle_id)


@router.get("/performance/reviews")
def list_reviews(
    db: DB,
    ctx: Auth,
    cycle_id: uuid.UUID | None = None,
    scope: Literal["mine", "team", "all"] = "mine",
    status_: Annotated[str | None, Query(alias="status", max_length=16)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict:
    return svc.list_reviews(db, ctx, cycle_id=cycle_id, scope=scope, status=status_, page=page, page_size=page_size)


@router.get("/performance/reviews/{review_id}")
def get_review(review_id: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.get_review(db, ctx, review_id)


@router.post("/performance/reviews/{review_id}/self")
def submit_self(review_id: uuid.UUID, body: SelfIn, db: DB, ctx: Auth) -> dict:
    return svc.submit_self(db, ctx, review_id, body.model_dump())


@router.post("/performance/reviews/{review_id}/manager")
def submit_manager(review_id: uuid.UUID, body: ManagerIn, db: DB, ctx: Auth) -> dict:
    return svc.submit_manager(db, ctx, review_id, body.model_dump())


@router.post("/performance/reviews/{review_id}/calibrate")
def calibrate(review_id: uuid.UUID, body: CalibrateIn, db: DB, ctx: Auth) -> dict:
    return svc.calibrate(db, ctx, review_id, body.final_rating, body.note)


@router.post("/performance/reviews/{review_id}/acknowledge")
def acknowledge(review_id: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.acknowledge(db, ctx, review_id)


@router.post("/performance/reviews/{review_id}/feedback-requests")
def request_feedback(review_id: uuid.UUID, body: FeedbackRequestIn, db: DB, ctx: Auth) -> dict:
    return svc.request_feedback(db, ctx, review_id, body.user_ids, body.relationship)


@router.get("/performance/reviews/{review_id}/feedback-candidates")
def feedback_candidates(
    review_id: uuid.UUID, db: DB, ctx: Auth, q: Annotated[str, Query(max_length=60)] = ""
) -> list[dict]:
    """Colleagues to ask for feedback (name and department only; search of 2+ characters)."""
    return svc.feedback_candidates(db, ctx, review_id, q)


@router.get("/performance/feedback")
def my_feedback_requests(db: DB, ctx: Auth) -> list[dict]:
    """360 feedback others asked the caller for."""
    return svc.my_feedback_requests(db, ctx)


@router.post("/performance/feedback/{feedback_id}")
def give_feedback(feedback_id: uuid.UUID, body: FeedbackIn, db: DB, ctx: Auth) -> dict:
    return svc.answer_feedback(db, ctx, feedback_id, body.model_dump())


@router.post("/performance/feedback/{feedback_id}/decline")
def decline_feedback(feedback_id: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.answer_feedback(db, ctx, feedback_id, None)


# --- Improvement plans --------------------------------------------------------------------


@router.get("/performance/plans")
def list_plans(db: DB, ctx: Auth, employee_id: uuid.UUID | None = None) -> list[dict]:
    return svc.list_plans(db, ctx, employee_id)


@router.post("/performance/plans", status_code=status.HTTP_201_CREATED)
def create_plan(body: PlanCreate, db: DB, ctx: Auth) -> dict:
    return svc.create_plan(db, ctx, body.model_dump())


@router.get("/performance/plans/{plan_id}")
def get_plan(plan_id: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.get_plan(db, ctx, plan_id)


@router.post("/performance/plans/{plan_id}/{action}")
def plan_action(
    plan_id: uuid.UUID,
    action: Literal["activate", "extend", "succeed", "not_met", "cancel", "acknowledge", "checkin"],
    body: PlanActionIn,
    db: DB,
    ctx: Auth,
) -> dict:
    """Outcomes are recorded for people to act on; nothing changes pay or employment automatically."""
    return svc.plan_action(db, ctx, plan_id, action, body.model_dump())


# --- Skills -------------------------------------------------------------------------------


@router.put("/performance/skill-requirements/{designation_id}")
def set_requirements(designation_id: uuid.UUID, body: list[SkillLevel], db: DB, ctx: Auth) -> list[dict]:
    return svc.set_requirements(db, ctx, designation_id, [s.model_dump() for s in body])


@router.put("/employees/{employee_id}/skills")
def set_skill(employee_id: uuid.UUID, body: SkillLevel, db: DB, ctx: Auth) -> dict:
    return svc.set_skill(db, ctx, employee_id, body.skill, body.level)


@router.get("/employees/{employee_id}/skills-gap")
def skills_gap(employee_id: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.skills_gap(db, ctx, employee_id)


# --- Learning -----------------------------------------------------------------------------


class SkillGain(_Strict):
    skill: str = Field(min_length=2, max_length=80)
    level: Rating


class CourseIn(_Strict):
    title: str = Field(min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=8000)
    category: str | None = Field(default=None, max_length=60)
    format: Literal["online", "classroom", "external", "video"] = "online"
    duration_hours: Decimal | None = Field(default=None, ge=0, le=10000)
    provider: str | None = Field(default=None, max_length=120)
    url: str | None = Field(default=None, max_length=500, pattern=r"^https://")
    skills: list[SkillGain] = Field(default_factory=list, max_length=20)
    status: Literal["draft", "published", "archived"] | None = None
    certificate_validity_months: int | None = Field(default=None, ge=1, le=120)


class EnrolIn(_Strict):
    employee_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5000)
    department_id: uuid.UUID | None = None
    due_date: date | None = None


class EnrolmentUpdate(_Strict):
    action: Literal["progress", "complete", "cancel"]
    progress: int | None = Field(default=None, ge=0, le=100)
    score: Decimal | None = Field(default=None, ge=0, le=100)


@router.get("/learning/courses")
def list_courses(
    db: DB,
    ctx: Auth,
    q: Annotated[str | None, Query(max_length=100)] = None,
    status_: Annotated[Literal["draft", "published", "archived"] | None, Query(alias="status")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict:
    return learning_service.list_courses(db, ctx, q=q, status=status_, page=page, page_size=page_size)


@router.post("/learning/courses", status_code=status.HTTP_201_CREATED)
def create_course(body: CourseIn, db: DB, ctx: Auth) -> dict:
    return learning_service.save_course(db, ctx, body.model_dump(exclude_unset=True))


@router.patch("/learning/courses/{course_id}")
def update_course(course_id: uuid.UUID, body: CourseIn, db: DB, ctx: Auth) -> dict:
    return learning_service.save_course(db, ctx, body.model_dump(exclude_unset=True), course_id)


@router.post("/learning/courses/{course_id}/enrolments", status_code=status.HTTP_201_CREATED)
def enrol(course_id: uuid.UUID, body: EnrolIn, db: DB, ctx: Auth) -> list[dict]:
    """Empty body: enrol yourself. ``employee_ids``/``department_id``: assign (HR or own team)."""
    return learning_service.enrol(db, ctx, course_id, body.model_dump())


@router.get("/learning/enrolments")
def list_enrolments(
    db: DB,
    ctx: Auth,
    scope: Literal["mine", "team", "all"] = "mine",
    employee_id: uuid.UUID | None = None,
    course_id: uuid.UUID | None = None,
    status_: Annotated[
        Literal["enrolled", "in_progress", "completed", "cancelled"] | None, Query(alias="status")
    ] = None,
    overdue: bool = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict:
    return learning_service.list_enrolments(
        db,
        ctx,
        scope=scope,
        employee_id=employee_id,
        course_id=course_id,
        status=status_,
        overdue=overdue,
        page=page,
        page_size=page_size,
    )


@router.patch("/learning/enrolments/{enrolment_id}")
def update_enrolment(enrolment_id: uuid.UUID, body: EnrolmentUpdate, db: DB, ctx: Auth) -> dict:
    if body.action == "progress" and body.progress is None:
        from app.core.errors import ValidationFailedError  # noqa: PLC0415

        raise ValidationFailedError("Give the progress")
    return learning_service.update_enrolment(db, ctx, enrolment_id, body.model_dump())


@router.get("/learning/dashboard")
def learning_dashboard(db: DB, ctx: Auth) -> dict:
    """Completion and overdue training for the caller's team (or the company for HR)."""
    return learning_service.team_dashboard(db, ctx)


# --- Engagement ---------------------------------------------------------------------------


class ActionItem(_Strict):
    title: str = Field(min_length=3, max_length=200)
    owner_user_id: uuid.UUID | None = None
    due_date: date | None = None
    done: bool = False


class ActionPlanIn(_Strict):
    survey_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    title: str = Field(min_length=3, max_length=200)
    finding: str = Field(min_length=10, max_length=4000)
    actions: list[ActionItem] = Field(default_factory=list, max_length=30)
    owner_user_id: uuid.UUID | None = None
    status: Literal["open", "in_progress", "done", "cancelled"] | None = None


@router.get("/engagement/trend")
def engagement_trend(db: DB, ctx: Auth) -> dict:
    return engagement_service.trend(db, ctx)


@router.get("/engagement/surveys/{survey_id}/departments")
def engagement_departments(survey_id: uuid.UUID, db: DB, ctx: Auth) -> dict:
    """Per-department score for one survey (named responses, minimum group size enforced)."""
    return engagement_service.department_scores(db, ctx, survey_id)


@router.get("/engagement/action-plans")
def list_action_plans(
    db: DB, ctx: Auth, status_: Annotated[str | None, Query(alias="status", max_length=12)] = None
) -> list[dict]:
    return engagement_service.list_plans(db, ctx, status_)


@router.post("/engagement/action-plans", status_code=status.HTTP_201_CREATED)
def create_action_plan(body: ActionPlanIn, db: DB, ctx: Auth) -> dict:
    return engagement_service.save_plan(db, ctx, body.model_dump())


@router.put("/engagement/action-plans/{plan_id}")
def update_action_plan(plan_id: uuid.UUID, body: ActionPlanIn, db: DB, ctx: Auth) -> dict:
    return engagement_service.save_plan(db, ctx, body.model_dump(), plan_id)
