"""Durable, bounded retry queue with jittered exponential backoff.

Failed agent submissions are persisted to disk and retried after a jittered
exponential delay. The queue bounds disk growth during long outages by
pruning expired entries and enforcing a maximum entry count, deduplicates
superseded snapshot payloads (heartbeat/telemetry/device-DNA), prioritises
command ACK/result traffic on reconnect, and writes atomically.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import random
import re
import tempfile
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from homepot.agent.identity import identity_dir

logger = logging.getLogger(__name__)

_BASE_DELAY = 30.0
_MAX_DELAY = 3600.0
_JITTER_MIN = 0.8
_JITTER_MAX = 1.2
_DEFAULT_MAX_ENTRIES = 500
_DEFAULT_TTL_SECONDS = 7 * 24 * 60 * 60
_COMMAND_STATUS_RE = re.compile(r"^/api/v1/devices/[^/]+/status$")
_COMMAND_ACK_RE = re.compile(r"^/api/v1/devices/[^/]+/commands/[^/]+/ack$")

_SNAPSHOT_PATHS = frozenset(
    {
        "/api/v1/agent/heartbeat",
        "/api/v1/agent/telemetry",
        "/api/v1/agent/device-dna",
    }
)


def _backoff_delay(retry_count: int) -> float:
    """Return the exponential backoff delay in seconds for the given retry count.

    Formula: min(30 * 2^retry_count, 3600)
    """
    return min(_BASE_DELAY * (2**retry_count), _MAX_DELAY)  # type: ignore[no-any-return]


def _jittered_backoff(retry_count: int, rng: Optional[random.Random] = None) -> float:
    """Return the backoff delay with bounded jitter to avoid fleet lockstep."""
    base = _backoff_delay(retry_count)
    sampler = rng or random
    jittered = base * sampler.uniform(_JITTER_MIN, _JITTER_MAX)
    return min(_MAX_DELAY, max(0.001, jittered))


def _utc_now() -> datetime:
    """Return the current aware UTC timestamp."""
    return datetime.now(timezone.utc)


def _parse_iso(value: Any) -> Optional[datetime]:
    """Parse an ISO timestamp, returning ``None`` for missing/malformed values."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _compute_next_retry(retry_count: int, rng: Optional[random.Random] = None) -> str:
    """Return an ISO-8601 UTC timestamp for the next allowed retry time."""
    return (
        _utc_now() + timedelta(seconds=_jittered_backoff(retry_count, rng))
    ).isoformat()


def _default_queue_path() -> Path:
    """Return the default queue file path inside the homepot identity directory."""
    return identity_dir() / ".agent_retry_queue.json"


def _dedupe_key(item: Dict[str, Any]) -> str:
    """Return the deduplication key for a queued submission.

    State-snapshot endpoints (heartbeat, telemetry, device-DNA) keep only the
    newest queued payload. Command ACK/status entries dedupe by command URL so
    different commands remain independent. Other payloads dedupe by exact
    method/URL/payload match.
    """
    explicit = item.get("dedupe_key")
    method = str(item.get("method", "POST")).upper()
    url = str(item.get("url", ""))
    path = urlsplit(url).path.rstrip("/")
    if explicit:
        return f"explicit|{explicit}"
    if path in _SNAPSHOT_PATHS:
        return f"{method}|{path}"
    if _COMMAND_STATUS_RE.match(path) or _COMMAND_ACK_RE.match(path):
        return f"{method}|{path}"
    payload = item.get("payload")
    try:
        payload_key = json.dumps(payload, sort_keys=True, default=str)
    except (TypeError, ValueError):
        payload_key = repr(payload)
    return f"{method}|{url}|{payload_key}"


