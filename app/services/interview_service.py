"""Interview scheduling and candidate LiveKit session orchestration."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import logging
from typing import Any, Protocol

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import Settings, get_settings
from app.models.ai_interviewer import AIInterviewer
from app.models.application import Application
from app.models.evaluation import Evaluation
from app.models.interview import Interview
from app.models.interview_transcript import InterviewTranscript
from app.models.job import Job
from app.models.organization_member import OrganizationMember
from app.models.resume_parse_run import ResumeParseRun
from app.models.user import User
from app.schemas.interview import (
    CandidateContext,
    InterviewConfig,
    InterviewScheduleRequest,
    JobContext,
    LiveKitStartResponse,
    QuestionPlan,
    SessionReportRequest,
)
from app.schemas.resume import ParsedResume
from app.services.question_planner import (
    GroqQuestionGenerator,
    QuestionPlanner,
    QuestionPlanningError,
    RuleBasedQuestionGenerator,
)

logger = logging.getLogger(__name__)

DISPATCH_STALE_AFTER = timedelta(minutes=2)
START_EARLY_GRACE = timedelta(minutes=15)
START_LATE_GRACE = timedelta(minutes=15)


class DispatchRejected(RuntimeError):
    """LiveKit definitely rejected a dispatch request."""


class DispatchClient(Protocol):
    async def create_dispatch(self, *, agent_name: str, room: str, metadata: str) -> Any: ...

    async def list_dispatch(self, room_name: str) -> list[Any]: ...

    async def agent_present(self, room_name: str) -> bool: ...

    async def delete_dispatch(self, *, dispatch_id: str, room_name: str) -> Any: ...


def _recruiter_id(user: User) -> int:
    if user.user_type != "recruiter" or user.recruiter is None:
        raise HTTPException(status_code=403, detail="Recruiter access is required")
    return user.recruiter.recruiter_id


def _safe_relationship(instance: Any, name: str) -> Any:
    try:
        return getattr(instance, name, None)
    except Exception:
        return None


def _candidate_context(db: Session, application: Any) -> CandidateContext | None:
    resume_id = getattr(application, "resume_id", None)
    if resume_id is None:
        logger.info("Candidate context unavailable: application has no resume_id")
        return None
    parse_run = db.scalar(
        select(ResumeParseRun)
        .where(ResumeParseRun.resume_id == resume_id, ResumeParseRun.status == "completed")
        .order_by(ResumeParseRun.parse_id.desc())
    )
    extracted = getattr(parse_run, "extracted_data", None) if parse_run is not None else None
    if not extracted:
        logger.warning(
            "Candidate context unavailable: no completed resume parse: resume_id=%s parse_id=%s",
            resume_id,
            getattr(parse_run, "parse_id", None),
        )
        return None
    try:
        parsed = ParsedResume.model_validate(extracted)
    except Exception as exc:
        logger.warning(
            "Ignoring invalid parsed resume data: resume_id=%s parse_id=%s error_type=%s",
            resume_id,
            getattr(parse_run, "parse_id", None),
            type(exc).__name__,
        )
        return None

    recent_roles: list[str] = []
    experience_highlights: list[str] = []
    for experience in parsed.work_experience[:3]:
        label = " at ".join(part for part in (experience.title, experience.organization) if part)
        if label:
            recent_roles.append(label)
        detail_parts = [part for part in (experience.description,) if part]
        detail_parts.extend((experience.responsibilities or [])[:2])
        detail_parts.extend((experience.achievements or [])[:1])
        detail = "; ".join(part.strip() for part in detail_parts if part and part.strip())
        if label and detail:
            experience_highlights.append(f"{label}: {detail[:280]}")
        elif detail:
            experience_highlights.append(detail[:280])
    projects = [project.name for project in parsed.projects[:4] if project.name]
    project_details: list[str] = []
    for project in parsed.projects[:4]:
        name = (project.name or "").strip()
        stack = ", ".join(item.strip() for item in (project.technology_stack or [])[:6] if item and item.strip())
        desc = (project.description or "").strip()
        bits = [name] if name else []
        if stack:
            bits.append(f"stack: {stack}")
        if desc:
            bits.append(desc[:260])
        if bits:
            project_details.append(" | ".join(bits))
    context = CandidateContext(
        professional_summary=parsed.professional_summary,
        skills=parsed.skills[:20],
        recent_roles=recent_roles,
        projects=projects,
        project_details=project_details,
        experience_highlights=experience_highlights,
    )
    if not any((context.professional_summary, context.skills, context.recent_roles, context.projects, context.project_details, context.experience_highlights)):
        logger.warning(
            "Candidate context empty after projection: resume_id=%s parse_id=%s",
            resume_id,
            getattr(parse_run, "parse_id", None),
        )
        return None
    logger.info(
        "Candidate context projected: resume_id=%s parse_id=%s skills=%s projects=%s project_details=%s roles=%s highlights=%s",
        resume_id,
        getattr(parse_run, "parse_id", None),
        len(context.skills),
        len(context.projects),
        len(context.project_details),
        len(context.recent_roles),
        len(context.experience_highlights),
    )
    return context


def _candidate_summary_text(context: CandidateContext | None) -> str | None:
    if context is None:
        return None
    parts: list[str] = []
    if context.professional_summary:
        parts.append(context.professional_summary)
    if context.skills:
        parts.append("Skills: " + ", ".join(context.skills[:12]))
    if context.recent_roles:
        parts.append("Recent roles: " + "; ".join(context.recent_roles[:2]))
    if context.project_details:
        parts.append("Projects: " + " ;; ".join(context.project_details[:2]))
    elif context.projects:
        parts.append("Projects: " + ", ".join(context.projects[:3]))
    return " | ".join(parts) or None


def _select_generator(interviewer: AIInterviewer) -> Any:
    settings = get_settings()
    configuration = interviewer.configuration or {}
    provider = (interviewer.model_provider or "").strip().lower()
    if provider == "groq" and settings.groq_api_key and settings.groq_model:
        try:
            temperature = float(configuration.get("temperature", 0.4))
        except (TypeError, ValueError):
            temperature = 0.4
        logger.info(
            "Question generator selected: provider=groq model=%s interviewer_id=%s",
            interviewer.model_name or settings.groq_model,
            interviewer.ai_interviewer_id,
        )
        return GroqQuestionGenerator(
            api_key=settings.groq_api_key,
            model=interviewer.model_name or settings.groq_model,
            temperature=temperature,
        )
    logger.warning(
        "Question generator selected: provider=rule_based configured_provider=%s groq_key=%s groq_model=%s interviewer_id=%s",
        provider or "none",
        bool(settings.groq_api_key),
        bool(settings.groq_model),
        interviewer.ai_interviewer_id,
    )
    return RuleBasedQuestionGenerator()


def _plan_interview(config: InterviewConfig, interviewer: AIInterviewer) -> QuestionPlan:
    try:
        plan = QuestionPlanner(_select_generator(interviewer)).plan(config)
        logger.info(
            "Question plan generated: style=%s candidate_context=%s question_count=%s sources=%s",
            config.question_style,
            config.candidate_context is not None,
            len(plan.questions),
            [question.source for question in plan.questions],
        )
        return plan
    except QuestionPlanningError as exc:
        logger.warning(
            "Question generation failed; falling back to rule-based planning: error_type=%s",
            type(exc).__name__,
            exc_info=exc,
        )
        fallback = QuestionPlanner(RuleBasedQuestionGenerator()).plan(config)
        logger.info(
            "Rule-based fallback plan generated: style=%s candidate_context=%s question_count=%s sources=%s",
            config.question_style,
            config.candidate_context is not None,
            len(fallback.questions),
            [question.source for question in fallback.questions],
        )
        return fallback


def schedule_interview(db: Session, application_id: int, current_user: User, data: InterviewScheduleRequest) -> Interview:
    recruiter_id = _recruiter_id(current_user)
    application = db.scalar(
        select(Application)
        .join(Job, Job.job_id == Application.job_id)
        .join(
            OrganizationMember,
            (OrganizationMember.organization_id == Job.organization_id)
            & (OrganizationMember.recruiter_id == recruiter_id),
        )
        .where(Application.application_id == application_id)
    )
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    if application.status != "shortlisted":
        raise HTTPException(status_code=409, detail="Application is not eligible for interview scheduling")
    if application.resume_id is None or application.candidate_id is None:
        raise HTTPException(status_code=409, detail="Application must have an accepted candidate resume before scheduling")
    if application.interview is not None:
        raise HTTPException(status_code=409, detail="Application already has an interview")

    interviewer = db.scalar(
        select(AIInterviewer).where(
            AIInterviewer.ai_interviewer_id == data.ai_interviewer_id,
            AIInterviewer.organization_id == application.job.organization_id,
            AIInterviewer.is_active.is_(True),
        )
    )
    if interviewer is None:
        raise HTTPException(status_code=409, detail="Active AI interviewer is not available for this job")

    config = InterviewConfig(
        job_context=JobContext(
            job_id=application.job.job_id,
            title=application.job.title,
            description=application.job.description,
            requirements=application.job.requirements,
        ),
        duration_minutes=data.duration_minutes,
        interview_type=data.interview_type,
        recruiter_questions=data.recruiter_questions,
        topics=data.topics,
        candidate_context=_candidate_context(db, application),
    )
    try:
        plan = _plan_interview(config, interviewer)
        interview = Interview(
            application_id=application.application_id,
            ai_interviewer_id=interviewer.ai_interviewer_id,
            scheduled_at=data.scheduled_at,
            duration_minutes=data.duration_minutes,
            question_plan=plan.model_dump(mode="json"),
            status="scheduled",
            livekit_dispatch_state="none",
        )
        db.add(interview)
        application.status = "interview_scheduled"
        db.flush()
        db.commit()
        db.refresh(interview)
        return interview
    except Exception:
        db.rollback()
        raise


def candidate_interview(db: Session, interview_id: int, candidate_id: int) -> Interview:
    """Return an interview only when it belongs to the candidate."""
    interview = db.scalar(
        select(Interview)
        .join(Application, Application.application_id == Interview.application_id)
        .where(
            Interview.interview_id == interview_id,
            Application.candidate_id == candidate_id,
        )
    )
    if interview is None:
        raise HTTPException(status_code=404, detail="Interview not found")
    return interview


def recruiter_interview(db: Session, interview_id: int, recruiter_id: int) -> Interview:
    """Return an interview only when its job is in the recruiter's organization."""
    interview = db.scalar(
        select(Interview)
        .join(Application, Application.application_id == Interview.application_id)
        .join(Job, Job.job_id == Application.job_id)
        .join(
            OrganizationMember,
            (OrganizationMember.organization_id == Job.organization_id)
            & (OrganizationMember.recruiter_id == recruiter_id),
        )
        .where(Interview.interview_id == interview_id)
    )
    if interview is None:
        raise HTTPException(status_code=404, detail="Interview not found")
    return interview


