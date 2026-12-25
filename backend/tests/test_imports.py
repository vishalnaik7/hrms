"""Bulk user import: parsing, validation, preview, confirmation, processing, limits,
error reports (formula-safe), retry and tenant isolation."""

import csv
import io

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import Employee, TenantMembership, User, UserImport, UserInvitation
from app.services import import_service
from tests.conftest import auth_headers

R = RoleCode
HEADER = "email,first_name,last_name,role,employee_code,department_code,location_code,designation,manager_email,date_of_joining,employment_type"


def upload(client, actor, text: str, name: str = "users.csv"):
    return client.post(
        "/api/v1/company/imports",
        files={"file": (name, text.encode("utf-8"), "text/csv")},
        headers=auth_headers(actor),
    )


@pytest.fixture
def admin(acme):
    return acme.users[R.COMPANY_ADMIN]


def rows(client, actor, import_id, status=None):
    params = {"page_size": 100, **({"status": status} if status else {})}
    return client.get(f"/api/v1/company/imports/{import_id}/rows", params=params, headers=auth_headers(actor)).json()


class TestParsing:
    def test_template_downloads(self, client, admin):
        r = client.get("/api/v1/company/imports/template.csv", headers=auth_headers(admin))
        assert r.status_code == 200 and r.text.splitlines()[0] == HEADER
        assert "attachment" in r.headers["content-disposition"]

    @pytest.mark.parametrize(
        "content,message",
        [
            ("", "empty"),
            ("first_name,last_name\nA,B\n", "Missing required column"),
            ("email,email,first_name,last_name\n", "duplicate"),
            ("email,first_name,last_name\n", "no data rows"),
            ('email,first_name,last_name\n"unterminated,A,B\n', "malformed"),
        ],
    )
    def test_malformed_files(self, client, admin, content, message):
        r = upload(client, admin, content)
        assert r.status_code == 422 and message.lower() in r.json()["error"]["message"].lower()

    def test_non_utf8_and_binary(self, client, admin):
        r = client.post(
            "/api/v1/company/imports",
            files={
                "file": ("u.csv", "email,first_name,last_name\nzoë@example.com,Z,O\n".encode("latin-1"), "text/csv")
            },
            headers=auth_headers(admin),
        )
        assert r.status_code == 422 and "UTF-8" in r.json()["error"]["message"]
        r = client.post(
            "/api/v1/company/imports",
            files={"file": ("x.csv", b"\x00\x01\x02", "text/csv")},
            headers=auth_headers(admin),
        )
        assert r.status_code == 422

    def test_row_and_size_caps(self, client, admin, monkeypatch):
        from app.core.config import get_settings

        monkeypatch.setattr(get_settings(), "import_max_rows", 2)
        text = "email,first_name,last_name\n" + "".join(f"u{i}@example.com,A,B\n" for i in range(3))
        r = upload(client, admin, text)
        assert r.status_code == 422 and "more than 2 rows" in r.json()["error"]["message"]
        monkeypatch.setattr(get_settings(), "import_max_bytes", 50)
        r = upload(client, admin, "email,first_name,last_name\n" + "a@example.com,A,B\n" * 5)
        assert r.status_code == 413

    def test_tenant_column_in_file_is_ignored(self, client, db, acme, admin, globex):
        text = f"email,first_name,last_name,tenant_id\nt@example.com,T,T,{globex.org.id}\n"
        r = upload(client, admin, text)
        assert r.status_code == 201 and r.json()["ignored_columns"] == ["tenant_id"]
        imp = db.get(UserImport, r.json()["id"])
        assert imp.tenant_id == acme.org.id


