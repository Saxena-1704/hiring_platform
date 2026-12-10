from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.resume import Resume


class ResumeParseRun(Base):
    __tablename__ = "resume_parse_runs"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'processing', 'completed', 'failed')"),
        Index("idx_parse_runs_resume", "resume_id"),
    )

    parse_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    resume_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("resumes.resume_id"), nullable=False)
    parser_version: Mapped[str | None] = mapped_column(String(50))
    extracted_data: Mapped[dict | None] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    status: Mapped[str | None] = mapped_column(String(30), server_default=text("'pending'"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    resume: Mapped["Resume"] = relationship(back_populates="parse_runs")
