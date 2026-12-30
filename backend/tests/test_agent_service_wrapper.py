"""Guards for the frozen Windows service entry point.

``backend/utils/homepot_agent_service_frozen.py`` cannot be imported on
non-Windows runners (it requires ``win32serviceutil``/``servicemanager`` at
import time), and the SCM start path can only be exercised on a real Windows
device. These tests therefore pin the *source* contracts that the device test
depends on, so a regression fails a cheap CI run instead of only showing up as
"the service never starts".
"""

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
SERVICE_WRAPPER = ROOT / "backend" / "utils" / "homepot_agent_service_frozen.py"
ELECTRON_DIR = ROOT / "user_app" / "electron"
APP_SERVICE = ELECTRON_DIR / "agentService.ts"
APP_IPC = ELECTRON_DIR / "ipcHandlers.ts"


def _wrapper_source() -> str:
    return SERVICE_WRAPPER.read_text(encoding="utf-8")


def _electron_source() -> str:
    return "\n".join(
        path.read_text(encoding="utf-8") for path in sorted(ELECTRON_DIR.glob("*.ts"))
    )


def test_scm_controlled_start_hosts_the_dispatcher():
    """With no arguments the SCM started us: host the service, do not print usage.

    ``win32serviceutil.HandleCommandLine`` only prints usage when it receives no
    command, so the no-argument path must call the dispatcher explicitly or the
    service exits immediately and never runs the agent at boot.
    """
    source = _wrapper_source()
    main_body = source[source.index("def main()") :]

    assert "servicemanager.Initialize()" in main_body
    assert "servicemanager.PrepareToHostSingle(HomepotAgentService)" in main_body
    assert "servicemanager.StartServiceCtrlDispatcher()" in main_body
    assert "win32serviceutil.HandleCommandLine(HomepotAgentService)" in main_body
    # The dispatcher must be reached before any management command handling.
    assert main_body.rindex("StartServiceCtrlDispatcher") < main_body.rindex(
        "HandleCommandLine"
    )


def test_no_argument_path_does_not_short_circuit(tmp_path: Path):
    """The old "print the docstring and return" guard must stay gone."""
    source = _wrapper_source()
    main_body = source[source.index("def main()") :]
    assert not re.search(r"len\(sys\.argv\)\s*==\s*1:\s*\n\s*print\(", main_body)


def test_service_name_matches_the_user_app():
    """The service name is a cross-process contract between SCM and the app."""
    source = _wrapper_source()
    match = re.search(r'_svc_name_\s*=\s*"([^"]+)"', source)
    assert match, "service name not found in the frozen wrapper"

    app_source = _electron_source()
    app_match = re.search(r"const AGENT_SERVICE_NAME = '([^']+)'", app_source)
    assert app_match, "AGENT_SERVICE_NAME not found in user_app/electron/"

    assert match.group(1) == app_match.group(1)


def test_unpair_removes_the_machine_wide_identity():
    """A remote unpair must clear the identity the service itself created use of.

    Under the service the app is not the supervisor, so nothing else removes the
    machine-wide credentials after the agent exits with the unpair code.
    """
    source = _wrapper_source()
    assert "def _clear_identity_files" in source
    assert '"agent", "agent-config.json"' in source
    assert '"agent", "ipc-token"' in source
    # Only the known files are removed, never a directory tree.
    assert "_clear_identity_files()" in source
    assert "shutil.rmtree" not in source
    assert "rmtree" not in source


def test_missing_agent_config_exits_cleanly_without_spawning():
    """A missing machine config waits for the app instead of using defaults."""
    source = _wrapper_source()
    assert "def _agent_config_available" in source
    run_body = source[source.index("def _run_agent") :]
    assert run_body.index("_agent_config_available()") < run_body.index(
        "subprocess.Popen"
    )
    assert "agent config missing; waiting for the app" in source


def test_unpair_removes_service_registration_and_config():
    """Remote unpair must not leave an auto-start service for a dead device."""
    source = _wrapper_source()
    assert "def _remove_service_registration" in source
    assert '"sc.exe", "delete", "HomepotAgent"' in source
    assert "_SERVICE_CONFIG_PATH.unlink" in source
    unpair_body = source[
        source.index("if code == _UNPAIRED_EXIT_CODE:") : source.index("if code == 0:")
    ]
    assert "_remove_service_registration()" in unpair_body
    assert unpair_body.index("_clear_identity_files()") < unpair_body.index(
        "_remove_service_registration()"
    )


