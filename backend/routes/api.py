import asyncio
import io
import json
import os
import zipfile
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel
import os
from services.generation_service import start_generation, get_status, get_files, get_run
from services.github_export import open_pull_request, push_project_to_github
from services.scorecard import compute_scorecard
from services.observability import compute_stats
from services.templates import get_templates
from services import run_store
from services.auth import User, auth_mode, get_user
from services.guard import rate_limit_dep, require_api_key

router = APIRouter()


def _own_run(run_id: str, user: Optional[User]) -> Dict:
    """Fetch a run and enforce ownership.

    A signed-in user sees their own runs plus legacy ownerless runs (user_id
    NULL, created before auth existed); anything owned by someone else is a
    plain 404 so run ids never leak existence. Anonymous callers (auth not
    configured) see everything, matching the pre-auth behavior.
    """
    run = get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    owner = run.get("user_id")
    if user and owner and owner != user.user_id:
        raise HTTPException(status_code=404, detail="Run not found")
    return run

class PromptRequest(BaseModel):
    prompt: str
    base_run_id: Optional[str] = None  # set to continue developing an existing project
    provider: Optional[str] = None  # per-run LLM provider ("auto"/None = deployment default)
    model_tier: Optional[str] = None  # OpenRouter only: "free" or "premium" (None = default model)
    edited_files: Optional[List[Dict[str, str]]] = None  # in-browser editor edits [{path, content}]

class GithubExportRequest(BaseModel):
    run_id: str
    repo_name: Optional[str] = None
    token: Optional[str] = None  # falls back to the GITHUB_TOKEN env var
    mode: Optional[str] = None  # "pr" = open a pull request on an existing repo (owner/name)

@router.get("/models")
async def list_models():
    """Provider options selectable per run (auto + configured providers).
    Read-only like /runs."""
    from config.llm_config import provider_choices
    return {"choices": provider_choices()}

@router.post("/generate", dependencies=[Depends(require_api_key), Depends(rate_limit_dep)])
async def generate_project(req: PromptRequest, user: Optional[User] = Depends(get_user)):
    try:
        run_id = await start_generation(
            req.prompt, req.base_run_id, req.provider, req.edited_files,
            req.model_tier, user_id=user.user_id if user else None,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"run_id": run_id, "message": "Generation started"}

@router.get("/status/{run_id}")
async def get_project_status(run_id: str, user: Optional[User] = Depends(get_user)):
    _own_run(run_id, user)
    state = get_status(run_id)
    if not state:
        raise HTTPException(status_code=404, detail="Run not found")
    return {
        "status": state["status"],
        "logs": state["logs"],
        "activity": state.get("activity", []),
        "failure_cause": state.get("failure_cause"),
        "failure_message": state.get("failure_message"),
    }

@router.get("/stream/{run_id}")
async def stream_run(run_id: str, user: Optional[User] = Depends(get_user)):
    """Server-Sent Events feed of a run's live status, logs and activity.

    Ownership is checked once, up front (the cookie travels with the SSE
    handshake, same as any other request); emits one event whenever status,
    logs or activity change, then closes on a terminal status. The frontend
    keeps 2s polling as automatic fallback.
    """
    _own_run(run_id, user)
    if not get_status(run_id):
        raise HTTPException(status_code=404, detail="Run not found")

    async def event_stream():
        last: Optional[str] = None
        idle = 0
        while True:
            state = get_status(run_id)
            if state is None:
                return
            payload = json.dumps({
                "status": state["status"],
                "logs": state["logs"],
                "activity": state.get("activity", []),
                "failure_cause": state.get("failure_cause"),
                "failure_message": state.get("failure_message"),
            })
            if payload != last:
                last = payload
                idle = 0
                yield f"data: {payload}\n\n"
                if state["status"] in ("completed", "failed"):
                    return
            else:
                idle += 1
                if idle % 15 == 0:
                    yield ": ping\n\n"  # keep proxies from closing an idle line
            await asyncio.sleep(1.0)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

@router.get("/runs")
async def list_runs(user: Optional[User] = Depends(get_user)):
    """Run history for the dashboard: newest first, capped at 50.

    Scoped to the signed-in user: own runs + legacy ownerless rows only —
    never another person's prompts. In anonymous open mode (auth not
    configured) it lists everything, as the local/demo always did.
    """
    return {"runs": run_store.list_runs(50, user.user_id if user else None)}

@router.get("/stats")
async def get_stats(user: Optional[User] = Depends(get_user)):
    """Operational stats over the run store: status counts, failure causes,
    avg build time/files/lines, self-heal total, top languages.
    Scoped to the signed-in user's runs."""
    return compute_stats(user_id=user.user_id if user else None)

@router.get("/scorecard/{run_id}")
async def get_scorecard(run_id: str, user: Optional[User] = Depends(get_user)):
    """Build statistics for a run: files, lines, languages, quality checks,
    self-heal count and duration. Owner-only."""
    run = _own_run(run_id, user)
    if not run.get("files"):
        raise HTTPException(status_code=404, detail="Run not found or has no files")
    return compute_scorecard(run)

@router.get("/files/{run_id}")
async def get_project_files(run_id: str, user: Optional[User] = Depends(get_user)):
    _own_run(run_id, user)
    files = get_files(run_id)
    if files is None:
        raise HTTPException(status_code=404, detail="Files not found")
    return {"files": files}

