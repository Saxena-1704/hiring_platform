from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.interview import Interview


class Evaluation(Base):
    __tablename__ = "evaluations"
    __table_args__ = (
        CheckConstraint("score >= 0 AND score <= 100"),
        CheckConstraint("recommendation IN ('strongly_recommend', 'recommend', 'neutral', 'not_recommend')"),
    )

    evaluation_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    interview_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("interviews.interview_id"), nullable=False, unique=True)
    score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    feedback: Mapped[str | None] = mapped_column(Text)
    strengths: Mapped[list | None] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    weaknesses: Mapped[list | None] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    recommendation: Mapped[str | None] = mapped_column(String(30))
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    interview: Mapped["Interview"] = relationship(back_populates="evaluation")
