"""Health must tell the truth about persistence, and failure causes must
survive a restart (persisted with the run, rehydrated by /status)."""
import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services import generation_service as gs
from services import run_store


@pytest.fixture()
def client():
    import routes.api as api
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app)


class TestHealth:
    def test_reports_sqlite_backend_ok(self, client, monkeypatch):
        monkeypatch.delenv("DATABASE_URL", raising=False)
        r = client.get("/api/health")
        assert r.status_code == 200
        body = r.json()
        assert body["db_backend"] == "sqlite"
        assert body["db_ok"] is True
        assert body["db_error"] is None

    def test_reports_broken_db(self, client, monkeypatch):
        # Mock the driver connection: a real psycopg2 connect to a dead host
        # can abort the interpreter in restricted CI sandboxes, and the unit
        # under test is check_db's error path, not libpq.
        def _boom():
            raise Exception("connection to server at \"localhost\" ( port 1) failed: Connection refused")
        monkeypatch.setenv("DATABASE_URL", "postgresql://broken:broken@localhost:1/nope")
        monkeypatch.setattr(run_store, "_pg_connect", _boom)
        r = client.get("/api/health")
        body = r.json()
        assert body["db_backend"] == "postgres"
        assert body["db_ok"] is False
        assert "Connection refused" in body["db_error"]


class TestFailurePersistence:
    def _seed_failed_run(self, run_id):
        gs._runs[run_id] = {
            "status": "failed",
            "logs": ["Run started.", "FAILED: boom"],
            "files": [],
            "activity": [],
            "prompt": "Build a valid test project here",
            "started_at": 1.0,
            "failure_cause": "rate_limit",
            "failure_message": "The LLM provider rate limit was hit.",
        }
        gs._persist(run_id)

    def test_failure_cause_persisted_and_rehydrated(self, monkeypatch):
        self._seed_failed_run("failcase1")
        gs._runs.pop("failcase1")  # simulate restart: only the DB remains
        state = gs.get_status("failcase1")
        assert state["status"] == "failed"
        assert state["failure_cause"] == "rate_limit"
        assert "rate limit" in state["failure_message"].lower()

    def test_status_endpoint_includes_failure_fields(self, client):
        self._seed_failed_run("failcase2")
        r = client.get("/status/failcase2")
        assert r.status_code == 200
        body = r.json()
        assert body["failure_cause"] == "rate_limit"
        assert body["failure_message"]

    def test_completed_run_has_no_failure(self):
        gs._runs["okcase1"] = {
            "status": "completed", "logs": [], "files": [], "activity": [],
            "prompt": "Build a valid test project here", "started_at": 1.0,
        }
        gs._persist("okcase1")
        state = gs.get_status("okcase1")
        assert state["failure_cause"] is None
        assert state["failure_message"] is None
