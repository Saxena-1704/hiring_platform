from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.orm import foreign

from app.database import Base

if TYPE_CHECKING:
    from app.models.ai_interviewer import AIInterviewer
    from app.models.job import Job
    from app.models.organization_member import OrganizationMember
    from app.models.recruiter import Recruiter


class Organization(Base):
    __tablename__ = "organizations"
    __table_args__ = (Index("uq_organizations_name_lower", text("lower(name)"), unique=True),)

    organization_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    website: Mapped[str | None] = mapped_column(String(255))
    industry: Mapped[str | None] = mapped_column(String(150))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("recruiters.recruiter_id"), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    creator: Mapped["Recruiter"] = relationship(back_populates="created_organizations")
    members: Mapped[list["OrganizationMember"]] = relationship(back_populates="organization")
    jobs: Mapped[list["Job"]] = relationship(
        back_populates="organization",
        primaryjoin="Organization.organization_id == foreign(Job.organization_id)",
        overlaps="creator_membership,jobs",
    )
    ai_interviewers: Mapped[list["AIInterviewer"]] = relationship(back_populates="organization")
