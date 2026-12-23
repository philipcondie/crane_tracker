"""Add crane links and anonymous link reports.

Revision ID: b7e2c4d91a35
Revises: d891a34b70f2
"""

import sqlalchemy as sa

from alembic import op

revision = "b7e2c4d91a35"
down_revision = "d891a34b70f2"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "crane_link",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "crane_id",
            sa.Uuid(),
            sa.ForeignKey("crane.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("url", sa.String(2048), nullable=False),
        sa.Column("title", sa.String(255), nullable=True),
        sa.Column(
            "added_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False
        ),
        sa.UniqueConstraint("crane_id", "url", name="crane_link_url"),
    )
    op.create_table(
        "link_report",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "link_id",
            sa.Uuid(),
            sa.ForeignKey("crane_link.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("reporter_ip_hash", sa.String(64), nullable=False),
        sa.Column(
            "added_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False
        ),
        sa.UniqueConstraint("link_id", "reporter_ip_hash", name="link_reporter"),
    )


def downgrade():
    op.drop_table("link_report")
    op.drop_table("crane_link")
