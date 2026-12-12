from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Identity, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.interview import Interview


class InterviewTranscript(Base):
    __tablename__ = "interview_transcripts"

    transcript_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    interview_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("interviews.interview_id"), nullable=False, unique=True
    )
    transcript: Mapped[list | None] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    session_report: Mapped[dict | None] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    failed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    failed_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    interview: Mapped["Interview"] = relationship(back_populates="transcript")
