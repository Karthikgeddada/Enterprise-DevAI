"""Full-project generation pipeline for the web app.

Runs the agent team (requirements -> architecture -> coding -> review ->
debug -> tests -> docs -> packaging) as a background asyncio task and tracks
progress in memory so the frontend can poll GET /status/{run_id}.

Statuses emitted (must match frontend/app.js):
    starting, analyzing_requirements, designing_architecture, generating_code,
    reviewing, debugging, testing, documenting, completed, failed
"""
import asyncio
import os
import time
import uuid
from typing import Any

from agents.architect_agent import architect_agent, architecture_files
from agents.coder_agent import coder_agent
from agents.debugger_agent import debugger_agent
from agents.documentation_agent import documentation_agent
from agents.packager_agent import packager_agent
from agents.requirement_agent import requirement_agent
from agents.reviewer_agent import reviewer_agent
from agents.tester_agent import tester_agent
from services import run_persistence, run_store
from services.failure_cause import CAUSE_INTERRUPTED, USER_MESSAGES, classify_exception

# A build costs ~6-7 model requests (requirements, architecture, code,
# review, optional debug, tests, docs). Anything shorter than this cannot
# describe a project and would burn quota for a guaranteed failure.
MIN_PROMPT_CHARS = 10

# In-memory run store: the live working copy the pipeline mutates on every
# step. Every change is mirrored to SQLite (services.run_store) so runs
# survive worker restarts - see _load/_persist below.
_runs: dict[str, dict[str, Any]] = {}

# Strong references to in-flight pipeline tasks (asyncio keeps only weak
# refs; without this a run can be garbage-collected mid-pipeline).
_background_tasks: set = set()

_TERMINAL = ("completed", "failed")


# Persistence lives in services.run_persistence (single writer thread,
# off the event loop). Attach the live run dict and keep the historical
# names as module attributes so tests and callers keep working unchanged.
run_persistence.attach_runs(lambda: _runs)  # reads the CURRENT binding
_persist = run_persistence.persist
_persist_async = run_persistence.persist_async
_flush_persistence = run_persistence.flush


def _load(run_id: str) -> dict[str, Any] | None:
    """Fetch a run from memory, or rehydrate it from SQLite after a restart.

    A run found on disk in a non-terminal state belonged to a pipeline that
    died with the old process, so it is marked failed (cause: interrupted)
    and persisted - a client should never poll a phantom "generating_code"
    forever. The files generated so far are kept, so "continue development"
    on the interrupted run is the resume path.
    """
    run = _runs.get(run_id)
    if run is not None:
        return run
    data = run_store.load(run_id)
    if data is None:
        return None
    status = data["status"]
    logs = list(data["logs"])
    interrupted = False
    if status not in _TERMINAL:
        status = "failed"
        interrupted = True
        logs.append(
            "Server restarted mid-run; this run stopped where it was. The "
            "files generated so far are kept - continue development to resume."
        )
    # Prompt travels with the run so the history dashboard can show it and
    # continue-mode keeps working after a restart rehydrates from SQLite.
    # Timing columns feed the scorecard (duration).
    run = {
        "status": status,
        "logs": logs,
        "files": data.get("files", []),
        "prompt": data.get("prompt", ""),
        "started_at": data.get("started_at"),
        "completed_at": data.get("completed_at"),
        "activity": list(data.get("activity", [])),
        "failure_cause": CAUSE_INTERRUPTED if interrupted else data.get("failure_cause"),
        "failure_message": USER_MESSAGES[CAUSE_INTERRUPTED] if interrupted else data.get("failure_message"),
        "user_id": data.get("user_id"),
        "base_run_id": data.get("base_run_id"),
        "verification": data.get("verification"),
    }
    _runs[run_id] = run
    if interrupted:
        # Persist the terminal state once so history/restarts never see the
        # phantom non-terminal status again (idempotent on re-load).
        _persist(run_id)
    return run


def _sanitize_path(path: Any) -> str | None:
    """Return a safe relative path, or None if the path is unsafe."""
    if not path or not isinstance(path, str):
        return None
    p = path.strip().replace("\\", "/").lstrip("/")
    parts = [seg for seg in p.split("/") if seg not in ("", ".", "..")]
    if not parts:
        return None
    return "/".join(parts)