class TestValidation:
    def test_row_errors_are_reported_per_row(self, client, db, acme, admin):
        existing = acme.users[R.FINANCE].email
        text = "\n".join(
            [
                HEADER,
                "ok@example.com,Ok,Person,Employee,,ENG,HQ,Engineer,,2026-01-05,full_time",
                "not-an-email,Bad,Email,,,,,,,,",
                "ok@example.com,Dup,Row,,,,,,,,",
                "nodept@example.com,No,Dept,,,NOPE,,,,,",
                f"{existing},Already,Member,,,,,,,,",
                "boss@example.com,Big,Boss,Company Admin,,,,,,,",
                "date@example.com,Bad,Date,,,,,,,05/01/2026,",
                "type@example.com,Bad,Type,,,,,,,,permanent",
                "mgr@example.com,Bad,Manager,,,,,,nobody@example.com,,",
                ",,,,,,,,,,",  # blank lines are skipped
            ]
        )
        r = upload(client, acme.users[R.HR_ADMIN], text)
        assert r.status_code == 201
        body = r.json()
        assert body["total_rows"] == 9 and body["valid_rows"] == 1 and body["invalid_rows"] == 8
        errors = {
            row["row_number"]: row["errors"][0]["field"] for row in rows(client, admin, body["id"], "invalid")["items"]
        }
        assert errors == {
            2: "email",
            3: "email",
            4: "department_code",
            5: "email",
            6: "role",  # HR Admin cannot grant Company Admin
            7: "date_of_joining",
            8: "employment_type",
            9: "manager_email",
        }
        # Nothing was created yet.
        assert db.scalar(select(User).where(User.normalized_email == "ok@example.com")) is None

    def test_existing_employee_is_linked_not_duplicated(self, client, acme, admin):
        outsider = acme.employees["outsider"]
        r = upload(client, admin, f"email,first_name,last_name\n{outsider.work_email},Omar,Outsider\n")
        row = rows(client, admin, r.json()["id"])["items"][0]
        assert row["status"] == "pending" and row["action"].startswith(f"Link employee {outsider.employee_code}")
        assert r.json()["new_employees"] == 0


class TestProcessing:
    def test_confirm_and_process(self, client, db, acme, admin, outbox):
        text = "\n".join(
            [
                HEADER,
                "lead@example.com,Lena,Lead,Manager,,ENG,HQ,Engineer,,2026-01-05,full_time",
                "dev@example.com,Dev,One,Employee,,ENG,HQ,,lead@example.com,,",
                f"{acme.employees['outsider'].work_email},Omar,Outsider,,,,,,,,",
                "bad@@example.com,Bad,Row,,,,,,,,",
            ]
        )
        imp = upload(client, admin, text).json()
        r = client.post(
            f"/api/v1/company/imports/{imp['id']}/confirm", json={"send_invitations": True}, headers=auth_headers(admin)
        )
        assert r.status_code == 200 and r.json()["status"] == "queued"
        assert import_service.process_pending(db) == 1
        done = client.get(f"/api/v1/company/imports/{imp['id']}", headers=auth_headers(admin)).json()
        assert done["status"] == "completed" and done["succeeded_rows"] == 3 and done["failed_rows"] == 0
        assert len([m for m in outbox if m.kind == "invitation"]) == 3
        # Second pass linked the in-file manager.
        lead = db.scalar(select(Employee).where(Employee.work_email == "lead@example.com"))
        dev = db.scalar(select(Employee).where(Employee.work_email == "dev@example.com"))
        assert dev.manager_id == lead.id and lead.employee_code.startswith("EMP")
        invited = db.scalars(select(UserInvitation).where(UserInvitation.import_id == imp["id"])).all()
        assert len(invited) == 3
        memberships = db.scalars(
            select(TenantMembership).where(TenantMembership.id.in_([i.membership_id for i in invited]))
        ).all()
        assert {m.status for m in memberships} == {"invited"}

    def test_plan_limit_fails_rows_beyond_it(self, client, db, acme, admin):
        from tests.test_entitlements import override

        live = db.query(Employee).filter(Employee.tenant_id == acme.org.id, Employee.archived_at.is_(None)).count()
        override(db, acme, limit_key="employees", limit_value=live + 2)
        text = "email,first_name,last_name\n" + "".join(f"cap{i}@example.com,Cap,{i}\n" for i in range(4))
        imp = upload(client, admin, text).json()
        assert imp["employee_slots_left"] == 2 and imp["new_employees"] == 4
        client.post(f"/api/v1/company/imports/{imp['id']}/confirm", json={}, headers=auth_headers(admin))
        import_service.process_pending(db)
        done = client.get(f"/api/v1/company/imports/{imp['id']}", headers=auth_headers(admin)).json()
        assert done["succeeded_rows"] == 2 and done["failed_rows"] == 2
        assert (
            db.query(Employee).filter(Employee.tenant_id == acme.org.id, Employee.archived_at.is_(None)).count()
            == live + 2
        )
        # Raise the limit and retry only the failed rows.
        override(db, acme, limit_key="employees", limit_value=live + 10)
        r = client.post(f"/api/v1/company/imports/{imp['id']}/retry", headers=auth_headers(admin))
        assert r.status_code == 200 and r.json()["status"] == "queued"
        import_service.process_pending(db)
        done = client.get(f"/api/v1/company/imports/{imp['id']}", headers=auth_headers(admin)).json()
        assert done["succeeded_rows"] == 4 and done["failed_rows"] == 0

    def test_confirmer_losing_access_stops_the_import(self, client, db, acme, admin):
        hr = acme.users[R.HR_ADMIN]
        imp = upload(client, hr, "email,first_name,last_name\nlost@example.com,Lost,Access\n").json()
        client.post(f"/api/v1/company/imports/{imp['id']}/confirm", json={}, headers=auth_headers(hr))
        client.post(f"/api/v1/company/users/{hr.id}/deactivate", json={}, headers=auth_headers(admin))
        import_service.process_pending(db)
        done = client.get(f"/api/v1/company/imports/{imp['id']}", headers=auth_headers(admin)).json()
        assert done["status"] == "failed" and "no longer has access" in done["last_error"]
        assert db.scalar(select(User).where(User.normalized_email == "lost@example.com")) is None

    def test_cancel_and_state_rules(self, client, admin):
        imp = upload(client, admin, "email,first_name,last_name\nc@example.com,C,C\n").json()
        r = client.post(f"/api/v1/company/imports/{imp['id']}/cancel", headers=auth_headers(admin))
        assert r.json()["status"] == "cancelled"
        assert (
            client.post(
                f"/api/v1/company/imports/{imp['id']}/confirm", json={}, headers=auth_headers(admin)
            ).status_code
            == 409
        )

    def test_nothing_to_confirm(self, client, admin):
        imp = upload(client, admin, "email,first_name,last_name\nbad,,\n").json()
        r = client.post(f"/api/v1/company/imports/{imp['id']}/confirm", json={}, headers=auth_headers(admin))
        assert r.status_code == 409


