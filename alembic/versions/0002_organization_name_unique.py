"""Add case-insensitive global uniqueness for organization names."""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_org_name_unique"
down_revision: str | None = "0001_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # IF NOT EXISTS makes this safe for databases reconciled manually before
    # the migration is applied. It does not alter an existing index.
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_organizations_name_lower "
        "ON organizations (LOWER(name))"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_organizations_name_lower")
