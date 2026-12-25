"""Phase 16: production readiness.

Covers:
- staging/production settings rules;
- secret files;
- API docs switch;
- release version;
- token-protected metrics;
- worker heartbeat;
- the pre-deploy check;
- error-tracking scrubbing.
"""

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core import error_tracking
from app.core.config import Settings, get_settings, load_secret_files
from app.scripts import predeploy_check, worker_health
from app.services import metrics_service

SECRET = "x" * 40
PROD_OK = dict(
    environment="production",
    jwt_secret=SECRET,
    secrets_encryption_key=SECRET,
    cookie_secure=True,
    public_url_scheme="https",
    public_url_port="",
    tenant_base_domains=["hr.example.com"],
    platform_hosts=["admin.hr.example.com"],
    email_backend="smtp",
    billing_provider="",
    document_scanner="clamav",
    storage_backend="s3",
    database_url="postgresql+psycopg://hrms:Own3rPass@db:5432/hrms",
    app_database_url="postgresql+psycopg://hrms_app:App9Pass@db:5432/hrms",
    cors_origins=["https://admin.hr.example.com"],
    esignature_providers=[],
)


def _settings(**overrides) -> Settings:
    # _env_file=None: only the given values, never a developer's .env.
    return Settings(_env_file=None, **{**PROD_OK, **overrides})  # type: ignore[call-arg]


class TestEnvironments:
    def test_production_baseline_is_valid(self):
        s = _settings()
        assert s.production_like and not s.docs_enabled

    def test_staging_runs_the_production_checks(self):
        with pytest.raises(ValidationError, match="JWT_SECRET"):
            _settings(environment="staging", jwt_secret="short")
        with pytest.raises(ValidationError, match="COOKIE_SECURE"):
            _settings(environment="staging", cookie_secure=False)
        with pytest.raises(ValidationError, match="APP_DATABASE_URL"):
            _settings(environment="staging", app_database_url=PROD_OK["database_url"])
        with pytest.raises(ValidationError, match="DOCUMENT_SCANNER"):
            _settings(environment="staging", document_scanner="none")

    def test_staging_allows_the_payment_simulator_but_production_does_not(self):
        assert _settings(environment="staging", billing_provider="mock").billing_provider == "mock"
        with pytest.raises(ValidationError, match="BILLING_PROVIDER=mock"):
            _settings(billing_provider="mock")

    def test_live_razorpay_stays_refused_everywhere(self):
        with pytest.raises(ValidationError, match="RAZORPAY_MODE=live"):
            _settings(
                environment="staging",
                billing_provider="razorpay",
                razorpay_mode="live",
                razorpay_key_id="rzp_live_x",
                razorpay_key_secret="s",
                razorpay_webhook_secret="w",
            )

    def test_short_metrics_token_refused(self):
        with pytest.raises(ValidationError, match="METRICS_TOKEN"):
            _settings(metrics_token="short")
        assert _settings(metrics_token="m" * 32).metrics_token

    def test_docs_switch(self):
        assert _settings(api_docs_enabled=True).docs_enabled
        assert Settings(_env_file=None, environment="development").docs_enabled  # type: ignore[call-arg]


class TestSecretFiles:
    def test_file_supplies_value_and_explicit_value_wins(self, tmp_path: Path):
        (tmp_path / "jwt").write_text("  from-file-secret-value \n", encoding="utf-8")
        (tmp_path / "key").write_text("file-key", encoding="utf-8")
        env = {
            "JWT_SECRET_FILE": str(tmp_path / "jwt"),
            "SECRETS_ENCRYPTION_KEY_FILE": str(tmp_path / "key"),
            "SECRETS_ENCRYPTION_KEY": "explicit",
            "UNRELATED_FILE": str(tmp_path / "nope"),
        }
        loaded = load_secret_files(env)
        assert loaded == ["JWT_SECRET"]
        assert env["JWT_SECRET"] == "from-file-secret-value"
        assert env["SECRETS_ENCRYPTION_KEY"] == "explicit"

    def test_unreadable_file_fails_without_echoing_a_value(self, tmp_path: Path):
        with pytest.raises(ValueError, match="JWT_SECRET_FILE") as exc:
            load_secret_files({"JWT_SECRET_FILE": str(tmp_path / "missing")})
        assert str(tmp_path) not in str(exc.value)


class TestVersionAndDocs:
    def test_live_reports_version(self, client, monkeypatch):
        monkeypatch.setattr(get_settings(), "app_version", "v16.0.0-test")
        body = client.get("/health/live").json()
        assert body == {"status": "ok", "version": "v16.0.0-test"}

    def test_docs_off_when_disabled(self, monkeypatch):
        from app import main  # noqa: PLC0415

        monkeypatch.setattr(get_settings(), "api_docs_enabled", False)
        with TestClient(main.create_app()) as c:
            assert c.get("/api/docs").status_code == 404
            assert c.get("/api/v1/openapi.json").status_code == 404
        monkeypatch.setattr(get_settings(), "api_docs_enabled", True)
        with TestClient(main.create_app()) as c:
            assert c.get("/api/v1/openapi.json").status_code == 200


