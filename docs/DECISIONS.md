# Architecture Decision Records — Enterprise-DevAI production upgrade

Small, dated records of decisions made during the upgrade. Newest at the
bottom. Each records the decision, why, and what was rejected.

## D1 — Retry budget for shared free-tier quota (2026-12-28, Phase 0)

**Decision.** Production LLM call sites cap retries at `RetryPolicy(max_retries=2,
rate_limit_retries=1)`; defaults stay `max_retries=3` for other callers.
A per-run request budget (`RUN_REQUEST_BUDGET`, default 10) counts every
outbound model call via a ContextVar and aborts the run when exceeded.

**Why.** One build costs ~6-7 model requests (requirements, architecture,
code, review, optional debug, tests, docs). With the old per-agent
`max_retries=4`, a bad day could burn ~29 requests against a shared
daily ceiling of 50 (OpenRouter free tier, verified in their docs).
Worst case now: ~21 and only when the provider keeps returning
retryable outages; 429s get exactly one retry honoring `Retry-After`.

**Rejected.** Cutting agents (reviewer/debugger) — loses product value;
the budget cap achieves the same worst-case bound deterministically.

## D2 — Failure taxonomy and persisted causes (2026-12-28, Phase 0)

**Decision.** `services/failure_cause.py` maps any pipeline exception to
one of five causes — `rate_limit`, `quota_exhausted`, `auth_error`,
`provider_outage`, `engine_error` — each with a fixed, user-facing
message. `run_store` persists `failure_cause` + `failure_message`
(columns added by inline migration for both Postgres and SQLite) and
`/status`, `/stream` return them.

**Why.** Raw provider text is neither actionable nor secret-safe. The
UI can now say "daily limit reached, resets at 00:00 UTC" instead of
showing a traceback.

**Rejected.** Sending raw exception strings to the client — leaks URLs
and occasionally embedded credentials.

## D3 — 402 is a quota error, never retried (2026-12-28, Phase 0)

**Decision.** `classify_error` treats HTTP 402 (and "payment required",
"insufficient credits") as `QUOTA_EXHAUSTED` (retryable=False). Also fixed
the enum value typo `quota_exhaustured` → `quota_exhausted` (checked: no
dependent on the misspelled string).

**Why.** Retrying a spent daily limit cannot succeed until 00:00 UTC and
burns the per-run request budget on guaranteed failures.

## D4 — Trivial prompts rejected before any model call (2026-12-28, Phase 0)

**Decision.** `start_generation` rejects prompts shorter than 10 chars or
with no alphabetic characters, before quota checks and pipeline start.

**Why.** "hi" would burn 6-7 requests for a guaranteed failure. Three
legacy tests used "x" as a placeholder prompt; they now use realistic
prompts (the gate is the product behavior they no longer exercise).

## D5 — Pre-build quota gate (2026-12-28, Phase 0)

**Decision.** `services/quota.py` reads OpenRouter's key endpoint
(`GET /api/v1/key`, 60s cache) server-side. `check_before_build` blocks
the run (400) when remaining < 8 (one build cannot fit), warns in the run
log below 15, and never estimates — when the counter is unavailable the
`/quota` endpoint reports `available: false`.

**Why.** The quota is shared by all users of the key; a client-side
counter would not see other users' usage. Counts only leave the backend —
the key never does.

**Rejected.** Estimating remaining quota from local counts (wrong under
multi-user sharing); blocking on missing counter data (would brick the
app when OpenRouter omits the field).

## D6 — Health tells the truth about persistence (2026-12-28, Phase 0)

**Decision.** `/api/health` now returns `{status, db_backend, db_ok,
db_error}` from a non-fatal `SELECT 1` probe plus the store's last
persistence error.

**Why.** Diagnosis Phase 0 found the deployed app reported `ok` while run
persistence was unverified — a broken `DATABASE_URL` was invisible.

**Rejected.** Failing the health check when the DB is down — the app
still serves cached content; monitoring wants the signal, not an outage.

## D7 — Supabase Auth with JWT verification (2026-12-28, Phase 1 — IMPLEMENTED)