def _sanitize_files(files: Any) -> list[dict[str, str]]:
    """Keep only files with a safe path and string content."""
    safe: list[dict[str, str]] = []
    if not isinstance(files, list):
        return safe
    for f in files:
        if not isinstance(f, dict):
            continue
        path = _sanitize_path(f.get("path"))
        content = f.get("content")
        if path is None or not isinstance(content, str):
            continue
        safe.append({"path": path, "content": content})
    return safe


def _project_context(base_files: list[dict[str, str]], per_file: int = 6000, max_chars: int = 60000) -> str:
    """Render the current project files as context for the coder agent."""
    parts: list[str] = []
    for f in base_files:
        content = f["content"]
        if len(content) > per_file:
            content = content[:per_file] + "\n... (truncated)"
        parts.append(f"--- {f['path']} ---\n{content}")
    return "\n\n".join(parts)[:max_chars]


def _merge_files(base_files: list[dict[str, str]], changes: list[dict[str, str]]) -> list[dict[str, str]]:
    """Overlay the coder's changed files onto the base project (by path)."""
    merged = {f["path"]: f["content"] for f in base_files}
    for f in changes:
        merged[f["path"]] = f["content"]
    return [{"path": p, "content": c} for p, c in merged.items()]


def _dedupe_files(files: list[dict[str, str]]) -> list[dict[str, str]]:
    """Drop duplicate paths, first occurrence wins.

    On continue runs the freshly generated ARCHITECTURE docs precede the
    copies inherited from the base project, so the new ones are kept.
    """
    seen = set()
    out: list[dict[str, str]] = []
    for f in files:
        if f["path"] in seen:
            continue
        seen.add(f["path"])
        out.append(f)
    return out


# ---------------------------------------------------------------- activity
# Structured activity events for the agent feed in the UI (Genie-style):
#   {"type": "thought", "text": "Analyzing requirements..."}
#   {"type": "file",    "action": "created"|"edited", "path": "app.py"}
#   {"type": "tool",    "label": "Generating test suite",
#                      "status": "running"|"done"|"failed", "detail": "..."}
# Every event carries a ts; the SSE feed ships the whole list and the
# frontend renders it. Emitters never raise.

def _add_activity(run_id: str, entry: dict[str, Any]) -> None:
    run = _runs.get(run_id)
    if run is None:
        return
    run.setdefault("activity", []).append({"ts": round(time.time(), 3), **entry})
    _persist_async(run_id)


def _tool_begin(run_id: str, label: str) -> None:
    """Open a tool row (renders with a live spinner in the UI)."""
    _add_activity(run_id, {"type": "tool", "label": label, "status": "running"})


def _tool_end(run_id: str, label: str, status: str = "done", detail: str = "") -> None:
    """Close the most recent running tool event with this label."""
    run = _runs.get(run_id)
    if run is not None:
        for ev in reversed(run.get("activity", [])):
            if (ev.get("type") == "tool" and ev.get("label") == label
                    and ev.get("status") == "running"):
                ev["status"] = status
                if detail:
                    ev["detail"] = detail
                ev["ended_ts"] = round(time.time(), 3)
                _persist_async(run_id)
                return
    # No matching begin (e.g. a restarted server rehydrated mid-run):
    # record the outcome as its own event so the UI stays truthful.
    _add_activity(run_id, {"type": "tool", "label": label,
                           "status": status, "detail": detail})


def _file_events(run_id: str, raw_files: Any) -> int:
    """Emit one 'created/edited file' event per generated file. Returns the
    count of events emitted (0 when the payload is unusable)."""
    n = 0
    for f in raw_files if isinstance(raw_files, list) else []:
        if not isinstance(f, dict):
            continue
        path = _sanitize_path(f.get("path"))
        if not path:
            continue
        _add_activity(run_id, {
            "type": "file",
            "action": "edited" if f.get("action") == "modify" else "created",
            "path": path,
        })
        n += 1
    return n


def _review_changes(base_files: list[dict[str, str]] | None,
                     code_files: list[dict[str, str]]) -> list[dict[str, str]] | None:
    """Diff summary for the reviewer on continue-runs (None on fresh runs).

    Focuses the review on what changed this iteration instead of
    re-reviewing — and re-paying for — the whole project.
    """
    if not base_files:
        return None
    from services.diff_service import project_diff
    diffs = project_diff(base_files, code_files)
    if not diffs:
        return None
    return [{"path": d["path"], "change": d["change"], "diff": d["diff"]} for d in diffs[:20]]


