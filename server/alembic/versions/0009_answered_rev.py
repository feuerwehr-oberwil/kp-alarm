"""which words an answer was given to, which presses are stored, and since when an alarm is no test any more"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("alarm_people", sa.Column("answered_rev", sa.BigInteger(), server_default="0", nullable=False))
    op.add_column("alarm_people", sa.Column("presses", JSONB(), server_default="[]", nullable=False))
    op.add_column("alarms", sa.Column("real_rev", sa.BigInteger(), server_default="0", nullable=False))


def downgrade() -> None:
    op.drop_column("alarms", "real_rev")
    op.drop_column("alarm_people", "presses")
    op.drop_column("alarm_people", "answered_rev")