**Decision.** `services/auth.py` verifies Supabase JWTs: RS256 via
`SUPABASE_JWKS_URL` (JWKS cached 1h) or HS256 via `SUPABASE_JWT_SECRET`
(local dev). Tokens travel only via `Authorization: Bearer` header or the
`access_token` cookie — never a URL query param. Two modes, chosen by env
at call time: `required` (either env var set → missing/invalid token =
401) and `open` (unset → anonymous local/demo use, visible in `/api/health`
as `auth_mode`). Only `sub` (user uuid) and `email` claims are extracted;
`role: anon` tokens are rejected — the anon key shares the signing secret
but is not a session. Misconfiguration (verify with no backend configured)
fails loud (500), never a silent pass.

Every run gets a `user_id` (SQLite + PG inline migrations, plus
`backend/migrations/0001_supabase_auth.sql` with RLS policies for own +
ownerless-legacy rows and a `schema_migrations`-tracked `apply.py`
runner); ownership is enforced on status, stream, files, preview,
scorecard, download, export, history listing, stats and continue mode — a
foreign run is a plain 404 (no existence leak). Legacy ownerless runs
(`user_id NULL`) stay visible to everyone signed in. In open mode
everything behaves as before (public demo).

**Deviations from the original plan, deliberate:** (1) `/runs` shows
prompts in both modes — in required mode anonymous callers can never reach
it (401), so cross-user leakage is already impossible and redacting would
only break the local demo's history UI; (2) migrations live in
`backend/migrations/` with a plain SQL runner rather than the Supabase CLI
— the deployed DB is reached via Render's pooled connection, and a plain
runner keeps deploys provider-agnostic.

## D8 — Keys out of URLs; per-user rate limiting (2026-12-28, Phase 1)

**Decision.** `services/guard.py` accepts the API key from X-API-Key,
Bearer header or `api_key` cookie — `?api_key=` is no longer a transport
(the browser download flow is fetch + blob, so this costs nothing). Rate
limiting keys by authenticated `user_id` when signed in, else by real
client IP (`X-Forwarded-For` first hop, as set by Render; falls back to
the socket peer).

**Why.** Keys/tokens in URLs leak into server logs, browser history and
Referer headers; per-IP limits punish users behind a NAT. Trade-offs,
documented: X-Forwarded-For is trustworthy only behind exactly one proxy
(Render sets it); the limiter is in-memory single-process — an honest local
cap, not a production limiter.

**Rejected.** Keeping the query param for the plain `<a>` download link
(fetch + blob replaces it); trusting XFF on self-hosted multi-proxy
setups (documented instead of coded around).

## D9 — No server GITHUB_TOKEN fallback (2026-12-28, Phase 1)

**Decision.** `/export/github` uses ONLY the token supplied in the request
body; the former `os.getenv("GITHUB_TOKEN")` fallback is removed.

**Why.** The fallback let any visitor push using the server's GitHub
credentials — a visitor's export must never act as the server's identity.
The frontend collects the user's own PAT per export.

## D10 — CORS allowlist with credentials (2026-12-28, Phase 1)

**Decision.** `ALLOWED_ORIGIN` unset = no cross-origin access (the
same-origin static frontend at `/` still works). Set = comma-separated
exact origins (the Vercel URL). `allow_credentials=True` (required for
cross-origin cookie-auth SSE) — safe only because the wildcard is gone;
`ALLOW_CORS_WILDCARD=true` is an explicit local-dev escape hatch.

## D11 — shell=True executor removed; Windows-style paths rejected (2026-12-28, Phase 1)

**Decision.** `SubprocessExecutor` (subprocess.run with shell=True behind a
first-token allowlist) is deleted; `IsolatedExecutor` remains the always-
unavailable stub, and Phase 4 sandboxing will use a container runner. Also:
`resolve_safe_path` now rejects Windows drive letters (`C:\src`, `c:/x`)
and any backslash outright.

**Why.** A shell allowlist is trivially bypassed (`python -c`, command
substitution), and the class was unreachable from the served app — risk
with no benefit.
