"""Resettable HTTP client wrapper for network handoffs and Doze resume.

The agent shares one ``httpx.AsyncClient`` across heartbeat, telemetry,
command, and event loops. On Android, the default network can change (Wi-Fi to
mobile) or resume after Doze with stale keep-alive sockets. This wrapper keeps
the same client interface while allowing a live swap to a fresh underlying
client plus a delayed close of the retired transport so in-flight requests on
the old connection can finish.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional, Set, Type

import httpx

logger = logging.getLogger(__name__)


class ResettableAsyncClient:
    """Async HTTP client facade that can swap connection pools safely."""

    def __init__(
        self,
        client_kwargs: Dict[str, Any],
        *,
        retire_delay_seconds: float = 15.0,
    ) -> None:
        """Create the active client and remember its construction settings."""
        self._client_kwargs = dict(client_kwargs)
        self._retire_delay_seconds = max(0.0, float(retire_delay_seconds))
        self._client = httpx.AsyncClient(**self._client_kwargs)
        self._retired_clients: Set[httpx.AsyncClient] = set()
        self._retire_tasks: Set[asyncio.Task[Any]] = set()
        self._reset_lock = asyncio.Lock()

    async def __aenter__(self) -> "ResettableAsyncClient":
        """Enter the active HTTP client context."""
        await self._client.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc: Optional[BaseException],
        tb: Any,
    ) -> None:
        """Close the active and retired clients on context exit."""
        await self.aclose()
        await self._client.__aexit__(exc_type, exc, tb)

    async def request(self, *args: Any, **kwargs: Any) -> Any:
        """Forward a request to the active client."""
        return await self._client.request(*args, **kwargs)

    async def get(self, *args: Any, **kwargs: Any) -> Any:
        """Forward a GET request to the active client."""
        return await self._client.get(*args, **kwargs)

    async def post(self, *args: Any, **kwargs: Any) -> Any:
        """Forward a POST request to the active client."""
        return await self._client.post(*args, **kwargs)

    async def reset_connections(self) -> None:
        """Swap to a fresh connection pool and retire the old client."""
        async with self._reset_lock:
            new_client = httpx.AsyncClient(**self._client_kwargs)
            await new_client.__aenter__()
            old_client = self._client
            self._client = new_client
            self._retired_clients.add(old_client)
            task = asyncio.create_task(self._retire(old_client))
            self._retire_tasks.add(task)
            task.add_done_callback(self._retire_tasks.discard)

    @staticmethod
    async def _close_client(client: Any) -> None:
        """Close a client using ``aclose`` or its async context exit."""
        close = getattr(client, "aclose", None)
        if callable(close):
            await close()
            return
        exit_method = getattr(client, "__aexit__", None)
        if callable(exit_method):
            await exit_method(None, None, None)

    async def _retire(self, client: httpx.AsyncClient) -> None:
        """Close a retired client after in-flight requests have had time to end."""
        try:
            await asyncio.sleep(self._retire_delay_seconds)
            await self._close_client(client)
        except asyncio.CancelledError:
            # Leave the client in _retired_clients so aclose() can close it
            # during shutdown instead of leaking the transport.
            raise
        except Exception as exc:  # noqa: BLE001 - best-effort transport cleanup
            logger.warning("Retired HTTP client close failed: %s", exc)
        self._retired_clients.discard(client)

    async def aclose(self) -> None:
        """Close the active client and any pending retired clients."""
        for task in list(self._retire_tasks):
            task.cancel()
        if self._retire_tasks:
            await asyncio.gather(*self._retire_tasks, return_exceptions=True)
        for client in list(self._retired_clients):
            try:
                await self._close_client(client)
            except Exception as exc:  # noqa: BLE001 - best-effort cleanup
                logger.warning("Retired HTTP client close failed: %s", exc)
        self._retired_clients.clear()
        await self._close_client(self._client)


__all__ = ["ResettableAsyncClient"]
