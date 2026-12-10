from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Identity, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.interview import Interview
    from app.models.organization import Organization


class AIInterviewer(Base):
    __tablename__ = "ai_interviewers"

    ai_interviewer_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organizations.organization_id"), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    model_provider: Mapped[str | None] = mapped_column(String(100))
    model_name: Mapped[str | None] = mapped_column(String(150))
    system_prompt: Mapped[str | None] = mapped_column(Text)
    voice: Mapped[str | None] = mapped_column(String(100))
    configuration: Mapped[dict | None] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    is_active: Mapped[bool | None] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    organization: Mapped["Organization"] = relationship(back_populates="ai_interviewers")
    interviews: Mapped[list["Interview"]] = relationship(back_populates="ai_interviewer")