def list_recruiter_interviews(db: Session, organization_id: int, recruiter_id: int) -> list[Interview]:
    """List interviews belonging to jobs in an authorized organization."""
    return list(
        db.scalars(
            select(Interview)
            .join(Application, Application.application_id == Interview.application_id)
            .join(Job, Job.job_id == Application.job_id)
            .join(
                OrganizationMember,
                (OrganizationMember.organization_id == Job.organization_id)
                & (OrganizationMember.recruiter_id == recruiter_id),
            )
            .where(Job.organization_id == organization_id)
            .order_by(Interview.scheduled_at, Interview.interview_id)
        ).all()
    )


def list_active_ai_interviewers(db: Session, organization_id: int, recruiter_id: int) -> list[AIInterviewer]:
    """List safe, active AI interviewer options for an authorized organization."""
    return list(
        db.scalars(
            select(AIInterviewer)
            .join(
                OrganizationMember,
                (OrganizationMember.organization_id == AIInterviewer.organization_id)
                & (OrganizationMember.recruiter_id == recruiter_id),
            )
            .where(
                AIInterviewer.organization_id == organization_id,
                AIInterviewer.is_active.is_(True),
            )
            .order_by(AIInterviewer.name, AIInterviewer.ai_interviewer_id)
        ).all()
    )


