"""Add expires_at column to device_credentials.

Revision ID: 20261206_add_credential_expiry
Revises: 20261128_add_provenance_to_alerts_anomaly_scans
Create Date: 2026-12-06
"""

from alembic import op
import sqlalchemy as sa

revision = "20261206_add_credential_expiry"
down_revision = "20261128_add_provenance_to_alerts_anomaly_scans"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add expires_at to device_credentials."""
    op.add_column(
        "device_credentials",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    """Rollback the expires_at column."""
    op.drop_column("device_credentials", "expires_at")
