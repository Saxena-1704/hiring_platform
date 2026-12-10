"""Baseline for the manually-created MVP schema.

The tables already exist in PostgreSQL. This revision intentionally does not
create or alter any database objects; stamp the existing database at this
revision before generating future migrations.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001_baseline"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
