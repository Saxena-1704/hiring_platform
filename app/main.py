from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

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
