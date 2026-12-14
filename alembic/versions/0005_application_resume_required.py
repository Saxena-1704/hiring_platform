"""Require resumes for non-invited applications."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "0005_application_resume_required"
down_revision: str | None = "0004_interview_transcripts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    # Skip data inspection during offline SQL generation; enforce at real migration time.
    if bind is not None and getattr(getattr(bind, "engine", None), "name", None) != "mock":
        result = bind.execute(
            sa.text(
                "SELECT application_id FROM applications WHERE status <> 'invited' AND resume_id IS NULL ORDER BY application_id LIMIT 20"
            )
        )
        bad = result.fetchall() if result is not None and hasattr(result, "fetchall") else []
        if bad:
            ids = ", ".join(str(row[0]) for row in bad)
            raise RuntimeError(f"Cannot require resumes: non-invited applications missing resume_id: {ids}")
    op.create_check_constraint(
        "ck_applications_submitted_has_resume",
        "applications",
        "status = 'invited' OR resume_id IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_constraint("ck_applications_submitted_has_resume", "applications", type_="check")
