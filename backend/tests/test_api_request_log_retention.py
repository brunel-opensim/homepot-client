"""Tests for the ``api_request_logs`` retention cleanup."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from homepot.app.models.AnalyticsModel import APIRequestLog
from homepot.database import DatabaseService


@pytest.fixture
async def retention_db():
    """Provide a private request-log table on the configured database dialect."""
    db = DatabaseService()
    control_engine = db.engine
    schema = None
    if control_engine.dialect.name == "postgresql":
        schema = f"retention_test_{uuid4().hex}"
        async with control_engine.begin() as conn:
            await conn.execute(CreateSchema(schema))
        db.engine = control_engine.execution_options(
            schema_translate_map={None: schema}
        )
    else:
        db.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    db.session_maker.configure(bind=db.engine)
    try:
        async with db.engine.begin() as conn:
            await conn.run_sync(APIRequestLog.__table__.create)
        yield db
    finally:
        await db.close()
        if schema is not None:
            async with control_engine.begin() as conn:
                await conn.execute(DropSchema(schema, cascade=True))
        await control_engine.dispose()


def _naive_utc(dt: datetime) -> datetime:
    """Return a naive-UTC datetime, matching ``AnalyticsModel.utc_now``."""
    return dt.replace(tzinfo=None)


def _make_log(endpoint: str, timestamp: datetime) -> APIRequestLog:
    return APIRequestLog(
        endpoint=endpoint,
        method="GET",
        status_code=200,
        response_time_ms=10.0,
        timestamp=timestamp,
    )


async def _marker_endpoints(db, marker: str) -> set:
    """Return the set of endpoints under ``marker/`` currently in the table."""
    async with db.get_session() as session:
        result = await session.execute(
            select(APIRequestLog.endpoint).where(
                APIRequestLog.endpoint.like(f"{marker}/%")
            )
        )
        return set(result.scalars().all())


@pytest.mark.asyncio
async def test_delete_old_api_request_logs_only_removes_expired_rows(retention_db):
    """Rows older than the retention window are deleted; recent rows survive."""
    db = retention_db
    marker = "/retention-test/expired"

    old = _naive_utc(datetime.now(timezone.utc) - timedelta(days=60))
    recent = _naive_utc(datetime.now(timezone.utc) - timedelta(days=1))

    async with db.get_session() as session:
        session.add(_make_log(f"{marker}/old", old))
        session.add(_make_log(f"{marker}/recent", recent))
        session.add(_make_log(f"{marker}/old-2", old))

    deleted = await db.delete_old_api_request_logs(retention_days=30)

    assert deleted == 2

    assert await _marker_endpoints(db, marker) == {f"{marker}/recent"}


@pytest.mark.asyncio
async def test_delete_old_api_request_logs_batches_large_backlogs(retention_db):
    """A backlog larger than one batch is cleared across multiple batches."""
    db = retention_db
    marker = "/retention-test/batch"

    old = _naive_utc(datetime.now(timezone.utc) - timedelta(days=60))
    async with db.get_session() as session:
        for i in range(15):
            session.add(_make_log(f"{marker}/{i}", old))

    deleted = await db.delete_old_api_request_logs(
        retention_days=30, batch_size=5, max_batches=10
    )

    assert deleted == 15
    assert await _marker_endpoints(db, marker) == set()
