from pathlib import Path

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.routers.auth import router as auth_router
from app.routers.applications import application_router, candidate_router, job_router
from app.routers.jobs import router as jobs_router
from app.routers.organizations import router as organizations_router
from app.routers.public_interviews import router as public_interviews_router
from app.routers.resumes import router as resumes_router
from app.routers.interviews import organization_router as interview_organization_router
from app.routers.interviews import router as interviews_router
from app.config import get_settings


app = FastAPI(title="AI Hiring Platform")
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().get_cors_allowed_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_router)
app.include_router(organizations_router)
app.include_router(jobs_router)
app.include_router(resumes_router)
app.include_router(job_router)
app.include_router(application_router)
app.include_router(candidate_router)
app.include_router(interviews_router)
app.include_router(interview_organization_router)
app.include_router(public_interviews_router)


# The React repository is built separately; resolve the copied output from
# this file instead of relying on the process working directory in Vercel.
FRONTEND_DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"
FRONTEND_INDEX = FRONTEND_DIST / "index.html"

if FRONTEND_DIST.is_dir():
    # Asset requests stay separate so missing assets remain 404s rather than
    # being mistaken for client-side routes.
    app.mount(
        "/assets",
        StaticFiles(directory=FRONTEND_DIST / "assets"),
        name="frontend-assets",
    )


def _frontend_file_or_404(frontend_path: str) -> Response:
    """Return a root-level built file, or 404 for a missing asset."""
    candidate = (FRONTEND_DIST / frontend_path).resolve()
    try:
        candidate.relative_to(FRONTEND_DIST.resolve())
    except ValueError:
        return Response(status_code=404)

    if candidate.is_file():
        return FileResponse(candidate)
    return Response(status_code=404)


@app.get("/", include_in_schema=False)
async def frontend_root() -> Response:
    if FRONTEND_INDEX.is_file():
        return FileResponse(FRONTEND_INDEX)
    return Response(status_code=404)


@app.get("/{frontend_path:path}", include_in_schema=False)
async def frontend_spa_fallback(frontend_path: str) -> Response:
    """Serve built files and hand extensionless paths to React Router.

    Backend and documentation routes are registered before this catch-all, so
    they retain precedence.
    """
    built_file = _frontend_file_or_404(frontend_path)
    if isinstance(built_file, FileResponse):
        return built_file

    # Never return index.html for missing root-level assets such as favicon.ico.
    if Path(frontend_path).suffix or frontend_path.startswith("assets/"):
        return built_file

    if FRONTEND_INDEX.is_file():
        return FileResponse(FRONTEND_INDEX)
    return Response(status_code=404)
