"""Trivial prompts must be rejected BEFORE any model call, and the per-run
request budget must stop retry storms from burning the shared daily quota."""
import asyncio

import pytest

import services.generation_service as gs
from config import llm_config


def _no_pipeline(run_id, prompt, base_files=None):
    async def _noop():
        return None
    return _noop()


@pytest.fixture(autouse=True)
def _fake_pipeline(monkeypatch):
    monkeypatch.setattr(gs, "_run_pipeline", _no_pipeline)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    llm_config.reset_run_requests()
    yield
    # ContextVars are process-global: clear them so later test files are not
    # silently routed to this file's provider/budget state.
    llm_config.reset_run_requests()
    llm_config.set_run_provider("")
    llm_config.set_run_model_tier("")


class TestTrivialPrompt:
    def test_rejects_one_word(self):
        with pytest.raises(ValueError) as ei:
            asyncio.run(gs.start_generation("hi"))
        assert "at least 10 characters" in str(ei.value)

    def test_rejects_short_no_model_call(self, monkeypatch):
        called = []
        monkeypatch.setattr(llm_config, "bump_run_requests",
                            lambda: called.append(1) or 1)
        with pytest.raises(ValueError):
            asyncio.run(gs.start_generation("x"))
        assert called == []  # gate fired before any request accounting

    def test_rejects_numbers_only(self):
        with pytest.raises(ValueError):
            asyncio.run(gs.start_generation("1234567890"))

    def test_accepts_real_prompt(self):
        run_id = asyncio.run(gs.start_generation("Build a CLI todo app in Python"))
        assert run_id


class TestRequestBudget:
    @staticmethod
    def _fake_client(monkeypatch):
        class _Msg:
            content = "ok"
        class _Choice:
            message = _Msg()
        class _Resp:
            choices = [_Choice()]
        class _Completions:
            async def create(self, **kwargs):
                return _Resp()
        class _Chat:
            completions = _Completions()
        class _Client:
            chat = _Chat()
        monkeypatch.setattr(llm_config, "get_async_client", lambda: (_Client(), None))

    def test_budget_blocks_after_cap(self, monkeypatch):
        monkeypatch.setenv("RUN_REQUEST_BUDGET", "2")
        llm_config.set_run_provider("ollama")  # deterministic, no key needed
        self._fake_client(monkeypatch)

        async def scenario():
            # All calls in ONE loop: the counter lives in the ContextVar, so
            # separate asyncio.run() calls each start from a fresh context.
            first = await llm_config.generate_response("ping")
            second = await llm_config.generate_response("ping")
            try:
                await llm_config.generate_response("ping")
            except Exception as e:
                return first, second, e
            raise AssertionError("budget did not block the 3rd request")

        first, second, exc = asyncio.run(scenario())
        assert first == "ok" and second == "ok"
        assert "request budget exceeded" in str(exc).lower()

    def test_budget_error_classifies_as_quota(self):
        from services.failure_cause import CAUSE_QUOTA, classify_exception
        exc = Exception("Run request budget exceeded: this build already made 10 model requests.")
        assert classify_exception(exc)["cause"] == CAUSE_QUOTA