def _item_priority(item: Dict[str, Any]) -> int:
    """Return delivery priority (lower number is delivered first)."""
    explicit = item.get("priority")
    if isinstance(explicit, int):
        return explicit
    url = str(item.get("url", ""))
    path = urlsplit(url).path.rstrip("/")
    if _COMMAND_STATUS_RE.match(path) or _COMMAND_ACK_RE.match(path):
        return 0
    if (
        path.endswith("/api/v1/agent/alert")
        or path == "/api/v1/agent/device-dna"
        or (path.endswith("/permissions") and "/api/v1/devices/device/" in path)
    ):
        return 1
    if path.endswith("/api/v1/agent/heartbeat") or path.endswith(
        "/api/v1/agent/telemetry"
    ):
        return 3
    if path.endswith("/api/v1/agent/logs"):
        return 2
    return 2


class RetryQueue:
    """File-backed retry queue with bounded storage and jittered backoff.

    Each item tracks ``retry_count``, ``next_retry_at``, and ``queued_at``.
    Use :meth:`dequeue_ready` to retrieve only items whose backoff has elapsed
    in priority order (command results first).
    """

    def __init__(
        self,
        queue_file: Optional[Path] = None,
        *,
        max_entries: int = _DEFAULT_MAX_ENTRIES,
        ttl_seconds: int = _DEFAULT_TTL_SECONDS,
        rng: Optional[random.Random] = None,
    ) -> None:
        """Initialize queue.

        Parameters
        ----------
        queue_file:
            Path to the JSON file.  Defaults to
            ``<identity_dir>/.agent_retry_queue.json``.
        max_entries:
            Maximum number of queued items retained.
        ttl_seconds:
            Maximum age of a queued item before pruning.
        rng:
            Optional random source for deterministic jitter tests.
        """
        self.path = queue_file or _default_queue_path()
        self.max_entries = max(1, int(max_entries))
        self.ttl_seconds = max(1, int(ttl_seconds))
        self._rng = rng

    def _quarantine_corrupt(self) -> None:
        """Move a malformed queue file aside instead of overwriting it."""
        stamp = _utc_now().strftime("%Y%m%dT%H%M%SZ")
        target = self.path.with_name(f"{self.path.name}.corrupt-{stamp}")
        try:
            os.replace(self.path, target)
        except OSError as exc:  # noqa: BLE001 - best-effort diagnostics
            logger.warning("Unable to quarantine corrupt retry queue: %s", exc)

    def _read_raw(self) -> List[Dict[str, Any]]:
        """Read raw dict items from disk, quarantining malformed files."""
        if not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Unable to read retry queue %s: %s", self.path, exc)
            self._quarantine_corrupt()
            return []
        if not isinstance(raw, list):
            logger.warning("Retry queue %s is not a JSON list", self.path)
            self._quarantine_corrupt()
            return []
        return [item for item in raw if isinstance(item, dict)]

    def _prune_items(
        self, items: List[Dict[str, Any]], *, now: Optional[datetime] = None
    ) -> List[Dict[str, Any]]:
        """Prune expired items and enforce the bounded entry count."""
        current = now or _utc_now()
        cutoff = current - timedelta(seconds=self.ttl_seconds)
        kept: List[Dict[str, Any]] = []
        for item in items:
            queued_at = _parse_iso(item.get("queued_at"))
            if queued_at is not None and queued_at < cutoff:
                continue
            kept.append(item)
        if len(kept) <= self.max_entries:
            return kept
        current_ts = current.timestamp()

        def _rank(index: int) -> Any:
            item = kept[index]
            queued_at = _parse_iso(item.get("queued_at"))
            timestamp = queued_at.timestamp() if queued_at else current_ts
            # Keep higher-priority items and, within a priority, newest first.
            return (_item_priority(item), -timestamp, index)

        chosen = set(sorted(range(len(kept)), key=_rank)[: self.max_entries])
        return [item for index, item in enumerate(kept) if index in chosen]

    def _atomic_write(self, items: List[Dict[str, Any]]) -> None:
        """Persist the item list atomically."""
        tmp_path: Optional[str] = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(
                prefix=f"{self.path.name}.",
                suffix=".tmp",
                dir=str(self.path.parent),
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(items, handle, indent=2, default=str)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.path)
            tmp_path = None
            try:
                dir_fd = os.open(str(self.path.parent), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
        except OSError as exc:
            logger.warning("Unable to persist retry queue %s: %s", self.path, exc)
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def load(self) -> List[Dict[str, Any]]:
        """Load queued payloads from disk, pruning expired/overflow entries."""
        return self._prune_items(self._read_raw())

    def save(self, items: List[Dict[str, Any]]) -> None:
        """Persist queued payloads to disk atomically."""
        self._atomic_write(self._prune_items(items))

    def _enqueue_with_retry_count(
        self,
        item: Dict[str, Any],
        retry_count: int,
        *,
        preserve_queued_at: bool,
    ) -> None:
        """Add or replace one item using deduplication and bounded retention."""
        enriched = dict(item)
        enriched["retry_count"] = retry_count
        enriched["next_retry_at"] = _compute_next_retry(retry_count, self._rng)
        if preserve_queued_at and item.get("queued_at"):
            enriched["queued_at"] = item["queued_at"]
        else:
            enriched["queued_at"] = _utc_now().isoformat()

        items = self._prune_items(self._read_raw())
        key = _dedupe_key(enriched)
        existing_index: Optional[int] = None
        for index, existing in enumerate(items):
            if _dedupe_key(existing) == key:
                existing_index = index
                break
        if existing_index is None:
            items.append(enriched)
        else:
            existing = items[existing_index]
            existing_queued = _parse_iso(existing.get("queued_at"))
            new_queued = _parse_iso(enriched.get("queued_at"))
            if (
                existing_queued is not None
                and new_queued is not None
                and existing_queued > new_queued
            ):
                # A newer snapshot is already queued; keep it.
                return
            items[existing_index] = enriched
        self._atomic_write(self._prune_items(items))

    def enqueue(self, item: Dict[str, Any]) -> None:
        """Add a payload to the retry queue.

        If the item already contains ``retry_count`` it is kept; otherwise it
        is initialised to ``0``. ``next_retry_at`` is recalculated from the
        current count with bounded jitter.
        """
        retry_count = item.get("retry_count", 0)
        if not isinstance(retry_count, int):
            retry_count = 0
        self._enqueue_with_retry_count(item, retry_count, preserve_queued_at=False)

    def requeue(self, item: Dict[str, Any]) -> None:
        """Re-enqueue a failed item, incrementing its retry count.

        Shortcut to ``enqueue`` after bumping ``retry_count`` by one.
        """
        retry_count = item.get("retry_count", 0)
        if not isinstance(retry_count, int):
            retry_count = 0
        self._enqueue_with_retry_count(item, retry_count + 1, preserve_queued_at=True)

    def dequeue_ready(self) -> List[Dict[str, Any]]:
        """Return items whose backoff delay has elapsed in priority order.

        Command ACK/status entries are returned before alerts/logs and stale
        heartbeat/telemetry snapshots. Items that are still within their
        backoff window remain queued.
        """
        now = _utc_now()
        items = self._prune_items(self._read_raw(), now=now)
        ready: List[Dict[str, Any]] = []
        pending: List[Dict[str, Any]] = []
        for item in items:
            next_at = _parse_iso(item.get("next_retry_at"))
            if next_at is not None and next_at > now:
                pending.append(item)
            else:
                ready.append(item)
        ready.sort(
            key=lambda entry: (
                _item_priority(entry),
                str(entry.get("next_retry_at") or ""),
                str(entry.get("queued_at") or ""),
            )
        )
        self._atomic_write(self._prune_items(pending, now=now))
        return ready

    def dequeue_all(self) -> List[Dict[str, Any]]:
        """Return all queued payloads regardless of backoff and clear the queue.

        Provided for compatibility; prefer :meth:`dequeue_ready` to
        respect exponential backoff.
        """
        items = self.load()
        self._atomic_write([])
        return items

    def clear(self) -> None:
        """Remove all items from the queue."""
        self._atomic_write([])

    def __len__(self) -> int:
        """Return the number of queued items."""
        return len(self.load())
