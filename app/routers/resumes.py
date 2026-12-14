"""Candidate-owned resume management routes."""

from fastapi import APIRouter, Depends, File, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.core.dependencies import require_roles
from app.database import get_db
from app.models.resume_parse_run import ResumeParseRun
from app.models.user import User
from app.schemas.resume import (
    ParsedResume,
    ResumeDownloadResponse,
    ResumeParseRunResponse,
    ResumeResponse,
    ResumeTextParseRequest,
    ResumeUploadAuthorizeRequest,
    ResumeUploadAuthorizeResponse,
    ResumeUploadConfirmRequest,
)
from app.services.resume_service import ResumeService


router = APIRouter(prefix="/resumes", tags=["resumes"])


def get_resume_service() -> ResumeService:
    return ResumeService()


@router.post("/upload", response_model=ResumeResponse, status_code=status.HTTP_201_CREATED)
async def upload_resume(
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles("candidate")),
    db: Session = Depends(get_db),
    service: ResumeService = Depends(get_resume_service),
) -> ResumeResponse:
    return await service.upload(db, current_user, file)


@router.post("/upload-authorize", response_model=ResumeUploadAuthorizeResponse)
def authorize_resume_upload(
    data: ResumeUploadAuthorizeRequest,
    current_user: User = Depends(require_roles("candidate")),
    service: ResumeService = Depends(get_resume_service),
) -> ResumeUploadAuthorizeResponse:
    return service.authorize_upload(current_user, data)


@router.post("/upload-confirm", response_model=ResumeResponse, status_code=status.HTTP_201_CREATED)
async def confirm_resume_upload(
    data: ResumeUploadConfirmRequest,
    current_user: User = Depends(require_roles("candidate")),
    db: Session = Depends(get_db),
    service: ResumeService = Depends(get_resume_service),
) -> ResumeResponse:
    return await service.confirm_upload_and_parse(db, current_user, data)


@router.post("/parse-text", response_model=ParsedResume)
def parse_text(
    data: ResumeTextParseRequest,
    current_user: User = Depends(require_roles("candidate")),
    service: ResumeService = Depends(get_resume_service),
) -> ParsedResume:
    return service.parse_text(current_user, data.text)


@router.post("/{resume_id}/parse", response_model=ResumeParseRunResponse)
async def parse_resume(
    resume_id: int,
    retry: bool = False,
    current_user: User = Depends(require_roles("candidate")),
    db: Session = Depends(get_db),
    service: ResumeService = Depends(get_resume_service),
) -> ResumeParseRun:
    return await service.parse_resume_async(db, current_user, resume_id, retry=retry)


@router.get("", response_model=list[ResumeResponse])
def list_resumes(
    current_user: User = Depends(require_roles("candidate")),
    db: Session = Depends(get_db),
    service: ResumeService = Depends(get_resume_service),
):
    return service.list_resumes(db, current_user)


@router.get("/{resume_id}", response_model=ResumeResponse)
def get_resume(
    resume_id: int,
    current_user: User = Depends(require_roles("candidate")),
    db: Session = Depends(get_db),
    service: ResumeService = Depends(get_resume_service),
):
    return service.get_resume(db, current_user, resume_id)


@router.get("/{resume_id}/download", response_model=ResumeDownloadResponse)
def download_resume(
    resume_id: int,
    current_user: User = Depends(require_roles("candidate")),
    db: Session = Depends(get_db),
    service: ResumeService = Depends(get_resume_service),
) -> ResumeDownloadResponse:
    return service.get_download_url(db, current_user, resume_id)


@router.get("/{resume_id}/parsing-history", response_model=list[ResumeParseRunResponse])
def parsing_history(
    resume_id: int,
    current_user: User = Depends(require_roles("candidate")),
    db: Session = Depends(get_db),
    service: ResumeService = Depends(get_resume_service),
):
    return service.parsing_history(db, current_user, resume_id)


@router.delete("/{resume_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_resume(
    resume_id: int,
    current_user: User = Depends(require_roles("candidate")),
    db: Session = Depends(get_db),
    service: ResumeService = Depends(get_resume_service),
) -> Response:
    service.delete_resume(db, current_user, resume_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
