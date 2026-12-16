from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import diagnostics
from app.config import get_settings
from app.routes import auth, clients, documents, firms, invites, query

CSRF_HEADER = "x-practicedesk-csrf"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

app = FastAPI(title="Practice Desk", version="0.1.0")


@app.middleware("http")
async def csrf_guard(request: Request, call_next):
    """Session cookies are SameSite=Lax; additionally every state-changing API call must
    carry a custom header. Browsers cannot add custom headers to cross-site form posts,
    and cross-origin fetch with one triggers CORS preflight, which this API never allows."""
    if request.method in UNSAFE_METHODS and request.url.path.startswith("/api/"):
        if request.headers.get(CSRF_HEADER) != "1":
            return JSONResponse({"detail": f"Missing {CSRF_HEADER} header"}, status_code=403)
    return await call_next(request)


@app.get("/api/health")
def health() -> dict:
    """Liveness: the API process is up. Does not touch dependencies."""
    return {"status": "ok"}


@app.get("/api/health/deep")
def health_deep() -> JSONResponse:
    """Readiness/diagnostics: exercises every heavy dependency. Exposes versions only, never config."""
    result = diagnostics.run_all()
    return JSONResponse(result, status_code=200 if result["ok"] else 503)


app.include_router(auth.router)
app.include_router(firms.router)
app.include_router(clients.router)
app.include_router(invites.router)
app.include_router(documents.router)
app.include_router(query.router)


# Built SPA: copied into app/static by the Docker build; STATIC_DIR can point elsewhere (e.g.
# frontend/dist for a local walkthrough). Absent in backend-only dev/tests.
STATIC_DIR = Path(get_settings().static_dir or Path(__file__).parent / "static")
if STATIC_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(status_code=404)
        return FileResponse(STATIC_DIR / "index.html")
