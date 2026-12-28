import pytest
import asyncio
import os
import tempfile
from unittest.mock import AsyncMock, MagicMock, patch

from providers.base import BaseProvider, GenerationRequest, GenerationResponse, ModelInfo
from providers.errors import ProviderError, ErrorCategory, classify_error
from providers.retry import RetryPolicy


class MockProvider(BaseProvider):
    """Mock provider for deterministic testing."""

    def __init__(self, response_content='{"tasks": []}', usage=None, fail_count=0):
        self._response_content = response_content
        self._usage = usage or {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30}
        self._fail_count = fail_count
        self._call_count = 0

    @property
    def name(self) -> str:
        return "mock"

    @property
    def display_name(self) -> str:
        return "Mock Provider"

    def is_available(self) -> bool:
        return True

    def get_models(self):
        return [ModelInfo(id="mock-model", name="Mock Model", provider="mock", supports_structured=True)]

    async def generate(self, request: GenerationRequest) -> GenerationResponse:
        self._call_count += 1
        if self._call_count <= self._fail_count:
            raise ProviderError("Simulated failure", ErrorCategory.RATE_LIMIT, retryable=True)
        return GenerationResponse(
            content=self._response_content,
            model=request.model,
            provider=self.name,
            usage=self._usage,
            finish_reason="stop",
        )

    async def stream_generate(self, request: GenerationRequest):
        yield self._response_content


class TestMockProvider:
    def test_mock_provider_available(self):
        p = MockProvider()
        assert p.is_available()
        assert p.name == "mock"

    def test_mock_provider_models(self):
        p = MockProvider()
        models = p.get_models()
        assert len(models) == 1
        assert models[0].id == "mock-model"

    def test_mock_provider_generate(self):
        p = MockProvider(response_content='{"tasks": [{"title": "T1"}]}')
        req = GenerationRequest(messages=[{"role": "user", "content": "test"}], model="mock-model")
        resp = asyncio.run(p.generate(req))
        assert resp.content == '{"tasks": [{"title": "T1"}]}'
        assert resp.provider == "mock"
        assert resp.usage["total_tokens"] == 30

    def test_mock_provider_stream(self):
        p = MockProvider(response_content="chunk1")
        req = GenerationRequest(messages=[{"role": "user", "content": "test"}], model="mock-model")

        async def collect():
            chunks = []
            async for c in p.stream_generate(req):
                chunks.append(c)
            return chunks

        chunks = asyncio.run(collect())
        assert chunks == ["chunk1"]

    def test_mock_provider_cost_estimation(self):
        p = MockProvider()
        cost = p.estimate_cost("mock-model", 1000, 2000)
        assert cost == 0.0  # No pricing set on mock


class TestProviderWithRetry:
    def test_retry_succeeds_after_failures(self):
        p = MockProvider(fail_count=2)
        req = GenerationRequest(messages=[{"role": "user", "content": "test"}], model="mock-model")
        retry = RetryPolicy(max_retries=3, base_delay=0.01)

        async def _call():
            return await p.generate(req)

        resp = asyncio.run(retry.execute_with_retry(_call))
        assert resp.content == '{"tasks": []}'
        assert p._call_count == 3  # 2 failures + 1 success

    def test_retry_exhausts_on_persistent_failure(self):
        p = MockProvider(fail_count=10)
        req = GenerationRequest(messages=[{"role": "user", "content": "test"}], model="mock-model")
        retry = RetryPolicy(max_retries=2, base_delay=0.01)

        async def _call():
            return await p.generate(req)

        with pytest.raises(ProviderError) as exc_info:
            asyncio.run(retry.execute_with_retry(_call))
        assert exc_info.value.category == ErrorCategory.RATE_LIMIT

    def test_non_retryable_error_not_retried(self):
        p = MockProvider()
        req = GenerationRequest(messages=[{"role": "user", "content": "test"}], model="mock-model")
        retry = RetryPolicy(max_retries=3, base_delay=0.01)
        call_count = 0

        async def _call():
            nonlocal call_count
            call_count += 1
            raise ProviderError("Auth error", ErrorCategory.AUTH_ERROR, retryable=False)

        with pytest.raises(ProviderError):
            asyncio.run(retry.execute_with_retry(_call))
        assert call_count == 1  # No retries


class TestMissingCredentials:
    def test_gemini_without_key_raises_auth_error(self):
        from providers.gemini_provider import GeminiProvider
        os.environ.pop('GEMINI_API_KEY', None)
        p = GeminiProvider(api_key=None)
        assert not p.is_available()
        req = GenerationRequest(messages=[{"role": "user", "content": "test"}], model="gemini-2.0-flash")
        with pytest.raises(ProviderError) as exc_info:
            asyncio.run(p.generate(req))
        assert exc_info.value.category == ErrorCategory.AUTH_ERROR

    def test_deepseek_without_key_not_available(self):
        from providers.deepseek_provider import DeepSeekProvider
        os.environ.pop('DEEPSEEK_API_KEY', None)
        p = DeepSeekProvider(api_key=None)
        assert not p.is_available()

    def test_qwen_without_key_not_available(self):
        from providers.qwen_provider import QwenProvider
        os.environ.pop('QWEN_API_KEY', None)
        p = QwenProvider(api_key=None)
        assert not p.is_available()

    def test_ollama_always_registered(self):
        from providers.ollama_provider import OllamaProvider
        p = OllamaProvider()
        # Ollama doesn't require an API key, just a server
        assert p.name == "ollama"




class TestGroqRegistryIntegration:
    """Groq is selectable per run (provider_choices) and must therefore be
    registered in the ProviderRegistry so the coder honors it too."""

    def test_registry_includes_groq_provider(self):
        from providers.registry import get_registry
        groq = get_registry().get_provider("groq")
        assert groq is not None
        assert groq.name == "groq"

    def test_registry_fallback_chain_contains_groq(self):
        from providers.registry import get_registry
        assert "groq" in get_registry().get_fallback_chain()

    def test_groq_uses_first_key_from_rotation_list(self, monkeypatch):
        from providers.groq_provider import GroqProvider
        monkeypatch.setenv("GROQ_API_KEYS", "k1,k2")
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        p = GroqProvider()
        assert p._api_key == "k1"
        assert p.is_available()

    def test_groq_without_key_not_available(self, monkeypatch):
        from providers.groq_provider import GroqProvider
        monkeypatch.delenv("GROQ_API_KEYS", raising=False)
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        p = GroqProvider(api_key=None)
        assert not p.is_available()

    def test_groq_default_model_matches_config(self):
        from providers.groq_provider import GroqProvider
        from config import llm_config
        p = GroqProvider()
        # llm_config routes 'groq' runs to DEFAULT_MODEL; the adapter must
        # use the same model as its registry default.
        if llm_config.DEFAULT_MODEL.startswith("llama-3.3"):
            assert p._default_model == llm_config.DEFAULT_MODEL
