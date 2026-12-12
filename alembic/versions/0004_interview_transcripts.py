"""Store finalized interview transcripts, session reports, and outcomes."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "0004_interview_transcripts"
down_revision: str | None = "0003_interview_livekit_start"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "interview_transcripts",
        sa.Column("transcript_id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("interview_id", sa.BigInteger(), nullable=False),
        sa.Column("transcript", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb")),
        sa.Column("session_report", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb")),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("failed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("failed_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(["interview_id"], ["interviews.interview_id"]),
        sa.UniqueConstraint("interview_id", name="uq_interview_transcripts_interview_id"),
    )


def downgrade() -> None:
    op.drop_table("interview_transcripts")
