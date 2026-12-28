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

## D7 — Planned: Supabase Auth with JWT verification (Phase 1, pre-recorded)

**Decision (to implement in Phase 1).** Verify Supabase JWTs in FastAPI
via `SUPABASE_JWKS_URL` (HS256 fallback to `SUPABASE_JWT_SECRET` for local
CLI dev). Every run gets a `user_id`; ownership enforced on run, files,
stream, download, preview, scorecard, stats and export (incl. continue
mode). Live progress authenticates via httpOnly SameSite cookie; downloads
via fetch + Bearer + blob (no tokens in URLs). Old ownerless runs keep
`user_id NULL` and are hidden from listings but still viewable by id.
`/runs` requires auth and filters by `user_id`. The server `GITHUB_TOKEN`
fallback in `/export/github` is removed — users supply their own PAT per
export. CORS moves to a required allowlist. Rate limiting becomes
per-user + real client IP (`X-Forwarded-For` from Render). Schema moves to
Supabase migrations with RLS enabled on all tables.