async def _maybe_verify(run_id: str, run: dict[str, Any]) -> None:
    """Post-build sandbox verification — advisory, never flips the run status.

    When SANDBOX_EXECUTOR=docker (and a Docker socket exists), runs the
    verify command over the generated files in a one-shot locked-down
    container. Default command: byte-compile every .py (offline, works in a
    stock slim image). Set SANDBOX_VERIFY_COMMAND/SANDBOX_IMAGE to run a
    real test suite (the container has no network to install pytest).
    Unavailable -> records {'available': False} so the UI can say
    verification is off, not silently imply tests passed.
    """
    try:
        from execution.docker_executor import DockerExecutor, run_in_sandbox
        if not DockerExecutor().is_available:
            run["verification"] = {"available": False}
            return
        run["logs"].append("Running sandbox verification...")
        run.setdefault("activity", []).append(
            {"ts": round(time.time(), 3), "type": "thought", "text": "Running sandbox verification..."})
        _tool_begin(run_id, "Sandbox verification")
        command = os.getenv("SANDBOX_VERIFY_COMMAND", "python -m compileall -q .").strip() \
            or "python -m compileall -q ."
        result = await asyncio.to_thread(run_in_sandbox, run.get("files", []), command, 120)
        ok = bool(result.get("success"))
        run["verification"] = {
            "available": True,
            "passed": ok,
            "executor": result.get("executor"),
            "exit_code": result.get("exit_code"),
            "output": (result.get("stdout") or result.get("stderr") or "")[-4000:],
        }
        _tool_end(run_id, "Sandbox verification", "done" if ok else "failed",
                  "all checks passed" if ok else f"exit {result.get('exit_code')}")
        run["logs"].append(
            f"Sandbox verification {'passed' if ok else 'failed'} (exit {result.get('exit_code')}).")
    except Exception as e:  # advisory only - verification must never fail a run
        run["verification"] = {"available": False, "error": str(e)[:200]}
    _persist_async(run_id)


async def _run_pipeline(run_id: str, prompt: str, base_files: list[dict[str, str]] | None = None) -> None:
    """Dispatch to the selected pipeline engine.

    PIPELINE_ENGINE env: "custom" (default - the proven asyncio pipeline) or
    "langgraph" (StateGraph orchestration in services.langgraph_pipeline). If
    the langgraph module isn't importable we log it and fall back to custom,
    so a missing dependency can never take the app down.
    """
    run = _runs[run_id]

    def log(msg: Any) -> None:
        run["logs"].append(str(msg))
        # Every log line doubles as a 'thought' in the activity feed, so
        # both pipeline engines stream the narrative without agent changes.
        run.setdefault("activity", []).append(
            {"ts": round(time.time(), 3), "type": "thought", "text": str(msg)})
        _persist_async(run_id)  # coalesced checkpoint write, off the event loop

    # Let code INSIDE the agents (coder retry loop, model calls) emit feed
    # events too. ContextVar is set in this task's context, so it dies with
    # the task — no cross-run leakage, no reset needed.
    from services import activity
    activity.set_emitter(lambda entry: _add_activity(run_id, entry))

    engine = os.getenv("PIPELINE_ENGINE", "custom").strip().lower()
    if engine == "langgraph":
        try:
            from services import langgraph_pipeline as _lg
        except ImportError as e:
            log(f"LangGraph engine unavailable ({e}); falling back to the custom pipeline.")
        else:
            try:
                final = await _lg.execute(
                    run_id,
                    prompt,
                    base_files,
                    set_status=lambda status: run.__setitem__("status", status),
                    log=log,
                )
                run["files"] = final.get("final_files", [])
                run["status"] = "completed"
                run["completed_at"] = time.time()  # scorecard duration
                log("Done. Project packaged as ZIP.")
                await _maybe_verify(run_id, run)
            except Exception as e:  # same failure contract as the custom engine
                run["status"] = "failed"
                cause = classify_exception(e)
                run["failure_cause"] = cause["cause"]
                run["failure_message"] = cause["message"]
                log(f"FAILED: {cause['message']}")
                log(f"Detail: {str(e)[:300]}")
            finally:
                # Terminal state: the one write that must be durable before
                # this coroutine ends (also drains the queued coalesced writes).
                _persist(run_id)
            return
    await _run_custom_pipeline(run_id, prompt, base_files)


