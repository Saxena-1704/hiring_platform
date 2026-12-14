"""Public, no-account resume-driven practice interview route."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.routers.interviews import _livekit_client
from app.schemas.interview import PublicInterviewStartResponse
from app.services.public_interview_service import start_public_interview
from app.services.rate_limit_service import check_rate_limit


router = APIRouter(prefix="/public/interviews", tags=["public interviews"])


@router.post("/start", response_model=PublicInterviewStartResponse, status_code=status.HTTP_201_CREATED)
async def start(
    request: Request,
    file: UploadFile = File(...),
    candidate_name: str | None = Form(default=None),
    duration_minutes: int = Form(default=20),
    db: Session = Depends(get_db),
) -> PublicInterviewStartResponse:
    settings = get_settings()
    ip = request.client.host if request.client else "unknown"
    limit = check_rate_limit(
        db,
        key=f"public-interview:{ip}",
        limit=settings.public_interview_rate_limit_count,
        window_seconds=settings.public_interview_rate_limit_window_seconds,
    )
    if not limit.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many practice interview requests. Please try again later.",
            headers={"Retry-After": str(max(1, int((limit.reset_at - datetime.now(timezone.utc)).total_seconds())))},
        )
    client = _livekit_client()
    try:
        return await start_public_interview(
            db,
            file,
            client,
            candidate_name=candidate_name,
            duration_minutes=duration_minutes,
        )
    finally:
        api = getattr(client, "_api", None)
        if api is not None:
            await api.aclose()
