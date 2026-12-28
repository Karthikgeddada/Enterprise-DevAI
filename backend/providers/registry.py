
from providers.base import BaseProvider, ModelInfo, ProviderInfo
from providers.retry import RetryPolicy


class ProviderRegistry:
    """
    Central registry for all LLM providers.
    Manages provider instances, model selection, and fallback chains.
    """

    def __init__(self):
        self._providers: dict[str, BaseProvider] = {}
        # Shared free-tier quota guard: cap retries (1 for 429s) so one
        # coding retry storm cannot exhaust the daily limit.
        self._retry_policy = RetryPolicy(max_retries=2, base_delay=1.0, max_delay=30.0, rate_limit_retries=1)
        self._fallback_chain: list[str] = []
        self._register_all()

    def _register_all(self):
        """Register all known providers. Safe to call even if deps are missing."""
        # OpenRouter (preferred: one key, many models)
        try:
            from providers.openrouter_provider import OpenRouterProvider
            openrouter = OpenRouterProvider()
            self._providers["openrouter"] = openrouter
        except Exception:
            pass

        # Gemini
        try:
            from providers.gemini_provider import GeminiProvider
            gemini = GeminiProvider()
            self._providers["gemini"] = gemini
        except Exception:
            pass

        # Groq (hosted llama inference; OpenAI-compatible)
        try:
            from providers.groq_provider import GroqProvider
            groq = GroqProvider()
            self._providers["groq"] = groq
        except Exception:
            pass

        # DeepSeek
        try:
            from providers.deepseek_provider import DeepSeekProvider
            deepseek = DeepSeekProvider()
            self._providers["deepseek"] = deepseek
        except Exception:
            pass

        # Qwen
        try:
            from providers.qwen_provider import QwenProvider
            qwen = QwenProvider()
            self._providers["qwen"] = qwen
        except Exception:
            pass

        # Ollama (always register - it's local)
        try:
            from providers.ollama_provider import OllamaProvider
            ollama = OllamaProvider()
            self._providers["ollama"] = ollama
        except Exception:
            pass

        # Set fallback chain: prefer OpenRouter, then other hosted providers, then local
        self._fallback_chain = [p for p in ["openrouter", "gemini", "groq", "deepseek", "qwen", "ollama"] if p in self._providers]

    def get_provider(self, name: str) -> BaseProvider | None:
        return self._providers.get(name)

    def get_available_providers(self) -> list[ProviderInfo]:
        """Return info about all registered providers."""
        result = []
        for name, provider in self._providers.items():
            result.append(ProviderInfo(
                name=name,
                display_name=provider.display_name,
                models=provider.get_models(),
                available=provider.is_available(),
                requires_api_key=provider.is_available() and name != "ollama",
            ))
        return result

    def get_provider_by_name(self, name: str) -> BaseProvider | None:
        return self._providers.get(name)

    def get_all_models(self) -> list[ModelInfo]:
        """Return all models from all providers."""
        models = []
        for provider in self._providers.values():
            models.extend(provider.get_models())
        return models

    def get_fallback_chain(self) -> list[str]:
        """Return the configured fallback chain of provider names."""
        return list(self._fallback_chain)

    def set_fallback_chain(self, chain: list[str]):
        """Configure the fallback chain."""
        self._fallback_chain = [p for p in chain if p in self._providers]

    @property
    def retry_policy(self) -> RetryPolicy:
        return self._retry_policy

    def get_default_provider(self) -> BaseProvider | None:
        """Return the first available provider."""
        for name in self._fallback_chain:
            provider = self._providers.get(name)
            if provider and provider.is_available():
                return provider
        return None

    def get_default_model(self, provider_name: str | None = None) -> str | None:
        """Return default model for a provider (or the first available provider)."""
        if provider_name:
            provider = self._providers.get(provider_name)
            if provider and provider.get_models():
                return provider.get_models()[0].id
        provider = self.get_default_provider()
        if provider and provider.get_models():
            return provider.get_models()[0].id
        return None


# Singleton instance
_registry: ProviderRegistry | None = None


def get_registry() -> ProviderRegistry:
    global _registry
    if _registry is None:
        _registry = ProviderRegistry()
    return _registry
