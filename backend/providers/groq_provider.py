import os
from typing import List, Optional

from providers.base import ModelInfo
from providers.deepseek_provider import OpenAICompatibleProvider


class GroqProvider(OpenAICompatibleProvider):
    """Groq: OpenAI-compatible hosted inference (llama family).

    Exists so a per-run 'groq' selection is honored by EVERY agent path —
    generate_response already supports Groq; without a registry adapter the
    coder silently fell back to another provider, mixing models inside one
    run. Key rotation (GROQ_API_KEYS) stays in llm_config for generate_response;
    this adapter uses the first configured key.
    """

    _provider_name = "groq"
    _display_name = "Groq"
    _api_key_env = "GROQ_API_KEY"
    _base_url = "https://api.groq.com/openai/v1"
    _default_model = os.getenv("DEFAULT_MODEL", "llama-3.3-70b-versatile")
    _models: List[ModelInfo] = [
        ModelInfo(id="llama-3.3-70b-versatile", name="Llama 3.3 70B Versatile",
                  provider="groq", context_window=131072, supports_streaming=True,
                  supports_structured=False, max_output_tokens=8192),
    ]
    _requires_key = True

    def _get_api_key(self) -> Optional[str]:
        raw = os.getenv("GROQ_API_KEYS") or ""
        first = raw.split(",")[0].strip().strip('"').strip("'") if raw.strip() else None
        return first or os.getenv(self._api_key_env)
