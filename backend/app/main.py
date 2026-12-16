from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import diagnostics

app = FastAPI(title="Practice Desk", version="0.1.0")


@app.get("/api/health")
def health() -> dict:
    """Liveness: the API process is up. Does not touch dependencies."""
    return {"status": "ok"}


@app.get("/api/health/deep")
def health_deep() -> JSONResponse:
    """Readiness/diagnostics: exercises every heavy dependency. Exposes versions only, never config."""
    result = diagnostics.run_all()
    return JSONResponse(result, status_code=200 if result["ok"] else 503)


# Built SPA (copied in by the Docker build). Absent in backend-only dev/tests.
STATIC_DIR = Path(__file__).parent / "static"
if STATIC_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(status_code=404)
        return FileResponse(STATIC_DIR / "index.html")