class TestErrorReport:
    def test_formula_cells_are_escaped(self, client, admin):
        text = 'email,first_name,last_name\n=HYPERLINK("http://evil"),+SUM(A1),-1\n@x,\t=1,ok\n'
        imp = upload(client, admin, text).json()
        r = client.get(f"/api/v1/company/imports/{imp['id']}/errors.csv", headers=auth_headers(admin))
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
        parsed = list(csv.reader(io.StringIO(r.text)))
        assert parsed[0][0] == "row" and parsed[0][-1] == "errors"
        cells = [c for row in parsed[1:] for c in row[1:] if c]
        assert all(not c.startswith(("=", "+", "-", "@", "\t")) for c in cells)
        assert '\'=HYPERLINK("http://evil")' in cells

    def test_safe_cell(self):
        assert import_service.safe_cell("=1+1") == "'=1+1"
        assert import_service.safe_cell("plain") == "plain"
        assert import_service.safe_cell(None) == ""


class TestAccess:
    def test_requires_users_invite(self, client, acme):
        r = upload(client, acme.users[R.HR_EXECUTIVE], "email,first_name,last_name\na@example.com,A,B\n")
        assert r.status_code == 403

    def test_imports_are_tenant_private(self, client, acme, admin, globex):
        imp = upload(client, admin, "email,first_name,last_name\np@example.com,P,P\n").json()
        h = auth_headers(globex.users[R.COMPANY_ADMIN])
        assert client.get(f"/api/v1/company/imports/{imp['id']}", headers=h).status_code == 404
        assert client.get(f"/api/v1/company/imports/{imp['id']}/errors.csv", headers=h).status_code == 404
        assert client.post(f"/api/v1/company/imports/{imp['id']}/confirm", json={}, headers=h).status_code == 404
        assert client.get("/api/v1/company/imports", headers=h).json()["total"] == 0

    def test_upload_rate_limit(self, client, admin, monkeypatch):
        from app.core.config import get_settings

        monkeypatch.setattr(get_settings(), "imports_per_tenant_per_hour", 1)
        assert upload(client, admin, "email,first_name,last_name\na1@example.com,A,B\n").status_code == 201
        assert upload(client, admin, "email,first_name,last_name\na2@example.com,A,B\n").status_code == 429