@router.get("/download/{run_id}", dependencies=[Depends(require_api_key)])
async def download_project(run_id: str, format: Optional[str] = None,
                            user: Optional[User] = Depends(get_user)):
    """Download the generated project (owner-only).

    The browser flow is fetch + Bearer + blob, so keys/tokens are never in
    the URL. format=vscode: an in-memory ZIP of the run's files plus VS Code
    workspace metadata (<name>.code-workspace and .vscode/settings.json)
    so the project opens ready-to-code. Default: the pipeline's ZIP.
    """
    _own_run(run_id, user)
    if format == "vscode":
        files = get_files(run_id)
        if not files:
            raise HTTPException(status_code=404, detail="Run not found or has no files")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in files:
                zf.writestr(f.get("path", "unnamed.txt"), f.get("content", ""))
            zf.writestr(
                "devteam_project.code-workspace",
                json.dumps(
                    {
                        "folders": [{"path": "."}],
                        "settings": {
                            "editor.formatOnSave": True,
                            "editor.tabSize": 4,
                            "files.exclude": {"**/__pycache__": True},
                        },
                        "extensions": {
                            "recommendations": [
                                "ms-python.python",
                                "ms-python.vscode-pylance",
                            ]
                        },
                    },
                    indent=2,
                ),
            )
            zf.writestr(
                ".vscode/settings.json",
                json.dumps(
                    {
                        "python.testing.pytestEnabled": True,
                        "python.testing.autoTestDiscoverOnSaveEnabled": True,
                        "editor.rulers": [100],
                    },
                    indent=2,
                ),
            )
        return Response(
            content=buf.getvalue(),
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="devteam_project_{run_id}_vscode.zip"'
            },
        )

    zip_path = f"generated_projects/{run_id}.zip"
    if not os.path.exists(zip_path):
        raise HTTPException(status_code=404, detail="ZIP not found or generation incomplete")
    return FileResponse(zip_path, media_type="application/zip", filename=f"devteam_project_{run_id}.zip")


@router.get("/templates")
async def list_templates():
    """One-click prompt templates for the gallery under the prompt box.
    Read-only like /models."""
    return {"templates": get_templates()}

@router.get("/preview/{run_id}")
async def preview_code(run_id: str, user: Optional[User] = Depends(get_user)):
    _own_run(run_id, user)
    files = get_files(run_id)
    if files is None:
        raise HTTPException(status_code=404, detail="Files not found")
    # Return html preview or just list for frontend
    return {"files": files}

@router.get("/api/health")
async def health():
    """Liveness + persistence truth: reports which store is configured and
    whether it actually answers, so a silently-broken DATABASE_URL is visible
    immediately instead of hiding behind 'ok'."""
    db = run_store.check_db()
    return {
        "status": "ok",
        "auth_mode": auth_mode(),
        "db_backend": db["backend"],
        "db_ok": db["ok"],
        "db_error": db["error"],
    }


@router.get("/quota")
async def quota_status():
    """Free-tier request counter for the UI's limit tracker.

    Reads OpenRouter's key endpoint server-side (60s cache) and returns ONLY
    the counts — the API key never leaves the backend. When the counter is
    unavailable, `available` is false and the UI shows 'unavailable' rather
    than an estimate.
    """
    from services.quota import current_quota
    return current_quota()

@router.post("/export/github", dependencies=[Depends(require_api_key), Depends(rate_limit_dep)])
async def export_to_github(req: GithubExportRequest, user: Optional[User] = Depends(get_user)):
    """Create a real GitHub repo from a finished run (user's PAT).

    The caller MUST supply their own token per request — the server's
    GITHUB_TOKEN is never used here, so a visitor can never push with the
    server's credentials. The token is used for this single request and
    never stored. PyGithub is blocking, so the push runs in a worker thread.
    """
    _own_run(req.run_id, user)
    files = get_files(req.run_id)
    if not files:
        raise HTTPException(status_code=404, detail="Run not found or has no files")

    token = (req.token or "").strip()
    if not token:
        raise HTTPException(
            status_code=400,
            detail="A GitHub personal access token is required (classic token with 'repo' scope, or fine-grained with Contents: write).",
        )

    if req.mode == "pr":
        full_name = (req.repo_name or "").strip()
        if "/" not in full_name or full_name.count("/") != 1:
            raise HTTPException(
                status_code=400,
                detail="Pull request mode needs an EXISTING repo as 'owner/name' (e.g. youruser/your-repo).",
            )
        run = get_run(req.run_id) or {}
        prompt = (run.get("prompt") or "").strip()
        pr_title = f"DevTeam AI: {prompt[:60]}" if prompt else "DevTeam AI: generated project"
        pr_body = (
            f"Project generated by DevTeam AI (run `{req.run_id}`) — "
            f"{len(files)} files. Review, then merge."
        )
        try:
            result = await asyncio.to_thread(
                open_pull_request, files, full_name, token, pr_title, pr_body
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except HTTPException:
            raise
        except Exception as e:
            msg = str(e)
            if "401" in msg or "Bad credentials" in msg:
                raise HTTPException(status_code=401, detail="GitHub rejected that token. Check it and its scopes.")
            raise HTTPException(status_code=502, detail=f"GitHub PR export failed: {msg[:300]}")
        return result

    try:
        result = await asyncio.to_thread(
            push_project_to_github,
            files,
            req.repo_name or f"devteam-ai-{req.run_id}",
            token,
        )
    except HTTPException:
        raise
    except Exception as e:
        msg = str(e)
        if "401" in msg or "Bad credentials" in msg:
            raise HTTPException(status_code=401, detail="GitHub rejected that token. Check it and its scopes.")
        raise HTTPException(status_code=502, detail=f"GitHub export failed: {msg[:300]}")
    return result
