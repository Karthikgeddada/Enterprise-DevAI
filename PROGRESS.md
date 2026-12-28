# Upgrade progress — Enterprise-DevAI production upgrade

Resume file: read this first after an interruption. Branch `upgrade`,
baseline tag `backup-before-upgrade`. Full plan in docs/DECISIONS.md D-records
plus the phase list in the upgrade brief.

## Phase 0 — Diagnose & quota/failure hardening — DONE (2026-12-28)

Findings (verified against the deployed app and code):
- Deployed backend (`enterprise-devai-les9.onrender.com`) reports `ok` but
  `/stats` shows 0 runs — Supabase persistence unverified; `/api/health` now
  exposes `db_backend/db_ok/db_error` so a broken `DATABASE_URL` is visible.
- Many "failed" runs traced to rate/quota errors shown as raw exceptions;
  root causes now classified and persisted (see DECISIONS.md D1-D6).

Changes:
- `services/failure_cause.py`: exception → cause + friendly message.
- `services/quota.py`: OpenRouter daily counter (60s cache), pre-build gate
  (block < 8 remaining, warn < 15), `/quota` endpoint (counts only, no key).
- `run_store.py`: failure_cause/failure_message columns (PG + SQLite inline
  migrations), `check_db()`, `last_error()`, `db_backend()`.
- `generation_service.py`: trivial-prompt gate (≥10 chars, has letters),
  quota pre-check wired, failures classified and persisted, `/status` + SSE
  payloads include failure fields.
- `providers/errors.py`: 402 → QUOTA_EXHAUSTED (never retried); fixed
  `quota_exhaustured` typo (nothing depended on the old string).
- `providers/retry.py`: opt-in `rate_limit_retries` cap; production call
  sites (llm_config, registry) use max_retries=2, 429→1 retry honoring
  Retry-After. Defaults unchanged — existing retry tests still pass.
- `config/llm_config.py`: per-run request budget (RUN_REQUEST_BUDGET=10).
- Legacy tests using prompt "x" updated to realistic prompts (gate is now
  product behavior; see DECISIONS.md D4).

Tests: 276 passed, 7 skipped (baseline 245 passed, 7 skipped). New files:
test_failure_cause.py, test_quota.py, test_prompt_gate.py,
test_health_and_failures.py. All LLM calls mocked.

Request budget per build: ~6-7 typical, ≤8 nominal cap, worst case ~21 only
under sustained provider outages; 429 → 1 retry; 402/daily-limit → 0 retries.

## Phase 1 — Security (auth, ownership, RLS, rate limits) — DONE
Implemented exactly as pre-recorded in DECISIONS.md D7 (plus D8–D11 for the
hardening details and deviations, all recorded there).

- `services/auth.py` (NEW): Supabase JWT verification (RS256 via
  SUPABASE_JWKS_URL with 1h JWKS cache, or HS256 via SUPABASE_JWT_SECRET);
  open/required modes by env; Bearer header or access_token cookie only;
  anon-role tokens rejected; /api/health reports auth_mode.
- `services/guard.py`: keys via X-API-Key/Bearer/api_key cookie (query param
  removed); rate limit keyed by user id or real client IP (X-Forwarded-For
  first hop, Render), window/max envs unchanged.
- `services/run_store.py`: user_id column (SQLite + PG inline migrations);
  save/load round-trip user_id; list_runs + fetch_stats_rows scoped by
  owner (own + legacy NULL rows); PG upsert COALESCEs user_id.
- `services/generation_service.py`: start_generation(user_id=...) threads
  ownership into runs and continue-mode base-run checks (foreign base =
  same "not found" error as missing).
- `routes/api.py`: _own_run() on status, stream, files, preview, scorecard,
  download (both formats), export/github, /runs and /stats scoped; auth deps
  on every run endpoint; server GITHUB_TOKEN fallback REMOVED (user PAT
  only); /api/health includes auth_mode.
- `app/main.py`: CORS allowlist-only (ALLOWED_ORIGIN, comma-separated;
  unset = same-origin only), allow_credentials=True,
  ALLOW_CORS_WILDCARD=true local-dev escape hatch.
- `migrations/` (NEW): 0001_supabase_auth.sql (columns, index, RLS policies
  own-or-legacy) + apply.py idempotent runner with schema_migrations table.
- `security/path_validator.py`: Windows drive letters (C:\, c:/x) and any
  backslash rejected.
- `execution/isolated_executor.py`: SubprocessExecutor (shell=True allowlist)
  deleted entirely.
