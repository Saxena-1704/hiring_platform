from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKeyConstraint, Identity, Index, String, Text, and_, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, foreign, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.application import Application
    from app.models.organization import Organization
    from app.models.organization_member import OrganizationMember


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "created_by"], ["organization_members.organization_id", "organization_members.recruiter_id"]),
        CheckConstraint("status IN ('draft', 'active', 'paused', 'closed')"),
        Index("idx_jobs_organization", "organization_id"),
    )

    job_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    requirements: Mapped[dict | None] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    employment_type: Mapped[str | None] = mapped_column(String(50))
    experience_required: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str | None] = mapped_column(String(30), server_default=text("'draft'"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    organization: Mapped["Organization"] = relationship(
        back_populates="jobs",
        primaryjoin="Organization.organization_id == foreign(Job.organization_id)",
        foreign_keys="Job.organization_id",
        overlaps="creator_membership,jobs",
    )
    creator_membership: Mapped["OrganizationMember"] = relationship(
        back_populates="jobs",
        primaryjoin="and_(foreign(Job.organization_id) == OrganizationMember.organization_id, foreign(Job.created_by) == OrganizationMember.recruiter_id)",
        foreign_keys="[Job.organization_id, Job.created_by]",
        overlaps="organization,jobs",
    )
    applications: Mapped[list["Application"]] = relationship(back_populates="job")
