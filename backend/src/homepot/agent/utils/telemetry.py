"""Telemetry payload utilities for the real device agent.

Provides system metric collection (CPU, memory, disk, uptime), a genuine
network-latency measurement against the backend, and a config-gated seam
for permitted POS/application signals.

Per the KPI evaluation roadmap, operational POS KPIs remain **excluded**
until a data-source agreement and side-by-side source validation exist;
``collect_pos_signals`` is inert unless a source path is configured.
"""

from collections import deque
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from threading import Lock
import time
from typing import Any, Deque, Dict, Optional, Tuple

import psutil

# A minimum elapsed time before a disk I/O delta is treated as a rate.
_DISK_IO_MIN_INTERVAL_SECONDS = 1.0

# Disk throughput is reported over a sliding window the size of the telemetry
# cadence, so the rate is stable regardless of how often this module is
# sampled between telemetry posts (other loops also collect host metrics).
_DISK_IO_WINDOW_SECONDS = 30.0
_DISK_IO_MAX_SAMPLES = 10_000

# Seed psutil's blocked-CPU baseline at import so the first interval-average
# sample reflects utilization since process start instead of returning 0.0.
# Android app sandboxes commonly restrict psutil reads; the embedded runtime
# prefers the native get_system_metrics action and keeps psutil as fallback so
# telemetry still imports and degrades cleanly instead of crashing.
try:
    psutil.cpu_percent(interval=None)
except Exception:  # noqa: BLE001 - restricted /proc permissions on Android
    pass

# Sliding history of (wall-clock, (read_bytes, write_bytes)) snapshots. The
# stored baseline behind a window-sized ``dt`` is used to report throughput
# that is independent of how frequently a caller samples this module.
_disk_io_baseline_lock = Lock()
DiskIoSample = Tuple[float, Tuple[float, float]]
_disk_io_samples: Deque[DiskIoSample] = deque()

try:
    counters = psutil.disk_io_counters()
    if counters is not None:
        _disk_io_samples.append(
            (time.time(), (counters.read_bytes, counters.write_bytes))
        )
except Exception:  # noqa: BLE001 - unreadable counters degrade to zero rate
    pass

# Sliding history of (wall-clock, (bytes_recv, bytes_sent)) snapshots for
# network throughput. The same window/cadence logic as disk I/O keeps the
# reported rate stable regardless of how often this module is sampled.
_net_io_baseline_lock = Lock()
NetIoSample = Tuple[float, Tuple[float, float]]
_net_io_samples: Deque[NetIoSample] = deque()

try:
    net_counters = psutil.net_io_counters()
    if net_counters is not None:
        _net_io_samples.append(
            (time.time(), (net_counters.bytes_recv, net_counters.bytes_sent))
        )
except Exception:  # noqa: BLE001 - unreadable counters degrade to zero rate
    pass


