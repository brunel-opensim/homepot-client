r"""Windows service wrapper for the frozen device agent binary.

The Electron User App ships a self-contained frozen ``homepot-agent`` binary and
no Python runtime, so the pip-based ``homepot_agent_service`` wrapper cannot host
it (that wrapper imports the ``homepot`` package in-process). This module is the
service entrypoint for the frozen model instead: it is itself frozen (PyInstaller,
``console=False``) into ``homepot-agent-service.exe``, registered as the
``HomepotAgent`` Windows service, and it spawns the frozen agent binary as a child
process.

The service reads ``%PROGRAMDATA%\Homepot\agent-service.json`` (written by the
installer) for the absolute path to the frozen ``homepot-agent`` binary. It holds
no other state and imports nothing from the ``homepot`` package, so the frozen
service binary stays small (pywin32 + stdlib only).

Crash recovery is delegated to the SCM: when the child exits unexpectedly the
service exits non-zero so ``sc failure`` restarts it. A graceful stop (unpair,
service stop) terminates the child and exits cleanly so it is not restarted.

Windows has no POSIX ``SIGUSR1`` wake signal and this wrapper intentionally has
no wake-forward path. The service-owned agent relies on its polling loops and
the WNS push channel for wake and recovery after resume or network changes.
"""

import json
import logging
import os
from pathlib import Path
import subprocess  # noqa: S404 - fixed argv, no shell
import sys
import threading
import time
from typing import Optional

logger = logging.getLogger(__name__)

try:
    import servicemanager
    import win32event
    import win32service
    import win32serviceutil
except ImportError as exc:  # pragma: no cover - Windows-only
    raise SystemExit(f"pywin32 is required: {exc}") from exc

_SERVICE_ACCEPT_PRESHUTDOWN = 0x00000100
_SERVICE_CONTROL_PRESHUTDOWN = 0x0000000F

_SERVICE_CONFIG_PATH = (
    Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    / "Homepot"
    / "agent-service.json"
)

_AGENT_CONFIG_PATH = (
    Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    / "Homepot"
    / "agent"
    / "agent-config.json"
)

_CLEAN_SHUTDOWN_MARKER = (
    Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    / "Homepot"
    / "clean-shutdown.marker"
)

# Poll cadence while waiting for either a stop request or the child to exit.
_WAIT_POLL_MS = 1000

# Hang detection: the agent emits ``__HOMEPOT_AGENT_ALIVE__`` to stdout every
# watchdog_interval (default 10s). Once the first marker is seen, if no
# heartbeat arrives for this long the service kills the child so the SCM
# restarts it. Older agents that never emit the marker are not killed (the same
# first-marker gate as the POSIX supervisor).
_HEARTBEAT_MARKER = "__HOMEPOT_AGENT_ALIVE__"
_HEARTBEAT_TIMEOUT_S = 60  # ~6 missed heartbeats

# Reserved agent exit code for remote unpair. Keep in sync with
# UNPAIRED_EXIT_CODE in homepot.agent.utils.command_poller.
_UNPAIRED_EXIT_CODE = 43

# Grace before escalating child termination to kill. Keep aligned with
# _SHUTDOWN_GRACE_S in homepot.agent.utils.service_supervisor.
_SHUTDOWN_GRACE_S = 30

# Machine-wide identity files written by the User App and the agent. A remote
# unpair revokes the device credentials, so the service removes these itself:
# the app is no longer the agent's supervisor and may not even be running.
_IDENTITY_FILES = (
    ("credentials",),
    ("identity",),
    (".agent_command_journal.json",),
    ("agent", "agent-config.json"),
    ("agent", "ipc-token"),
)


def _clear_identity_files() -> None:
    r"""Remove the machine-wide agent identity files after a remote unpair.

    Only the known identity files are removed (never whole directories), so a
    remote unpair cannot delete anything else under ``%PROGRAMDATA%\\Homepot``.
    Failures are logged and ignored: a leftover file is retried by the app's
    own unpair cleanup.
    """
    base = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Homepot"
    for parts in _IDENTITY_FILES:
        target = base.joinpath(*parts)
        try:
            target.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("unpair cleanup: could not remove %s: %s", target, exc)


def _mark_clean_shutdown() -> None:
    """Write the marker the Python agent expects for an intentional stop."""
    try:
        _CLEAN_SHUTDOWN_MARKER.parent.mkdir(parents=True, exist_ok=True)
        _CLEAN_SHUTDOWN_MARKER.write_text(
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            encoding="utf-8",
        )
    except OSError as exc:
        logger.warning("Could not write clean-shutdown marker: %s", exc)


