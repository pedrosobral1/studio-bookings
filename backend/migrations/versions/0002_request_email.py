"""Add an optional reply address to booking requests."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "booking_requests",
        sa.Column("email", sa.String(254), nullable=False, server_default=""),
    )


def downgrade() -> None:
    with op.batch_alter_table("booking_requests") as batch:
        batch.drop_column("email")
