"""Track thumbnail objects on photos and cleanup jobs."""

import sqlalchemy as sa

from alembic import op

revision = "ae084b61d931"
down_revision = "b7e2c4d91a35"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("crane_photo", "outbox_job"):
        op.add_column(
            table, sa.Column("thumbnail_storage_key", sa.String(1024), nullable=True)
        )


def downgrade():
    for table in ("outbox_job", "crane_photo"):
        op.drop_column(table, "thumbnail_storage_key")
