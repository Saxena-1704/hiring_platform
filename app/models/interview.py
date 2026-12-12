from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.ai_interviewer import AIInterviewer
    from app.models.application import Application
    from app.models.evaluation import Evaluation
    from app.models.interview_transcript import InterviewTranscript


class Interview(Base):
    __tablename__ = "interviews"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'scheduled', 'in_progress', 'completed', 'cancelled', 'failed')"),
        CheckConstraint("duration_minutes IS NULL OR duration_minutes BETWEEN 1 AND 240"),
        CheckConstraint("livekit_dispatch_state IN ('none', 'creating', 'created', 'unknown')"),
        Index("idx_interviews_status", "status"),
        Index("idx_interviews_schedule", "scheduled_at"),
    )

    interview_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    application_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("applications.application_id"), nullable=False, unique=True)
    ai_interviewer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ai_interviewers.ai_interviewer_id"), nullable=False)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str | None] = mapped_column(String(30), server_default=text("'pending'"))
    meeting_url: Mapped[str | None] = mapped_column(Text)
    question_plan: Mapped[dict | None] = mapped_column(JSONB)
    duration_minutes: Mapped[int | None] = mapped_column(Integer)
    livekit_room_name: Mapped[str | None] = mapped_column(String(255), unique=True)
    livekit_dispatch_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    livekit_dispatch_state: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'none'"))
    livekit_dispatch_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    application: Mapped["Application"] = relationship(back_populates="interview")
    ai_interviewer: Mapped["AIInterviewer"] = relationship(back_populates="interviews")
    evaluation: Mapped["Evaluation | None"] = relationship(back_populates="interview", uselist=False)
    transcript: Mapped["InterviewTranscript | None"] = relationship(back_populates="interview", uselist=False)