- `.env.example`, `backend/requirements-web.txt` (PyJWT, cryptography)
  updated.

Tests: 302 passed, 7 skipped (was 276 after Phase 0). New:
test_auth.py (14 tests), test_ownership.py (10 tests), Windows-path tests in
test_path_security.py. Updated deliberately: test_api_guard (query param
now rejected; bucket key ip:testclient), test_github_export (env-token
fallback now refused), test_edited_files/test_multi_model (fake signatures,
  run seeding for owner checks). All LLM calls mocked; no network/DB dials.

Deploy notes (Render): set SUPABASE_JWKS_URL (or SUPABASE_JWT_SECRET) and
ALLOWED_ORIGIN=<frontend URL>; run `python backend/migrations/apply.py`
with DATABASE_URL once. Without those envs the app stays in open mode and
behaves exactly as the current deployment.

## Phase 2 — Structure & cleanup — DONE (2026-12-29)

- Dead subsystem removal (import-graph verified unreachable first): deleted
  `backend/storage/` (repository, sqlite_repository), `backend/workflows/`
  (graph, task_state), `services/{persistence,task_service,diff_service,
  project_service,checkpoint_service,usage_service}.py`, `security/audit.py`,
  `config/settings.py` (dead DEVTEAM_* settings), `agents/{planner_agent,
  context_agent}.py`; coder_agent lost its dead project_id/task_id params and
  unreachable usage hook. Obsolete tests (test_integration,
  test_project_persistence, test_diff_patch, test_task_state) removed in a
  SEPARATE commit, only after a green scratch-suite run.
- Event-loop persistence fix: single FIFO writer thread serializes all
  run_store writes; hot paths (_add_activity, _tool_end, both pipeline log
  closures) queue coalesced dirty-flag writes; run start + terminal states
  use the durable synchronous persist. New test pins coalescing (50 queued
  checkpoints → ≤10 writes, final state durable).
- `migrations/apply.py` shipped a broken string literal (mangled escape) —
  fixed; new `tests/test_syntax_sweep.py` parses every backend .py file.
- ruff + mypy adopted (`backend/pyproject.toml`) — ~500 findings fixed
  (typing modernization, import order, raise-from-in-except, async-generator
  supertype signature, DeepSeek str|None return, selected_model guard);
  `coder_agent_legacy` deleted (its call was missing `context` — would
  TypeError if ever invoked); asyncio tasks now hold strong refs (no mid-run
  GC). See DECISIONS.md D12.
- generation_service split: persistence writer extracted to
  `services/run_persistence.py`; historical names kept as aliases in
  generation_service so callers/tests unchanged (see D13). Engine-orchestration
  dedupe evaluated and REJECTED — dispatcher already thin, engines stay
  independent. Pydantic request models already existed
  (PromptRequest/GithubExportRequest) — no churn.

Tests: 250 passed, 7 skipped, 3 warnings (~5s; was 302 before obsolete-test
removal, 245 baseline). ruff: clean. mypy: clean (51 files). All LLM calls
mocked; no network/DB dials.

## Phase 3 — React + TS frontend — DONE (2026-12-29)

Legacy vanilla app (app.js 51KB, dashboard.html, config.js, style.css)
replaced with a Vite + React 18 + TypeScript + Tailwind app in `frontend/`
(see DECISIONS.md D14):

- VS Code-style workspace: explorer, Monaco editor, generate/continue
  panel, live agent activity feed, run history, scorecard modal,
  dashboard, export-to-GitHub dialog, download (ZIP / VS Code bundle).
- SSE over fetch streaming (Authorization header; EventSource can't send
  headers) with the 2s /status polling fallback.
- Supabase email magic-link sign-in (optional; anonymous open mode when
  env unset) — Bearer token on every call, never in URLs.
- Free-tier tracker ring polls GET /quota (counts only; key never leaves
  the backend). TanStack Query for server state.
- In-browser Monaco edits feed the next continue-run as edited_files.
- `?api_key=` query-param download URLs gone — fetch + blob + headers.
- `frontend/dist` COMMITTED (root .gitignore un-ignores it): FastAPI
  (app/main.py) and Docker serve it same-origin; no node toolchain on
  Render. Vercel: `framework: vite`, rootDirectory frontend, builds
  itself. CI: new frontend job (npm ci, typecheck+build, dist freshness
  check) + lint job (ruff+mypy).
