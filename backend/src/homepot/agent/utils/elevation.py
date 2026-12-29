"""OS elevation layer for the real device agent.

The agent never receives blanket sudo. Managed ("root_access") elevation is
scoped to a single root-owned helper, ``homepot-ctl``, which executes a fixed
allowlisted set of host operations as root (``restart``/``shutdown``) plus the
owner-authorized free-form ``exec`` op (a script read from stdin and run via
the shell). Everything else is refused.

Lifecycle
---------
* **Install** (one-time, needs an OS admin prompt): the User App runs the
  bundled installer as root via ``osascript`` (macOS), ``pkexec`` (Linux), or
  a UAC-elevated PowerShell command (Windows). It copies ``homepot-ctl`` into
  place and writes a NOPASSWD sudoers rule for the app user scoped **only**
  to that helper. On Windows, the helper is registered as a scheduled task
  that runs with SYSTEM privileges.
* **Provision/repair**: the agent re-runs ``sudo -n homepot-ctl
  ensure-allowlist`` (POSIX) or verifies the scheduled task exists (Windows)
  whenever the grant is present. This can only repair the allowlist file;
  re-creating a removed sudoers drop-in requires the one-time installer
  because no rule exists any more.
* **Retention on revoke**: revoking ``root_access`` updates backend consent
  only. The installed helper, sudoers drop-in and boot-time agent service stay
  in place so the device remains enrolled and connected, and the User App's
  locally remembered approval lets a later grant reuse the layer without a
  second OS admin prompt. The backend permission gate still refuses Manage
  commands while the grant is absent. ``deprovision_elevation()`` remains
  available for explicit teardown (for example an uninstall/cleanup path).

Consent model: the owner's ``root_access`` grant is the one authorization —
operators who reach this layer through the backend permission gate may run
power ops and free-form shell commands, and every command is audited. All paths
are redirected via ``HOMEPOT_ELEVATION_ROOT`` in tests so nothing touches
``/etc`` on developer machines.
"""

import json
import logging
import os
import platform
import subprocess  # noqa: S404 - fixed argv list, no shell
import time
from typing import Any, Dict, Optional
import uuid

from homepot.agent.utils.os_identity import is_android
from homepot.agent.utils.timeouts import agent_timeout

logger = logging.getLogger(__name__)

CTL_PATH_ENV = "HOMEPOT_CTL_PATH"
ELEVATION_ROOT_ENV = "HOMEPOT_ELEVATION_ROOT"

SUPPORTED_PLATFORMS = ("darwin", "linux", "windows")

# The only host operations the elevation helper may perform as root.
ALLOWED_OPS: tuple[str, ...] = ("restart", "shutdown", "exec")

# Helper op that carries free-form shell execution (script read from stdin).
EXEC_OP = "exec"

# Dispatch command types served by the free-form ``exec`` op.
FREE_FORM_COMMANDS = ("run_command", "run_script")

# Windows scheduled task name for the elevation helper.
WINDOWS_TASK_NAME = "HOMEPOT-Elevation"
# Windows service name for the boot-time device agent.
WINDOWS_SERVICE_NAME = "HomepotAgent"


def elevation_root() -> str:
    """Return the install root (redirectable for tests/packaging)."""
    env_root = os.environ.get(ELEVATION_ROOT_ENV)
    if env_root:
        return env_root
    if os.name == "nt":
        # On Windows, use ProgramData (typically C:\\ProgramData)
        program_data = os.environ.get("PROGRAMDATA", "C:\\ProgramData")
        return os.path.join(program_data, "Homepot")
    return "/usr/local/homepot"


def ctl_path() -> str:
    """Return the path to the ``homepot-ctl`` helper binary."""
    env_path = os.environ.get(CTL_PATH_ENV)
    if env_path:
        return env_path
    root = elevation_root()
    if os.name == "nt":
        return os.path.join(root, "homepot-ctl.ps1")
    return os.path.join(root, "homepot-ctl")


