"""Interview scheduling and LiveKit session routes."""

from datetime import datetime, timezone
import hmac
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.dependencies import get_organization_member, require_roles
from app.database import get_db
from app.models.user import User
from app.schemas.interview import (
    AIInterviewerOptionResponse,
    CandidateInterviewResponse,
    InterviewResponse,
    InterviewScheduleRequest,
    LiveKitStartResponse,
    LiveKitWebhookResponse,
    RecruiterInterviewResponse,
    SessionReportRequest,
)
from app.services.interview_service import (
    DispatchRejected,
    candidate_interview,
    finalize_interview_session,
    handle_candidate_join,
    list_active_ai_interviewers,
    list_recruiter_interviews,
    recruiter_interview,
    schedule_interview,
    start_candidate_interview,
)


router = APIRouter(prefix="/interviews", tags=["interviews"])
organization_router = APIRouter(prefix="/organizations", tags=["interviews"])
logger = logging.getLogger(__name__)


def _recruiter_id(current_user: User) -> int:
    if current_user.recruiter is None:
        raise HTTPException(status_code=403, detail="Recruiter profile is required")
    return current_user.recruiter.recruiter_id


def _recruiter_interview_payload(interview) -> dict:
    application = interview.application
    job = application.job
    candidate = application.candidate
    return {
        "interview_id": interview.interview_id,
        "application_id": interview.application_id,
        "ai_interviewer_id": interview.ai_interviewer_id,
        "scheduled_at": interview.scheduled_at,
        "started_at": interview.started_at,
        "ended_at": interview.ended_at,
        "status": interview.status,
        "duration_minutes": interview.duration_minutes,
        "question_plan": interview.question_plan,
        "job_id": job.job_id,
        "organization_id": job.organization_id,
        "candidate_id": application.candidate_id,
        "candidate_name": candidate.user.name if candidate is not None else None,
        "candidate_email": candidate.user.email if candidate is not None else application.invited_email,
    }


def _livekit_client():
    settings = get_settings()
    if not settings.livekit_url or not settings.livekit_api_key or not settings.livekit_api_secret:
        raise HTTPException(status_code=503, detail="LiveKit backend configuration is incomplete")
    from livekit import api, rtc
    import aiohttp

    class Client:
        def __init__(self):
            self._api = api.LiveKitAPI(settings.livekit_url, settings.livekit_api_key, settings.livekit_api_secret)

        async def create_dispatch(self, *, agent_name: str, room: str, metadata: str):
            try:
                return await self._api.agent_dispatch.create_dispatch(
                    api.CreateAgentDispatchRequest(agent_name=agent_name, room=room, metadata=metadata)
                )
            except api.ServerError as exc:
                logger.warning(
                    "LiveKit dispatch rejected: code=%s status=%s message=%s",
                    exc.code,
                    exc.status,
                    exc.message,
                )
                if 400 <= exc.status < 500:
                    raise DispatchRejected from exc
                raise
            except aiohttp.ClientResponseError as exc:
                if 400 <= exc.status < 500:
                    raise DispatchRejected from exc
                raise

        async def list_dispatch(self, room_name: str):
            try:
                return await self._api.agent_dispatch.list_dispatch(room_name)
            except Exception as exc:
                # A room that has not been created yet has no dispatch list.
                # That is a valid first-start condition; other failures must
                # remain visible to the orchestration service as retryable.
                if getattr(exc, "code", None) == "not_found":
                    return []
                raise

        async def agent_present(self, room_name: str) -> bool:
            try:
                response = await self._api.room.list_participants(
                    api.ListParticipantsRequest(room=room_name)
                )
            except api.ServerError as exc:
                if exc.code == "not_found":
                    return False
                raise
            return any(
                participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_AGENT
                for participant in response.participants
            )

        async def delete_dispatch(self, *, dispatch_id: str, room_name: str):
            try:
                return await self._api.agent_dispatch.delete_dispatch(dispatch_id, room_name)
            except api.ServerError as exc:
                if exc.code == "not_found":
                    return None
                raise

    return Client()


@router.post("/applications/{application_id}", response_model=InterviewResponse, status_code=status.HTTP_201_CREATED)
def schedule(
    application_id: int,
    data: InterviewScheduleRequest,
    current_user: User = Depends(require_roles("recruiter")),
    db: Session = Depends(get_db),
):
    return schedule_interview(db, application_id, current_user, data)


