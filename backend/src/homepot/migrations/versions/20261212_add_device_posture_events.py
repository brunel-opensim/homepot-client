"""Add device_posture_events table for per-check security posture.

The device agent reports a security check every ``security_interval_seconds``.
Previously that landed in ``error_logs`` as a ``security``-category line and was
only discoverable through a JSON context cast. This table gives posture its own
home, with the compliance-critical signals as scalar columns and the full
posture dictionary retained in ``context``.

Revision ID: 20261212_add_device_posture_events
Revises: 20261211_add_device_taxonomy
Create Date: 2026-12-12
"""

from alembic import op
import sqlalchemy as sa

revision = "20261212_add_device_posture_events"
down_revision = "20261211_add_device_taxonomy"
branch_labels = None
depends_on = None

TABLE = "device_posture_events"
INDEX = "idx_device_posture_device_timestamp"


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return table in inspector.get_table_names()


def upgrade() -> None:
    """Create the device_posture_events table."""
    if _has_table(TABLE):
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, index=True),
        sa.Column("timestamp", sa.DateTime(), nullable=False, index=True),
        sa.Column(
            "device_id",
            sa.Integer(),
            sa.ForeignKey("devices.id"),
            nullable=False,
            index=True,
        ),
        sa.Column("level", sa.String(20), nullable=False, index=True),
        sa.Column("av_status", sa.String(20), nullable=True),
        sa.Column("firewall_status", sa.String(20), nullable=True),
        sa.Column("active_threat_count", sa.Integer(), nullable=True),
        sa.Column("av_definitions_age_days", sa.Integer(), nullable=True),
        sa.Column("disk_encryption_status", sa.String(20), nullable=True),
        sa.Column("secure_boot_status", sa.String(20), nullable=True),
        sa.Column("pending_reboot", sa.String(20), nullable=True),
        sa.Column("os_security_update_age_days", sa.Integer(), nullable=True),
        sa.Column("network_quality_status", sa.String(20), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("context", sa.JSON(), nullable=True),
        sa.Column("provenance", sa.String(20), nullable=True, index=True),
    )
    op.create_index(INDEX, TABLE, ["device_id", "timestamp"])


def downgrade() -> None:
    """Drop the device_posture_events table."""
    if not _has_table(TABLE):
        return
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_table(TABLE)
