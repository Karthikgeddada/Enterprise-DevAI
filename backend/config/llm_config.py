import os
import threading
from contextvars import ContextVar

from dotenv import load_dotenv

load_dotenv()

# -----------------------------
# LLM Provider Configuration
# -----------------------------
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openrouter").lower()

# Per-run provider override (Feature 8: multi-model). set_run_provider()
# is called at run start BEFORE asyncio.create_task, so the value is
# inherited by the whole pipeline task — every agent's generate_response
# call sees it without a single agent signature change.
_run_provider: ContextVar[str] = ContextVar("run_provider", default="")


def set_run_provider(name: str) -> None:
    """Set the provider for the current run task chain; "" clears it."""
    _run_provider.set(name or "")


def get_run_provider() -> str:
    """Per-run override if set, else "" (caller falls back to LLM_PROVIDER)."""
    return _run_provider.get()


# Per-run model tier for OpenRouter ("free" | "premium" | "" = OPENROUTER_MODEL).
_run_model_tier: ContextVar[str] = ContextVar("run_model_tier", default="")


def set_run_model_tier(tier: str) -> None:
    """Set the OpenRouter model tier for the current run chain; "" clears it."""
    _run_model_tier.set(tier or "")


def get_run_model_tier() -> str:
    return _run_model_tier.get()


# Per-run request budget: a build costs ~6-7 model calls; the cap stops a
# retry storm from burning the shared free-tier quota (50/day on OpenRouter
# free models). Reads the env at call time so tests can shrink it.
def _run_request_budget() -> int:
    try:
        return max(1, int(os.getenv("RUN_REQUEST_BUDGET", "10")))
    except ValueError:
        return 10


_run_request_count: ContextVar[int] = ContextVar("run_request_count", default=0)


def bump_run_requests() -> int:
    """Count one outbound model request for this run; returns the new count."""
    n = _run_request_count.get() + 1
    _run_request_count.set(n)
    return n


def reset_run_requests() -> None:
    """Reset the per-run counter (called at run start; tests use it too)."""
    _run_request_count.set(0)


def resolve_run_provider() -> str:
    """Provider this run should use: per-run override, else the deployment
    default. Single source of truth for BOTH agent paths — generate_response
    and the registry-based coder — so one run never mixes providers across
    pipeline stages."""
    return get_run_provider() or LLM_PROVIDER


def resolve_run_model(provider_name: str = ""):
    """Model this run should use for the given provider: the per-run tier
    (premium/free/default) for OpenRouter, the env-configured model otherwise.
    Returns None for providers with no llm_config entry (qwen, custom) — the
    caller then falls back to the provider's registry default model."""
    provider = provider_name or resolve_run_provider()
    if provider == "openrouter":
        tier = get_run_model_tier()
        if tier == "premium":
            return OPENROUTER_PREMIUM_MODEL
        if tier == "free":
            return OPENROUTER_FREE_MODEL
        return OPENROUTER_MODEL
    if provider == "gemini":
        return GEMINI_MODEL
    if provider == "deepseek":
        return DEEPSEEK_MODEL
    if provider in ("groq", "ollama"):
        return DEFAULT_MODEL
    return None


def provider_choices() -> list:
    """Provider options a client may choose per run: 'auto' plus every
    provider with credentials configured on this deployment."""
    choices = [{"id": "auto", "label": f"Auto ({LLM_PROVIDER})"}]
    if os.getenv("GEMINI_API_KEY"):
        choices.append({"id": "gemini", "label": "Gemini"})
    if os.getenv("OPENROUTER_API_KEY"):
        choices.append({"id": "openrouter", "label": "OpenRouter"})
    if os.getenv("GROQ_API_KEYS") or os.getenv("GROQ_API_KEY"):
        choices.append({"id": "groq", "label": "Groq"})
    if os.getenv("DEEPSEEK_API_KEY"):
        choices.append({"id": "deepseek", "label": "DeepSeek"})
    if LLM_PROVIDER == "ollama" or os.getenv("OLLAMA_BASE_URL"):
        choices.append({"id": "ollama", "label": "Ollama (local)"})
    return choices


OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")
OPENROUTER_BASE_URL = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free")  # $0 default
OPENROUTER_FREE_MODEL = os.getenv("OPENROUTER_FREE_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free")
OPENROUTER_PREMIUM_MODEL = os.getenv("OPENROUTER_PREMIUM_MODEL", "deepseek/deepseek-v4.1-flash-1017")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")  # keep current: Google retires -latest aliases
DEFAULT_MODEL = os.getenv("DEFAULT_MODEL", "llama-3.3-70b-versatile" if LLM_PROVIDER == "groq" else "llama3:8b")

# -----------------------------
# API Key Rotation (Groq only)
# -----------------------------
def _load_keys():
    raw_keys = os.getenv("GROQ_API_KEYS") or os.getenv("GROQ_API_KEY") or ""
    keys = [k.strip().strip('"').strip("'") for k in raw_keys.split(",") if k.strip()]
    return keys

API_KEYS = _load_keys()
_key_index = 0
_lock = threading.Lock()

def get_async_client():
    if LLM_PROVIDER == "openrouter":
        from openai import AsyncOpenAI
        api_key = os.getenv("OPENROUTER_API_KEY")
        if not api_key:
            raise Exception("OPENROUTER_API_KEY is missing! Get one at https://openrouter.ai/keys and set it in your environment (or .env / Streamlit Secrets).")
        return AsyncOpenAI(api_key=api_key, base_url=OPENROUTER_BASE_URL), "openrouter"

    if LLM_PROVIDER == "ollama":
        from openai import AsyncOpenAI
        return AsyncOpenAI(
            api_key="ollama", # Ignored by Ollama
            base_url=OLLAMA_BASE_URL
        ), "ollama"

    # Default to Groq
    global _key_index
    if not API_KEYS:
        raise Exception("GROQ_API_KEY is missing! Please set it in Streamlit Secrets or your .env file.")

    with _lock:
        key = API_KEYS[_key_index]
        _key_index = (_key_index + 1) % len(API_KEYS)

    from groq import AsyncGroq
    return AsyncGroq(api_key=key), "groq"