@router.get("/{interview_id}/candidate", response_model=CandidateInterviewResponse)
def candidate_detail(
    interview_id: int,
    current_user: User = Depends(require_roles("candidate")),
    db: Session = Depends(get_db),
) -> CandidateInterviewResponse:
    if current_user.candidate is None:
        raise HTTPException(status_code=403, detail="Candidate profile is required")
    interview = candidate_interview(db, interview_id, current_user.candidate.candidate_id)
    return CandidateInterviewResponse(
        interview_id=interview.interview_id,
        application_id=interview.application_id,
        scheduled_at=interview.scheduled_at,
        duration_minutes=interview.duration_minutes,
        status=interview.status,
        started_at=interview.started_at,
        ended_at=interview.ended_at,
    )


@router.get("/{interview_id}", response_model=RecruiterInterviewResponse)
def recruiter_detail(
    interview_id: int,
    current_user: User = Depends(require_roles("recruiter")),
    db: Session = Depends(get_db),
) -> dict:
    interview = recruiter_interview(db, interview_id, _recruiter_id(current_user))
    return _recruiter_interview_payload(interview)


@organization_router.get("/{organization_id}/interviews", response_model=list[RecruiterInterviewResponse])
def recruiter_list(
    organization_id: int,
    current_user: User = Depends(require_roles("recruiter")),
    _membership=Depends(get_organization_member),
    db: Session = Depends(get_db),
) -> list[dict]:
    interviews = list_recruiter_interviews(db, organization_id, _recruiter_id(current_user))
    return [_recruiter_interview_payload(interview) for interview in interviews]


@organization_router.get("/{organization_id}/ai-interviewers", response_model=list[AIInterviewerOptionResponse])
def ai_interviewer_options(
    organization_id: int,
    current_user: User = Depends(require_roles("recruiter")),
    _membership=Depends(get_organization_member),
    db: Session = Depends(get_db),
):
    return list_active_ai_interviewers(db, organization_id, _recruiter_id(current_user))


@router.post("/{interview_id}/livekit/start", response_model=LiveKitStartResponse)
async def start(
    interview_id: int,
    current_user: User = Depends(require_roles("candidate")),
    db: Session = Depends(get_db),
):
    client = _livekit_client()
    try:
        return await start_candidate_interview(db, interview_id, current_user, client)
    finally:
        api = getattr(client, "_api", None)
        if api is not None:
            await api.aclose()


@router.post("/{interview_id}/session-report")
def session_report(
    interview_id: int,
    payload: SessionReportRequest,
    x_internal_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    if not settings.internal_api_secret:
        raise HTTPException(status_code=503, detail="Internal session reporting is disabled")
    if not x_internal_token or not hmac.compare_digest(x_internal_token, settings.internal_api_secret):
        raise HTTPException(status_code=401, detail="Invalid internal token")
    interview = finalize_interview_session(db, interview_id, payload)
    return {"interview_id": interview.interview_id, "status": interview.status}


@router.post("/livekit/webhook", response_model=LiveKitWebhookResponse)
async def livekit_webhook(
    request: Request,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    from livekit import api

    if not authorization:
        raise HTTPException(status_code=401, detail="Missing LiveKit webhook authorization")
    settings = get_settings()
    if not settings.livekit_api_key or not settings.livekit_api_secret:
        raise HTTPException(status_code=503, detail="LiveKit backend configuration is incomplete")
    body = (await request.body()).decode("utf-8")
    try:
        event = api.WebhookReceiver(api.TokenVerifier(settings.livekit_api_key, settings.livekit_api_secret)).receive(
            body, authorization
        )
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid LiveKit webhook") from exc
    if event.event == "participant_joined" and event.room.name and event.participant.identity:
        logger.info(
            "LiveKit participant_joined webhook: room=%s identity=%s",
            event.room.name,
            event.participant.identity,
        )
        handle_candidate_join(
            db,
            event.room.name,
            event.participant.identity,
            datetime.fromtimestamp(event.created_at, tz=timezone.utc) if event.created_at else None,
        )
    return LiveKitWebhookResponse(accepted=True)
