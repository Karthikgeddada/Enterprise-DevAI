import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from routes.api import router


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    """Startup housekeeping: prune runs older than RUN_RETENTION_DAYS
    (default 30; 0 disables). Cheap, single DELETE pass, never fatal."""
    try:
        from services import run_store
        days = int(os.getenv("RUN_RETENTION_DAYS", "30") or 0)
        deleted = run_store.prune_expired(days)
        if deleted:
            print(f"[startup] pruned {deleted} run(s) older than {days} day(s)", flush=True)
    except Exception as e:  # housekeeping must never block boot
        print(f"[startup] run retention pruning skipped: {e}", flush=True)
    yield


app = FastAPI(title="DevTeam AI", description="Autonomous AI Software Engineer Platform", lifespan=_lifespan)

# CORS: the Vercel frontend calls this API cross-origin. Cross-origin
# access is ALLOWLIST-ONLY: set ALLOWED_ORIGIN to your frontend URL(s),
# comma-separated (e.g. "https://your-app.vercel.app"). Unset = no
# cross-origin access - same-origin requests (the bundled static frontend
# served at "/") still work.
# Cookies are sent cross-origin (allow_credentials) for SSE/auth, which the
# spec forbids combining with a wildcard - the allowlist keeps it safe.
_allowed_origin = os.getenv("ALLOWED_ORIGIN", "").strip()
_origins = [o.strip().rstrip("/") for o in _allowed_origin.split(",") if o.strip()]
if os.getenv("ALLOW_CORS_WILDCARD", "").strip().lower() == "true":
    # Explicit, opt-in escape hatch for local development only.
    _origins = ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# API routes first so they take precedence over the static frontend
app.include_router(router)

# Serve the BUILT web UI (frontend/dist, committed: a backend-only deploy on
# Render/Docker needs no node toolchain). Mounted AFTER the router so
# /generate, /status/... are matched first. When dist is missing (e.g. a
# source-only checkout), skip the mount with a loud warning instead of
# crashing the API.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_WEBUI_DIR = os.path.join(_REPO_ROOT, "frontend", "dist")
if os.path.isdir(_WEBUI_DIR):
    app.mount("/", StaticFiles(directory=_WEBUI_DIR, html=True), name="frontend")
else:  # pragma: no cover - only hit on source-only checkouts
    print(
        "WARNING: frontend/dist not found - the API still works, but no web UI "
        "is served. Run 'npm --prefix frontend install && npm --prefix frontend "
        "run build' and commit dist/ (see frontend/README.md).",
        flush=True,
    )

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=int(os.getenv("PORT", 8000)))