def _plan_for(interview: Interview) -> QuestionPlan:
    try:
        return QuestionPlan.model_validate(interview.question_plan)
    except Exception as exc:
        raise HTTPException(status_code=409, detail="Interview has no valid finalized question plan") from exc


def room_name_for(interview_id: int) -> str:
    return f"interview-{interview_id}"


def candidate_identity(candidate_id: int, interview_id: int) -> str:
    return f"candidate-{candidate_id}-interview-{interview_id}"


def _metadata(
    interview: Interview,
    plan: QuestionPlan,
    *,
    interviewer: AIInterviewer | None = None,
    candidate_summary: str | None = None,
) -> str:
    payload: dict[str, Any] = {
        "interview_id": interview.interview_id,
        "question_plan": plan.model_dump(mode="json"),
        "duration_minutes": interview.duration_minutes,
    }
    if interviewer is not None:
        configuration = interviewer.configuration or {}
        payload["persona"] = interviewer.name
        payload["system_prompt"] = interviewer.system_prompt
        payload["voice"] = interviewer.voice
        payload["max_follow_ups"] = configuration.get("max_follow_ups", 2)
    if candidate_summary:
        payload["candidate_summary"] = candidate_summary
    return json.dumps(payload, separators=(",", ":"), sort_keys=True, default=str)


