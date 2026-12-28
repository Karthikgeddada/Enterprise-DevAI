# DevTeam AI frontend (React + TypeScript + Vite)

VS Code-style workspace UI: generate/continue projects, live agent feed over
SSE, Monaco editor with in-browser edits that ride along on the next
continue-run, run history, scorecard, GitHub export, dashboard, and the
free-tier request tracker.

## Develop

    npm install
    npm run dev        # http://localhost:5173 (proxies /api calls to :8000)

Copy `.env.example` to `.env.local` and point `VITE_API_BASE` at your
backend (empty = same origin, served by the FastAPI app at `/`). Supabase
vars are optional - unset means anonymous open mode.

## Build

    npm run build      # typecheck (tsc --noEmit) + vite build -> dist/

`dist/` is COMMITTED on purpose: the Render backend (FastAPI, `app/main.py`)
and the Docker image serve the prebuilt bundle same-origin at `/`, so a
backend-only deploy needs no node toolchain. Vercel ignores it and builds
from source (`framework: vite`, see `../vercel.json`). CI fails if a source
change ships without a matching `dist/` rebuild.

## Auth model

When `VITE_SUPABASE_URL`/`VITE_SUPABASE_ANON_KEY` are set (same Supabase
project the backend verifies JWTs against), the UI offers email magic-link
sign-in and attaches the session token as a Bearer header on every request
—including SSE, which is why the stream client uses fetch, not
EventSource. The anon key is public by design; the backend is the
enforcement point.

The free-tier tracker calls GET /quota: the backend reads OpenRouter's key
endpoint server-side (60s cache) and returns counts only - the API key
never reaches the browser.
