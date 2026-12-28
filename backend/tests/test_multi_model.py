"""Tests for multi-model (Feature 8): per-run provider choice threaded via
a ContextVar from POST /generate through generate_response, plus GET /models.
"""
import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import routes.api as api
from services import generation_service as gs
from config import llm_config
from config.llm_config import provider_choices, set_run_provider, get_run_provider


class _Resp:
    def __init__(self, content):
        self.content = content


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app)


# ---------------------------------------------------------- choices
def test_provider_choices_auto_always_first(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEYS", raising=False)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.setattr(llm_config, "LLM_PROVIDER", "gemini")
    choices = provider_choices()
    assert choices[0] == {"id": "auto", "label": "Auto (gemini)"}


def test_provider_choices_list_configured(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    choices = {c["id"] for c in provider_choices()}
    assert {"auto", "gemini", "openrouter"} <= choices


def test_provider_choices_include_deepseek(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert "deepseek" not in {c["id"] for c in provider_choices()}
    monkeypatch.setenv("DEEPSEEK_API_KEY", "x")
    assert "deepseek" in {c["id"] for c in provider_choices()}


def test_generate_response_deepseek_path(monkeypatch):
    """DeepSeek provider: routed through AsyncOpenAI with the DeepSeek base
    URL and model, retried like the other hosted providers."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    set_run_provider("")

    captured = {}

    class FakeCompletions:
        async def create(self, **kwargs):
            captured.update(kwargs)

            class _M:
                content = "deepseek says hi"

            class _C:
                message = _M()

            class _R:
                choices = [_C()]

            return _R()

    class FakeOpenAI:
        def __init__(self, api_key=None, base_url=None):
            captured["api_key"] = api_key
            captured["base_url"] = base_url
            self.chat = type("Chat", (), {"completions": FakeCompletions()})()

    import config.llm_config as lc
    monkeypatch.setattr("openai.AsyncOpenAI", FakeOpenAI)
    monkeypatch.setattr(lc, "LLM_PROVIDER", "gemini")  # default differs from override

    async def scenario():
        set_run_provider("deepseek")
        out = await llm_config.generate_response("hi")
        set_run_provider("")
        return out

    out = asyncio.run(scenario())
    assert out == "deepseek says hi"
    assert captured["api_key"] == "test-key"
    assert captured["base_url"] == lc.DEEPSEEK_BASE_URL
    assert captured["model"] == lc.DEEPSEEK_MODEL


# ---------------------------------------------------------- endpoints
def test_models_endpoint(client):
    r = client.get("/models")
    assert r.status_code == 200
    body = r.json()
    assert body["choices"][0]["id"] == "auto"


def test_templates_endpoint(client):
    """Template gallery: read-only list of one-click prompts."""
    r = client.get("/templates")
    assert r.status_code == 200
    templates = r.json()["templates"]
    assert len(templates) >= 3
    for t in templates:
        assert {"id", "name", "icon", "prompt"} <= set(t)
        assert t["prompt"].strip()


def test_download_vscode_format(client, monkeypatch):
    """format=vscode: a ZIP of the run's files plus workspace metadata."""
    import io
    import zipfile

    monkeypatch.setenv("API_KEY", "test-key")  # endpoint requires a key; pin it
    files = [
        {"path": "app.py", "content": "print('hi')\n"},
        {"path": "static/index.html", "content": "<h1>hi</h1>"},
    ]
    monkeypatch.setattr(api, "get_files", lambda rid: files if rid == "r1" else None)
    # The download is owner-checked, so the run itself must exist.
    gs._runs["r1"] = {"status": "completed", "logs": [], "files": files,
                      "prompt": "demo project", "user_id": None}

    r = client.get("/download/r1", params={"format": "vscode"}, headers={"X-API-Key": "test-key"})
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"
    gs._runs.pop("r1", None)
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(zf.namelist())
    assert {"app.py", "static/index.html", "devteam_project.code-workspace", ".vscode/settings.json"} <= names
    import json as _json
    ws = _json.loads(zf.read("devteam_project.code-workspace"))
    assert ws["folders"] == [{"path": "."}]


def test_download_vscode_404_without_files(client, monkeypatch):
    monkeypatch.setenv("API_KEY", "test-key")
    monkeypatch.setattr(api, "get_files", lambda rid: None)
    r = client.get("/download/missing", params={"format": "vscode"}, headers={"X-API-Key": "test-key"})
    assert r.status_code == 404


def test_generate_rejects_unknown_provider(client):
    # Non-trivial prompt: the prompt gate must not shadow the provider check.
    r = client.post("/generate", json={"prompt": "Build a small app", "provider": "nope"})
    assert r.status_code == 400
    assert "Unknown provider" in r.json()["detail"]


# ------------------------------------------- contextvar threading
def test_generate_response_honors_override(monkeypatch):
    monkeypatch.setattr(llm_config, "LLM_PROVIDER", "openrouter")

    seen = []

    class FakeGemini:
        async def generate(self, request):
            seen.append("gemini")
            return _Resp("ok")

    monkeypatch.setattr("providers.gemini_provider.GeminiProvider", FakeGemini)

    async def scenario():
        # Inside a task created after set_run_provider, the override wins.
        set_run_provider("gemini")
        return await llm_config.generate_response("hello")

    assert asyncio.run(scenario()) == "ok"
    assert seen == ["gemini"]
    # Cleared override falls back to the deployment default provider.
    set_run_provider("")
    assert get_run_provider() == ""


def test_contextvar_inherited_by_asyncio_task(monkeypatch):
    """The exact mechanism start_generation relies on: a ContextVar set
    before asyncio.create_task is visible inside the task."""
    monkeypatch.setattr(llm_config, "LLM_PROVIDER", "openrouter")

    class FakeGemini:
        async def generate(self, request):
            return _Resp("from-gemini")

    monkeypatch.setattr("providers.gemini_provider.GeminiProvider", FakeGemini)

    async def parent():
        set_run_provider("gemini")
        task = asyncio.create_task(llm_config.generate_response("hi"))
        return await task

    assert asyncio.run(parent()) == "from-gemini"


# ---------------------------------------------- OpenRouter model tiers
def _fake_openrouter_client(captured):
    """Fake OpenAI-compatible client; records the create() kwargs."""
    class FakeCompletions:
        async def create(self, **kwargs):
            captured.update(kwargs)

            class _M:
                content = "tier-ok"

            class _C:
                message = _M()

            class _R:
                choices = [_C()]

            return _R()

    class FakeClient:
        def __init__(self):
            self.chat = type("Chat", (), {"completions": FakeCompletions()})()

    return FakeClient()


def _run_openrouter_tier(monkeypatch, tier, captured):
    import config.llm_config as lc
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(lc, "get_async_client",
                        lambda: (_fake_openrouter_client(captured), None))

    async def _inner():
        set_run_provider("openrouter")
        lc.set_run_model_tier(tier)
        out = await llm_config.generate_response("hi")
        lc.set_run_model_tier("")
        set_run_provider("")
        return out

    return asyncio.run(_inner())




# ------------------------------------- coder agent provider parity (fix)
# The coder used to bypass the per-run provider ContextVar and use the
# registry default directly, so one run could mix providers/models across
# stages. These tests pin the parity contract.
from agents.coder_agent import coder_agent
from config.llm_config import set_run_model_tier
from providers.base import GenerationResponse, ModelInfo

_VALID_CODER_JSON = (
    '{"files": [{"path": "app.py", "content": "print(1)", "action": "create"}]}'
)


class _RecordingProvider:
    """Registry stand-in that records the model each coder request uses."""

    def __init__(self, name):
        self.name = name
        self.display_name = name
        self.requests = []

    def is_available(self):
        return True

    def get_models(self):
        return [
            ModelInfo(id="free/x", name="Free", provider=self.name,
                      supports_structured=False, max_output_tokens=8192),
            ModelInfo(id="premium/x", name="Premium", provider=self.name,
                      supports_structured=False, max_output_tokens=16384),
        ]

    async def generate(self, request):
        self.requests.append(request)
        return GenerationResponse(
            content=_VALID_CODER_JSON, model=request.model,
            provider=self.name, usage=None, finish_reason="stop",
        )


class _StubRegistry:
    def __init__(self, provider):
        self._provider = provider

    def get_provider(self, name):
        return self._provider if name == self._provider.name else None

    def get_default_provider(self):
        return self._provider

    def get_default_model(self, provider_name=None):
        return self._provider.get_models()[0].id


def _run_coder_with_override(monkeypatch, provider_name, tier=""):
    provider = _RecordingProvider(provider_name)
    monkeypatch.setattr("agents.coder_agent.get_registry",
                        lambda: _StubRegistry(provider))

    async def scenario():
        set_run_provider(provider_name)
        set_run_model_tier(tier)
        try:
            files = await coder_agent("build a demo", "all files", "the full app", "")
        finally:
            set_run_model_tier("")
            set_run_provider("")
        return files

    files = asyncio.run(scenario())
    return provider, files


def test_coder_honors_run_provider_override(monkeypatch):
    """A run started with provider='gemini' must route the CODER through
    gemini too — previously the coder used the registry default instead."""
    monkeypatch.setattr(llm_config, "LLM_PROVIDER", "openrouter")
    provider, files = _run_coder_with_override(monkeypatch, "gemini")
    assert provider.name == "gemini"
    assert provider.requests[0].model == llm_config.GEMINI_MODEL
    assert files[0]["path"] == "app.py"


def test_coder_openrouter_premium_tier_selects_premium_model(monkeypatch):
    monkeypatch.setattr(llm_config, "LLM_PROVIDER", "openrouter")
    provider, _ = _run_coder_with_override(monkeypatch, "openrouter", tier="premium")
    assert provider.requests[0].model == llm_config.OPENROUTER_PREMIUM_MODEL


def test_coder_openrouter_default_tier_selects_default_model(monkeypatch):
    monkeypatch.setattr(llm_config, "LLM_PROVIDER", "openrouter")
    provider, _ = _run_coder_with_override(monkeypatch, "openrouter", tier="")
    assert provider.requests[0].model == llm_config.OPENROUTER_MODEL


def test_explicit_provider_argument_wins_over_run_override(monkeypatch):
    """An explicit provider_name passed to the coder beats the ContextVar."""
    monkeypatch.setattr(llm_config, "LLM_PROVIDER", "openrouter")
    gemini = _RecordingProvider("gemini")
    monkeypatch.setattr("agents.coder_agent.get_registry",
                        lambda: _StubRegistry(gemini))

    async def scenario():
        set_run_provider("openrouter")
        try:
            return await coder_agent("build", "t", "d", "", provider_name="gemini")
        finally:
            set_run_provider("")

    asyncio.run(scenario())
    assert gemini.requests[0].model == llm_config.GEMINI_MODEL


def test_resolve_run_model_mapping():
    from config.llm_config import resolve_run_model
    set_run_provider("")
    set_run_model_tier("")
    assert resolve_run_model("deepseek") == llm_config.DEEPSEEK_MODEL
    assert resolve_run_model("gemini") == llm_config.GEMINI_MODEL
    assert resolve_run_model("groq") == llm_config.DEFAULT_MODEL
    assert resolve_run_model("qwen") is None  # registry default falls back


def test_openrouter_default_tier_uses_default_model(monkeypatch):
    captured = {}
    out = _run_openrouter_tier(monkeypatch, "", captured)
    assert out == "tier-ok"
    assert captured["model"] == llm_config.OPENROUTER_MODEL


def test_openrouter_free_tier_uses_free_model(monkeypatch):
    captured = {}
    out = _run_openrouter_tier(monkeypatch, "free", captured)
    assert out == "tier-ok"
    assert captured["model"] == llm_config.OPENROUTER_FREE_MODEL


def test_openrouter_premium_tier_uses_premium_model(monkeypatch):
    captured = {}
    out = _run_openrouter_tier(monkeypatch, "premium", captured)
    assert out == "tier-ok"
    assert captured["model"] == llm_config.OPENROUTER_PREMIUM_MODEL


def test_start_generation_rejects_bad_model_tier(client):
    r = client.post("/generate", json={"prompt": "build a todo app", "model_tier": "ultra"})
    assert r.status_code == 400
    assert "free" in r.json()["detail"]


def test_start_generation_accepts_premium_tier(client, monkeypatch):
    """model_tier='premium' passes validation and reaches the run logs."""
    import services.generation_service as gs

    captured = {}
    monkeypatch.setattr(gs, "_run_pipeline",
                        lambda run_id, prompt, base_files=None: _async_noop(captured, run_id))
    r = client.post("/generate", json={"prompt": "build a todo app", "model_tier": "premium"})
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    run = gs.get_run(run_id)
    assert "Model tier: premium." in run["logs"]


async def _async_noop(captured, run_id):
    captured["run_id"] = run_id
