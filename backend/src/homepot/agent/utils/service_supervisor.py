"""POSIX service supervisor for the frozen device agent (launchd + systemd).

The OS service manager (macOS LaunchDaemon or Linux systemd unit) runs the
frozen ``homepot-agent`` binary with ``--service-supervisor``. This process
supervises the real agent child:

* starts the agent with the heartbeat marker enabled,
* returns non-zero on crashes, ``restart_agent`` (42) and hangs so launchd or
  systemd relaunches the job,
* treats a clean exit (0) and remote unpair (43) as terminal so launchd's
  ``KeepAlive``/``SuccessfulExit=false`` and systemd's ``Restart=on-failure``
  do not restart them,
* clears the known POSIX identity files and removes the installed service
  registration on remote unpair (the LaunchDaemon plist on macOS, the systemd
  unit/symlink and copied agent directory on Linux) so the device does not keep
  retrying revoked credentials before any user logs in,
* waits without crash-looping if the agent config is missing/not readable yet
  (for example before the app regenerates it after login),
* forwards wake signals (``SIGUSR1``) received by the supervisor to the agent
  child so the app's service wake path resets HTTP connections and wakes
  runtime loops immediately.

The supervisor mirrors the Windows service wrapper
(``backend/utils/homepot_agent_service_frozen.py``) for the POSIX
service-managed runtimes.
"""

import os
from pathlib import Path
import shutil
import signal
import subprocess  # noqa: S404 - fixed argv list, no shell
import sys
import threading
import time
from typing import IO, Any, Dict, List, Optional, Sequence, Tuple

_HEARTBEAT_MARKER = "__HOMEPOT_AGENT_ALIVE__"
_HEARTBEAT_TIMEOUT_S = 60
_UNPAIRED_EXIT_CODE = 43
_WAIT_POLL_S = 0.5
_SHUTDOWN_GRACE_S = 30
# POSIX identity directory used by the agent when running as root
# (``identity.py`` prefers /var/lib/homepot when writable).
_POSIX_IDENTITY_DIR = Path("/var/lib/homepot")
# macOS system LaunchDaemon plist installed by homepot-ctl.
_MACOS_LAUNCH_DAEMON_PLIST = Path(
    "/Library/LaunchDaemons/com.homepot.agent.service.plist"
)
# Linux systemd unit and enablement symlink installed by homepot-ctl.
_LINUX_SYSTEMD_UNIT = Path("/etc/systemd/system/com.homepot.agent.service")
_LINUX_SYSTEMD_WANTS_LINK = Path(
    "/etc/systemd/system/multi-user.target.wants/com.homepot.agent.service"
)
_LINUX_AGENT_BIN_DIR = Path("/usr/local/homepot/agent-bin")


class _HeartbeatState:
    """Thread-safe last-heartbeat timestamp collected from the child stdout."""

    def __init__(self) -> None:
        """Create an empty heartbeat state."""
        self._lock = threading.Lock()
        self._seen = False
        self._last = time.monotonic()

    def mark(self) -> None:
        """Record that the agent emitted a liveness marker."""
        with self._lock:
            self._seen = True
            self._last = time.monotonic()

    def snapshot(self) -> Tuple[bool, float]:
        """Return ``(seen, last_marker_monotonic)``."""
        with self._lock:
            return self._seen, self._last


def _clean_shutdown_marker_path() -> Path:
    """Return the clean-shutdown marker path used by the agent process."""
    return Path.home() / "Homepot" / "clean-shutdown.marker"


