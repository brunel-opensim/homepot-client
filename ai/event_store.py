"""Event Store module for caching and retrieving device events."""

from datetime import datetime
import logging
import os
from typing import Any, Dict, List

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    text,
)
from sqlalchemy.engine import Engine
import yaml

logger = logging.getLogger(__name__)


class EventStore:
    """Manages storage and retrieval of device events."""

    def __init__(self, config_path: str | None = None) -> None:
        """Initialize the EventStore with configuration."""
        use_default_config = config_path is None
        if config_path is None:
            config_path = os.path.join(os.path.dirname(__file__), "config.yaml")

        self.config = self._load_config(config_path)
        # One source for the database URL: the backend settings (DATABASE__URL
        # in backend/.env). ``database.url`` in a config file still wins when
        # present, e.g. for tests or a standalone AI service.
        self.db_url = (self.config.get("database", {}) or {}).get("url")
        # The backend owns its own schema (Alembic). Only create the table when
        # this store has its own database; never create a reduced
        # ``device_metrics`` table in the backend database.
        self._owns_schema = bool(self.db_url)
        if not self.db_url and use_default_config:
            self.db_url = self._backend_database_url()
        self.engine: Engine | None = None

        if self.db_url:
            try:
                self.engine = create_engine(self.db_url)
                self._init_db()
                logger.info("Connected to event database.")
            except Exception as e:
                logger.error(f"Failed to connect to database: {e}")

        # In-memory cache for recent events: {device_id: [events]}
        self.cache: Dict[str, List[Dict[str, Any]]] = {}
        memory_cfg = self.config.get("memory", {}) or {}
        self.cache_limit = int(memory_cfg.get("event_cache_limit", 100))

    @staticmethod
    def _backend_database_url() -> str | None:
        """Return the backend's configured database URL, or ``None``."""
        try:
            from homepot.config import get_settings

            url = get_settings().database.url
        except Exception as exc:  # noqa: BLE001 - AI service may run without backend
            logger.warning(
                "Event store: backend database settings unavailable (%s); "
                "running cache-only without persistence",
                exc,
            )
            return None
        # This store uses a synchronous engine; drop async driver suffixes.
        for async_driver in ("+aiosqlite", "+asyncpg"):
            url = url.replace(async_driver, "")
        return url

    def _init_db(self) -> None:
        """Initialize database tables if they don't exist."""
        if not self.engine or not self._owns_schema:
            return

        metadata = MetaData()
        Table(
            "device_metrics",
            metadata,
            Column("id", Integer, primary_key=True),
            Column("device_id", String),
            Column("timestamp", DateTime),
            Column("cpu_percent", Float),
            Column("memory_percent", Float),
            Column("disk_percent", Float),
            Column("network_latency_ms", Float),
            Column("error_rate", Float),
        )
        metadata.create_all(self.engine)

    def _load_config(self, path: str) -> Dict[str, Any]:
        try:
            with open(path, "r") as f:
                config = yaml.safe_load(f)
                if isinstance(config, dict):
                    return config
                return {}
        except Exception as e:
            logger.error(f"Failed to load config: {e}")
            return {}

    def add_event(self, event: Dict[str, Any]) -> None:
        """Add an event to the store and cache."""
        device_id = event.get("device_id")
        if not device_id:
            logger.warning("Event missing device_id, skipping.")
            return

        # Add to cache
        if device_id not in self.cache:
            self.cache[device_id] = []

        # Add timestamp if missing
        if "timestamp" not in event:
            event["timestamp"] = datetime.now().isoformat()

        self.cache[device_id].append(event)

        # Trim cache
        if len(self.cache[device_id]) > self.cache_limit:
            self.cache[device_id] = self.cache[device_id][-self.cache_limit :]

        # Persist to DB (Optional/Async in real impl)
        if self.engine:
            self._persist_event(event)

    def _persist_event(self, event: Dict[str, Any]) -> None:
        """Persist event to database."""
        if not self.engine:
            return

        try:
            # We map the generic 'event' to the 'device_metrics' table structure
            # Assuming 'value' contains the metrics dict
            metrics = event.get("value", {})
            if not isinstance(metrics, dict):
                # If value is not a dict, we might be storing a different type of event
                # For now, we only support metrics updates in this table
                return

            query = text(
                """
                INSERT INTO device_metrics (
                    device_id, timestamp, cpu_percent, memory_percent,
                    disk_percent, network_latency_ms, error_rate
                ) VALUES (
                    :device_id, :timestamp, :cpu, :memory, :disk, :latency, :error_rate
                )
            """
            )

            with self.engine.connect() as conn:
                conn.execute(
                    query,
                    {
                        "device_id": event.get("device_id"),
                        "timestamp": event.get("timestamp"),
                        "cpu": metrics.get("cpu_percent"),
                        "memory": metrics.get("memory_percent"),
                        "disk": metrics.get("disk_percent"),
                        "latency": metrics.get("network_latency_ms"),
                        "error_rate": metrics.get("error_rate"),
                    },
                )
                conn.commit()
        except Exception as e:
            logger.error(f"Failed to persist event: {e}")

    def get_recent_events(
        self, device_id: str, limit: int = 10
    ) -> List[Dict[str, Any]]:
        """Get recent events for a device."""
        # Try cache first
        if device_id in self.cache and self.cache[device_id]:
            return self.cache[device_id][-limit:]

        # Fallback to DB if cache empty
        if self.engine:
            try:
                query = text(
                    """
                    SELECT * FROM device_metrics
                    WHERE device_id = :device_id
                    ORDER BY timestamp DESC
                    LIMIT :limit
                """
                )
                with self.engine.connect() as conn:
                    result = conn.execute(
                        query, {"device_id": device_id, "limit": limit}
                    )
                    events = []
                    for row in result:
                        # Handle timestamp that might be string or datetime
                        ts = row.timestamp
                        if hasattr(ts, "isoformat"):
                            ts_str = ts.isoformat()
                        else:
                            ts_str = str(ts) if ts else None

                        events.append(
                            {
                                "device_id": row.device_id,
                                "timestamp": ts_str,
                                "event": "metrics_update",
                                "value": {
                                    "cpu_percent": row.cpu_percent,
                                    "memory_percent": row.memory_percent,
                                    "disk_percent": row.disk_percent,
                                    "network_latency_ms": row.network_latency_ms,
                                    "error_rate": row.error_rate,
                                },
                            }
                        )
                    # Reverse to chronological order
                    return events[::-1]
            except Exception as e:
                logger.error(f"Failed to fetch events from DB: {e}")

        return []

    def get_events_summary(self, device_id: str) -> str:
        """Generate a text summary of recent events for LLM context."""
        events = self.get_recent_events(device_id)
        if not events:
            return "No recent events found."

        summary = []
        for e in events:
            timestamp = e.get("timestamp", "Unknown time")
            event_type = e.get("event", "Unknown event")
            value = e.get("value", "N/A")
            summary.append(f"- [{timestamp}] {event_type}: {value}")

        return "\n".join(summary)
