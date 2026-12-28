"""Quota service: reads OpenRouter's key endpoint server-side, caches it,
returns only counts (never the key), and gates builds on the daily limit."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services import quota


def _key_data(used, limit=50):
    return {"free_model_daily_requests": {"usage": used, "limit": limit}}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    quota.reset_cache()
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    yield
    quota.reset_cache()


class TestCurrentQuota:
    def test_unavailable_without_data(self, monkeypatch):
        monkeypatch.setattr(quota, "_fetch_key_info", lambda: None)
        q = quota.current_quota()
        assert q["available"] is False
        assert q["used"] is None and q["remaining"] is None

    def test_counts_returned_key_never_leaked(self, monkeypatch):
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-SUPERSECRET")
        monkeypatch.setattr(quota, "_fetch_key_info", lambda: _key_data(12, 50))
        q = quota.current_quota()
        assert q == {"available": True, "used": 12, "limit": 50,
                     "remaining": 38, "reset_at": q["reset_at"]}
        assert q["reset_at"]  # next UTC midnight
        assert "SUPERSECRET" not in str(q)

    def test_response_cached_60s(self, monkeypatch):
        calls = []
        def fake_fetch():
            calls.append(1)
            return _key_data(1, 50)
        monkeypatch.setattr(quota, "_fetch_key_info", fake_fetch)
        quota.current_quota()
        quota.current_quota()
        assert len(calls) == 1  # second call served from cache


class TestPreBuildGate:
    def _patch(self, monkeypatch, used, limit=50, llm_provider="openrouter"):
        monkeypatch.setattr(quota, "_fetch_key_info", lambda: _key_data(used, limit))
        monkeypatch.setattr(quota, "current_quota", quota.current_quota)
        import os
        monkeypatch.setenv("OPENROUTER_API_KEY", "k")
        return quota.check_before_build("openrouter", llm_provider)

    def test_no_check_for_non_openrouter(self, monkeypatch):
        monkeypatch.setattr(quota, "current_quota", lambda: (_ for _ in ()).throw(AssertionError("must not be called")))
        assert quota.check_before_build("gemini", "openrouter") is None

    def test_block_when_quota_too_low(self, monkeypatch):
        with pytest.raises(ValueError) as ei:
            self._patch(monkeypatch, used=45, limit=50)
        assert "Not enough free-model quota" in str(ei.value)
        assert "resets at" in str(ei.value)

    def test_warning_when_running_low(self, monkeypatch):
        warning = self._patch(monkeypatch, used=40, limit=50)
        assert warning and "10 free-model requests remain" in warning

    def test_pass_when_plenty_left(self, monkeypatch):
        assert self._patch(monkeypatch, used=10, limit=50) is None

    def test_never_blocks_when_data_unavailable(self, monkeypatch):
        monkeypatch.setenv("OPENROUTER_API_KEY", "k")
        monkeypatch.setattr(quota, "_fetch_key_info", lambda: None)
        assert quota.check_before_build("openrouter", "openrouter") is None


class TestQuotaEndpoint:
    def test_endpoint_returns_counts_only(self, monkeypatch):
        import routes.api as api
        monkeypatch.setattr("services.quota.current_quota",
                            lambda force=False: {"available": True, "used": 5,
                                                 "limit": 50, "remaining": 45,
                                                 "reset_at": "2026-12-29T00:00:00+00:00"})
        app = FastAPI()
        app.include_router(api.router)
        client = TestClient(app)
        r = client.get("/quota")
        assert r.status_code == 200
        body = r.json()
        assert body["used"] == 5 and body["remaining"] == 45
        assert "key" not in body and "Authorization" not in str(body)
