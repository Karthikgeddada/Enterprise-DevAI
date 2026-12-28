"""Request guards for the expensive/exploit-prone API endpoints.

Two independent protections:

1. Optional API key: when the API_KEY env var is set, mutating/expensive
   endpoints (/generate, /download) require a matching X-API-Key header,
   Authorization: Bearer header, or `api_key` cookie. Query params are
   deliberately NOT accepted - keys in URLs leak into logs, history and
   Referer headers. The browser download flow uses fetch + blob, so a
   header/cookie always works.
   Unset (default) = open, so the public demo keeps working.

2. Rate limit on /generate and /export/github: keyed by authenticated user
   id when signed in, else the real client IP (X-Forwarded-For behind Render
   / other proxies). In-memory sliding window, single process - an honest
   local limit; at real scale it would move to Redis.

Env vars: API_KEY (empty = open), RATE_LIMIT_MAX (default 5),
RATE_LIMIT_WINDOW (default 600 seconds).
"""
import os
import time
from collections import deque
from typing import Optional

from fastapi import Depends, HTTPException, Request

from services.auth import User, get_user


def _api_key() -> str:
    # Read at call time so tests (and hot reloads) see env changes.
    return os.getenv("API_KEY", "").strip()


def _rate_limit_max() -> int:
    try:
        return max(1, int(os.getenv("RATE_LIMIT_MAX", "5")))
    except ValueError:
        return 5


def _rate_limit_window() -> int:
    try:
        return max(1, int(os.getenv("RATE_LIMIT_WINDOW", "600")))
    except ValueError:
        return 600


def provided_key(request: Request) -> str:
    """The caller's API key from a safe transport (header or cookie) only."""
    header = request.headers.get("X-API-Key", "").strip()
    if header:
        return header
    authz = request.headers.get("Authorization", "")
    if authz.lower().startswith("bearer "):
        return authz[7:].strip()
    return (request.cookies.get("api_key") or "").strip()


def require_api_key(request: Request) -> None:
    expected = _api_key()
    if not expected:
        return  # no key configured - endpoint stays open
    if provided_key(request) != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing API key.")


def client_ip(request: Request) -> str:
    """Real client IP: first hop of X-Forwarded-For (set by Render), else the
    socket peer. Untrusted single-proxy assumption documented in DECISIONS."""
    xff = request.headers.get("X-Forwarded-For", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# rate-limit key -> timestamps of recent calls (single process only)
_rate_buckets: dict = {}


def _limit_key(request: Request, user: Optional[User]) -> str:
    # Signed-in users are limited as a person, not as an IP shared with a
    # campus NAT; anonymous callers fall back to the real client IP.
    if user:
        return f"user:{user.user_id}"
    return f"ip:{client_ip(request)}"


def rate_limit(request: Request, user: Optional[User] = None) -> None:
    if user is None:
        # Direct calls (not via FastAPI's Depends) still resolve the user.
        user = get_user(request)
    key = _limit_key(request, user)
    now = time.time()
    window = _rate_limit_window()
    bucket = _rate_buckets.setdefault(key, deque())
    while bucket and now - bucket[0] > window:
        bucket.popleft()
    if len(bucket) >= _rate_limit_max():
        raise HTTPException(
            status_code=429,
            detail="Rate limit reached. Please wait a few minutes and try again.",
        )
    bucket.append(now)


def reset_rate_limiter() -> None:
    """Test helper."""
    _rate_buckets.clear()


def rate_limit_dep(request: Request, user: Optional[User] = Depends(get_user)) -> None:
    """FastAPI dependency form of rate_limit (Depends-injected user)."""
    rate_limit(request, user)
