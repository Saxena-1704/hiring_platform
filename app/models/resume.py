from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.application import Application
    from app.models.candidate import Candidate
    from app.models.resume_parse_run import ResumeParseRun


class Resume(Base):
    __tablename__ = "resumes"
    __table_args__ = (
        UniqueConstraint("resume_id", "candidate_id"),
        Index("idx_resumes_candidate", "candidate_id"),
    )

    resume_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    candidate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("candidates.candidate_id"), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_url: Mapped[str] = mapped_column(Text, nullable=False)
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    candidate: Mapped["Candidate"] = relationship(back_populates="resumes")
    parse_runs: Mapped[list["ResumeParseRun"]] = relationship(back_populates="resume")
    applications: Mapped[list["Application"]] = relationship(back_populates="resume", overlaps="candidate,applications")
