import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from routes.api import router

app = FastAPI(title="DevTeam AI", description="Autonomous AI Software Engineer Platform")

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

# Serve the static web UI from the repo-root frontend/ (index.html at /, assets
# alongside it). Mounted AFTER the router so /generate, /status/... are matched first.
_WEBUI_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "frontend")
app.mount("/", StaticFiles(directory=_WEBUI_DIR, html=True), name="frontend")  # serves repo-root frontend/

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=int(os.getenv("PORT", 8000)))
