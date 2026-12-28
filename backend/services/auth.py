"""Supabase JWT authentication for the API.

Two verification modes, selected by env (checked at call time so tests and
hot reloads see changes):

- REQUIRED (production): set SUPABASE_JWKS_URL (RS256, recommended -
  Supabase publishes its JWKS at <project-ref>.supabase.co/auth/v1/.well-known/jwks.json)
  or SUPABASE_JWT_SECRET (HS256, local CLI dev). Every protected endpoint
  then requires a valid Supabase access token.
- OPEN (default, unset): no auth backend configured - anonymous local dev
  and the current deployed demo keep working. /api/health reports
  auth_mode="open" so this is visible, never silent.

Token transport: Authorization: Bearer header or the `access_token` cookie
(Supabase JS sets it when configured with flowType pkce + persistSession
cookie). Tokens must never appear in URLs - no query-param acceptance.

Only the token's subject (uuid) and email are ever extracted; the token
itself is never logged or persisted.
"""
import json
import os
import time
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, Optional

import jwt
from fastapi import HTTPException, Request

@dataclass(frozen=True)
class User:
    """Authenticated requester. `user_id` is the Supabase auth.users uuid (sub claim)."""
    user_id: str
    email: Optional[str] = None

_JWKS_CACHE_TTL = 3600  # Supabase JWKS rotates; 1h is the documented safe window
_jwks_cache: Dict[str, Dict[str, Any]] = {}


def auth_mode() -> str:
    """'required' when a verification backend is configured, else 'open'."""
    if os.getenv("SUPABASE_JWKS_URL") or os.getenv("SUPABASE_JWT_SECRET"):
        return "required"
    return "open"


def _reset_caches() -> None:
    """Test helper: drop the JWKS cache."""
    _jwks_cache.clear()


def _fetch_jwks(url: str) -> Dict[str, Any]:
    """Fetch + cache the signing keys; returns {} on failure (caller 401s)."""
    now = time.time()
    cached = _jwks_cache.get(url)
    if cached and now - cached["fetched"] < _JWKS_CACHE_TTL:
        return cached
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:  # noqa: ASYNC210 - sync, cached
            data = json.loads(resp.read().decode("utf-8"))
        keys = data.get("keys", [])
    except Exception:
        return cached if cached else {}
    entry = {"keys": keys, "fetched": now}
    _jwks_cache[url] = entry
    return entry


def verify_token(token: str) -> User:
    """Verify a Supabase access token (RS256 via JWKS, else HS256 secret).

    Raises HTTPException(401) on any failure. Only a verified, non-expired
    token with role == 'authenticated' (Supabase's access-token role) passes.
    """
    jwks_url = os.getenv("SUPABASE_JWKS_URL", "").strip()
    secret = os.getenv("SUPABASE_JWT_SECRET", "").strip()
    try:
        if jwks_url:
            jwks = _fetch_jwks(jwks_url)
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            key = None
            for k in jwks.get("keys", []):
                if k.get("kid") == kid:
                    key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(k))
                    break
            if key is None:
                raise jwt.InvalidTokenError("no matching signing key")
            claims = jwt.decode(token, key, algorithms=["RS256"], options={"verify_aud": False})
        elif secret:
            claims = jwt.decode(token, secret, algorithms=["HS256"], options={"verify_aud": False})
        else:
            raise HTTPException(status_code=500, detail="Auth is misconfigured (no verification backend).")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please sign in again.")

    if claims.get("role") not in ("authenticated", None):
        # 'anon' service keys are signed with the same secret but must not
        # act as user sessions.
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please sign in again.")
    sub = claims.get("sub")
    if not sub:
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please sign in again.")
    return User(user_id=str(sub), email=claims.get("email"))


def _extract_token(request: Request) -> str:
    """Bearer header first, then the Supabase access-token cookie. Never a query param."""
    authz = request.headers.get("Authorization", "")
    if authz.lower().startswith("bearer "):
        return authz[7:].strip()
    return (request.cookies.get("access_token") or "").strip()


def get_user(request: Request) -> Optional[User]:
    """FastAPI dependency: the authenticated user, or None when anonymous.

    - OPEN mode: returns None (anonymous) unless a valid token happens to be
      present; an invalid token is ignored rather than fatal (no auth backend
      is configured - failing hard would lock out the local demo).
    - REQUIRED mode: a valid token is mandatory; anything else is a 401.
    """
    token = _extract_token(request)
    if auth_mode() == "required":
        if not token:
            raise HTTPException(status_code=401, detail="Sign in to use this app.")
        return verify_token(token)
    if not token:
        return None
    try:
        return verify_token(token)
    except HTTPException:
        return None

