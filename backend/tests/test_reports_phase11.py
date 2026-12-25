"""Reporting, Phase 11 (increment 6): recruitment funnel, project delivery, payroll summary,
workflow runs and AI usage definitions (plan + module permission gated, aggregated, no sensitive
detail), and Excel/PDF output for queued runs with formula-safe cells and an audit trail."""

# ruff: noqa: F811
import io
from datetime import date, timedelta

from openpyxl import load_workbook
from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import AiRequest, AuditLog, ReportRun
from app.services import report_exports, report_library_service
from tests.conftest import auth_headers
from tests.test_recruitment import approved, candidate, grant

LIB = "/api/v1/reports/library"


def h(fx, role):
    return auth_headers(fx.users[role])


def defs(client, fx, role):
    return {d["key"]: d for d in client.get(f"{LIB}/definitions", headers=h(fx, role)).json()}


def run(client, db, fx, role, key, fmt="csv", filters=None):
    r = client.post(
        f"{LIB}/runs", json={"report_key": key, "format": fmt, "filters": filters or {}}, headers=h(fx, role)
    )
    assert r.status_code == 202, r.text
    report_library_service.process_runs(db)
    return r.json()["id"]


def test_new_definitions_follow_plan_and_permissions(client, db, acme):
    hr = defs(client, acme, R.HR_ADMIN)
    assert hr["recruitment_funnel"]["reason"] == "not_in_plan"
    assert hr["project_delivery"]["reason"] == "not_in_plan"
    assert hr["payroll_summary"]["reason"] == "no_permission"  # HR admin has no payroll:read
    assert hr["workflow_runs"]["available"] and hr["ai_usage"]["available"]
    assert defs(client, acme, R.PAYROLL_ADMIN)["payroll_summary"]["available"]
    assert defs(client, acme, R.HR_EXECUTIVE)["workflow_runs"]["reason"] == "no_permission"


def test_recruitment_funnel_counts_without_candidate_details(client, db, acme):
    grant(db, acme)
    req = approved(client, acme)
    c = candidate(client, acme)
    client.post(
        "/api/v1/recruitment/applications",
        json={"candidate_id": c["id"], "requisition_id": req["id"]},
        headers=h(acme, R.HR_EXECUTIVE),
    )
    r = client.post(f"{LIB}/preview", json={"report_key": "recruitment_funnel"}, headers=h(acme, R.HR_ADMIN)).json()
    assert r["rows"] == [[req["code"], "Backend Engineer", "", "approved", "2", "1", "1", "0", "0", "0", "0"]]
    assert "Arjun" not in str(r) and "arjun@example.org" not in str(r)


def test_project_delivery_excludes_budget(client, db, acme):
    from tests.test_projects import project, task  # noqa: PLC0415

    grant(db, acme, "projects.project_management")
    p = project(client, acme)
    task(client, acme, p["id"], due_date=(date.today() - timedelta(days=2)).isoformat())
    r = client.post(f"{LIB}/preview", json={"report_key": "project_delivery"}, headers=h(acme, R.HR_ADMIN)).json()
    assert r["rows"] == [["WEB", "Website", "", "planning", "", "1", "0", "1", "0", "0/0"]]
    assert not any("budget" in c.lower() for c in r["columns"])


def test_ai_usage_cost_only_with_admin_prices(client, db, acme):
    db.add(
        AiRequest(
            tenant_id=acme.org.id,
            kind="policy_question",
            status="answered",
            model="m",
            input_tokens=1_000_000,
            output_tokens=0,
        )
    )
    db.commit()
    r = client.post(f"{LIB}/preview", json={"report_key": "ai_usage"}, headers=h(acme, R.HR_ADMIN)).json()
    assert r["rows"][0][-1] == ""  # no prices: no cost
    grant(db, acme, "ai.policy_assistant")
    client.patch(
        "/api/v1/assistant/governance",
        json={"input_price_per_mtok": "2.5", "output_price_per_mtok": "10", "price_currency": "EUR"},
        headers=h(acme, R.HR_ADMIN),
    )
    r = client.post(f"{LIB}/preview", json={"report_key": "ai_usage"}, headers=h(acme, R.HR_ADMIN)).json()
    assert r["rows"][0][-1] == "2.5000 EUR"


def test_excel_and_pdf_runs_are_formula_safe_private_and_audited(client, db, acme):
    db.execute(
        acme.departments["ENG"]
        .__table__.update()
        .where(acme.departments["ENG"].__table__.c.id == acme.departments["ENG"].id)
        .values(name="=cmd|'/c calc'!A0")
    )
    db.commit()
    xlsx_id = run(client, db, acme, R.HR_ADMIN, "employee_directory", "xlsx")
    r = client.get(f"{LIB}/runs/{xlsx_id}/download", headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 200 and r.headers["content-type"] == report_exports.CONTENT_TYPES["xlsx"]
    assert '.xlsx"' in r.headers["content-disposition"]
    ws = load_workbook(io.BytesIO(r.content)).active
    cells = [c.value for row in ws.iter_rows() for c in row]
    assert "'=cmd|'/c calc'!A0" in cells and not any(str(v).startswith("=") for v in cells if v)
    assert ws.max_row == 11  # header + 10 employees

    pdf_id = run(client, db, acme, R.HR_ADMIN, "employee_directory", "pdf")
    r = client.get(f"{LIB}/runs/{pdf_id}/download", headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and r.headers["content-type"] == "application/pdf"
    # Only the requester can download; formats are recorded and audited.
    assert client.get(f"{LIB}/runs/{pdf_id}/download", headers=h(acme, R.COMPANY_ADMIN)).status_code == 404
    assert db.get(ReportRun, pdf_id).format == "pdf"
    logged = db.scalars(
        select(AuditLog).where(AuditLog.action == "report.run_requested", AuditLog.tenant_id == acme.org.id)
    )
    assert {(a.meta or {}).get("format") for a in logged} >= {"xlsx", "pdf"}


def test_pdf_is_limited_and_says_so(client, db, acme, monkeypatch):
    monkeypatch.setattr(report_exports, "PDF_MAX_ROWS", 3)
    run_id = run(client, db, acme, R.HR_ADMIN, "employee_directory", "pdf")
    r = db.get(ReportRun, run_id)
    assert r.status == "failed" and "use CSV or Excel" in r.error


def test_unknown_format_is_rejected(client, acme):
    r = client.post(
        f"{LIB}/runs", json={"report_key": "employee_directory", "format": "docx"}, headers=h(acme, R.HR_ADMIN)
    )
    assert r.status_code == 422
