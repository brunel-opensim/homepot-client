"""Tests for the POSIX service supervisor (macOS launchd and Linux systemd)."""

import io
from pathlib import Path
import threading

import pytest

from homepot.agent.utils import service_supervisor


class FakePopen:
    """Minimal Popen stand-in with scripted exit code and stdout."""

    def __init__(self, code=None, stdout=""):
        """Create a fake child; ``code=None`` keeps it running until stopped."""
        self._exit_code = code
        self.returncode = code
        self.stdout = io.StringIO(stdout)
        self.terminated = 0
        self.killed = 0
        self.signals = []

    def send_signal(self, sig):
        """Record a signal sent to the child."""
        self.signals.append(sig)

    def poll(self):
        """Return the current return code, or None while still running."""
        return self.returncode

    def terminate(self):
        """Simulate graceful termination."""
        self.terminated += 1
        if self.returncode is None:
            self.returncode = -15

    def kill(self):
        """Simulate forceful termination."""
        self.killed += 1
        if self.returncode is None:
            self.returncode = -9

    def wait(self, timeout=None):
        """Return the exit code (the fake exits immediately)."""
        return self.returncode


def _patch_popen(monkeypatch, child):
    """Patch Popen and speed up the supervisor poll interval for tests."""
    captured = {}

    def fake_popen(argv, **kwargs):
        captured["argv"] = argv
        captured["kwargs"] = kwargs
        return child

    monkeypatch.setattr(service_supervisor.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(service_supervisor, "_WAIT_POLL_S", 0.01)
    return captured


def test_clean_exit_returns_zero_without_cleanup(monkeypatch, tmp_path):
    """A clean agent exit (code 0) stops the POSIX service job cleanly."""
    child = FakePopen(code=0)
    captured = _patch_popen(monkeypatch, child)

    assert (
        service_supervisor.run_service_supervisor(
            agent_command=["/fake/agent"],
            clean_marker_path=tmp_path / "marker",
        )
        == 0
    )
    assert captured["argv"] == ["/fake/agent"]
    assert captured["kwargs"]["env"]["HOMEPOT_AGENT_HEARTBEAT"] == "1"
    assert not (tmp_path / "marker").exists()


def test_nonzero_exit_requests_service_manager_restart(monkeypatch, tmp_path):
    """Crash and restart_agent exits return non-zero so launchd/systemd relaunches."""
    for code in (1, 42):
        child = FakePopen(code=code)
        _patch_popen(monkeypatch, child)
        assert (
            service_supervisor.run_service_supervisor(
                agent_command=["/fake/agent"],
                clean_marker_path=tmp_path / "marker",
            )
            == 1
        )


def test_unpaired_exit_clears_identity_and_exits_cleanly(monkeypatch, tmp_path):
    """A remote unpair removes known identity files and does not restart."""
    home = tmp_path / "home"
    config_path = home / ".homepot" / "agent" / "agent-config.json"
    files = [
        config_path,
        config_path.with_name("ipc-token"),
        home / ".homepot" / "credentials",
        home / ".homepot" / "identity",
        home / ".homepot" / ".agent_command_journal.json",
        home / ".homepot" / ".agent_restart_count",
    ]
    for file_path in files:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text("x", encoding="utf-8")

    identity_dir = tmp_path / "var-lib-homepot"
    identity_dir.mkdir()
    machine_files = [
        identity_dir / "identity",
        identity_dir / ".agent_command_journal.json",
        identity_dir / ".agent_restart_count",
    ]
    for file_path in machine_files:
        file_path.write_text("x", encoding="utf-8")
    monkeypatch.setattr(service_supervisor, "_POSIX_IDENTITY_DIR", identity_dir)
    plist_path = tmp_path / "com.homepot.agent.service.plist"
    plist_path.write_text("<plist/>", encoding="utf-8")
    monkeypatch.setattr(service_supervisor, "_MACOS_LAUNCH_DAEMON_PLIST", plist_path)
    unit_path = tmp_path / "com.homepot.agent.service"
    wants_path = tmp_path / "multi-user.target.wants" / "com.homepot.agent.service"
    wants_path.parent.mkdir(parents=True)
    unit_path.write_text("[Service]\n", encoding="utf-8")
    wants_path.write_text("link", encoding="utf-8")
    agent_bin_dir = tmp_path / "agent-bin"
    agent_bin_dir.mkdir()
    (agent_bin_dir / "homepot-agent").write_text("bin", encoding="utf-8")
    monkeypatch.setattr(service_supervisor, "_LINUX_SYSTEMD_UNIT", unit_path)
    monkeypatch.setattr(service_supervisor, "_LINUX_SYSTEMD_WANTS_LINK", wants_path)
    monkeypatch.setattr(service_supervisor, "_LINUX_AGENT_BIN_DIR", agent_bin_dir)

    child = FakePopen(code=43)
    _patch_popen(monkeypatch, child)

    assert (
        service_supervisor.run_service_supervisor(
            agent_command=["/fake/agent"],
            config_path=config_path,
            clean_marker_path=tmp_path / "marker",
        )
        == 0
    )
    for file_path in files + machine_files:
        assert not file_path.exists()
    assert not plist_path.exists()
    assert not unit_path.exists()
    assert not wants_path.exists()
    assert not agent_bin_dir.exists()


def test_missing_config_exits_cleanly_without_spawning(monkeypatch, tmp_path):
    """A missing config waits for the app instead of crash-looping the service."""

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("supervisor should not spawn without a config")

    monkeypatch.setattr(service_supervisor.subprocess, "Popen", fail_if_called)

    assert (
        service_supervisor.run_service_supervisor(
            agent_command=["/fake/agent"],
            config_path=tmp_path / "missing" / "agent-config.json",
            clean_marker_path=tmp_path / "marker",
        )
        == 0
    )


def test_stop_event_marks_clean_shutdown_and_terminates_child(monkeypatch, tmp_path):
    """A POSIX service stop terminates the child gracefully with a clean marker."""
    child = FakePopen(code=None)
    _patch_popen(monkeypatch, child)
    marker = tmp_path / "clean-shutdown.marker"
    stop_event = threading.Event()
    stop_event.set()

    assert (
        service_supervisor.run_service_supervisor(
            agent_command=["/fake/agent"],
            clean_marker_path=marker,
            stop_event=stop_event,
        )
        == 0
    )
    assert marker.exists()
    assert child.terminated == 1


def test_wake_event_forwards_sigusr1_to_child(monkeypatch, tmp_path):
    """A supervisor wake forwards SIGUSR1 to the real agent child."""
    import signal

    sigusr1 = getattr(signal, "SIGUSR1", None)
    if sigusr1 is None:
        pytest.skip("SIGUSR1 is not available on this platform")
    child = FakePopen(code=None)
    _patch_popen(monkeypatch, child)
    wake_event = threading.Event()
    stop_event = threading.Event()
    wake_event.set()
    stop_event.set()

    assert (
        service_supervisor.run_service_supervisor(
            agent_command=["/fake/agent"],
            clean_marker_path=tmp_path / "marker",
            stop_event=stop_event,
            wake_event=wake_event,
        )
        == 0
    )
    assert child.signals == [sigusr1]
    assert child.terminated == 1


def test_signal_handlers_register_wake_signal():
    """SIGUSR1 is installed to drive the wake event and then restored."""
    import signal

    sigusr1 = getattr(signal, "SIGUSR1", None)
    if sigusr1 is None:
        pytest.skip("SIGUSR1 is not available on this platform")
    stop_event = threading.Event()
    wake_event = threading.Event()
    previous = service_supervisor._install_stop_handlers(stop_event, wake_event)
    try:
        handler = signal.getsignal(sigusr1)
        assert callable(handler)
        handler(sigusr1, None)
        assert wake_event.is_set() is True
        assert stop_event.is_set() is False
    finally:
        service_supervisor._restore_stop_handlers(previous)


def test_wake_signal_forward_failure_is_logged(monkeypatch, tmp_path):
    """A failed SIGUSR1 forward does not crash the supervisor loop."""
    import signal

    sigusr1 = getattr(signal, "SIGUSR1", None)
    if sigusr1 is None:
        pytest.skip("SIGUSR1 is not available on this platform")
    child = FakePopen(code=None)

    def fail_send(_sig):
        raise OSError("gone")

    child.send_signal = fail_send  # type: ignore[method-assign]
    _patch_popen(monkeypatch, child)
    wake_event = threading.Event()
    stop_event = threading.Event()
    wake_event.set()
    stop_event.set()

    assert (
        service_supervisor.run_service_supervisor(
            agent_command=["/fake/agent"],
            clean_marker_path=tmp_path / "marker",
            stop_event=stop_event,
            wake_event=wake_event,
        )
        == 0
    )
    assert child.terminated == 1


def test_missing_heartbeat_restarts_hung_agent(monkeypatch, tmp_path):
    """An agent that stops emitting heartbeats is terminated for restart."""
    child = FakePopen(code=None, stdout=f"{service_supervisor._HEARTBEAT_MARKER}\n")
    _patch_popen(monkeypatch, child)

    assert (
        service_supervisor.run_service_supervisor(
            agent_command=["/fake/agent"],
            clean_marker_path=tmp_path / "marker",
            heartbeat_timeout=0.05,
        )
        == 1
    )
    assert child.terminated == 1


def test_spawn_failure_returns_nonzero(monkeypatch, tmp_path):
    """A missing/unexecutable agent binary is reported to the service manager."""

    def broken_popen(*_args, **_kwargs):
        raise OSError("no such binary")

    monkeypatch.setattr(service_supervisor.subprocess, "Popen", broken_popen)

    assert (
        service_supervisor.run_service_supervisor(
            agent_command=["/missing"],
            clean_marker_path=tmp_path / "marker",
        )
        == 1
    )


def test_identity_cleanup_ignores_unlink_errors(monkeypatch, tmp_path):
    """Cleanup failures are logged, not raised."""
    identity_dir = tmp_path / "missing-dir"
    monkeypatch.setattr(service_supervisor, "_POSIX_IDENTITY_DIR", identity_dir)
    target = tmp_path / "unremovable"
    target.mkdir()

    def fail_unlink(self, missing_ok=False):
        raise OSError("busy")

    monkeypatch.setattr(Path, "unlink", fail_unlink)
    service_supervisor._clear_identity_files(target)
    monkeypatch.undo()


@pytest.mark.parametrize("frozen", [False, True])
def test_agent_command_uses_frozen_binary_or_module(monkeypatch, frozen):
    """The default child command matches frozen and source layouts."""
    monkeypatch.setattr(service_supervisor.sys, "executable", "/fake/homepot-agent")
    monkeypatch.setattr(service_supervisor.sys, "frozen", frozen, raising=False)
    command = service_supervisor._agent_command(None)
    if frozen:
        assert command == ["/fake/homepot-agent"]
    else:
        assert command == [
            "/fake/homepot-agent",
            "-u",
            "-m",
            "homepot.agent.real_device_agent",
        ]
