"""Add device_role, os_family and management_mode to devices.

Introduces the three taxonomy axes (see ``docs/device-taxonomy.md``) as
stored columns and backfills existing rows:

- ``device_role`` from the legacy ``device_type`` value,
- ``os_family`` from ``os_details`` via ``os_capabilities.os_family``,
- ``management_mode`` from the role/OS support matrix.

The columns are nullable: rows created by paths that predate the taxonomy
(seed factories, emulators) are covered by the backfill here and by the
read-time fallback in the device serializers.

Revision ID: 20261211_add_device_taxonomy
Revises: 20261206_add_credential_expiry
Create Date: 2026-12-11
"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "20261211_add_device_taxonomy"
down_revision = "20261206_add_credential_expiry"
branch_labels = None
depends_on = None

TABLE = "devices"
COLUMNS = [
    ("device_role", 50),
    ("os_family", 20),
    ("management_mode", 20),
]


def _column_exists(table: str, column: str) -> bool:
    """Return whether column is already present on table."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if table not in inspector.get_table_names():
        return False
    return column in {c["name"] for c in inspector.get_columns(table)}


def _backfill() -> None:
    """Populate the taxonomy columns for existing rows."""
    from homepot.app.schemas.device_taxonomy import resolve_device_taxonomy

    bind = op.get_bind()
    devices = sa.table(
        TABLE,
        sa.column("id", sa.Integer),
        sa.column("device_type", sa.String),
        sa.column("os_details", sa.String),
        sa.column("device_role", sa.String),
        sa.column("os_family", sa.String),
        sa.column("management_mode", sa.String),
    )
    rows = bind.execute(
        sa.select(devices.c.id, devices.c.device_type, devices.c.os_details)
    ).fetchall()
    for row in rows:
        role, family, mode = resolve_device_taxonomy(row[1] or "other", row[2])
        bind.execute(
            devices.update()
            .where(devices.c.id == row[0])
            .values(device_role=role, os_family=family, management_mode=mode)
        )


def upgrade() -> None:
    """Add and backfill the taxonomy columns, idempotently."""
    for column, length in COLUMNS:
        if not _column_exists(TABLE, column):
            op.add_column(
                TABLE, sa.Column(column, sa.String(length=length), nullable=True)
            )
    _backfill()


def downgrade() -> None:
    """Remove the taxonomy columns."""
    for column, _length in COLUMNS:
        if _column_exists(TABLE, column):
            op.drop_column(TABLE, column)