async def generate_response(prompt_or_messages) -> str:
    """
    Unified ASYNC LLM generation supporting Groq (Free Tier) and Ollama (Local).
    """
    n = bump_run_requests()
    if n > _run_request_budget():
        # Wording matters: the pipeline's failure classifier maps this to
        # quota_exhausted (never retried) and shows a clear message.
        raise Exception(
            f"Run request budget exceeded: this build already made {n - 1} "
            "model requests (cap set by RUN_REQUEST_BUDGET). Stopping to "
            "protect the shared daily limit."
        )
    if isinstance(prompt_or_messages, str):
        messages = [{"role": "user", "content": prompt_or_messages}]
    else:
        messages = prompt_or_messages

    # Per-run override (Feature 8) falls back to the deployment default.
    provider = get_run_provider() or LLM_PROVIDER

    # For Local Ollama, we don't need failover
    if provider == "ollama":
        try:
            client, _ = get_async_client()
            response = await client.chat.completions.create(
                model=DEFAULT_MODEL,
                messages=messages,
                temperature=0.2,
                max_tokens=4096
            )
            return response.choices[0].message.content
        except Exception as e:
            raise Exception(f"Local LLM failed. Ensure Ollama is running at {OLLAMA_BASE_URL}. Original error: {e!s}") from e

    # Gemini (Google - hosted, cheap flash-lite models)
    if provider == "gemini":
        from providers.base import GenerationRequest
        from providers.gemini_provider import GeminiProvider
        from providers.retry import RetryPolicy

        gemini = GeminiProvider()
        # Demand spikes ("503 ... high demand") are common on the free tier;
        # bounded backoff retries them instead of failing the whole run.
        # max_retries=2 + rate_limit_retries=1 caps the worst case so one bad
        # build cannot burn the shared daily quota (see docs/DECISIONS.md).
        retry = RetryPolicy(max_retries=2, rate_limit_retries=1)

        async def _gemini_call() -> str:
            response = await gemini.generate(GenerationRequest(
                messages=messages,
                model=GEMINI_MODEL,
                temperature=0.2,
                max_tokens=4096,
            ))
            return response.content

        try:
            return await retry.execute_with_retry(_gemini_call)
        except Exception as e:
            raise Exception(f"Gemini API error: {e!s}") from e  # same error surface as before

    # OpenRouter (default): one key, many models; per-run tier picks free or premium
    if provider == "openrouter":
        from providers.errors import ProviderError, classify_error
        from providers.retry import RetryPolicy

        retry = RetryPolicy(max_retries=2, rate_limit_retries=1)
        tier = get_run_model_tier()
        model_id = (OPENROUTER_PREMIUM_MODEL if tier == "premium"
                    else OPENROUTER_FREE_MODEL if tier == "free"
                    else OPENROUTER_MODEL)

        async def _openrouter_call() -> str:
            try:
                client, _ = get_async_client()
                response = await client.chat.completions.create(
                    model=model_id,
                    messages=messages,
                    temperature=0.2,
                    max_tokens=4096
                )
                return response.choices[0].message.content
            except ProviderError:
                raise
            except Exception as e:
                raise classify_error(e) from e  # normalize so retryability applies

        try:
            return await retry.execute_with_retry(_openrouter_call)
        except Exception as e:
            raise Exception(f"OpenRouter API error: {e!s}") from e  # same error surface as before

    # DeepSeek: OpenAI-compatible API, cheap coding models
    if provider == "deepseek":
        from openai import AsyncOpenAI

        from providers.errors import ProviderError, classify_error
        from providers.retry import RetryPolicy

        api_key = os.getenv("DEEPSEEK_API_KEY")
        if not api_key:
            raise Exception("DEEPSEEK_API_KEY is missing! Get one at https://platform.deepseek.com and set it in your environment (or .env / Render env vars).")

        retry = RetryPolicy(max_retries=2, rate_limit_retries=1)

        async def _deepseek_call() -> str:
            try:
                client = AsyncOpenAI(api_key=api_key, base_url=DEEPSEEK_BASE_URL)
                response = await client.chat.completions.create(
                    model=DEEPSEEK_MODEL,
                    messages=messages,  # type: ignore[arg-type]
                    temperature=0.2,
                    max_tokens=4096
                )
                return response.choices[0].message.content or ""
            except ProviderError:
                raise
            except Exception as e:
                raise classify_error(e) from e  # normalize so retryability applies

        try:
            return await retry.execute_with_retry(_deepseek_call)
        except Exception as e:
            raise Exception(f"DeepSeek API error: {e!s}") from e

    # Groq Key Failover Logic
    last_error = "Unknown error"

    for _ in range(max(1, len(API_KEYS))):
        try:
            client, _ = get_async_client()
            response = await client.chat.completions.create(
                model=DEFAULT_MODEL,
                messages=messages,
                temperature=0.2,
                max_tokens=3500
            )
            return response.choices[0].message.content
        except Exception as e:
            last_error = str(e)
            print(f"API Attempt failed: {last_error}")
            if "invalid_api_key" in last_error.lower() or "401" in last_error or "organization_restricted" in last_error.lower() or "rate_limit" in last_error.lower() or "connection" in last_error.lower():
                continue
            raise Exception(f"Groq API Error: {last_error}") from e

    raise Exception(f"Groq API Error: {last_error}")