def _write_clean_shutdown_marker(path: Path) -> None:
    """Write the marker the agent expects for an intentional stop."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            encoding="utf-8",
        )
    except OSError as exc:
        print(
            f"homepot-agent-service: could not write clean-shutdown marker: {exc}",
            file=sys.stderr,
            flush=True,
        )


def _identity_files_to_clear(config_path: Optional[Path]) -> List[Path]:
    """Return the known identity files to remove after a remote unpair."""
    files: List[Path] = []
    if config_path is not None:
        files.append(config_path)
        files.append(config_path.with_name("ipc-token"))
        if config_path.parent.name == "agent":
            app_root = config_path.parent.parent
            files.extend(
                [
                    app_root / "credentials",
                    app_root / "identity",
                    app_root / ".agent_command_journal.json",
                    app_root / ".agent_restart_count",
                ]
            )
    files.extend(
        [
            _POSIX_IDENTITY_DIR / "identity",
            _POSIX_IDENTITY_DIR / ".agent_command_journal.json",
            _POSIX_IDENTITY_DIR / ".agent_restart_count",
        ]
    )
    return files


def _remove_linux_systemd_unit() -> None:
    """Remove the Linux systemd unit and copied agent on unpair (best effort)."""
    for target in (_LINUX_SYSTEMD_UNIT, _LINUX_SYSTEMD_WANTS_LINK):
        try:
            target.unlink(missing_ok=True)
        except OSError as exc:
            print(
                f"homepot-agent-service: could not remove {target}: {exc}",
                file=sys.stderr,
                flush=True,
            )
    try:
        if _LINUX_AGENT_BIN_DIR.exists():
            shutil.rmtree(_LINUX_AGENT_BIN_DIR)
    except OSError as exc:
        print(
            f"homepot-agent-service: could not remove {_LINUX_AGENT_BIN_DIR}: {exc}",
            file=sys.stderr,
            flush=True,
        )


def _clear_identity_files(config_path: Optional[Path]) -> None:
    """Remove known identity files and any Linux systemd unit after unpair."""
    for target in _identity_files_to_clear(config_path):
        try:
            target.unlink(missing_ok=True)
        except OSError as exc:
            print(
                f"homepot-agent-service: could not remove {target}: {exc}",
                file=sys.stderr,
                flush=True,
            )
    _remove_linux_systemd_unit()


def _remove_launch_daemon_plist() -> None:
    """Remove the installed macOS LaunchDaemon plist after remote unpair."""
    try:
        _MACOS_LAUNCH_DAEMON_PLIST.unlink(missing_ok=True)
    except OSError as exc:
        print(
            f"homepot-agent-service: could not remove LaunchDaemon plist: {exc}",
            file=sys.stderr,
            flush=True,
        )


def _resolve_config_path(config_path: Optional[Path]) -> Optional[Path]:
    """Resolve the agent config path from the argument or environment."""
    if config_path is not None:
        return config_path
    raw = os.environ.get("HOMEPOT_AGENT_CONFIG")
    if raw:
        return Path(raw)
    return None


def _agent_command(agent_command: Optional[Sequence[str]]) -> List[str]:
    """Return the command used to spawn the real agent process."""
    if agent_command:
        return list(agent_command)
    if getattr(sys, "frozen", False):
        # In a PyInstaller bundle sys.executable is the homepot-agent binary;
        # invoking it without the supervisor flag runs the normal agent.
        return [sys.executable]
    return [sys.executable, "-u", "-m", "homepot.agent.real_device_agent"]


def _read_agent_stdout(stream: Optional[IO[str]], heartbeat: _HeartbeatState) -> None:
    """Drain the child's stdout and track liveness markers."""
    if stream is None:
        return
    try:
        for line in iter(stream.readline, ""):
            if not line:
                break
            if _HEARTBEAT_MARKER in line:
                heartbeat.mark()
    except Exception:  # noqa: BLE001 - reader must never crash the supervisor
        return
    finally:
        try:
            stream.close()
        except Exception:  # noqa: BLE001 - best-effort cleanup
            pass


def _terminate_child(proc: "subprocess.Popen[str]") -> None:
    """Terminate the agent child gracefully, escalating to SIGKILL."""
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        pass
    try:
        proc.wait(timeout=_SHUTDOWN_GRACE_S)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _forward_child_wake(proc: "subprocess.Popen[str]") -> None:
    """Forward a supervisor wake signal to the running agent child."""
    sigusr1 = getattr(signal, "SIGUSR1", None)
    if sigusr1 is None or proc.poll() is not None:
        return
    try:
        proc.send_signal(sigusr1)
    except OSError as exc:
        print(
            f"homepot-agent-service: could not forward wake signal: {exc}",
            file=sys.stderr,
            flush=True,
        )