def utc_now_iso() -> str:
    """Return current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _android_native_system_metrics() -> Optional[Dict[str, Any]]:
    """Return native Android system metrics when the embedded bridge is active.

    Returns ``None`` outside Android or when the bridge callback is missing,
    failed, or returned a non-object result so callers can fall back to
    psutil without crashing the telemetry loop.
    """
    try:
        from homepot.agent.android_bridge import execute_native_action
        from homepot.agent.utils.os_identity import is_android

        if not is_android():
            return None
        response = execute_native_action("get_system_metrics", {})
    except Exception:  # noqa: BLE001 - bridge/import errors fall back to psutil
        return None
    if not isinstance(response, dict) or not response.get("ok"):
        return None
    result = response.get("result")
    return result if isinstance(result, dict) else None


def _native_percent_metric(
    native: Optional[Dict[str, Any]], key: str
) -> Optional[float]:
    """Return a finite 0-100 native percentage for ``key``, else ``None``."""
    if not native:
        return None
    value = native.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0.0 or number > 100.0:
        return None
    return number


def _native_nonnegative_metric(
    native: Optional[Dict[str, Any]], key: str
) -> Optional[float]:
    """Return a finite non-negative native metric for ``key``, else ``None``."""
    if not native:
        return None
    value = native.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        return None
    return number


def _native_uptime_seconds(native: Optional[Dict[str, Any]]) -> Optional[int]:
    """Return a non-negative native uptime in whole seconds, else ``None``."""
    if not native:
        return None
    value = native.get("uptime_seconds")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        return None
    return int(number)


def collect_uptime_seconds() -> int:
    """Return host OS uptime in whole seconds derived from the boot time.

    Android uses the native runtime's ``SystemClock.elapsedRealtime()`` value
    when available because psutil cannot reliably read boot time from the app
    sandbox. The backend ``AgentTelemetryRequest`` schema expects
    ``uptime_seconds`` as an integer, so the fractional part is truncated.
    """
    native_uptime = _native_uptime_seconds(_android_native_system_metrics())
    if native_uptime is not None:
        return native_uptime
    try:
        return int(max(0.0, time.time() - psutil.boot_time()))
    except Exception:
        return 0


def _disk_io_bytes_per_second() -> float:
    """Return combined disk read/write throughput (bytes/s) over a sliding window.

    The rate is computed between the most recent counter snapshot and an
    anchor snapshot roughly ``_DISK_IO_WINDOW_SECONDS`` in the past.  Because
    the anchor is retained across rapid successive calls, the reported rate
    reflects genuine disk activity since the last meaningful interval rather
    than a sub-second sliver (which would round to ``0.0`` for callers that
    sample immediately after another loop).

    Returns ``0.0`` when the OS exposes no per-disk counters, too little time
    has elapsed since the anchor, or the counters are unavailable.
    """
    global _disk_io_samples
    with _disk_io_baseline_lock:
        now_ts = time.time()
        try:
            now_io = psutil.disk_io_counters()
        except Exception:  # noqa: BLE001 - unreadable counters degrade to zero rate
            return 0.0
        if now_io is None:
            return 0.0
        now_sample: DiskIoSample = (
            now_ts,
            (now_io.read_bytes, now_io.write_bytes),
        )
        _disk_io_samples.append(now_sample)

        # Drop front samples until the front is at least a window behind now,
        # but never empty the history: the retained front acts as the anchor.
        while (
            len(_disk_io_samples) >= 2
            and now_ts - _disk_io_samples[1][0] >= _DISK_IO_WINDOW_SECONDS
        ):
            _disk_io_samples.popleft()
        if len(_disk_io_samples) > _DISK_IO_MAX_SAMPLES:
            # Preserve the current anchor sample at index 0 and keep the
            # newest non-anchor samples up to the configured cap.
            anchor = _disk_io_samples[0]
            tail_count = _DISK_IO_MAX_SAMPLES - 1
            samples_after_anchor = iter(_disk_io_samples)
            next(samples_after_anchor, None)
            tail = deque(samples_after_anchor, maxlen=tail_count)
            _disk_io_samples = deque((anchor,))
            _disk_io_samples.extend(tail)

        anchor_ts, anchor_io = _disk_io_samples[0]
        dt = now_ts - anchor_ts
        if dt < _DISK_IO_MIN_INTERVAL_SECONDS:
            return 0.0
        read_bytes = max(0.0, now_io.read_bytes - anchor_io[0])
        write_bytes = max(0.0, now_io.write_bytes - anchor_io[1])
        return (read_bytes + write_bytes) / dt


def _network_io_bytes_per_second() -> Tuple[float, float]:
    """Return (download, upload) throughput in bytes/s over a sliding window.

    Download maps to ``bytes_recv`` and upload to ``bytes_sent`` from
    ``psutil.net_io_counters()``.  The same sliding-window logic as the disk
    I/O helper keeps the rate stable across callers that sample at different
    cadences (telemetry loop, status report, live logs).

    Returns ``(0.0, 0.0)`` when the OS exposes no network counters, too little
    time has elapsed since the anchor, or the counters are unavailable.
    """
    global _net_io_samples
    with _net_io_baseline_lock:
        now_ts = time.time()
        try:
            now_io = psutil.net_io_counters()
        except Exception:  # noqa: BLE001 - restricted /proc/net on Android
            return (0.0, 0.0)
        if now_io is None:
            return (0.0, 0.0)
        now_sample: NetIoSample = (
            now_ts,
            (now_io.bytes_recv, now_io.bytes_sent),
        )
        _net_io_samples.append(now_sample)

        # Drop front samples until the front is at least a window behind now,
        # but never empty the history: the retained front acts as the anchor.
        while (
            len(_net_io_samples) >= 2
            and now_ts - _net_io_samples[1][0] >= _DISK_IO_WINDOW_SECONDS
        ):
            _net_io_samples.popleft()
        if len(_net_io_samples) > _DISK_IO_MAX_SAMPLES:
            anchor = _net_io_samples[0]
            tail_count = _DISK_IO_MAX_SAMPLES - 1
            samples_after_anchor = iter(_net_io_samples)
            next(samples_after_anchor, None)
            tail = deque(samples_after_anchor, maxlen=tail_count)
            _net_io_samples = deque((anchor,))
            _net_io_samples.extend(tail)

        anchor_ts, anchor_io = _net_io_samples[0]
        dt = now_ts - anchor_ts
        if dt < _DISK_IO_MIN_INTERVAL_SECONDS:
            return (0.0, 0.0)
        download = max(0.0, now_io.bytes_recv - anchor_io[0]) / dt
        upload = max(0.0, now_io.bytes_sent - anchor_io[1]) / dt
        return (download, upload)


def collect_system_telemetry() -> Dict[str, Any]:
    """Collect basic CPU, memory, disk, network, and uptime metrics from the host.

    ``cpu_usage`` is the average utilization since the previous call in the
    same process (honest per-read sample over the collection interval) rather
    than a short blocking snapshot; the baseline is seeded at import.
    ``disk_io_bytes_s`` is the combined read/write throughput (bytes per
    second) and ``network_download_bytes_s`` / ``network_upload_bytes_s`` the
    network receive/transmit throughput, each over a sliding window matching
    the telemetry cadence, so they stay meaningful even when other loops
    sample metrics in between. On Android, the embedded runtime prefers the
    native ``get_system_metrics`` action for CPU, memory, data-partition disk
    usage, uptime, and network throughput, falling back to psutil for values
    the bridge omits.
    """
    native = _android_native_system_metrics()
    if native is not None:
        download = _native_nonnegative_metric(native, "network_download_bytes_s")
        upload = _native_nonnegative_metric(native, "network_upload_bytes_s")
        if download is None and upload is None:
            # Native network traffic is unavailable; do not present psutil's
            # sandbox-blocked zeros as genuine throughput.
            download = None
            upload = None
        elif download is None:
            download = 0.0
        elif upload is None:
            upload = 0.0
    else:
        download, upload = _network_io_bytes_per_second()
    native_cpu = _native_percent_metric(native, "cpu_usage")
    if native_cpu is not None:
        cpu_usage = round(native_cpu, 1)
    else:
        try:
            cpu_usage = round(max(0.0, psutil.cpu_percent(interval=None)), 1)
        except Exception:  # noqa: BLE001 - restricted /proc/stat on Android
            cpu_usage = 0.0
    native_memory = _native_percent_metric(native, "memory_usage")
    if native_memory is not None:
        memory_usage = native_memory
    else:
        try:
            memory_usage = psutil.virtual_memory().percent
        except Exception:  # noqa: BLE001 - restricted /proc/meminfo on Android
            memory_usage = 0.0
    native_disk = _native_percent_metric(native, "disk_usage")
    if native_disk is not None:
        disk_usage = native_disk
    else:
        try:
            disk_usage = psutil.disk_usage("/").percent
        except Exception:  # noqa: BLE001 - storage stat may be denied on Android
            disk_usage = 0.0
    native_uptime = _native_uptime_seconds(native)
    uptime_seconds = (
        native_uptime if native_uptime is not None else collect_uptime_seconds()
    )
    return {
        "cpu_usage": float(cpu_usage),
        "memory_usage": float(memory_usage),
        "disk_usage": float(disk_usage),
        "disk_io_bytes_s": float(round(_disk_io_bytes_per_second(), 1)),
        "network_download_bytes_s": (
            float(round(download, 1)) if download is not None else None
        ),
        "network_upload_bytes_s": (
            float(round(upload, 1)) if upload is not None else None
        ),
        "uptime_seconds": uptime_seconds,
    }


async def measure_network_latency_ms(
    client: Any, backend_url: str, *, timeout: float = 5.0
) -> Optional[float]:
    """Measure end-to-end round-trip latency to the backend in milliseconds.

    Sends a lightweight ``GET`` to the backend root URL and returns the
    elapsed time in milliseconds, or ``None`` when the backend is
    unreachable or the request fails.
    """
    url = f"{backend_url.rstrip('/')}/"
    start = time.perf_counter()
    try:
        await client.get(url, timeout=timeout)
    except Exception:
        # Transport errors (unreachable, timeout, DNS) yield no measurement.
        return None
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    return elapsed_ms


def collect_pos_signals(source: Optional[str]) -> Optional[Dict[str, Any]]:
    """Collect permitted POS/application signals from a configured source.

    Reads a JSON file whose top level is an object of POS metrics (for
    example ``transaction_count``, ``transaction_volume``, ``error_rate``).
    Returns ``None`` when no ``source`` is configured (the default) so the
    agent never fabricates POS data.  This seam stays inert until a
    data-source agreement and side-by-side source validation exist.
    """
    if not source:
        return None
    try:
        data = json.loads(Path(source).read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    return data


def build_telemetry_payload(
    device_id: str,
    *,
    extra: Optional[Dict[str, Any]] = None,
    network_latency_ms: Optional[float] = None,
    collection_interval_seconds: Optional[int] = None,
) -> Dict[str, Any]:
    """Build telemetry payload using host metrics and optional extra fields.

    The payload timestamp is the device sample time (UTC ISO-8601) used as
    the PF-02 latency reference point.
    """
    payload: Dict[str, Any] = {
        "device_id": device_id,
        "timestamp": utc_now_iso(),
    }
    payload.update(collect_system_telemetry())
    if network_latency_ms is not None:
        payload["network_latency_ms"] = network_latency_ms
    if collection_interval_seconds is not None:
        payload["collection_interval_seconds"] = collection_interval_seconds
    if extra:
        payload["extra"] = extra
    return payload
