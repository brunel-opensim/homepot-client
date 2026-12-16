"""Add is_guest column to users table for consortium data-sharing access.

Revision ID: 20261217_add_is_guest_to_users
Revises: 20261212_add_device_posture_events
Create Date: 2026-12-17
"""

from alembic import op
import sqlalchemy as sa

revision = "20261217_add_is_guest_to_users"
down_revision = "20261212_add_device_posture_events"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return column in {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    """Add is_guest column to users table."""
    if _has_column("users", "is_guest"):
        return
    op.add_column(
        "users",
        sa.Column(
            "is_guest", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )


def downgrade() -> None:
    """Remove is_guest column from users table."""
    if not _has_column("users", "is_guest"):
        return
    op.drop_column("users", "is_guest")