def dropin_path() -> str:
    """Return the path of the scoped sudoers drop-in file (POSIX) or task marker (Windows)."""
    root = os.environ.get(ELEVATION_ROOT_ENV)
    if os.name == "nt":
        if root:
            return os.path.join(root, "elevation_installed.marker")
        program_data = os.environ.get("PROGRAMDATA", "C:\\ProgramData")
        return os.path.join(program_data, "Homepot", "elevation_installed.marker")
    if root:
        return os.path.join(root, "sudoers.d", "homepot")
    return "/etc/sudoers.d/homepot"


def allowlist_path() -> str:
    """Return the path of the root-owned allowlist file."""
    root = os.environ.get(ELEVATION_ROOT_ENV)
    if os.name == "nt":
        if root:
            return os.path.join(root, "allowlist.json")
        program_data = os.environ.get("PROGRAMDATA", "C:\\ProgramData")
        return os.path.join(program_data, "Homepot", "allowlist.json")
    if root:
        return os.path.join(root, "allowlist.json")
    return "/etc/homepot/allowlist.json"


def is_elevation_supported() -> bool:
    """Whether this platform can host the scoped elevation layer."""
    if is_android():
        return False
    return platform.system().lower() in SUPPORTED_PLATFORMS


def is_elevation_installed() -> bool:
    """Whether ``homepot-ctl`` is present on disk."""
    return os.path.isfile(ctl_path())


def is_provisioned() -> bool:
    """Whether the scoped sudoers drop-in or scheduled task marker exists."""
    if os.name == "nt":
        # On Windows, check for the scheduled task or marker file
        try:
            result = subprocess.run(  # noqa: S603, S607
                ["schtasks", "/query", "/tn", WINDOWS_TASK_NAME],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
                check=False,
            )
            if result.returncode == 0:
                return True
        except (OSError, subprocess.TimeoutExpired):
            pass
        return os.path.isfile(dropin_path())
    return os.path.isfile(dropin_path())


def elevation_status() -> Dict[str, Any]:
    """Return the local elevation state as a status dict."""
    return {
        "supported": is_elevation_supported(),
        "installed": is_elevation_installed(),
        "provisioned": is_provisioned(),
        "ops": list(ALLOWED_OPS),
        "ctl_path": ctl_path(),
        "dropin_path": dropin_path(),
    }


def _run_ctl(argv: list[str]) -> Dict[str, Any]:
    """Run ``sudo -n homepot-ctl <...>`` (POSIX) or ``powershell <script>`` (Windows)."""
    if os.name == "nt":
        # On Windows, execute the PowerShell helper directly
        ctl = ctl_path()
        if not os.path.isfile(ctl):
            return {"ok": False, "error": f"Helper not found: {ctl}"}
        # Build PowerShell command: & 'C:\...\homepot-ctl.ps1' <args>
        ps_args = [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            ctl,
        ] + argv
        try:
            completed = subprocess.run(  # noqa: S603
                ps_args,
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_medium_seconds"),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"ok": False, "error": str(exc)}
        return {
            "ok": completed.returncode == 0,
            "exit_code": completed.returncode,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
        }
    # POSIX: use sudo
    cmd = ["sudo", "-n", ctl_path(), *argv]
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv list, no shell
            cmd,
            capture_output=True,
            text=True,
            timeout=agent_timeout("command_medium_seconds"),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": completed.returncode == 0,
        "exit_code": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
    }