def _install_stop_handlers(
    stop_event: threading.Event,
    wake_event: Optional[threading.Event] = None,
) -> List[Tuple[int, Any]]:
    """Install SIGTERM/SIGINT and wake (SIGUSR1) handlers."""

    def _handle_stop(_signum: int, _frame: Any) -> None:
        stop_event.set()

    def _handle_wake(_signum: int, _frame: Any) -> None:
        if wake_event is not None:
            wake_event.set()

    previous: List[Tuple[int, Any]] = []
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            previous.append((sig, signal.getsignal(sig)))
            signal.signal(sig, _handle_stop)
        except (ValueError, OSError):
            # Not in the main thread or signal unsupported; the OS service
            # manager shutdown will still terminate the process.
            pass
    sigusr1 = getattr(signal, "SIGUSR1", None)
    if sigusr1 is not None and wake_event is not None:
        try:
            previous.append((sigusr1, signal.getsignal(sigusr1)))
            signal.signal(sigusr1, _handle_wake)
        except (ValueError, OSError):
            pass
    return previous


def _restore_stop_handlers(previous: Sequence[Tuple[int, Any]]) -> None:
    """Restore signal handlers captured before supervision started."""
    for sig, handler in previous:
        try:
            signal.signal(sig, handler)
        except (ValueError, OSError):
            pass


def run_service_supervisor(
    agent_command: Optional[Sequence[str]] = None,
    *,
    config_path: Optional[Path] = None,
    clean_marker_path: Optional[Path] = None,
    heartbeat_timeout: float = _HEARTBEAT_TIMEOUT_S,
    stop_event: Optional[threading.Event] = None,
    wake_event: Optional[threading.Event] = None,
) -> int:
    """Supervise the agent child for a launchd job or systemd unit.

    Returns ``0`` for a clean stop or remote unpair and non-zero when the OS
    service manager should relaunch the job (crash, ``restart_agent`` or hang).
    """
    resolved_config = _resolve_config_path(config_path)
    if resolved_config is not None and not resolved_config.exists():
        # The app regenerates the config on login. Exit cleanly instead of
        # launch-looping with a missing config (launchd KeepAlive and systemd
        # Restart=on-failure only restart non-zero exits); the next app launch
        # re-installs and starts the job.
        print(
            "homepot-agent-service: agent config missing; waiting for the app",
            flush=True,
        )
        return 0
    marker_path = clean_marker_path or _clean_shutdown_marker_path()
    env: Dict[str, str] = dict(os.environ)
    env["HOMEPOT_AGENT_HEARTBEAT"] = "1"

    try:
        proc = subprocess.Popen(  # noqa: S603 - fixed argv list, no shell
            _agent_command(agent_command),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
    except OSError as exc:
        print(
            f"homepot-agent-service: could not start agent: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return 1

    heartbeat = _HeartbeatState()
    reader = threading.Thread(
        target=_read_agent_stdout,
        args=(proc.stdout, heartbeat),
        daemon=True,
    )
    reader.start()

    stop = stop_event or threading.Event()
    wake = wake_event or threading.Event()
    previous_handlers = _install_stop_handlers(stop, wake)
    try:
        while proc.poll() is None:
            if wake.is_set():
                wake.clear()
                _forward_child_wake(proc)
            if stop.is_set():
                _write_clean_shutdown_marker(marker_path)
                _terminate_child(proc)
                return 0
            seen, last_marker = heartbeat.snapshot()
            if seen and (time.monotonic() - last_marker) > heartbeat_timeout:
                print(
                    "homepot-agent-service: agent hung (no heartbeat); restarting",
                    file=sys.stderr,
                    flush=True,
                )
                _terminate_child(proc)
                return 1
            stop.wait(_WAIT_POLL_S)
    finally:
        _restore_stop_handlers(previous_handlers)

    code = proc.returncode
    if code == 0:
        return 0
    if code == _UNPAIRED_EXIT_CODE:
        _clear_identity_files(resolved_config)
        _remove_launch_daemon_plist()
        print(
            "homepot-agent-service: agent unpaired; identity files and service registration removed",
            flush=True,
        )
        return 0
    print(
        f"homepot-agent-service: agent exited unexpectedly (code {code})",
        file=sys.stderr,
        flush=True,
    )
    return 1
