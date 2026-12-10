"""Store finalized interview plans and LiveKit dispatch state."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "0003_interview_livekit_start"
down_revision: str | None = "0002_org_name_unique"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("interviews", sa.Column("question_plan", postgresql.JSONB(), nullable=True))
    op.add_column("interviews", sa.Column("duration_minutes", sa.Integer(), nullable=True))
    op.add_column("interviews", sa.Column("livekit_room_name", sa.String(length=255), nullable=True))
    op.add_column("interviews", sa.Column("livekit_dispatch_id", sa.String(length=255), nullable=True))
    op.add_column(
        "interviews",
        sa.Column("livekit_dispatch_state", sa.String(length=20), nullable=False, server_default=sa.text("'none'")),
    )
    op.add_column("interviews", sa.Column("livekit_dispatch_claimed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_unique_constraint("uq_interviews_livekit_room_name", "interviews", ["livekit_room_name"])
    op.create_unique_constraint("uq_interviews_livekit_dispatch_id", "interviews", ["livekit_dispatch_id"])
    op.create_check_constraint(
        "ck_interviews_duration_minutes",
        "interviews",
        "duration_minutes IS NULL OR duration_minutes BETWEEN 1 AND 240",
    )
    op.create_check_constraint(
        "ck_interviews_livekit_dispatch_state",
        "interviews",
        "livekit_dispatch_state IN ('none', 'creating', 'created', 'unknown')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_interviews_livekit_dispatch_state", "interviews", type_="check")
    op.drop_constraint("ck_interviews_duration_minutes", "interviews", type_="check")
    op.drop_constraint("uq_interviews_livekit_dispatch_id", "interviews", type_="unique")
    op.drop_constraint("uq_interviews_livekit_room_name", "interviews", type_="unique")
    op.drop_column("interviews", "livekit_dispatch_claimed_at")
    op.drop_column("interviews", "livekit_dispatch_state")
    op.drop_column("interviews", "livekit_dispatch_id")
    op.drop_column("interviews", "livekit_room_name")
    op.drop_column("interviews", "duration_minutes")
    op.drop_column("interviews", "question_plan")
