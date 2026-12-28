"""Classify pipeline failures into a small set of user-facing causes.

Every failed run stores a `failure_cause` (machine readable, one of the
CAUSE_* constants) and a `failure_message` (a specific, friendly sentence the
UI can show directly). Raw provider/exception text stays in the run logs for
debugging but is never the primary message — it can contain model ids and
endpoint URLs that mean nothing to the user.

Causes:
- rate_limit:       provider said 429 / "rate limit" (free tier: 20 req/min,
                    shared across every user of the key).
- quota_exhausted:  daily free-model limit (50/day) or payment required (402).
                    Never retried — retrying cannot help until tomorrow.
- auth_error:       invalid/missing API key.
- provider_outage:  5xx, overload, timeouts, connection errors.
- engine_error:     a bug or unusable model output inside the pipeline itself.
- interrupted:       the server restarted mid-run (set on rehydration, never
                    classified from an exception).
"""
import re
from typing import Any

CAUSE_RATE_LIMIT = "rate_limit"
CAUSE_QUOTA = "quota_exhausted"
CAUSE_AUTH = "auth_error"
CAUSE_OUTAGE = "provider_outage"
CAUSE_ENGINE = "engine_error"
# Not an exception classification - set directly when a restart rehydrates a
# run that died with the old process (see generation_service._load).
CAUSE_INTERRUPTED = "interrupted"

USER_MESSAGES = {
    CAUSE_RATE_LIMIT: (
        "The LLM provider rate limit was hit (free tier allows 20 requests "
        "per minute, shared by everyone using this key). The run was stopped "
        "early to protect the remaining quota — wait about a minute and try again."
    ),
    CAUSE_QUOTA: (
        "The daily free-model limit was reached (50 requests per day on the "
        "free tier, shared by everyone using this key). The run was stopped "
        "without burning retries — try again after the daily reset, or buy "
        "OpenRouter credits to raise the limit to 1,000/day."
    ),
    CAUSE_AUTH: (
        "The LLM provider rejected the API key. Check the provider key in the "
        "deployment environment variables."
    ),
    CAUSE_OUTAGE: (
        "The LLM provider was temporarily unavailable (overloaded or timed "
        "out after a bounded retry). Try again in a few minutes."
    ),
    CAUSE_ENGINE: (
        "The pipeline hit an unexpected error while building (bad model "
        "output or an internal bug). See the log detail below."
    ),
    CAUSE_INTERRUPTED: (
        "The server restarted while this build was running, so it stopped "
        "mid-way. The files generated so far are kept — open this run and "
        "continue development to pick up where it left off."
    ),
}

# Provider errors travel wrapped ("OpenRouter API error: 429 Too Many
# Requests"), so classify by status-code attribute first, then by text.
_QUOTA_RE = re.compile(
    r"\b402\b|payment required|insufficient (?:quota|credits)|quota|billing|"
    r"daily (?:limit|request)|request budget|exhausted",
    re.IGNORECASE,
)
_RATE_RE = re.compile(r"\b429\b|rate limit|rate_limit|too many requests", re.IGNORECASE)
_AUTH_RE = re.compile(r"\b401\b|unauthorized|invalid api key|invalid_api_key|invalid key", re.IGNORECASE)
_OUTAGE_RE = re.compile(
    r"\b5\d\d\b|timeout|timed out|unavailable|overload|high demand|"
    r"connection|unreachable|refused|reset by peer",
    re.IGNORECASE,
)


def classify_exception(exc: Any) -> dict:
    """Return {'cause': CAUSE_*, 'message': friendly_sentence} for any error.

    Never raises and never includes secrets — the returned message is
    template text only; the raw exception stays in the run logs.
    """
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    text = str(exc)

    category = getattr(exc, "category", None)  # ProviderError carries one
    cause: str
    if status == 429 or (category is not None and getattr(category, "name", "") == "RATE_LIMIT") or _RATE_RE.search(text):
        cause = CAUSE_RATE_LIMIT
    elif status == 402 or (category is not None and getattr(category, "name", "") == "QUOTA_EXHAUSTED") or _QUOTA_RE.search(text):
        cause = CAUSE_QUOTA
    elif status == 401 or (category is not None and getattr(category, "name", "") == "AUTH_ERROR") or _AUTH_RE.search(text):
        cause = CAUSE_AUTH
    elif (category is not None and getattr(category, "name", "") in ("PROVIDER_OUTAGE", "NETWORK_TIMEOUT")) or _OUTAGE_RE.search(text):
        cause = CAUSE_OUTAGE
    else:
        cause = CAUSE_ENGINE

    return {"cause": cause, "message": USER_MESSAGES[cause]}
