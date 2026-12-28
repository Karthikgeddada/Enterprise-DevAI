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

## D12 — Lint + typing baseline: ruff and mypy adopted (2026-12-29, Phase 2)

**Decision.** `backend/pyproject.toml` now carries the tool config: ruff
(target py312; select E/F/W/I/B/UP/C4/SIM/RUF) and mypy (incremental —
`check_untyped_defs`, `no_implicit_optional`, tests excluded until
annotations land), plus pytest config. Finds are ignored individually,
with a reason in the file, never blanket-suppressed: EXE002 (workspace
checkouts carry +x but git records 100644 — not a repo issue), B008
(FastAPI's `Depends()` in defaults is the framework idiom), BLE001/S110
(the pipeline contract is "never crash the app", so broad excepts are
deliberate and narrowed where it matters), RUF012 (mutable class
defaults — known debt), E501/SIM108/SIM117/RUF001-003 (line length is
formatter territory; ternary/nested-with rewrites hurt readability; the
unicode punctuation in feed strings is intentional).

**Why.** ~500 findings at baseline, mostly mechanical (PEP 585/604 typing
modernization, import order, unused imports). All fixed and verified
before commit (pytest + ruff + mypy green in a fresh clone). Two real
bugs surfaced: `coder_agent_legacy` called `coder_agent` without the
required `context` argument (dead code that would TypeError if ever
invoked — deleted) and `migrations/apply.py` shipped with an unterminated
string literal (mangled regex escape) that would have killed the one-time
Render migration — fixed, plus a new syntax sweep test parsing every
backend .py file.

**Rejected.** Strict mypy now (`disallow_untyped_defs` everywhere) —
annotation work is staged after structure lands; committing lint fixes
without running the suite in a fresh clone (the earlier apply.py bug
proved green tests alone can hide script-level syntax errors).

## D13 — generation_service split scope; engine dedupe rejected (2026-12-29, Phase 2)

**Decision.** The single-writer persistence machinery moves to
`services/run_persistence.py` — `persist` (durable synchronous write),
`persist_async` (coalesced hot-path write), `flush` (drain), plus
`attach_runs()` which binds the live run dict. `generation_service`
keeps the historical names (`_persist`, `_persist_async`,
`_flush_persistence`) as module aliases, so callers and tests are
unchanged. The binding is attached as a *callable* reading the current
`_runs` attribute, so tests that rebind `gs._runs` keep persistence
working.

**Why.** generation_service had grown to 657 lines mixing pipeline
orchestration with persistence infrastructure; the writer is a
self-contained concern with its own docstring contract and its own
thread.

**Rejected.** Deduping the custom-vs-langgraph orchestration in
`_run_pipeline`: the dispatcher is ~50 lines whose branches share only
the log/persist wiring; merging them would couple two deliberately
independent engines (langgraph is an optional import with fallback).
Also rejected: moving the activity emitters out — they are
pipeline-internal. Pydantic request models were NOT added anew —
`PromptRequest`/`GithubExportRequest` already exist in `routes/api.py`;
churn would add risk for zero product value.

## D14 — Frontend: React+TS+Vite with a committed dist bundle (2026-12-29, Phase 3)

**Decision.** The legacy vanilla app (app.js, 51KB; dashboard.html; config.js;
style.css) is replaced by a Vite + React 18 + TypeScript + Tailwind app in
`frontend/`. The built bundle `frontend/dist/` is COMMITTED on purpose:
the FastAPI app (app/main.py) and the Docker image serve it same-origin at
`/`, so a backend-only deploy (Render free tier) needs no node toolchain;
Vercel builds from source instead (`framework: vite`). CI has a dedicated
frontend job that runs `npm ci && npm run build` and fails when the
committed `dist/` is stale (the root `.gitignore` `dist/` rule — a Python
packaging rule — is explicitly un-ignored for `frontend/dist`). The legacy
`?api_key=` query-param download URLs are gone: downloads are fetch + blob
with header auth, closing the last Phase 1 inconsistency (the backend had
already started rejecting query-param keys).

Stack choices: SSE over `fetch` streaming rather than `EventSource`
(EventSource cannot send the Authorization header, and tokens must never
ride in query params) with the 2s `/status` polling fallback preserved;
Supabase email magic-link sign-in via `supabase-js` (optional — anonymous
open mode when env vars are unset, matching the backend's open/required
auth modes); TanStack Query for server state; `@monaco-editor/react` for
the editor with in-browser edits feeding the next continue-run as
`edited_files`; the free-tier tracker ring polls GET `/quota` (counts
only — the OpenRouter key never reaches the browser).

**Why.** The old 1400-line vanilla app had no type safety, no component
structure, and leaked credentials into URLs. A typed React app gives
compile-time verification of every API integration point (this build
typechecked clean before commit). Committing dist keeps the two deploy
targets honest: Render/Docker never need npm, and CI guarantees the
bundle matches the source.

**Rejected.** Keeping/serving the old app alongside the new one (two UIs to
maintain, double the auth surface); Next.js (no SSR/SEO need — this is an
authenticated workspace tool; Vite is simpler and builds static); sending
the API key or token via query param or localStorage (headers only);
uncommitted dist + a Render npm build stage (would change the current
Render settings and add a node runtime to a Python service for no gain).
Node/npm were unavailable in the authoring environment, so the frontend
was scaffolded and verified with a pip-installed node/npm wheel (node 24,
npm 11) — `npm run build` (tsc --noEmit + vite) ran green before commit.

## D15 — Phase 4: diff-focused review, Docker sandbox, interrupted resume, retention (2026-12-29)

**Decision.** Four lifecycle upgrades, no rewrites: (1) a pure-difflib
`services/diff_service.py` computes per-file unified diffs of a
continue-run vs its base; the reviewer agent receives them (both engines)
so review focuses on what changed, and `GET /diff/{run_id}` (owner-only)
exposes the same diffs to the UI. (2) `execution/docker_executor.py` is
the Phase 4 sandbox: an opt-in (`SANDBOX_EXECUTOR=docker`) one-shot
docker-run with `--network none`, `--cap-drop ALL`, `--no-new-privileges`,
non-root uid, memory/cpu/pids caps and a hard wall-clock timeout; the
post-build `_maybe_verify` step is advisory (never flips run status) and
records `{'available': false}` when no sandbox is configured. (3) Restart
rehydration marks non-terminal runs failed with the new `interrupted`
cause and persists it; since their files are kept, `start_generation` now
accepts failed-with-files bases — "continue development" on an interrupted
run IS the resume path (no pipeline checkpoint restore; a restart
mid-build restarts the build from the kept files). (4)
`RUN_RETENTION_DAYS` (default 30, 0=off) prunes stale runs in one startup
DELETE pass via a FastAPI lifespan; `run_store` gains `base_run_id` and
`verification` columns (inline migrations, SQLite + Postgres).

**Why.** The reviewer re-reviewed the entire project on every continue
run — most expensive wasted tokens in the loop. Subprocess-based
execution was removed in Phase 1 as trivially bypassable; "sandboxed"
execution must actually be isolated or it is a lie. Phantom
"generating_code" runs polled forever after a restart and carried no
actionable state. An unbounded shared SQLite store on a free tier is a
time bomb.

**Rejected.** Restoring the pipeline from in-flight checkpoints (true
resume: complex, engine-coupled, and the LLM pipeline is only ~6 calls —
restarting from kept files is cheap and already user-visible);
running generated pytest in the sandbox by default (the stock slim image
has no pytest and the container has no network to install it — the
default verify command is an offline `python -m compileall` byte-compile
sweep; a custom SANDBOX_IMAGE/SANDBOX_VERIFY_COMMAND can run real
suites); E2B or gVisor (another vendor dependency); per-file TTL instead
of a startup sweep (one DELETE is enough at this scale); marking
verification results as pass/fail gating for the run status (advisory
only — a generated test suite failing is information, not a broken
build).