def provision_elevation() -> Dict[str, Any]:
    """Repair the allowlist while a grant is present.

    Re-creating a missing sudoers drop-in is impossible without an admin
    prompt (there is no rule to go through ``sudo -n``), so when the drop-in
    is gone this returns ``reinstall_required`` for the User App to run the
    one-time installer. Returns ``{"provisioned": True}`` when the grant's OS
    state is in place.
    """
    if not is_elevation_supported():
        return {"provisioned": False, "reason": "os_unsupported"}
    if not is_elevation_installed():
        return {"provisioned": False, "reason": "not_installed"}
    if not is_provisioned():
        return {"provisioned": False, "reason": "reinstall_required"}
    if os.name == "nt":
        # On Windows, provision is a no-op if the task exists; just ensure
        # the allowlist file is in place.
        _ensure_windows_allowlist()
        return {"provisioned": True, "reason": None}
    outcome = _run_ctl(["ensure-allowlist"])
    return {
        "provisioned": bool(outcome["ok"]),
        "reason": (
            None
            if outcome["ok"]
            else f"ctl error: {outcome.get('stderr') or outcome.get('error')}"
        ),
    }


def _ensure_windows_allowlist() -> None:
    """Write the allowlist file on Windows."""
    allowlist = allowlist_path()
    os.makedirs(os.path.dirname(allowlist), exist_ok=True)
    with open(allowlist, "w") as f:
        f.write("op:restart\nop:shutdown\nop:exec\n")


