"""Tests for Supabase JWT auth (services/auth.py) — all local, no network.

HS256 mode via SUPABASE_JWT_SECRET is exercised end-to-end: tokens are
minted with PyJWT in-test. The RS256/JWKS path shares verify_token's claim
checks; its HTTP fetch is not exercised here by design (no real dials).
"""
import time

import jwt as pyjwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import routes.api as api
from services import auth

SECRET = "test-secret"


def make_token(sub="user-1", role="authenticated", exp_offset=600, secret=SECRET):
    now = int(time.time())
    return pyjwt.encode(
        {"sub": sub, "email": f"{sub}@example.com", "role": role,
         "iat": now, "exp": now + exp_offset},
        secret, algorithm="HS256",
    )


@pytest.fixture(autouse=True)
def _open_mode(monkeypatch):
    # Default to open mode (like local dev); individual tests opt in to
    # required mode by setting SUPABASE_JWT_SECRET.
    monkeypatch.delenv("SUPABASE_JWT_SECRET", raising=False)
    monkeypatch.delenv("SUPABASE_JWKS_URL", raising=False)
    auth._reset_caches()
    yield


@pytest.fixture()
def app():
    app = FastAPI()
    app.include_router(api.router)
    return app


# ------------------------------------------------------------- unit level

def test_auth_mode_open_by_default():
    assert auth.auth_mode() == "open"


def test_auth_mode_required_when_secret_set(monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    assert auth.auth_mode() == "required"


def test_verify_token_hs256_valid(monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    user = auth.verify_token(make_token(sub="abc-123"))
    assert user.user_id == "abc-123"
    assert user.email == "abc-123@example.com"


def test_verify_token_expired_rejected(monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    with pytest.raises(auth.HTTPException) as e:
        auth.verify_token(make_token(exp_offset=-30))
    assert e.value.status_code == 401


def test_verify_token_wrong_secret_rejected(monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    with pytest.raises(auth.HTTPException):
        auth.verify_token(make_token(secret="other-secret"))


def test_verify_token_anon_role_rejected(monkeypatch):
    # The anon key is signed with the same secret but must never count as a
    # user session.
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    with pytest.raises(auth.HTTPException) as e:
        auth.verify_token(make_token(role="anon"))
    assert e.value.status_code == 401


def test_verify_token_misconfigured(monkeypatch):
    # No backend configured -> misconfiguration is loud, not a silent pass.
    with pytest.raises(auth.HTTPException) as e:
        auth.verify_token(make_token())
    assert e.value.status_code == 500


# ---------------------------------------------------------- dependency level

def test_open_mode_allows_anonymous(app):
    r = TestClient(app).get("/runs")
    assert r.status_code == 200


def test_required_mode_blocks_anonymous(app, monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    r = TestClient(app).get("/runs")
    assert r.status_code == 401
    assert "Sign in" in r.json()["detail"]


def test_required_mode_rejects_bad_token(app, monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    r = TestClient(app).get("/runs", headers={"Authorization": "Bearer nope.nope.nope"})
    assert r.status_code == 401
    assert "expired" in r.json()["detail"]


def test_bearer_header_transport(app, monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    r = TestClient(app).get("/runs", headers={"Authorization": f"Bearer {make_token()}"})
    assert r.status_code == 200


def test_access_token_cookie_transport(app, monkeypatch):
    # The SSE/auth flow rides on the httpOnly cookie; it must authenticate.
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    r = TestClient(app).get("/runs", cookies={"access_token": make_token()})
    assert r.status_code == 200


def test_open_mode_ignores_invalid_token(app, monkeypatch):
    # Open mode has no backend configured; a stale browser token must not
    # lock the local demo out.
    r = TestClient(app).get("/runs", cookies={"access_token": "stale-junk"})
    assert r.status_code == 200


def test_health_reports_auth_mode(app, monkeypatch):
    c = TestClient(app)
    assert c.get("/api/health").json()["auth_mode"] == "open"
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    assert c.get("/api/health").json()["auth_mode"] == "required"
