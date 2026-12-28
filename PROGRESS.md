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

## Phase 1 — Security (auth, ownership, RLS, rate limits) — NOT STARTED
Plan recorded in docs/DECISIONS.md D7.

## Phase 2 — Structure & cleanup — NOT STARTED
## Phase 3 — React + TS frontend — NOT STARTED
## Phase 4 — Review diffs, sandboxed tests, resume — NOT STARTED
## Phase 5 — Observability & CI — NOT STARTED
## Phase 6 — Docs & final push — NOT STARTED