def _within_start_window(interview: Interview, now: datetime) -> bool:
    if interview.scheduled_at is None or interview.duration_minutes is None:
        return False
    start = interview.scheduled_at - START_EARLY_GRACE
    end = interview.scheduled_at + timedelta(minutes=interview.duration_minutes) + START_LATE_GRACE
    return start <= now < end


def _dispatch_matches(dispatch: Any, interview: Interview, plan: QuestionPlan, agent_name: str) -> bool:
    if getattr(dispatch, "room", None) != interview.livekit_room_name:
        return False
    if getattr(dispatch, "agent_name", None) != agent_name:
        return False
    try:
        payload = json.loads(getattr(dispatch, "metadata", ""))
        return int(payload["interview_id"]) == interview.interview_id and QuestionPlan.model_validate(
            payload["question_plan"]
        ) == plan
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return False


def _commit_created(db: Session, interview_id: int, dispatch_id: str, claim_time: datetime | None) -> bool:
    interview = db.scalar(select(Interview).where(Interview.interview_id == interview_id).with_for_update())
    if interview is None:
        db.rollback()
        return False
    # Allow idempotent persist when claim was already cleared by a reconciler.
    if claim_time is not None and interview.livekit_dispatch_claimed_at not in {None, claim_time}:
        db.rollback()
        return False
    if interview.livekit_dispatch_state == "created" and interview.livekit_dispatch_id and interview.livekit_dispatch_id != dispatch_id:
        db.rollback()
        return False
    interview.livekit_dispatch_id = dispatch_id
    interview.livekit_dispatch_state = "created"
    interview.livekit_dispatch_claimed_at = None
    db.commit()
    return True


def _mark_unknown(db: Session, interview_id: int, claim_time: datetime | None) -> None:
    try:
        interview = db.scalar(select(Interview).where(Interview.interview_id == interview_id).with_for_update())
        if interview is not None and (claim_time is None or interview.livekit_dispatch_claimed_at == claim_time):
            interview.livekit_dispatch_state = "unknown"
            db.commit()
        else:
            db.rollback()
    except Exception:
        db.rollback()


def _reset_dispatch_claim(db: Session, interview_id: int, claim_time: datetime | None) -> None:
    interview = db.scalar(select(Interview).where(Interview.interview_id == interview_id).with_for_update())
    if interview is not None and (claim_time is None or interview.livekit_dispatch_claimed_at == claim_time):
        interview.livekit_dispatch_state = "none"
        interview.livekit_dispatch_id = None
        interview.livekit_dispatch_claimed_at = None
        db.commit()
    else:
        db.rollback()


def _candidate_token(settings: Settings, room_name: str, identity: str) -> str:
    if not settings.livekit_api_key or not settings.livekit_api_secret or not settings.livekit_url:
        raise HTTPException(status_code=503, detail="LiveKit backend configuration is incomplete")
    try:
        from livekit import api

        return (
            api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
            .with_identity(identity)
            .with_ttl(timedelta(seconds=settings.livekit_token_ttl_seconds))
            .with_grants(
                api.VideoGrants(
                    room_join=True,
                    room=room_name,
                    can_publish=True,
                    can_subscribe=True,
                    can_publish_sources=["microphone"],
                )
            )
            .to_jwt()
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail="LiveKit token creation is unavailable") from exc


def _start_response(settings: Settings, room_name: str, candidate_id: int, interview_id: int) -> LiveKitStartResponse:
    return LiveKitStartResponse(
        livekit_url=settings.livekit_url or "",
        room_name=room_name,
        participant_token=_candidate_token(settings, room_name, candidate_identity(candidate_id, interview_id)),
    )