def _load_agent_binary() -> Optional[str]:
    """Return the absolute path to the frozen agent binary, or ``None``."""
    try:
        data = json.loads(_SERVICE_CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    binary = data.get("agent_binary") if isinstance(data, dict) else None
    if isinstance(binary, str) and binary and Path(binary).exists():
        return binary
    return None


def _agent_config_available() -> bool:
    """Whether the agent config exists (avoid falling back to bundled defaults)."""
    env_path = os.environ.get("HOMEPOT_AGENT_CONFIG")
    if env_path:
        return Path(env_path).is_file()
    return _AGENT_CONFIG_PATH.is_file()


def _remove_service_registration() -> None:
    """Remove the service registration/config after a remote unpair (best effort)."""
    try:
        subprocess.run(  # noqa: S603, S607 - fixed argv list, no shell
            ["sc.exe", "delete", "HomepotAgent"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("unpair cleanup: could not delete service registration: %s", exc)
    try:
        _SERVICE_CONFIG_PATH.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("unpair cleanup: could not remove service config: %s", exc)


class HomepotAgentService(win32serviceutil.ServiceFramework):
    """Windows service that supervises the frozen device agent."""

    _svc_name_ = "HomepotAgent"
    _svc_display_name_ = "HOMEPOT Device Agent"
    _svc_description_ = (
        "Managed endpoint runtime for HOMEPOT device management. "
        "Handles enrolment, heartbeat, telemetry, and command execution."
    )
    # Controls the SCM is allowed to send us. `_svc_accepted_controls_` is the
    # attribute pywin32 reads when building the status report; passing the mask
    # positionally to ReportServiceStatus is wrong (it is interpreted as the
    # wait hint / exit code) and makes SetServiceStatus fail with
    # ERROR_INVALID_DATA.
    _svc_accepted_controls_ = (
        win32service.SERVICE_ACCEPT_STOP | win32service.SERVICE_ACCEPT_SHUTDOWN
    )

    def __init__(self, args: list[str]) -> None:
        """Create the service and its stop event."""
        win32serviceutil.ServiceFramework.__init__(self, args)
        self._stop_event = win32event.CreateEvent(None, 0, 0, None)
        self._proc: Optional[subprocess.Popen] = None
        self._last_heartbeat: float = 0.0
        self._heartbeat_seen: bool = False
        self._heartbeat_reader: Optional[threading.Thread] = None

    def SvcDoRun(self) -> None:
        """Start the agent child when the SCM starts the service."""
        servicemanager.LogMsg(
            servicemanager.EVENTLOG_INFORMATION_TYPE,
            servicemanager.PYS_SERVICE_STARTED,
            (self._svc_name_, ""),
        )
        self._report_status(win32service.SERVICE_RUNNING)
        self._run_agent()

    def SvcStop(self) -> None:
        """Stop the agent child when the SCM stops the service."""
        self._report_status(win32service.SERVICE_STOP_PENDING)
        servicemanager.LogMsg(
            servicemanager.EVENTLOG_INFORMATION_TYPE,
            servicemanager.PYS_SERVICE_STOPPED,
            (self._svc_name_, ""),
        )
        self._signal_shutdown()

    def SvcShutdown(self) -> None:
        """Stop the agent child on system shutdown."""
        servicemanager.LogMsg(
            servicemanager.EVENTLOG_INFORMATION_TYPE,
            servicemanager.PYS_SERVICE_STOPPED,
            (self._svc_name_, "System shutdown"),
        )
        self._signal_shutdown()

    def SvcOther(self, control: int) -> None:
        """Handle preshutdown and delegate any other control to the base class."""
        if control == _SERVICE_CONTROL_PRESHUTDOWN:
            self._handle_preshutdown()
        else:
            super().SvcOther(control)

    def _handle_preshutdown(self) -> None:
        servicemanager.LogMsg(
            servicemanager.EVENTLOG_INFORMATION_TYPE,
            servicemanager.PYS_SERVICE_STOPPED,
            (self._svc_name_, "Preshutdown phase starting"),
        )
        self._signal_shutdown()

    def _signal_shutdown(self) -> None:
        # The service stops its child by terminating it; mark the stop as
        # intentional before doing so, otherwise the next agent start reports
        # the previous session as an unexpected exit.
        _mark_clean_shutdown()
        win32event.SetEvent(self._stop_event)
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def _report_status(self, state: int) -> None:
        # pywin32's ServiceFramework.ReportServiceStatus takes the state as its
        # first argument (plus optional waitHint/win32ExitCode/svcExitCode). The
        # accepted controls come from the class-level _svc_accepted_controls_
        # attribute, NOT from a positional argument. Passing them positionally
        # made SetServiceStatus receive SERVICE_WIN32_OWN_PROCESS as the state,
        # which the SCM rejects with ERROR_INVALID_DATA (13).
        self.ReportServiceStatus(state)

    def _run_agent(self) -> None:
        if not _agent_config_available():
            # The app regenerates the machine config on login. Exit cleanly
            # instead of spawning the agent with the bundled default config
            # (which contains placeholder credentials) or crash-looping via SCM.
            servicemanager.LogMsg(
                servicemanager.EVENTLOG_INFORMATION_TYPE,
                servicemanager.PYS_SERVICE_STOPPED,
                (self._svc_name_, "agent config missing; waiting for the app"),
            )
            return

        binary = _load_agent_binary()
        if binary is None:
            servicemanager.LogErrorMsg(f"{self._svc_name_}: no agent binary configured")
            return

        # The frozen agent runs `run_agent()` with no arguments and reads its
        # identity from the machine-wide config (see load_agent_config).  We
        # enable the heartbeat marker so the hang-watcher below can detect a
        # stuck (not exited) agent and restart it via SCM.
        env = {**os.environ, "HOMEPOT_AGENT_HEARTBEAT": "1"}
        self._proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            [binary],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

        self._last_heartbeat = time.monotonic()
        self._heartbeat_seen = False
        self._heartbeat_reader = threading.Thread(
            target=self._read_agent_stdout, daemon=True
        )
        self._heartbeat_reader.start()

        # Wait until a stop is requested (graceful) or the child exits on its
        # own (crash). The child is the liveness source of truth: if it dies the
        # service exits non-zero so the SCM's restart-on-failure brings it back.
        while True:
            stopped = (
                win32event.WaitForSingleObject(self._stop_event, _WAIT_POLL_MS)
                == win32event.WAIT_OBJECT_0
            )
            if stopped:
                self._terminate_child()
                return
            if self._proc.poll() is not None:
                code = self._proc.returncode
                # A remote unpair exits with a reserved code; that is a clean
                # stop, not a crash, so exit 0 and let the SCM leave it stopped.
                # (Keep in sync with UNPAIRED_EXIT_CODE in command_poller.py.)
                if code == _UNPAIRED_EXIT_CODE:
                    # The owner revoked the device: remove the machine-wide
                    # identity so the next app launch starts unpaired instead of
                    # retrying with dead credentials, and remove the service
                    # registration so the next boot does not restart a dead
                    # service.
                    _clear_identity_files()
                    _remove_service_registration()
                    servicemanager.LogMsg(
                        servicemanager.EVENTLOG_INFORMATION_TYPE,
                        servicemanager.PYS_SERVICE_STOPPED,
                        (
                            self._svc_name_,
                            "agent unpaired; identity files removed and service unregistered",
                        ),
                    )
                    return
                if code == 0:
                    servicemanager.LogMsg(
                        servicemanager.EVENTLOG_INFORMATION_TYPE,
                        servicemanager.PYS_SERVICE_STOPPED,
                        (self._svc_name_, f"agent exited cleanly (code {code})"),
                    )
                    return
                # Crash, or a `restart_agent` (code 42): exit non-zero so the
                # SCM's restart-on-failure brings the agent back.
                servicemanager.LogErrorMsg(
                    f"{self._svc_name_}: agent process exited unexpectedly (code {code})"
                )
                os._exit(1)  # noqa: S607 - trigger SCM restart-on-failure

            # Hang detection: once the agent has emitted its first marker, kill
            # it if heartbeats stop for too long so the SCM restarts it. There
            # is no time-based grace timer: older agent binaries that never
            # emit the marker are left alone (mirrors the POSIX supervisor).
            now = time.monotonic()
            if (
                self._heartbeat_seen
                and (now - self._last_heartbeat) > _HEARTBEAT_TIMEOUT_S
            ):
                servicemanager.LogErrorMsg(
                    f"{self._svc_name_}: agent hung (no heartbeat for "
                    f"{int(now - self._last_heartbeat)}s); restarting"
                )
                try:
                    self._proc.kill()
                except OSError:
                    pass
                try:
                    self._proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
                os._exit(1)  # noqa: S607 - trigger SCM restart-on-failure

    def _read_agent_stdout(self) -> None:
        """Drain the agent's stdout, tracking heartbeats for hang detection."""
        try:
            for line in self._proc.stdout:
                if _HEARTBEAT_MARKER in line:
                    self._last_heartbeat = time.monotonic()
                    self._heartbeat_seen = True
                # Other output (logs, markers) is drained and ignored.
        except Exception as exc:  # noqa: BLE001
            servicemanager.LogErrorMsg(
                f"{self._svc_name_}: stdout reader failed: {exc}"
            )

    def _terminate_child(self) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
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


def main() -> None:
    """Entry point for the frozen service binary.

    With no arguments the Service Control Manager started this process, so it
    must host the service in-process: ``win32serviceutil.HandleCommandLine``
    only prints usage when it is given no command, so the SCM dispatch has to be
    explicit. Any argument (``install``, ``remove``, ``start``, ...) is a
    management command and is delegated to pywin32.
    """
    logging.basicConfig(level=logging.INFO)
    if getattr(sys, "frozen", False):
        sys.argv[0] = sys.executable
    if len(sys.argv) <= 1:
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(HomepotAgentService)
        servicemanager.StartServiceCtrlDispatcher()
        return
    win32serviceutil.HandleCommandLine(HomepotAgentService)


if __name__ == "__main__":
    main()
