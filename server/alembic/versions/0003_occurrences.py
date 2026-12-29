"""where an alarm came from, and an id of its own for each one"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IDS = (("alarms", "id"), ("comparisons", "alarm_id"), ("alarm_people", "alarm_id"), ("receipts", "alarm_id"))
IDS += (("send_alarms", "alarm_id"), ("send_pushes", "alarm_id"))


def upgrade() -> None:
    for table, column in IDS:
        op.alter_column(table, column, type_=sa.String(length=120), existing_type=sa.String(length=100))
    op.add_column("alarms", sa.Column("origin", sa.String(length=32), nullable=False, server_default=""))
    op.add_column("alarms", sa.Column("everybody", sa.Boolean(), nullable=False, server_default="false"))
    for column in ("origin", "everybody"):
        op.alter_column("alarms", column, server_default=None)
    for table, column in (("alarms", "id"), ("send_alarms", "alarm_id")):
        op.add_column(table, sa.Column("number", sa.String(length=100), nullable=True))
        op.execute(f"update {table} set number = {column}")  # noqa: S608 – both are written here
        op.alter_column(table, "number", nullable=False)
        op.create_index(op.f(f"ix_{table}_number"), table, ["number"])
    # An alarm has one mode. Of one that a trial and the real thing both took, the real one stays.
    op.execute(
        "delete from send_alarms s using send_alarms l"
        " where s.alarm_id = l.alarm_id and s.mode = 'shadow' and l.mode = 'live'"
    )
    op.drop_constraint("send_alarms_pkey", "send_alarms", type_="primary")
    op.create_primary_key("send_alarms_pkey", "send_alarms", ["alarm_id"])


def downgrade() -> None:
    op.drop_constraint("send_alarms_pkey", "send_alarms", type_="primary")
    op.create_primary_key("send_alarms_pkey", "send_alarms", ["alarm_id", "mode"])
    for table in ("send_alarms", "alarms"):
        op.drop_index(op.f(f"ix_{table}_number"), table)
        op.drop_column(table, "number")
    op.drop_column("alarms", "everybody")
    op.drop_column("alarms", "origin")