def _load_start_interview(db: Session, *, interview_id: int, candidate_id: int):
    return db.scalar(
        select(Interview)
        .join(Application, Application.application_id == Interview.application_id)
        .where(
            Interview.interview_id == interview_id,
            Application.candidate_id == candidate_id,
        )
        .options(selectinload(Interview.application), selectinload(Interview.ai_interviewer))
        .with_for_update()
    )


def _validate_start_state(interview: Interview, *, settings: Settings, current_time: datetime) -> None:
    if interview.status not in {"scheduled", "in_progress"}:
        raise HTTPException(status_code=409, detail="Interview cannot be started in its current state")
    if not settings.livekit_dev_bypass_start_window and not _within_start_window(interview, current_time):
        raise HTTPException(status_code=409, detail="Interview start window has closed or is not open")


async def start_interview_for_candidate(
    db: Session,
    interview_id: int,
    candidate_id: int,
    dispatch_client: DispatchClient,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> LiveKitStartResponse:
    """Start dispatch and issue a token for one validated candidate ID.

    DB row locks are held only during short validation/state-transition transactions.
    LiveKit network calls happen after the DB transaction is released.
    """
    settings = settings or get_settings()
    current_time = now or datetime.now(timezone.utc)

    interview = _load_start_interview(db, interview_id=interview_id, candidate_id=candidate_id)
    if interview is None:
        raise HTTPException(status_code=404, detail="Interview not found")
    _validate_start_state(interview, settings=settings, current_time=current_time)

    plan = _plan_for(interview)
    room_name = interview.livekit_room_name or room_name_for(interview.interview_id)
    interview.livekit_room_name = room_name
    state = interview.livekit_dispatch_state
    claim_time = interview.livekit_dispatch_claimed_at
    replacing_dispatch = False
    old_dispatch_id: str | None = None
    logger.info(
        "LiveKit start requested: interview_id=%s status=%s room=%s dispatch_state=%s dispatch_id=%s agent_name=%s",
        interview_id,
        interview.status,
        room_name,
        state,
        interview.livekit_dispatch_id or "",
        settings.livekit_agent_name,
    )

    if state == "created" and interview.livekit_dispatch_id:
        force_replacement = settings.livekit_dev_force_new_dispatch
        dispatch_id = interview.livekit_dispatch_id
        interview_status = interview.status
        db.commit()  # release row lock before network call
        try:
            agent_present = await dispatch_client.agent_present(room_name)
        except Exception as exc:
            _mark_unknown(db, interview_id, None)
            raise HTTPException(status_code=503, detail="LiveKit room status is unavailable; retry later") from exc

        interview = _load_start_interview(db, interview_id=interview_id, candidate_id=candidate_id)
        if interview is None:
            db.rollback()
            raise HTTPException(status_code=404, detail="Interview not found")
        _validate_start_state(interview, settings=settings, current_time=current_time)
        # Another request may have changed state while lock was released.
        if interview.livekit_dispatch_state != "created" or interview.livekit_dispatch_id != dispatch_id:
            state = interview.livekit_dispatch_state
            claim_time = interview.livekit_dispatch_claimed_at
            room_name = interview.livekit_room_name or room_name
            plan = _plan_for(interview)
            db.rollback()
        elif agent_present:
            logger.info("Reusing active LiveKit agent: interview_id=%s room=%s", interview_id, room_name)
            db.commit()
            return _start_response(settings, room_name, candidate_id, interview_id)
        elif interview_status != "in_progress" and not settings.livekit_dev_allow_reconnect and not force_replacement:
            logger.info("Reusing dispatch while agent is pending: interview_id=%s room=%s", interview_id, room_name)
            db.commit()
            return _start_response(settings, room_name, candidate_id, interview_id)
        else:
            claim_time = current_time
            old_dispatch_id = interview.livekit_dispatch_id
            logger.info(
                "Replacing inactive LiveKit dispatch: interview_id=%s room=%s old_dispatch_id=%s",
                interview_id,
                room_name,
                old_dispatch_id,
            )
            interview.livekit_dispatch_state = "creating"
            interview.livekit_dispatch_claimed_at = claim_time
            interview.livekit_dispatch_id = None
            db.commit()
            try:
                await dispatch_client.delete_dispatch(dispatch_id=old_dispatch_id, room_name=room_name)
            except Exception as exc:
                _mark_unknown(db, interview_id, claim_time)
                raise HTTPException(status_code=503, detail="Previous LiveKit dispatch could not be reconciled; retry later") from exc
            replacing_dispatch = True
            state = "none"

            interview = _load_start_interview(db, interview_id=interview_id, candidate_id=candidate_id)
            if interview is None:
                db.rollback()
                raise HTTPException(status_code=404, detail="Interview not found")
            _validate_start_state(interview, settings=settings, current_time=current_time)
            plan = _plan_for(interview)
            room_name = interview.livekit_room_name or room_name

    if state == "creating":
        if claim_time and current_time - claim_time <= DISPATCH_STALE_AFTER:
            db.rollback()
            raise HTTPException(status_code=503, detail="LiveKit agent dispatch is in progress; retry shortly")
        interview.livekit_dispatch_state = "unknown"
        db.commit()
        state = "unknown"
    elif state == "unknown":
        db.commit()
    elif state == "none":
        if not replacing_dispatch:
            claim_time = current_time
            interview.livekit_dispatch_state = "creating"
            interview.livekit_dispatch_claimed_at = claim_time
            interview.livekit_dispatch_id = None
            db.commit()
        else:
            # Replacement already claimed state before delete.
            db.commit()
    else:
        db.rollback()
        raise HTTPException(status_code=409, detail="Invalid LiveKit dispatch state")

    # Load context after lock release; network calls below must not hold DB locks.
    interview = db.scalar(
        select(Interview)
        .options(selectinload(Interview.application), selectinload(Interview.ai_interviewer))
        .where(Interview.interview_id == interview_id)
    )
    if interview is None:
        raise HTTPException(status_code=404, detail="Interview not found")
    plan = _plan_for(interview)
    application = _safe_relationship(interview, "application")
    candidate_context = _candidate_context(db, application) if application is not None else None
    plan_metadata = _metadata(
        interview,
        plan,
        interviewer=_safe_relationship(interview, "ai_interviewer"),
        candidate_summary=_candidate_summary_text(candidate_context),
    )

    if not replacing_dispatch:
        try:
            existing = await dispatch_client.list_dispatch(room_name)
            logger.info(
                "LiveKit dispatch list returned: interview_id=%s room=%s count=%s",
                interview_id,
                room_name,
                len(existing),
            )
        except Exception as exc:
            _mark_unknown(db, interview_id, claim_time)
            raise HTTPException(status_code=503, detail="LiveKit dispatch status is unavailable; retry later") from exc
        match = next((item for item in existing if _dispatch_matches(item, interview, plan, settings.livekit_agent_name)), None)
        if match is not None:
            if not _commit_created(db, interview_id, str(match.id), claim_time):
                raise HTTPException(status_code=503, detail="LiveKit dispatch state changed; retry later")
            return _start_response(settings, room_name, candidate_id, interview_id)
    if state == "unknown":
        _mark_unknown(db, interview_id, claim_time)
        raise HTTPException(status_code=503, detail="LiveKit dispatch outcome is unresolved; retry later")

    try:
        logger.info("Calling LiveKit CreateDispatch: interview_id=%s room=%s", interview_id, room_name)
        created = await dispatch_client.create_dispatch(
            agent_name=settings.livekit_agent_name,
            room=room_name,
            metadata=plan_metadata,
        )
    except DispatchRejected:
        _reset_dispatch_claim(db, interview_id, claim_time)
        raise HTTPException(status_code=503, detail="LiveKit rejected the agent dispatch")
    except Exception as exc:
        _mark_unknown(db, interview_id, claim_time)
        raise HTTPException(status_code=503, detail="LiveKit dispatch outcome is unresolved; retry later") from exc

    dispatch_id = str(getattr(created, "id", ""))
    logger.info(
        "LiveKit CreateDispatch returned: interview_id=%s room=%s dispatch_id=%s",
        interview_id,
        room_name,
        dispatch_id,
    )
    if not dispatch_id:
        _mark_unknown(db, interview_id, claim_time)
        raise HTTPException(status_code=503, detail="LiveKit returned no dispatch identifier")
    try:
        persisted = _commit_created(db, interview_id, dispatch_id, claim_time)
    except Exception as exc:
        _mark_unknown(db, interview_id, claim_time)
        raise HTTPException(status_code=503, detail="LiveKit dispatch was created but could not be recorded") from exc
    if not persisted:
        _mark_unknown(db, interview_id, claim_time)
        raise HTTPException(status_code=503, detail="LiveKit dispatch state changed; reconcile before retrying")
    return _start_response(settings, room_name, candidate_id, interview_id)


async def start_candidate_interview(
    db: Session,
    interview_id: int,
    current_user: User,
    dispatch_client: DispatchClient,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> LiveKitStartResponse:
    if current_user.user_type != "candidate" or current_user.candidate is None:
        raise HTTPException(status_code=403, detail="Candidate access is required")
    return await start_interview_for_candidate(
        db,
        interview_id,
        current_user.candidate.candidate_id,
        dispatch_client,
        settings,
        now,
    )


def handle_candidate_join(
    db: Session,
    room_name: str,
    participant_identity: str,
    joined_at: datetime | None = None,
) -> bool:
    interview = db.scalar(
        select(Interview)
        .join(Application, Application.application_id == Interview.application_id)
        .where(Interview.livekit_room_name == room_name)
        .with_for_update()
    )
    if interview is None or interview.status != "scheduled" or interview.livekit_dispatch_state != "created":
        db.rollback()
        return False
    if interview.application.candidate_id is None or participant_identity != candidate_identity(
        interview.application.candidate_id, interview.interview_id
    ):
        db.rollback()
        return False
    interview.status = "in_progress"
    interview.started_at = joined_at or datetime.now(timezone.utc)
    db.commit()
    return True


def finalize_interview_session(
    db: Session,
    interview_id: int,
    payload: SessionReportRequest,
    *,
    now: datetime | None = None,
) -> Interview:
    interview = db.scalar(
        select(Interview).where(Interview.interview_id == interview_id).with_for_update()
    )
    if interview is None:
        raise HTTPException(status_code=404, detail="Interview not found")

    ended_at = payload.ended_at or now or datetime.now(timezone.utc)
    transcript = db.scalar(
        select(InterviewTranscript)
        .where(InterviewTranscript.interview_id == interview_id)
        .with_for_update()
    )
    if transcript is None:
        transcript = InterviewTranscript(interview_id=interview_id)
        db.add(transcript)
    transcript.transcript = [turn.model_dump(mode="json") for turn in payload.transcript]
    transcript.session_report = payload.session_report
    transcript.failed = payload.failed
    transcript.failed_reason = payload.failed_reason
    transcript.duration_seconds = _report_duration(payload, interview, ended_at)

    interview.ended_at = interview.ended_at or ended_at
    if payload.failed:
        interview.status = "failed"
    else:
        interview.status = "completed"
        application = getattr(interview, "application", None)
        if application is not None and application.status in {"interview_scheduled", "interview_completed"}:
            application.status = "interview_completed"

    if payload.evaluation is not None:
        _upsert_evaluation(db, interview, payload.evaluation)

    db.commit()
    db.refresh(interview)
    return interview


def _report_duration(
    payload: SessionReportRequest,
    interview: Interview,
    ended_at: datetime,
) -> int | None:
    if payload.session_report:
        value = payload.session_report.get("duration")
        if isinstance(value, (int, float)):
            return int(value)
        value = payload.session_report.get("duration_ms")
        if isinstance(value, (int, float)):
            return int(value / 1000)
    if interview.started_at is not None:
        started_at = interview.started_at
        if started_at.tzinfo is None:
            started_at = started_at.replace(tzinfo=timezone.utc)
        return max(0, int((ended_at - started_at).total_seconds()))
    return None


def _upsert_evaluation(db: Session, interview: Interview, evaluation: Any) -> None:
    record = db.scalar(select(Evaluation).where(Evaluation.interview_id == interview.interview_id))
    if record is None:
        record = Evaluation(interview_id=interview.interview_id)
        db.add(record)
    record.score = Decimal(str(evaluation.score)) if evaluation.score is not None else None
    record.feedback = evaluation.feedback
    record.strengths = evaluation.strengths
    record.weaknesses = evaluation.weaknesses
    record.recommendation = evaluation.recommendation
