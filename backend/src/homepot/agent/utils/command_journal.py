"""Bounded durable journal of executed device commands.

The journal is the at-most-once commit point described in
``docs/adr/0001-command-delivery-semantics.md``.  A command result is persisted
before the agent attempts to ACK or report it to the backend, so a process
crash, restart, or device reboot cannot cause the same command ID to execute
twice and can flush an unreported result after recovery.

The file is written atomically using a temporary file in the same directory
followed by :func:`os.replace`, and entries are pruned by age and count.
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import tempfile
from typing import Any, Dict, List, Optional

from homepot.agent.identity import identity_dir

logger = logging.getLogger(__name__)

_JOURNAL_FILENAME = ".agent_command_journal.json"
_DEFAULT_MAX_ENTRIES = 500
_DEFAULT_TTL_SECONDS = 24 * 60 * 60

_ALLOWED_UPDATE_FIELDS = frozenset(
    {
        "command_type",
        "status",
        "result",
        "acked",
        "reported",
        "deferred",
        "routed",
    }
)


def _default_journal_path() -> Path:
    """Return the default per-device command journal path."""
    return identity_dir() / _JOURNAL_FILENAME


def _utc_now() -> datetime:
    """Return the current aware UTC timestamp."""
    return datetime.now(timezone.utc)


def _parse_recorded_at(raw: Any) -> Optional[datetime]:
    """Parse an ISO timestamp, returning ``None`` for malformed values."""
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


class CommandJournal:
    """File-backed, bounded journal of recently executed command results.

    Entries are keyed by ``command_id`` and remain in the journal for a
    bounded time/count window so a re-poll after an ACK outage skips execution.
    """

    def __init__(
        self,
        path: Optional[Path] = None,
        *,
        max_entries: int = _DEFAULT_MAX_ENTRIES,
        ttl_seconds: int = _DEFAULT_TTL_SECONDS,
    ) -> None:
        """Initialize the journal at ``path`` (or the per-device default)."""
        self.path = path or _default_journal_path()
        self.max_entries = max(1, int(max_entries))
        self.ttl_seconds = max(1, int(ttl_seconds))

    def _quarantine_corrupt(self) -> None:
        """Move a malformed journal aside instead of silently overwriting it."""
        stamp = _utc_now().strftime("%Y%m%dT%H%M%SZ")
        target = self.path.with_name(f"{self.path.name}.corrupt-{stamp}")
        try:
            os.replace(self.path, target)
        except OSError as exc:  # noqa: BLE001 - best-effort diagnostics
            logger.warning("Unable to quarantine corrupt command journal: %s", exc)

    def _load_entries(self) -> Dict[str, Dict[str, Any]]:
        """Load and validate entries from disk, pruning expired records."""
        if not self.path.exists():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Unable to read command journal %s: %s", self.path, exc)
            self._quarantine_corrupt()
            return {}
        entries_raw = raw.get("entries") if isinstance(raw, dict) else None
        entries: Dict[str, Dict[str, Any]] = {}
        if isinstance(entries_raw, dict):
            for command_id, entry in entries_raw.items():
                if isinstance(command_id, str) and isinstance(entry, dict):
                    entries[command_id] = entry
        return self._prune(entries)

    def _prune(
        self, entries: Dict[str, Dict[str, Any]], *, now: Optional[datetime] = None
    ) -> Dict[str, Dict[str, Any]]:
        """Drop expired entries and enforce the maximum entry count."""
        current = now or _utc_now()
        cutoff = current - timedelta(seconds=self.ttl_seconds)
        kept: List[tuple[datetime, str, Dict[str, Any]]] = []
        for command_id, entry in entries.items():
            recorded = _parse_recorded_at(entry.get("recorded_at"))
            if recorded is None:
                # Keep malformed timestamp entries but age them as oldest so
                # the count limit still bounds the file.
                recorded = datetime.min.replace(tzinfo=timezone.utc)
            if recorded != datetime.min.replace(tzinfo=timezone.utc):
                if recorded < cutoff:
                    continue
            kept.append((recorded, command_id, entry))
        kept.sort(key=lambda item: item[0])
        if len(kept) > self.max_entries:
            kept = kept[-self.max_entries :]
        return {command_id: entry for _, command_id, entry in kept}

    def _save(self, entries: Dict[str, Dict[str, Any]]) -> None:
        """Persist entries atomically, pruning before write."""
        pruned = self._prune(entries)
        payload = {"version": 1, "entries": pruned}
        tmp_path: Optional[str] = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(
                prefix=f"{self.path.name}.",
                suffix=".tmp",
                dir=str(self.path.parent),
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, sort_keys=True, default=str)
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
                # Directory fsync is not available on every platform/filesystem.
                pass
        except OSError as exc:
            logger.warning("Unable to persist command journal %s: %s", self.path, exc)
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def get(self, command_id: str) -> Optional[Dict[str, Any]]:
        """Return a copy of one journal entry, or ``None`` if absent."""
        if not command_id:
            return None
        entry = self._load_entries().get(command_id)
        return copy.deepcopy(entry) if entry is not None else None

    def entries(self) -> List[Dict[str, Any]]:
        """Return a copy of all journal entries."""
        return [copy.deepcopy(entry) for entry in self._load_entries().values()]

    def record(
        self,
        command_id: str,
        command_type: str,
        status: str,
        result: Optional[Dict[str, Any]] = None,
        *,
        deferred: bool = False,
        routed: bool = False,
        acked: bool = False,
        reported: bool = False,
    ) -> Dict[str, Any]:
        """Record or replace one command result and persist it durably."""
        entries = self._load_entries()
        existing = entries.get(command_id)
        if existing is not None and existing.get("acked"):
            acked = True
        entry: Dict[str, Any] = {
            "command_id": command_id,
            "command_type": command_type,
            "status": status,
            "result": copy.deepcopy(result),
            "recorded_at": _utc_now().isoformat(),
            "acked": bool(acked),
            "reported": bool(reported),
            "deferred": bool(deferred),
            "routed": bool(routed),
        }
        entries[command_id] = entry
        self._save(entries)
        return copy.deepcopy(entry)

    def update(self, command_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        """Update allowed fields on one journal entry and persist it."""
        if not command_id:
            return None
        entries = self._load_entries()
        entry = entries.get(command_id)
        if entry is None:
            return None
        for key, value in fields.items():
            if key in _ALLOWED_UPDATE_FIELDS:
                entry[key] = copy.deepcopy(value)
        entries[command_id] = entry
        self._save(entries)
        return copy.deepcopy(entry)

    def mark_acked(self, command_id: str) -> Optional[Dict[str, Any]]:
        """Mark a journal entry as acknowledged to the backend."""
        return self.update(command_id, acked=True)

    def mark_reported(self, command_id: str) -> Optional[Dict[str, Any]]:
        """Mark a journal entry's terminal result as reported to the backend."""
        return self.update(command_id, reported=True)
