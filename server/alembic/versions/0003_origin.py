"""where an alarm came from"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # "" for alarms from before
    op.add_column("alarms", sa.Column("origin", sa.String(length=32), nullable=False, server_default=""))
    op.alter_column("alarms", "origin", server_default=None)


def downgrade() -> None:
    op.drop_column("alarms", "origin")