class TestMetrics:
    def test_off_without_token(self, client, monkeypatch):
        monkeypatch.setattr(get_settings(), "metrics_token", "")
        assert client.get("/health/metrics").status_code == 404

    def test_token_required(self, client, monkeypatch):
        monkeypatch.setattr(get_settings(), "metrics_token", "t" * 32)
        assert client.get("/health/metrics").status_code == 401
        assert client.get("/health/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/api/v1/health/metrics", headers={"Authorization": "Bearer " + "u" * 32}).status_code == 401

    def test_exposition(self, client, db, acme, monkeypatch):
        from app.models import DomainEvent  # noqa: PLC0415

        db.add(
            DomainEvent(
                tenant_id=acme.org.id,
                event_type="test.metrics",
                subject_type="test",
                subject_id="1",
                payload={},
                status="pending",
            )
        )
        db.flush()
        text = metrics_service.collect(db)
        for name in (
            "hrms_build_info",
            "hrms_db_up 1",
            "hrms_db_connections{",
            "hrms_db_max_connections",
            'hrms_api_requests_5m{status_class="5xx"}',
            'hrms_queue_depth{queue="domain_events"}',
            'hrms_queue_oldest_age_seconds{queue="notification_email"}',
            "hrms_metrics_scrape_ms",
        ):
            assert name in text, name
        depth = next(line for line in text.splitlines() if line.startswith('hrms_queue_depth{queue="domain_events"}'))
        assert int(depth.split()[-1]) >= 1
        # Aggregates only: no company id, slug or name in any label.
        assert str(acme.org.id) not in text and acme.org.slug not in text and acme.org.name not in text
        for line in text.splitlines():
            if not line.startswith("#"):
                assert line.split("{")[0].split(" ")[0].startswith("hrms_")

    def test_endpoint_serves_prometheus_text(self, client, monkeypatch):
        monkeypatch.setattr(get_settings(), "metrics_token", "t" * 32)
        monkeypatch.setattr(metrics_service, "collect", lambda: "hrms_db_up 1\n")
        r = client.get("/health/metrics", headers={"Authorization": "Bearer " + "t" * 32})
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/plain; version=0.0.4")
        assert r.text == "hrms_db_up 1\n"


class TestWorkerHeartbeat:
    def test_missing_fresh_and_stale(self, tmp_path: Path, monkeypatch, capsys):
        beat_file = tmp_path / "hb"
        monkeypatch.setenv("WORKER_HEARTBEAT_FILE", str(beat_file))
        monkeypatch.setenv("WORKER_HEARTBEAT_MAX_AGE", "60")
        assert worker_health.main() == 1
        worker_health.beat()
        assert worker_health.main() == 0
        old = time.time() - 120
        os.utime(beat_file, (old, old))
        assert worker_health.main() == 1
        assert "stale" in capsys.readouterr().err


class TestPredeployCheck:
    def test_passes_at_head_on_the_test_database(self):
        result = predeploy_check.run(require_head=True)
        by_name = {c["check"]: c for c in result["checks"]}
        assert result["ok"], result
        assert by_name["migrations"]["detail"].startswith("at head")
        assert "no superuser, no BYPASSRLS" in by_name["app_role"]["detail"]
        assert by_name["rls"]["ok"]
        # The output never carries a password.
        assert os.environ["APP_DB_PASSWORD"] not in str(result)

    def test_invalid_settings_report_rules_not_values(self, monkeypatch):
        def boom():
            return Settings(_env_file=None, environment="production", jwt_secret="topsecretvalue")  # type: ignore[call-arg]

        monkeypatch.setattr("app.core.config.get_settings", boom)
        result = predeploy_check.run()
        assert not result["ok"]
        detail = result["checks"][0]["detail"]
        assert "JWT_SECRET" in detail and "topsecretvalue" not in detail


class TestErrorTrackingScrub:
    def test_event_is_reduced_to_code_facts(self):
        event = {
            "request": {
                "method": "POST",
                "url": "https://acme.hr.example.com/api/v1/employees/1?q=priya",
                "data": {"pan": "ABCDE1234F"},
                "headers": {"Authorization": "Bearer abc"},
                "cookies": {"hrms_refresh": "r"},
                "query_string": "q=priya",
            },
            "user": {"email": "a@b.c"},
            "breadcrumbs": {"values": [{"message": "salary 50000"}]},
            "extra": {"x": 1},
            "exception": {
                "values": [
                    {
                        "type": "IntegrityError",
                        "value": "duplicate key [SQL: INSERT ...] [parameters: ('ABCDE1234F',)]",
                        "stacktrace": {"frames": [{"function": "f", "vars": {"pan": "ABCDE1234F"}}]},
                    }
                ]
            },
        }
        out = error_tracking._scrub_event(event)
        assert out is not None
        assert out["request"] == {"method": "POST", "url": "/api/v1/employees/1"}
        assert "user" not in out and "breadcrumbs" not in out and "extra" not in out
        exc = out["exception"]["values"][0]
        assert exc["value"] == "duplicate key"
        assert "vars" not in exc["stacktrace"]["frames"][0]
        assert "ABCDE1234F" not in str(out) and "priya" not in str(out)

    def test_off_without_dsn(self):
        assert error_tracking.init(_settings(error_tracking_dsn="")) is False