def test_manage_revoke_service_removal_is_not_treated_as_remote_unpair():
    """Revoking Manage stops the service intentionally and keeps enrolment.

    ``removeAgentService`` is called while toggling Manage off. The IPC poller
    must not treat that expected stop as a remote unpair (which would clear
    credentials and route the UI to setup), and the app must fall back to the
    unprivileged child-process agent so Monitor-only access continues.
    """
    source = APP_SERVICE.read_text(encoding="utf-8")
    remove_body = source[
        source.index("async function removeAgentService") : source.index(
            "async function handleServiceStopped"
        )
    ]
    assert "serviceStopExpected = true" in remove_body
    assert "stopServiceCommandExecutor()" in remove_body

    poll_body = source[
        source.index("function handleServiceIpcFailure") : source.index(
            "async function fetchPendingServiceCommands"
        )
    ]
    assert "serviceStopExpected" in poll_body
    assert "serviceUpdateInProgress" in poll_body

    ipc_source = APP_IPC.read_text(encoding="utf-8")
    deprovision_idx = ipc_source.index("ipcMain.handle('elevation:deprovision'")
    deprovision_body = ipc_source[
        deprovision_idx : ipc_source.index("})", deprovision_idx) + 2
    ]
    assert "startAgentProcess()" in deprovision_body


def test_report_status_does_not_use_missing_win32service_constant():
    """``win32service`` has no ``NO_ERROR`` attribute.

    pywin32 does not define it, so passing it raises ``AttributeError``
    inside ``SvcDoRun`` and the service exits with
    ``SERVICE_SPECIFIC_ERROR`` before it ever spawns the agent. Use the
    literal ``0`` for the Win32 exit code on success.
    """
    for relative in (
        "backend/utils/homepot_agent_service.py",
        "backend/utils/homepot_agent_service_frozen.py",
    ):
        source = (ROOT / relative).read_text(encoding="utf-8")
        assert (
            "win32service.NO_ERROR" not in source
        ), f"{relative} still references the undefined win32service.NO_ERROR"


def test_report_status_calls_reportservicestatus_with_state_only():
    """``ServiceFramework.ReportServiceStatus`` takes the state as its first argument.

    Passing the service type / controls mask positionally made the SCM reject
    the status report with ERROR_INVALID_DATA (13) and the service never
    started.
    """
    for relative in (
        "backend/utils/homepot_agent_service.py",
        "backend/utils/homepot_agent_service_frozen.py",
    ):
        source = (ROOT / relative).read_text(encoding="utf-8")
        report_idx = source.index("def _report_status")
        method = source[report_idx : source.index("def ", report_idx + 1)]
        assert (
            "self.ReportServiceStatus(state)" in method
        ), f"{relative}: _report_status must call ReportServiceStatus(state) only"
        assert "SERVICE_WIN32_OWN_PROCESS,\n            state," not in method.replace(
            " ", ""
        ), f"{relative}: _report_status must not pass service type positionally"


def test_service_sets_accepted_controls_via_class_attribute():
    """Controls accepted must be declared on ``_svc_accepted_controls_``.

    They must not be passed positionally to ReportServiceStatus.
    """
    for relative in (
        "backend/utils/homepot_agent_service.py",
        "backend/utils/homepot_agent_service_frozen.py",
    ):
        source = (ROOT / relative).read_text(encoding="utf-8")
        assert (
            "_svc_accepted_controls_ = (" in source
        ), f"{relative}: accepted controls must be a class attribute"


def test_service_marks_clean_shutdown_before_terminating_agent():
    """An intentional service stop must write the agent clean-shutdown marker.

    The wrapper terminates its child process without a catchable signal, so
    otherwise the next agent start misreports the stop as an unexpected exit.
    """
    source = _wrapper_source()
    assert "clean-shutdown.marker" in source
    assert "def _mark_clean_shutdown" in source
    signal_body = source[
        source.index("def _signal_shutdown") : source.index("def _report_status")
    ]
    assert "_mark_clean_shutdown()" in signal_body
    assert signal_body.index("_mark_clean_shutdown()") < signal_body.index(
        "proc.terminate()"
    )


def test_service_spawns_agent_with_heartbeat_enabled():
    """The service must spawn the agent with HOMEPOT_AGENT_HEARTBEAT set.

    Otherwise the hang-watcher has nothing to watch and could not distinguish
    a stuck agent from one that is still running.
    """
    source = _wrapper_source()
    assert "HOMEPOT_AGENT_HEARTBEAT" in source
    assert "stdout=subprocess.PIPE" in source or "stdout = subprocess.PIPE" in source


def test_service_has_hang_detection():
    """The service must kill a hung agent.

    It kills the agent so the SCM restarts it, mirroring the child-mode
    supervisor.
    """
    source = _wrapper_source()
    assert "_heartbeat_seen" in source
    assert "_HEARTBEAT_TIMEOUT_S" in source
    assert "_HEARTBEAT_GRACE_S" not in source
    assert "os._exit(1)" in source