def deprovision_elevation() -> bool:
    """Explicitly remove the scoped elevation (no admin prompt needed).

    Uses the existing NOPASSWD rule for ``homepot-ctl`` to remove the drop-in
    and allowlist. On Windows, removes the scheduled task and marker file.
    This is an explicit cleanup helper; normal Manage revocation keeps the
    elevation layer installed so a later grant needs no second OS prompt.
    Returns ``True`` when the OS no longer grants the helper (or never did).
    """
    if not is_elevation_supported():
        return True
    if not is_elevation_installed():
        return True
    if os.name == "nt":
        # On Windows, remove the scheduled task and marker file
        try:
            subprocess.run(  # noqa: S603, S607
                ["schtasks", "/delete", "/tn", WINDOWS_TASK_NAME, "/f"],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        # Remove marker and allowlist
        marker = dropin_path()
        allowlist = allowlist_path()
        for path in (marker, allowlist):
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except OSError:
                pass
        # Remove the boot-time agent service too: the Manage grant owns it, so
        # a remote revoke must not leave the SYSTEM service running (the app
        # detects the stop with the config still present and resumes the child
        # agent in Monitor-only mode).
        for argv in (
            ["sc.exe", "delete", WINDOWS_SERVICE_NAME],
            ["sc.exe", "stop", WINDOWS_SERVICE_NAME],
        ):
            try:
                subprocess.run(  # noqa: S603, S607 - fixed argv list, no shell
                    argv,
                    capture_output=True,
                    text=True,
                    timeout=agent_timeout("command_seconds"),
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                logger.warning("Service cleanup failed for %s: %s", argv, exc)
        return True
    outcome = _run_ctl(["deprovision"])
    if outcome["ok"] or not is_provisioned():
        return True
    logger.warning(
        "Deprovision failed: %s", outcome.get("stderr") or outcome.get("error")
    )
    return False


def sync_os_elevation(permissions: Optional[Dict[str, bool]]) -> None:
    """Reconcile the local OS elevation with the backend permission state.

    Best-effort and idempotent: while ``root_access`` is granted the allowlist
    is kept in place. When it is revoked the installed elevation layer and
    boot-time service are intentionally retained so the device stays connected
    and a later grant needs no second OS approval; the backend permission gate
    blocks Manage commands independently of the OS state. Failures shorten to a
    warning — reconcile must never crash the polling loop.
    """
    if is_android() or not is_elevation_supported():
        return
    granted = bool((permissions or {}).get("root_access", False))
    if not granted:
        return
    try:
        if not is_provisioned():
            logger.info(
                "Elevation not provisioned while root_access granted; app must run installer"
            )
            return
        if os.name == "nt" and is_windows_task_stale():
            # The task exists but runs an action from an older release, so
            # it never answers an elevation request. Only a fresh install
            # (re-running the installer) can repair it; the User App does
            # that automatically, so the owner is not asked to toggle.
            logger.warning(
                "Elevation task '%s' runs a stale action; the app must re-run "
                "the installer to repair it",
                WINDOWS_TASK_NAME,
            )
        if not os.path.isfile(allowlist_path()):
            provision_elevation()
    except Exception as exc:  # noqa: BLE001 - reconcile must never crash the loop
        logger.warning("Elevation reconcile failed: %s", exc)


def elevated_command_argv(command_type: str) -> Optional[list[str]]:
    """Return the argv used to elevate a fixed host operation.

    Returns ``None`` when elevation is not available on this platform, the
    helper is not installed, or the operation is not allowlisted.
    """
    if not is_elevation_supported():
        return None
    if command_type not in ALLOWED_OPS:
        return None
    if not is_elevation_installed():
        return None
    if os.name == "nt":
        # On Windows, execute the PowerShell helper directly (it runs via
        # the scheduled task or the elevated service context).
        return [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            ctl_path(),
            "run",
            command_type,
        ]
    return ["sudo", "-n", ctl_path(), "run", command_type]


def elevated_exec_argv() -> Optional[list[str]]:
    """Return the argv used to elevate a free-form shell command.

    Free-form ``run_command`` / ``run_script`` on macOS/Linux real devices run
    through the same scoped helper (``homepot-ctl run exec``); the command or
    script text is piped on stdin and the helper runs it via the shell as
    root. On Windows, the PowerShell helper reads from stdin and executes via
    PowerShell. Returns ``None`` when elevation is not available on this
    platform or the helper is not installed.
    """
    if not is_elevation_supported():
        return None
    if not is_elevation_installed():
        return None
    if os.name == "nt":
        return [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            ctl_path(),
            "run",
            EXEC_OP,
        ]
    return ["sudo", "-n", ctl_path(), "run", EXEC_OP]


def _elevation_request_path() -> str:
    return os.path.join(elevation_root(), "elevation-request.json")


def _elevation_result_path(request_id: str) -> str:
    return os.path.join(elevation_root(), f"elevation-result-{request_id}.json")


def _elevation_helper_error_path() -> str:
    return os.path.join(elevation_root(), "elevation_helper_error.txt")


def _read_helper_error() -> str:
    """Return the helper's last recorded error (empty when there is none)."""
    try:
        with open(_elevation_helper_error_path(), "r", encoding="utf-8-sig") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def _windows_task_arguments() -> Optional[str]:
    """Return the elevation task's raw ``Arguments`` string, or None.

    The Task Scheduler API (via PowerShell's ``Get-ScheduledTask``) is used
    because ``schtasks /fo LIST`` wraps long values at the console width. A
    wrapped "Task To Run" line can split the ``execute-request`` verb across
    two lines and make a perfectly working task look stale — which would then
    wrongly block ``update_program`` and friends. This is the same API the
    installer uses to verify the task it just registered, and it grants
    Authenticated Users read access to the task for exactly this check.

    Returns None when the task or its arguments cannot be read, so the caller
    can treat the state as unknown instead of guessing.
    """
    if os.name != "nt":
        return None
    script = (
        f"$t = Get-ScheduledTask -TaskName '{WINDOWS_TASK_NAME}' "
        "-ErrorAction Stop; "
        "($t.Actions | ForEach-Object { $_.Arguments }) -join ' '"
    )
    try:
        result = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=agent_timeout("powershell_seconds"),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    arguments = (result.stdout or "").strip()
    return arguments or None


def windows_task_state() -> Dict[str, Any]:
    """Return the Windows elevation task's registration state.

    ``registered`` is False when the task does not exist and ``action`` holds
    the task's arguments (best effort) for diagnostics.

    ``current`` is deliberately tri-state:

    * ``True`` — the task runs this release's ``execute-request`` verb.
    * ``False`` — the task positively runs a different (older) action, so it
      will never answer an elevation request and needs a fresh grant.
    * ``None`` — the task exists but its action could not be read. Callers must
      treat this as "unknown", not "stale": blocking a command that may well
      work is worse than attempting it and diagnosing a real timeout.

    A task left over from an older release still looks healthy to Task
    Scheduler but never produces a result, so it is worth recognising before a
    long timeout — but only when the action can actually be read.
    """
    state: Dict[str, Any] = {"registered": False, "action": "", "current": None}
    if os.name != "nt":
        return state
    try:
        result = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell
            ["schtasks", "/query", "/tn", WINDOWS_TASK_NAME, "/fo", "LIST"],
            capture_output=True,
            text=True,
            timeout=agent_timeout("command_seconds"),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return state
    if result.returncode != 0:
        return state
    state["registered"] = True

    arguments = _windows_task_arguments()
    if arguments is not None:
        state["action"] = arguments
        state["current"] = "execute-request" in arguments
        return state

    # The API was unreadable. Fall back to the plain-text listing, but only
    # trust a positive match: a wrap may have split the verb, so its absence is
    # reported as unknown (None) rather than stale (False).
    full_output = result.stdout or ""
    for line in full_output.splitlines():
        if "homepot-ctl" in line or "execute-request" in line:
            state["action"] = line.strip()
            break
    if "execute-request" in full_output:
        state["current"] = True
    return state


def is_windows_task_current() -> bool:
    """Whether the task positively runs the current ``execute-request`` verb."""
    return windows_task_state()["current"] is True


def is_windows_task_stale() -> bool:
    """Whether the task exists and positively runs an older action.

    Unknown/unreadable actions are not reported as stale, so a detection
    glitch never blocks a command that would otherwise work.
    """
    state = windows_task_state()
    return bool(state["registered"]) and state["current"] is False


def run_elevated(
    op: str, script: Optional[str] = None, timeout: int = 30
) -> Dict[str, Any]:
    """Run an elevated operation through the scoped helper and return its result.

    POSIX: ``sudo -n homepot-ctl run <op>`` (script piped on stdin, run as
    root). Windows: write a request file, trigger the SYSTEM scheduled task via
    ``schtasks /run``, and poll for the result file the helper writes back.

    Returns ``{"ok", "exit_code", "stdout", "stderr"}`` on completion, or
    ``{"ok": False, "error": ...}`` when the operation could not be run.
    """
    if not is_elevation_supported():
        return {"ok": False, "error": "elevation is not supported on this platform"}
    if not is_elevation_installed():
        return {"ok": False, "error": "elevation helper is not installed"}

    if os.name != "nt":
        argv = ["sudo", "-n", ctl_path(), "run", op]
        try:
            completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
                argv,
                input=script,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"ok": False, "error": str(exc)}
        return {
            "ok": completed.returncode == 0,
            "exit_code": completed.returncode,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
        }

    # Windows: the helper runs as SYSTEM only via the scheduled task. Write a
    # request the agent can author but only the SYSTEM task may execute, then
    # poll for the result the helper writes back.
    request_id = uuid.uuid4().hex
    request_path = _elevation_request_path()
    result_path = _elevation_result_path(request_id)

    try:
        if os.path.isfile(result_path):
            os.remove(result_path)
    except OSError:
        pass

    # A request left over from an earlier attempt would be executed by the
    # next scheduled task run, so drop it before writing the current one.
    try:
        if os.path.isfile(request_path):
            os.remove(request_path)
    except OSError:
        pass

    try:
        with open(request_path, "w", encoding="utf-8") as fh:
            json.dump({"request_id": request_id, "op": op, "script": script}, fh)
    except OSError as exc:
        return {"ok": False, "error": f"could not write elevation request: {exc}"}

    try:
        trigger = (
            subprocess.run(  # noqa: S603, S607 - fixed argv, no shell; schtasks on PATH
                ["schtasks", "/run", "/tn", WINDOWS_TASK_NAME],
                capture_output=True,
                text=True,
                timeout=agent_timeout("command_seconds"),
                check=False,
            )
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": f"could not trigger elevation task: {exc}"}

    if trigger.returncode != 0:
        detail = (trigger.stderr or trigger.stdout or "").strip()
        return {
            "ok": False,
            "error": (
                f"could not trigger elevation task '{WINDOWS_TASK_NAME}' "
                f"(schtasks exited {trigger.returncode}): {detail}"
            ),
        }

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if os.path.isfile(result_path):
            try:
                # utf-8-sig: Windows PowerShell writes UTF-8 with a BOM, which
                # is not valid JSON and would otherwise parse as garbage.
                with open(result_path, "r", encoding="utf-8-sig") as fh:
                    result = json.load(fh)
                os.remove(result_path)
            except (OSError, ValueError):
                result = {}
            return {
                "ok": result.get("exit_code", 1) == 0,
                "exit_code": result.get("exit_code", 1),
                "stdout": result.get("stdout", "") or "",
                "stderr": result.get("stderr", "") or "",
            }
        time.sleep(0.5)

    # Timed out. Report *why* rather than just "timed out": a pending request
    # means the scheduled task never ran the helper, while a consumed request
    # means the helper ran but died before writing a result.
    request_pending = os.path.isfile(request_path)
    details = [
        (
            "the request is still pending, so the scheduled task never ran the helper"
            if request_pending
            else "the request was consumed, so the helper ran but wrote no result"
        )
    ]
    task_state = windows_task_state()
    if task_state["registered"] and task_state["action"]:
        details.append(f"task action: {task_state['action']}")
    elif task_state["registered"]:
        details.append(
            f"task '{WINDOWS_TASK_NAME}' is registered but its action could "
            "not be read"
        )
    else:
        details.append(f"task '{WINDOWS_TASK_NAME}' is not registered")
    helper_error = _read_helper_error()
    if helper_error:
        details.append(f"helper error: {helper_error}")

    # Do not leave a pending request behind: the next scheduled task run would
    # execute it out of band.
    try:
        if request_pending:
            os.remove(request_path)
    except OSError:
        pass

    return {
        "ok": False,
        "error": (
            "elevation request timed out waiting for the helper ("
            + "; ".join(details)
            + ")"
        ),
    }


# Cache for the elevated posture query so the slow collectors that need it
# (BitLocker, thermal throttling) share a single elevated round-trip per cycle.
_POSTURE_CACHE_TTL_SECONDS = 300.0
_posture_cache: Optional[Dict[str, Any]] = None
_posture_cache_at: float = 0.0


def collect_posture() -> Optional[Dict[str, Any]]:
    """Run the fixed, read-only elevated posture query and return its parsed dict.

    The elevated helper runs a hardcoded, safe query for this op (it ignores any
    script in the request), so it does not go through the owner-granted
    free-form ``exec`` allowlist. The result is cached briefly so the several
    slow collectors that need elevation (BitLocker, thermal throttling) share a
    single elevated round-trip per security cycle. Returns ``None`` when
    elevation is unavailable, not installed, or the query fails, so callers can
    degrade the affected posture signal to ``unknown``.
    """
    global _posture_cache, _posture_cache_at  # noqa: PLW0603

    now = time.monotonic()
    if (
        _posture_cache is not None
        and now - _posture_cache_at < _POSTURE_CACHE_TTL_SECONDS
    ):
        return _posture_cache

    data: Optional[Dict[str, Any]] = None
    outcome = run_elevated("posture", timeout=30)
    if outcome.get("ok"):
        raw = outcome.get("stdout") or ""
        try:
            parsed = json.loads(raw.strip())
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            data = parsed

    _posture_cache = data
    _posture_cache_at = now
    return data


def parse_ctl_status(output: str) -> Dict[str, Any]:
    """Parse ``homepot-ctl status`` JSON output into a dict."""
    try:
        parsed = json.loads(output)
        if isinstance(parsed, dict):
            return parsed
    except (ValueError, TypeError):
        pass
    return {}
