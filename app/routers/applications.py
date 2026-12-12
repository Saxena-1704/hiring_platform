"""Application management routes."""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user, get_organization_member, require_roles
from app.database import get_db
from app.models.application import Application
from app.models.organization_member import OrganizationMember
from app.models.user import User
from app.schemas.application import (
    ApplicationCreate, ApplicationCreateResponse, ApplicationResponse, ApplicationStatusUpdate,
    BulkApplicationCreate, BulkApplicationResponse, CandidateApplicationResponse,
    InvitationAcceptance, RecruiterApplicationResponse,
)
from app.schemas.resume import ParsedResumeResponse, ResumeParseRunResponse, ResumeParsingStatusResponse
from app.services.resume_service import ResumeService
from app.services.application_service import (
    accept_invitation, create_application, create_bulk_applications,
    delete_application, get_application, get_candidate_application, recruiter_application,
    recruiter_application_resume,
    list_applications, list_candidate_applications, update_application_status,
)


job_router = APIRouter(prefix="/organizations/{organization_id}/jobs/{job_id}/applications", tags=["applications"])
application_router = APIRouter(prefix="/applications", tags=["applications"])
candidate_router = APIRouter(prefix="/candidate", tags=["candidate"])


@job_router.post("", response_model=ApplicationCreateResponse, status_code=status.HTTP_201_CREATED)
def create(
    organization_id: int, job_id: int, data: ApplicationCreate,
    _membership: OrganizationMember = Depends(get_organization_member), db: Session = Depends(get_db),
) -> Application:
    application, token = create_application(db, organization_id, job_id, data)
    application.invitation_token = token
    return application


@job_router.post("/bulk", response_model=BulkApplicationResponse, status_code=status.HTTP_207_MULTI_STATUS)
def bulk_create(
    organization_id: int, job_id: int, data: BulkApplicationCreate,
    _membership: OrganizationMember = Depends(get_organization_member), db: Session = Depends(get_db),
) -> dict:
    return {"results": create_bulk_applications(db, organization_id, job_id, data.applications)}


@job_router.get("", response_model=list[RecruiterApplicationResponse])
def list_for_job(
    organization_id: int, job_id: int, _membership: OrganizationMember = Depends(get_organization_member), db: Session = Depends(get_db),
) -> list[Application]:
    return list_applications(db, organization_id, job_id)


@application_router.post("/invitations/accept", response_model=CandidateApplicationResponse)
def accept(data: InvitationAcceptance, current_user: User = Depends(require_roles("candidate")), db: Session = Depends(get_db)) -> Application:
    return accept_invitation(db, current_user, data.token, data.resume_id)


@candidate_router.get("/applications", response_model=list[CandidateApplicationResponse])
def list_candidate_owned_applications(
    current_user: User = Depends(require_roles("candidate")),
    db: Session = Depends(get_db),
) -> list[Application]:
    if current_user.candidate is None:
        raise HTTPException(status_code=403, detail="Candidate profile is required")
    return list_candidate_applications(db, current_user.candidate.candidate_id)


def _recruiter_resume_context(application_id: int, current_user: User, db: Session):
    if current_user.recruiter is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Recruiter profile is required")
    return recruiter_application_resume(db, application_id, current_user.recruiter.recruiter_id)


@application_router.post("/{application_id}/resume/parse", response_model=ResumeParseRunResponse)
def parse_application_resume(
    application_id: int,
    retry: bool = False,
    current_user: User = Depends(require_roles("recruiter")),
    db: Session = Depends(get_db),
) -> ResumeParseRun:
    resume = _recruiter_resume_context(application_id, current_user, db)
    return ResumeService().parse_existing_resume(db, resume, retry=retry)


@application_router.get("/{application_id}/resume/parsed", response_model=ParsedResumeResponse)
def parsed_application_resume(
    application_id: int,
    current_user: User = Depends(require_roles("recruiter")),
    db: Session = Depends(get_db),
) -> ResumeParseRun:
    resume = _recruiter_resume_context(application_id, current_user, db)
    return ResumeService().latest_parsed_resume(db, resume)


@application_router.get("/{application_id}/resume/parsing-status", response_model=ResumeParsingStatusResponse)
def application_resume_parsing_status(
    application_id: int,
    current_user: User = Depends(require_roles("recruiter")),
    db: Session = Depends(get_db),
) -> ResumeParseRun:
    resume = _recruiter_resume_context(application_id, current_user, db)
    return ResumeService().latest_parsing_status(db, resume)


@application_router.get("/{application_id}/resume/parsing-history", response_model=list[ResumeParseRunResponse])
def application_resume_parsing_history(
    application_id: int,
    current_user: User = Depends(require_roles("recruiter")),
    db: Session = Depends(get_db),
) -> list[ResumeParseRun]:
    resume = _recruiter_resume_context(application_id, current_user, db)
    return ResumeService().parsing_history_for_resume(db, resume)


@application_router.get("/{application_id}/resume", response_class=FileResponse)
def download_application_resume(
    application_id: int,
    current_user: User = Depends(require_roles("recruiter")),
    db: Session = Depends(get_db),
) -> FileResponse:
    if current_user.recruiter is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Recruiter profile is required")
    resume = recruiter_application_resume(db, application_id, current_user.recruiter.recruiter_id)
    from app.utils.file_handler import InvalidResumeFile, ResumeStorage
    try:
        path = ResumeStorage().path_for(resume.file_url)
    except InvalidResumeFile as exc:
        raise HTTPException(status_code=404, detail="Resume not found") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Resume file not found")
    media_type = "application/pdf" if path.suffix.casefold() == ".pdf" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return FileResponse(path=path, media_type=media_type, filename=resume.file_name)


@application_router.get("/{application_id}", response_model=ApplicationResponse)
def retrieve(application_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Application:
    if current_user.user_type == "candidate":
        if current_user.candidate is None:
            return get_candidate_application(db, application_id, -1)
        return get_candidate_application(db, application_id, current_user.candidate.candidate_id)
    if current_user.recruiter is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Recruiter profile is required")
    return recruiter_application(db, application_id, current_user.recruiter.recruiter_id)


@application_router.patch("/{application_id}/status", response_model=RecruiterApplicationResponse)
def update_status(application_id: int, data: ApplicationStatusUpdate, current_user: User = Depends(require_roles("recruiter")), db: Session = Depends(get_db)) -> Application:
    if current_user.recruiter is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Recruiter profile is required")
    recruiter_application(db, application_id, current_user.recruiter.recruiter_id)
    return update_application_status(db, application_id, data)


@application_router.delete("/{application_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove(application_id: int, current_user: User = Depends(require_roles("recruiter")), db: Session = Depends(get_db)) -> Response:
    if current_user.recruiter is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Recruiter profile is required")
    recruiter_application(db, application_id, current_user.recruiter.recruiter_id)
    delete_application(db, application_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