async def _run_custom_pipeline(run_id: str, prompt: str, base_files: list[dict[str, str]] | None = None) -> None:
    run = _runs[run_id]

    def log(msg: Any) -> None:
        run["logs"].append(str(msg))
        # Mirror the narrative into the activity feed (Genie-style thoughts).
        run.setdefault("activity", []).append(
            {"ts": round(time.time(), 3), "type": "thought", "text": str(msg)})
        _persist_async(run_id)  # coalesced checkpoint write, off the event loop

    try:
        run["status"] = "analyzing_requirements"
        log("Analyzing requirements...")
        _tool_begin(run_id, "Analyzing requirements")
        requirements = await requirement_agent(prompt)
        _tool_end(run_id, "Analyzing requirements", "done", "Requirements extracted")
        log("Requirements extracted.")

        run["status"] = "designing_architecture"
        log("Designing architecture...")
        _tool_begin(run_id, "Designing architecture")
        architecture = await architect_agent(prompt, requirements)
        log("Architecture designed.")
        # Persist the design doc + Mermaid diagram as project files when the
        # architect included a mermaid block (empty otherwise).
        arch_files = architecture_files(architecture)
        _tool_end(run_id, "Designing architecture", "done",
                  f"{len(arch_files)} design file(s)" if arch_files else "")

        run["status"] = "generating_code"
        _tool_begin(run_id, "Writing project files")
        if base_files:
            log(f"Continuing development on the existing project ({len(base_files)} files)...")
            raw_code = await coder_agent(
                user_request=prompt,
                task_title="Apply the requested change to the existing project",
                task_description=architecture,
                context=_project_context(base_files),
            )
            _file_events(run_id, raw_code)
            code_files = _sanitize_files(raw_code)
            if not code_files:
                raise RuntimeError("Code generation returned no usable files.")
            code_files = _merge_files(base_files, code_files)
            log(f"Project updated — now {len(code_files)} files.")
        else:
            log("Generating code files...")
            raw_code = await coder_agent(
                user_request=prompt,
                task_title="Generate the full project",
                task_description=architecture,
                context="",
            )
            _file_events(run_id, raw_code)
            code_files = _sanitize_files(raw_code)
            if not code_files:
                raise RuntimeError("Code generation returned no usable files.")
            log(f"Generated {len(code_files)} code files.")
        _tool_end(run_id, "Writing project files", "done", f"{len(code_files)} file(s)")

        run["status"] = "reviewing"
        log("Reviewing code...")
        _tool_begin(run_id, "Reviewing code")
        review = await reviewer_agent(code_files, changes=_review_changes(base_files, code_files))
        _tool_end(run_id, "Reviewing code", "done", "Review complete")
        log(f"Review: {str(review)[:200]}")

        run["status"] = "debugging"
        log("Applying fixes if needed...")
        _tool_begin(run_id, "Applying self-heal fixes")
        fixed = _sanitize_files(await debugger_agent(code_files, review))
        if fixed:
            code_files = fixed
        _tool_end(run_id, "Applying self-heal fixes", "done",
                  f"{len(fixed)} file(s) patched" if fixed else "No fixes needed")

        # Genie-style verification: static checks on the patched code,
        # shown in the feed like any other tool row. Advisory only — a
        # crash here must never fail the run.
        _tool_begin(run_id, "Checking code")
        try:
            from services.validation_service import ValidationService
            vres = ValidationService().run_static_validation(run_id, code_files)
            if vres.passed:
                _tool_end(run_id, "Checking code", "done", "All static checks passed")
            else:
                _tool_end(run_id, "Checking code", "failed",
                          f"{len(vres.errors)} error(s), {len(vres.warnings)} warning(s)")
        except Exception as ve:
            _tool_end(run_id, "Checking code", "done", f"Checks skipped ({str(ve)[:80]})")

        run["status"] = "testing"
        log("Generating tests...")
        _tool_begin(run_id, "Generating test suite")
        raw_tests = await tester_agent(code_files)
        _file_events(run_id, raw_tests)
        test_files = _sanitize_files(raw_tests)
        log(f"Generated {len(test_files)} test files.")
        _tool_end(run_id, "Generating test suite", "done", f"{len(test_files)} test file(s)")

        run["status"] = "documenting"
        log("Writing documentation...")
        _tool_begin(run_id, "Writing documentation")
        raw_docs = await documentation_agent(code_files, requirements)
        _file_events(run_id, raw_docs)
        docs_files = _sanitize_files(raw_docs)
        log(f"Generated {len(docs_files)} documentation files.")
        _tool_end(run_id, "Writing documentation", "done", f"{len(docs_files)} doc file(s)")

        _tool_begin(run_id, "Packaging project")
        await packager_agent({
            "run_id": run_id,
            "code_files": code_files,
            "tests_files": test_files,
            "docs_files": arch_files + docs_files,
        })

        _tool_end(run_id, "Packaging project", "done", "ZIP ready")

        run["files"] = _dedupe_files(arch_files + code_files + test_files + docs_files)
        run["status"] = "completed"
        run["completed_at"] = time.time()  # scorecard duration (custom engine)
        log("Done. Project packaged as ZIP.")
        await _maybe_verify(run_id, run)
    except Exception as e:  # surface every failure to the UI, never crash the app
        run["status"] = "failed"
        # Classify so the UI can show a specific, actionable message instead
        # of a raw traceback (429 vs quota vs outage vs a pipeline bug).
        cause = classify_exception(e)
        run["failure_cause"] = cause["cause"]
        run["failure_message"] = cause["message"]
        # Close whatever stage tool was in flight so the feed shows ✕ on it.
        for ev in reversed(run.get("activity", [])):
            if ev.get("type") == "tool" and ev.get("status") == "running":
                ev["status"] = "failed"
                ev["detail"] = str(e)[:200]
                ev["ended_ts"] = round(time.time(), 3)
                break
        log(f"FAILED: {cause['message']}")
        log(f"Detail: {str(e)[:300]}")
    finally:
        # Terminal state (completed or failed - and even if the task is
        # cancelled): the one write that must be durable before this
        # coroutine ends. Also drains the queued coalesced writes.
        _persist(run_id)


