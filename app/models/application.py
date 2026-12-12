from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Identity, Index, String, Text, and_, text
from sqlalchemy.orm import foreign
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.candidate import Candidate
    from app.models.interview import Interview
    from app.models.job import Job
    from app.models.resume import Resume


class Application(Base):
    __tablename__ = "applications"
    __table_args__ = (
        ForeignKeyConstraint(["resume_id", "candidate_id"], ["resumes.resume_id", "resumes.candidate_id"]),
        CheckConstraint("resume_id IS NULL OR candidate_id IS NOT NULL"),
        CheckConstraint("status = 'invited' OR resume_id IS NOT NULL", name="ck_applications_submitted_has_resume"),
        CheckConstraint("status IN ('invited', 'applied', 'screening', 'shortlisted', 'interview_scheduled', 'interview_completed', 'selected', 'rejected')"),
        Index("idx_applications_job", "job_id"),
        Index("idx_applications_candidate", "candidate_id"),
        Index("idx_applications_status", "status"),
        Index("unique_job_candidate_email", "job_id", text("lower(invited_email)"), unique=True),
        Index(
            "unique_candidate_job_application",
            "job_id",
            "candidate_id",
            unique=True,
            postgresql_where=text("candidate_id IS NOT NULL"),
        ),
    )

    application_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("jobs.job_id"), nullable=False)
    candidate_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("candidates.candidate_id"))
    invited_email: Mapped[str] = mapped_column(String(255), nullable=False)
    resume_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(30), nullable=False, server_default=text("'invited'"))
    invitation_token_hash: Mapped[str | None] = mapped_column(Text, unique=True)
    invitation_expiry: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invitation_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    job: Mapped["Job"] = relationship(back_populates="applications")
    candidate: Mapped["Candidate | None"] = relationship(back_populates="applications")
    resume: Mapped["Resume | None"] = relationship(
        back_populates="applications",
        primaryjoin="and_(foreign(Application.resume_id) == Resume.resume_id, foreign(Application.candidate_id) == Resume.candidate_id)",
        foreign_keys=[resume_id, candidate_id],
        overlaps="candidate,applications",
    )
    interview: Mapped["Interview | None"] = relationship(back_populates="application", uselist=False)

    @property
    def interview_id(self) -> int | None:
        """Expose only the related interview reference to response schemas."""
        return self.interview.interview_id if self.interview is not None else None
