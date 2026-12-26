"""Process-wide cap on concurrent SSE streams."""

import threading
from typing import AsyncGenerator

from homepot.config import get_settings

_lock = threading.Lock()
_semaphore: threading.BoundedSemaphore | None = None


def _get_semaphore() -> threading.BoundedSemaphore:
    global _semaphore
    if _semaphore is None:
        with _lock:
            if _semaphore is None:
                limit = max(1, int(get_settings().api.max_sse_connections))
                _semaphore = threading.BoundedSemaphore(limit)
    return _semaphore


def try_acquire_sse_slot() -> bool:
    """Reserve one SSE stream slot without blocking.

    Returns ``True`` when the caller must call :func:`release_sse_slot` in a
    ``finally`` block when the stream ends.
    """
    return bool(_get_semaphore().acquire(blocking=False))


def release_sse_slot() -> None:
    """Release a previously reserved SSE stream slot."""
    _get_semaphore().release()


async def guarded_sse_stream(
    inner: AsyncGenerator[str, None],
) -> AsyncGenerator[str, None]:
    """Yield from an SSE stream and release its slot when it ends."""
    try:
        async for chunk in inner:
            yield chunk
    finally:
        release_sse_slot()


def reset_sse_limiter() -> None:
    """Reset the limiter state (used by tests and settings reloads)."""
    global _semaphore
    with _lock:
        _semaphore = None
