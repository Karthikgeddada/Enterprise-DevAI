"""OpenRouter free-tier quota visibility and pre-build guard.

Reads GET https://openrouter.ai/api/v1/key with the server-side
OPENROUTER_API_KEY to learn how many free-model requests are used/allowed
today (`free_model_daily_requests`). The response is cached for 60s; only
the counts ever leave this module — the API key is NEVER returned, logged,
or sent to the browser.

Free-tier facts (verified in OpenRouter's docs, Dec 2026):
- free models: 20 requests/minute
- 50 requests/day with <10 credits ever purchased; 1,000/day at >=10 credits

If the key data lacks the daily counter, `available` is False and the UI
must show "unavailable" — we never estimate.
"""
import datetime as _dt
import json
import os
import threading
import urllib.request
from typing import Any, Dict, Optional

_KEY_URL = "https://openrouter.ai/api/v1/key"
_CACHE_TTL_SECONDS = 60.0

# One build costs ~6-7 model requests (requirements, architecture, code,
# review, optional debug, tests, docs). A build is blocked only when fewer
# than one more build could complete.
MIN_RUN_REQUESTS = 8
WARN_REMAINING = 15

_cache_lock = threading.Lock()
_cache: Optional[Dict[str, Any]] = None  # {"fetched_at": float, "data": ...}


def _fetch_key_info() -> Optional[Dict[str, Any]]:
    """Call OpenRouter's key endpoint. Returns the parsed 'data' object or
    None on any failure (missing key, network error, bad JSON)."""
    key = (os.getenv("OPENROUTER_API_KEY") or "").strip()
    if not key:
        return None
    try:
        req = urllib.request.Request(_KEY_URL, headers={
            "Authorization": f"Bearer {key}",
            "User-Agent": "devteam-ai/1.0",
        })
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return payload.get("data") if isinstance(payload, dict) else None
    except Exception:  # noqa: BLE001 — quota visibility must never break a build
        return None


def current_quota(force: bool = False) -> Dict[str, Any]:
    """{'available': bool, 'used': int|None, 'limit': int|None,
    'remaining': int|None, 'reset_at': str|None} — counts only, no key.

    reset_at is the next 00:00 UTC (the daily limit resets at midnight UTC);
    None when the counter itself is unavailable.
    """
    global _cache
    import time
    now = time.time()
    with _cache_lock:
        if not force and _cache is not None and now - _cache["fetched_at"] < _CACHE_TTL_SECONDS:
            data = _cache["data"]
        else:
            data = _fetch_key_info()
            _cache = {"fetched_at": now, "data": data}

    result: Dict[str, Any] = {
        "available": False, "used": None, "limit": None,
        "remaining": None, "reset_at": None,
    }
    if not isinstance(data, dict):
        return result

    counter = data.get("free_model_daily_requests")
    used: Optional[int] = None
    limit: Optional[int] = None
    if isinstance(counter, dict):
        used = _as_int(counter.get("usage"))
        limit = _as_int(counter.get("limit"))
    elif isinstance(counter, (int, float)):
        used = int(counter)
    if used is None:
        return result

    result["available"] = True
    result["used"] = used
    result["limit"] = limit
    result["remaining"] = (limit - used) if limit is not None else None
    tomorrow = _dt.datetime.now(_dt.timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    ) + _dt.timedelta(days=1)
    result["reset_at"] = tomorrow.isoformat()
    return result


def _as_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def reset_cache() -> None:
    """Test helper."""
    global _cache
    with _cache_lock:
        _cache = None


def check_before_build(provider: Optional[str] = None,
                       llm_provider_default: str = "") -> Optional[str]:
    """Gate a new build on the remaining daily quota. Returns a warning
    string to log into the run (may be None), or raises ValueError with a
    clear user-facing reason when there is not enough quota left for one
    more build.

    Only consults OpenRouter when this run would actually use it.
    """
    run_provider = provider if provider not in (None, "") else llm_provider_default
    if run_provider != "openrouter":
        return None
    if not os.getenv("OPENROUTER_API_KEY"):
        return None

    q = current_quota()
    if not q["available"]:
        return None  # never block on data we cannot see; UI shows 'unavailable'
    remaining = q["remaining"]
    if remaining is not None and remaining < MIN_RUN_REQUESTS:
        used, limit = q["used"], q["limit"]
        raise ValueError(
            f"Not enough free-model quota left today: {used}/{limit} requests "
            f"used, {remaining} remaining, and one build needs about "
            f"{MIN_RUN_REQUESTS - 1}-{MIN_RUN_REQUESTS}. The limit resets at "
            f"{q['reset_at']} (UTC midnight), or buy OpenRouter credits to "
            "raise it to 1,000/day."
        )
    if remaining is not None and remaining < WARN_REMAINING:
        return (
            f"Warning: only {remaining} free-model requests remain today "
            f"({q['used']}/{q['limit']} used). Builds cost ~6-7 requests."
        )
    return None
