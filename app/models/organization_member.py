from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.job import Job
    from app.models.organization import Organization
    from app.models.recruiter import Recruiter


class OrganizationMember(Base):
    __tablename__ = "organization_members"
    __table_args__ = (
        UniqueConstraint("organization_id", "recruiter_id"),
        CheckConstraint("role IN ('admin', 'recruiter')"),
    )

    organization_member_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organizations.organization_id"), nullable=False)
    recruiter_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("recruiters.recruiter_id"), nullable=False)
    role: Mapped[str] = mapped_column(String(30), nullable=False, server_default=text("'recruiter'"))
    joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    organization: Mapped["Organization"] = relationship(back_populates="members")
    recruiter: Mapped["Recruiter"] = relationship(back_populates="memberships")
    jobs: Mapped[list["Job"]] = relationship(back_populates="creator_membership", overlaps="organization,creator_membership")
