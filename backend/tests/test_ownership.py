"""Ownership tests: a signed-in user sees only their own runs (plus legacy
ownerless rows) across every run endpoint — status, files, preview,
scorecard, stream, download, export, history listing, stats, and continue
mode. Other people's runs are a plain 404 (no existence leak).

All JWTs are minted locally (HS256); LLM calls, the pipeline and the GitHub
push are faked; SQLite runs in a tmp dir. No network, no real DB dials.
"""
import asyncio
import time

import jwt as pyjwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import routes.api as api
from services import generation_service as gs
from services import guard
from services import run_store

SECRET = "test-secret"
FILES = [{"path": "main.py", "content": "print('hi')\n"}]


def make_token(sub):
    now = int(time.time())
    return pyjwt.encode(
        {"sub": sub, "email": f"{sub}@example.com", "role": "authenticated",
         "iat": now, "exp": now + 600},
        SECRET, algorithm="HS256",
    )


def hdr(sub):
    return {"Authorization": f"Bearer {make_token(sub)}"}


def _seed_runs():
    gs._runs.update({
        "runA": {"status": "completed", "logs": ["done"],
                 "files": [dict(f) for f in FILES], "prompt": "build a thing now",
                 "user_id": "user-a"},
        "runB": {"status": "completed", "logs": ["done"],
                 "files": [dict(f) for f in FILES], "prompt": "build another thing",
                 "user_id": "user-b"},
        # Legacy ownerless run (pre-auth): visible to everyone signed in.
        "runL": {"status": "completed", "logs": ["done"],
                 "files": [dict(f) for f in FILES], "prompt": "legacy run",
                 "user_id": None},
    })


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    monkeypatch.setenv("RUNS_DB", str(tmp_path / "runs.db"))
    run_store.reset_broken()
    guard.reset_rate_limiter()
    gs._runs.clear()
    _seed_runs()
    app = FastAPI()
    app.include_router(api.router)
    yield TestClient(app)
    gs._runs.clear()
    guard.reset_rate_limiter()
    run_store.reset_broken()


# ------------------------------------------------------------------ reads

def test_status_scoped_to_owner(client):
    assert client.get("/status/runA", headers=hdr("user-a")).status_code == 200
    assert client.get("/status/runL", headers=hdr("user-a")).status_code == 200
    assert client.get("/status/runB", headers=hdr("user-b")).status_code == 200
    # Someone else's run is a plain 404 - never a 401/403 that leaks existence.
    assert client.get("/status/runB", headers=hdr("user-a")).status_code == 404
    assert client.get("/status/runA", headers=hdr("user-b")).status_code == 404


def test_every_run_endpoint_hides_others_runs(client):
    for path in (
        "/files/runB", "/preview/runB", "/scorecard/runB", "/stream/runB",
        "/download/runB", "/download/runB?format=vscode",
    ):
        r = client.get(path, headers=hdr("user-a"))
        assert r.status_code == 404, path
    # Sanity: the same paths work for the owner.
    assert client.get("/files/runB", headers=hdr("user-b")).status_code == 200
    assert client.get("/preview/runB", headers=hdr("user-b")).status_code == 200
    assert client.get("/scorecard/runB", headers=hdr("user-b")).status_code == 200


def test_export_github_hides_others_runs(client, monkeypatch):
    async def fake_push(*a, **k):
        raise AssertionError("must not be reached")

    monkeypatch.setattr(api, "push_project_to_github", fake_push)
    r = client.post("/export/github", json={"run_id": "runB", "token": "tok"},
                    headers=hdr("user-a"))
    assert r.status_code == 404


# --------------------------------------------------------- history + stats

def test_runs_listing_scoped(client, tmp_path):
    run_store.save(run_id="histA", status="completed", logs=["done"], files=[],
                   prompt="mine", user_id="user-a")
    run_store.save(run_id="histB", status="completed", logs=["done"], files=[],
                   prompt="theirs", user_id="user-b")
    run_store.save(run_id="histL", status="completed", logs=["done"], files=[],
                   prompt="legacy")

    ids_a = [r["run_id"] for r in client.get("/runs", headers=hdr("user-a")).json()["runs"]]
    assert "histA" in ids_a and "histL" in ids_a
    assert "histB" not in ids_a


def test_stats_scoped_to_user(client):
    run_store.save(run_id="statA", status="completed", logs=["done"], files=[],
                   prompt="mine", user_id="user-a")
    run_store.save(run_id="statB", status="failed", logs=["FAILED: boom"], files=[],
                   prompt="theirs", user_id="user-b")

    body = client.get("/stats", headers=hdr("user-a")).json()
    assert body["runs"]["total"] == 1
    assert body["runs"]["by_status"] == {"completed": 1}


def test_generate_threads_user_id(client, monkeypatch):
    seen = {}

    async def fake_start(prompt, base_run_id=None, provider=None, edited_files=None,
                         model_tier=None, user_id=None):
        seen["user_id"] = user_id
        return "run-new"

    monkeypatch.setattr(api, "start_generation", fake_start)
    r = client.post("/generate", json={"prompt": "Build a small app"}, headers=hdr("user-a"))
    assert r.status_code == 200
    assert seen["user_id"] == "user-a"


# ------------------------------------------------------------ continue mode

def test_continue_mode_rejects_foreign_base(client, monkeypatch):
    async def fake_pipeline(*a, **k):
        return None

    monkeypatch.setattr(gs, "_run_pipeline", fake_pipeline)
    # runB belongs to user-b; user-a must not be able to build on top of it.
    with pytest.raises(ValueError, match="Previous run not found"):
        asyncio.run(gs.start_generation(
            "Continue this project with a stats feature",
            base_run_id="runB", user_id="user-a",
        ))


def test_continue_mode_allows_own_and_legacy_base(client, monkeypatch):
    async def fake_pipeline(*a, **k):
        return None

    monkeypatch.setattr(gs, "_run_pipeline", fake_pipeline)
    # Own base and legacy ownerless base both pass the ownership gate.
    run_id = asyncio.run(gs.start_generation(
        "Continue this project with a stats feature",
        base_run_id="runA", user_id="user-a",
    ))
    assert gs._runs[run_id]["user_id"] == "user-a"
    run_id2 = asyncio.run(gs.start_generation(
        "Continue this project with a docs feature",
        base_run_id="runL", user_id="user-a",
    ))
    assert gs._runs[run_id2]["user_id"] == "user-a"


# ------------------------------------------------------------ open mode

def test_open_mode_keeps_prewauth_behavior(client, monkeypatch):
    # No auth backend configured: everything stays reachable anonymously,
    # exactly as before auth existed (the public demo / local dev).
    monkeypatch.delenv("SUPABASE_JWT_SECRET")
    assert client.get("/status/runB").status_code == 200
    assert client.get("/files/runB").status_code == 200
    ids = [r["run_id"] for r in client.get("/runs").json()["runs"]]
    assert "histA" not in ids  # empty store, no error


def test_run_persisted_with_user_id(client, monkeypatch):
    async def fake_pipeline(run_id, prompt, base_files=None):
        return None  # the pipeline itself is covered by engine tests

    monkeypatch.setattr(gs, "_run_pipeline", fake_pipeline)
    before = set(gs._runs)
    asyncio.run(gs.start_generation("Build a small demo app now", user_id="user-a"))
    new_id = (set(gs._runs) - before).pop()
    # user_id survives the memory -> SQLite round trip.
    row = run_store.load(new_id)
    assert row is not None and row["user_id"] == "user-a"
