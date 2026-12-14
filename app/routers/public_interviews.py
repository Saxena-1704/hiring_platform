"""Public, no-account resume-driven practice interview route."""

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.routers.interviews import _livekit_client
from app.schemas.interview import PublicInterviewStartResponse
from app.services.public_interview_service import start_public_interview


router = APIRouter(prefix="/public/interviews", tags=["public interviews"])


@router.post("/start", response_model=PublicInterviewStartResponse, status_code=status.HTTP_201_CREATED)
async def start(
    file: UploadFile = File(...),
    candidate_name: str | None = Form(default=None),
    duration_minutes: int = Form(default=20),
    db: Session = Depends(get_db),
) -> PublicInterviewStartResponse:
    return await start_public_interview(
        db,
        file,
        _livekit_client(),
        candidate_name=candidate_name,
        duration_minutes=duration_minutes,
    )