def _sanitize_edited_files(edited_files) -> list[dict[str, str]]:
    """Validate user-edited files from the in-browser editor. Returns a
    clean [{path, content}] list; raises ValueError so bad input becomes
    a 400 instead of a failed run."""
    if not edited_files:
        return []
    if not isinstance(edited_files, list):
        raise ValueError("edited_files must be a list of {path, content} objects.")
    if len(edited_files) > 50:
        raise ValueError("Too many edited files (max 50).")
    out: list[dict[str, str]] = []
    for e in edited_files:
        if not isinstance(e, dict):
            raise ValueError("Each edited file must be an object with 'path' and 'content'.")
        path = str(e.get("path") or "").strip()
        content = e.get("content")
        if not path or content is None:
            raise ValueError("Each edited file needs a non-empty 'path' and 'content'.")
        if path.startswith("/") or "\\" in path or ".." in path.split("/"):
            raise ValueError(f"Invalid file path: {path}")
        out.append({"path": path, "content": str(content)})
    return out


async def start_generation(prompt: str, base_run_id: str | None = None,
                           provider: str | None = None,
                           edited_files: list[dict[str, str]] | None = None,
                           model_tier: str | None = None,
                           user_id: str | None = None) -> str:
    """Start a generation run in the background. Returns the run id.

    With base_run_id, the run continues development on that completed run's
    project: the coder receives the current files as context and its changes
    are merged on top of them.

    With provider ("auto"/None = deployment default), the run's LLM calls
    all go through that provider — threaded via a ContextVar set before
    asyncio.create_task, so every agent in the pipeline task inherits it.

    model_tier (OpenRouter only): "free" or "premium" — picks the free or
    paid OpenRouter model for this run; None = OPENROUTER_MODEL default.
    """
    if not prompt or not prompt.strip():
        raise ValueError("Prompt is required.")
    stripped = prompt.strip()
    if len(stripped) < MIN_PROMPT_CHARS or not any(c.isalpha() for c in stripped):
        raise ValueError(
            f"Please describe what to build in at least {MIN_PROMPT_CHARS} "
            "characters (e.g. 'Build a CLI todo app in Python'). A build costs "
            "6-7 LLM requests, so trivial one-word prompts are rejected before "
            "any model call."
        )

    # Validate early (before the task starts) so bad input is a 400, not a
    # failed run. "auto" and None both mean the deployment default.
    from config.llm_config import provider_choices, set_run_provider
    valid = {c["id"] for c in provider_choices()}
    if provider is None or provider == "auto":
        provider = ""
    elif provider not in valid:
        raise ValueError(f"Unknown provider '{provider}'. Available: {sorted(valid)}")

    if model_tier is not None and model_tier not in ("free", "premium"):
        raise ValueError("model_tier must be 'free' or 'premium'.")

    base_files: list[dict[str, str]] | None = None
    if base_run_id:
        base = _load(base_run_id)
        if not base:
            raise ValueError("Previous run not found. The server may have restarted.")
        base_status = base.get("status")
        if base_status not in ("completed", "failed"):
            raise ValueError("Previous run is still in progress; wait for it to finish.")
        # A failed base is allowed deliberately: interrupted runs keep the
        # files generated so far, and "continue development" on them IS the
        # resume path (see _load).
        # Ownership: a signed-in user may only continue their own runs (or
        # legacy ownerless ones). Runs owned by someone else are invisible —
        # the same rule the read endpoints enforce.
        base_owner = base.get("user_id")
        if user_id and base_owner and base_owner != user_id:
            raise ValueError("Previous run not found. The server may have restarted.")
        base_files = [dict(f) for f in base.get("files", [])]
        if not base_files:
            raise ValueError("Previous run has no files to continue from.")

    # Merge user edits (in-browser editor) onto the base snapshot — edits
    # win by path; edits without a base_run_id seed a fresh project.
    edits = _sanitize_edited_files(edited_files)
    if edits:
        if base_files is None:
            base_files = []
        by_path = {f["path"]: i for i, f in enumerate(base_files)}
        for e in edits:
            if e["path"] in by_path:
                base_files[by_path[e["path"]]]["content"] = e["content"]
            else:
                base_files.append(dict(e))

    # Pre-build quota gate: block when the shared free-tier daily pool cannot
    # afford one more build (~7 requests); warn when it is running low.
    from config.llm_config import LLM_PROVIDER as _DEFAULT_PROVIDER
    from services import quota as quota_service
    quota_warning = quota_service.check_before_build(provider, _DEFAULT_PROVIDER)

    run_id = uuid.uuid4().hex[:12]
    # Fresh per-run request counter so the budget applies per build.
    from config.llm_config import reset_run_requests
    reset_run_requests()
    # ContextVar BEFORE create_task: the pipeline task (and every agent
    # call inside it) inherits this value — zero agent-signature churn.
    set_run_provider(provider)
    from config.llm_config import set_run_model_tier
    set_run_model_tier(model_tier or "")
    _runs[run_id] = {
        "status": "starting",
        "logs": ["Run started.",
                 f"Provider: {provider or 'auto'}."] +
                ([f"Model tier: {model_tier}."] if model_tier else []) +
                ([f"User edits applied: {len(edits)} file(s)."] if edits else []) +
                ([quota_warning] if quota_warning else []),
        "files": [],
        "activity": [],
        "prompt": prompt.strip(),
        "started_at": time.time(),  # scorecard duration
        "user_id": user_id,
        "base_run_id": base_run_id,
    }
    _persist(run_id)
    # Keep a reference: asyncio only keeps weak refs to tasks, so an
    # unreferenced task can be garbage-collected mid-run.
    task = asyncio.create_task(_run_pipeline(run_id, prompt.strip(), base_files))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return run_id


def get_run(run_id: str) -> dict[str, Any] | None:
    """Full run dict (live or rehydrated), with run_id attached.

    Used by the scorecard; exposes exactly the stored state, no more.
    """
    run = _load(run_id)
    if run is None:
        return None
    run = dict(run)
    run["run_id"] = run_id
    return run

def get_status(run_id: str) -> dict[str, Any] | None:
    run = _load(run_id)
    if not run:
        return None
    return {
        "status": run["status"],
        "logs": list(run["logs"]),
        "activity": list(run.get("activity", [])),
        "failure_cause": run.get("failure_cause"),
        "failure_message": run.get("failure_message"),
        "base_run_id": run.get("base_run_id"),
        "verification": run.get("verification"),
    }


def get_files(run_id: str) -> list[dict[str, str]] | None:
    """Return generated files (only meaningful once status is completed)."""
    run = _load(run_id)
    if not run:
        return None
    return list(run.get("files", []))