- Node/npm unavailable in the authoring environment — verified with a
  pip-installed node/npm wheel (node 24 / npm 11): `npm install` +
  `npm run build` (tsc --noEmit + vite build) green; bundle served by the
  app under TestClient (GET / 200, /api/health ok).

Verification this phase (fresh stage copy of the full repo): 250 passed,
7 skipped, 3 warnings; ruff clean; mypy clean (50 files; the “51 files”
note in the Phase 2 record was a miscount — 50 is the true baseline,
reconfirmed on HEAD). Secret scan of the full diff: clean (only hit was a
placeholder inside a deleted legacy file).

Commits: 2fd50fe (frontend + dist + gitignore), 7c539e8 (deploy configs:
main.py mount, vercel.json, render.yaml, CI jobs, .env.example).

Deploy notes (unchanged from Phase 1 + new): Render needs ALLOWED_ORIGIN
set to the Vercel URL (sync:false in render.yaml) for cross-origin; Vercel
project needs VITE_API_BASE + optional VITE_SUPABASE_URL/ANON_KEY build
vars; dist is already committed so the CURRENT Render build/start commands
still work as-is.
## Phase 4 — Review diffs, sandboxed tests, resume — DONE (2026-12-29)

Built in a scratch stage (/tmp/s4, full repo copy) and applied as one
patch after the whole phase was green: **264 passed / 7 skipped / 3
warnings (~5.8s)** — up from 250, +14 new tests — ruff clean, mypy clean
(52 files), TestClient boot check with the new dist (GET / → 200, /api/health
ok, lifespan prune exercised), stage↔workspace diff identity verified,
secret scan clean (the one grep hit is supabase-js's own JWT-prefix
constant inside the minified bundle — library code, was in the Phase 3
dist too).

What shipped:

- **Diff-focused review** (D15): `services/diff_service.py` (difflib,
  capped at 100 files / 2000 lines); reviewer_agent takes `changes=` on
  continue-runs (custom + langgraph engines); `GET /diff/{run_id}`
  (owner-only, 404 when no base).
- **Docker sandbox** (D15): `execution/docker_executor.py` — opt-in via
  `SANDBOX_EXECUTOR=docker`, one-shot `docker run --rm` with network none,
  cap-drop ALL, no-new-privileges, uid 1000, mem/cpu/pids caps, hard
  timeout; `run_in_sandbox()` materializes generated files into a temp
  dir (deleted after). Advisory `_maybe_verify` post-build step (never
  flips status, records `available:false` when off). Default verify
  command: offline `python -m compileall -q .`; override with
  `SANDBOX_VERIFY_COMMAND` + `SANDBOX_IMAGE`.
- **Interrupted-run resume** (D15): new `interrupted` failure cause;
  `_load()` marks non-terminal rehydrated runs failed/interrupted and
  persists the terminal state; `start_generation` accepts failed bases
  WITH files (in-progress bases still rejected: "still in progress");
  run dicts persist `base_run_id` + `verification` (new store columns,
  both backends, inline migration).
- **Retention** (D15): `prune_expired(days)` in run_store + FastAPI
  lifespan startup sweep, `RUN_RETENTION_DAYS` (default 30, 0=off);
  `render.yaml` documents it.
- **Frontend**: DiffModal ("Changes vs base", colored +/-), sandbox
  verification badge in the status bar, one /status fetch on completion
  to pick up fields the SSE payload lacks; dist rebuilt (index-C9xHLKaV
  → index-uGvaDkAk.js, 459.57 kB; tsc --noEmit green, 148 modules).

Tests added: test_run_lifecycle.py (interrupted rehydration + persisted
terminal state, continue-from-failed, prune only-old-runs, disabled=0),
test_docker_executor.py (env gating, lockdown flags in argv, timeout,
no-file-writes short-circuit, temp-dir cleanup — docker subprocess faked,
nothing executes), test_diff_service.py (change kinds, +/- counts, caps,
endpoint flow). Updated: base-status contract tests (live non-terminal →
"still in progress"), reviewer mocks accept `changes=`.

Commits: dfec7ce (lifecycle + retention + sandbox), 5f86cc9 (diff-based
review + /diff), 5401af3 (frontend diff modal + badge + dist rebuild).

Deploy notes (Phase 4 adds): nothing required — retention defaults to
30 days and the sandbox is off unless `SANDBOX_EXECUTOR=docker` is set on
a Docker-capable host (Render free tier has no Docker socket; sandbox
stays off there and the UI reports "verification off", which is honest).
## Phase 5 — Observability & CI — NOT STARTED
## Phase 6 — Docs & final push — NOT STARTED
