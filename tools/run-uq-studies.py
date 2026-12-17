#!/usr/bin/env python3
r"""Run all UQ studies sequentially.

Catching errors so one failure does not interrupt the pipeline.

This is the UQ counterpart of ``tools/ai-soak-test.py``. Where that script
drives the AI delegation loop, this one drives the UQ study pipeline:

1. For each study, set up the environment (HOMEPOT_PATH, EASYVVUQ_DIR).
2. Run the study script as a subprocess.
3. Capture stdout/stderr and exit code.
4. Report pass/fail for each study.
5. Continue to the next study even if one fails.

Usage
-----
Run all studies:
    python tools/run-uq-studies.py

Run specific studies:
    python tools/run-uq-studies.py --studies 1 2 5

Run on the server (SSH):
    python tools/run-uq-studies.py --remote demouser

Dry run (list studies without executing):
    python tools/run-uq-studies.py --list

Options
-------
--studies N [N ...]   Study numbers to run (default: all)
--easyvvuq-dir DIR    Path to EasyVVUQ installation (default: auto-detect)
--homepot-path DIR    Path to homepot-client root (default: auto-detect)
--timeout SECONDS     Per-study timeout (default: 600; Study 9 always gets
                      at least 7200)
--output PATH         Write JSON results to this file
--list                List available studies and exit
--remote HOST         Run on a remote host via SSH
"""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import subprocess  # noqa: S404
import sys
import time
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# Study registry
# ---------------------------------------------------------------------------

STUDIES: Dict[int, Dict[str, str]] = {
    1: {
        "name": "Anomaly Detector Sensitivity",
        "script": "uq/study1_anomaly/run_anomaly_uq.py",
        "doc": "docs/uq/study1-anomaly.md",
    },
    2: {
        "name": "Simulator Scenario Validation",
        "script": "uq/study2_simulator/run_simulator_uq.py",
        "doc": "docs/uq/study2-simulator.md",
    },
    3: {
        "name": "Push Notification Reliability",
        "script": "uq/study3_push/run_push_uq.py",
        "doc": "docs/uq/study3-push.md",
    },
    4: {
        "name": "Extended Anomaly Detector Sensitivity",
        "script": "uq/study4_extended/run_extended_uq.py",
        "doc": "docs/uq/study4-extended.md",
    },
    5: {
        "name": "Validation Gate B Sensitivity",
        "script": "uq/study5_gates/run_gates_uq.py",
        "doc": "docs/uq/study5-gates.md",
    },
    6: {
        "name": "Failure Predictor Sensitivity",
        "script": "uq/study6_failure_predictor/run_failure_predictor_uq.py",
        "doc": "docs/uq/study6-failure-predictor.md",
    },
    7: {
        "name": "Context Budget Sensitivity",
        "script": "uq/study7_context_budget/run_context_budget_uq.py",
        "doc": "docs/uq/study7-context-budget.md",
    },
    8: {
        "name": "Real LLM Sensitivity",
        "script": "uq/study8_llm_sensitivity/run_llm_sensitivity_uq.py",
        "doc": "docs/uq/study8-llm-sensitivity.md",
    },
    9: {
        "name": "Security Posture Sensitivity",
        "script": "uq/study9_security_posture/run_security_uq.py",
        "doc": "docs/uq/study9-security-posture.md",
    },
}

#: Studies that need longer than the default ``--timeout``. Study 9 runs
#: 38 400 samples (about 30-90 min depending on the machine).
STUDY_MIN_TIMEOUT: Dict[int, int] = {9: 7200}


def find_homepot_root() -> Path:
    """Find the homepot-client root directory."""
    # Try relative to this script
    script_dir = Path(__file__).resolve().parent
    candidate = script_dir.parent
    if (candidate / "uq").is_dir() and (candidate / "ai").is_dir():
        return candidate
    # Try current working directory
    cwd = Path.cwd()
    if (cwd / "uq").is_dir() and (cwd / "ai").is_dir():
        return cwd
    raise RuntimeError("Cannot find homepot-client root (need uq/ and ai/ directories)")


def find_easyvvuq_dir(homepot_root: Path) -> Optional[Path]:
    """Find EasyVVUQ installation directory."""
    # Check common locations
    candidates = [
        homepot_root.parent / "EasyVVUQ",
        Path("/home/demouser/easyvvuq"),
        Path("/opt/easyvvuq"),
        Path(os.environ.get("EASYVVUQ_DIR", "")),
    ]
    for c in candidates:
        if c and c.is_dir() and (c / "easyvvuq").is_dir():
            return c
    # Check if easyvvuq is importable
    try:
        import easyvvuq

        return Path(easyvvuq.__file__).resolve().parent.parent
    except ImportError:
        pass
    return None


def list_studies() -> None:
    """Print available studies."""
    print("Available UQ studies:")
    print(f"{'#':>3}  {'Name':<40}  {'Script'}")
    print("-" * 90)
    for num in sorted(STUDIES):
        info = STUDIES[num]
        print(f"{num:>3}  {info['name']:<40}  {info['script']}")


def run_study_local(
    study_num: int,
    homepot_root: Path,
    easyvvuq_dir: Optional[Path],
    timeout: int,
) -> Dict[str, Any]:
    """Run a single study locally and return results."""
    if study_num not in STUDIES:
        return {
            "study": study_num,
            "name": f"Study {study_num}",
            "status": "SKIP",
            "error": f"Unknown study: {study_num}",
            "duration_s": 0,
            "stdout": "",
            "stderr": "",
        }
    info = STUDIES[study_num]
    script_path = homepot_root / info["script"]

    if not script_path.exists():
        return {
            "study": study_num,
            "name": info["name"],
            "status": "SKIP",
            "error": f"Script not found: {script_path}",
            "duration_s": 0,
            "stdout": "",
            "stderr": "",
        }

    env = os.environ.copy()
    env["HOMEPOT_PATH"] = str(homepot_root)
    if easyvvuq_dir:
        env["EASYVVUQ_DIR"] = str(easyvvuq_dir)
        # Add EasyVVUQ to PYTHONPATH if not already installed
        pythonpath = env.get("PYTHONPATH", "")
        if str(easyvvuq_dir) not in pythonpath:
            env["PYTHONPATH"] = (
                f"{easyvvuq_dir}:{pythonpath}" if pythonpath else str(easyvvuq_dir)
            )

    # Find Python executable — prefer EasyVVUQ venv (has chaospy, easyvvuq)
    python_exe = None
    if easyvvuq_dir:
        ev_python = easyvvuq_dir / ".venv" / "bin" / "python"
        if ev_python.exists():
            python_exe = ev_python
    if python_exe is None:
        python_exe = homepot_root / ".venv" / "bin" / "python"
    if not python_exe.exists():
        python_exe = Path(sys.executable)

    cmd = [str(python_exe), str(script_path)]
    start = time.monotonic()

    try:
        result = subprocess.run(  # noqa: S603
            cmd,
            cwd=str(homepot_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        duration = round(time.monotonic() - start, 1)
        status = "PASS" if result.returncode == 0 else "FAIL"
        return {
            "study": study_num,
            "name": info["name"],
            "status": status,
            "returncode": result.returncode,
            "duration_s": duration,
            "stdout": result.stdout[-2000:] if result.stdout else "",
            "stderr": result.stderr[-2000:] if result.stderr else "",
        }
    except subprocess.TimeoutExpired:
        duration = round(time.monotonic() - start, 1)
        return {
            "study": study_num,
            "name": info["name"],
            "status": "TIMEOUT",
            "error": f"Timed out after {timeout}s",
            "duration_s": duration,
            "stdout": "",
            "stderr": "",
        }
    except Exception as exc:
        duration = round(time.monotonic() - start, 1)
        return {
            "study": study_num,
            "name": info["name"],
            "status": "ERROR",
            "error": str(exc),
            "duration_s": duration,
            "stdout": "",
            "stderr": "",
        }


def run_study_remote(
    study_num: int,
    host: str,
    easyvvuq_dir: Optional[str],
    timeout: int,
) -> Dict[str, Any]:
    """Run a single study on a remote host via SSH."""
    info = STUDIES[study_num]
    script = info["script"]
    homepot_path = "/var/www/homepot.cabera.com"

    env_parts = [f"HOMEPOT_PATH={homepot_path}"]
    if easyvvuq_dir:
        env_parts.append(f"EASYVVUQ_DIR={easyvvuq_dir}")
        env_parts.append(f"PYTHONPATH={easyvvuq_dir}")

    # Forward study-specific env vars (N_MC overrides, LLM provider) so a
    # remote run honours the same overrides as a local one.
    for key, value in os.environ.items():
        if key.startswith("STUDY"):
            env_parts.append(f"{key}={shlex.quote(value)}")

    env_str = " ".join(env_parts)
    python_exe = (
        f"{easyvvuq_dir}/.venv/bin/python" if easyvvuq_dir else ".venv/bin/python"
    )
    cmd = f"cd {homepot_path} && {env_str} {python_exe} {script}"

    start = time.monotonic()
    try:
        result = subprocess.run(  # noqa: S603
            ["/usr/bin/ssh", host, cmd],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        duration = round(time.monotonic() - start, 1)
        status = "PASS" if result.returncode == 0 else "FAIL"
        return {
            "study": study_num,
            "name": info["name"],
            "status": status,
            "returncode": result.returncode,
            "duration_s": duration,
            "stdout": result.stdout[-2000:] if result.stdout else "",
            "stderr": result.stderr[-2000:] if result.stderr else "",
        }
    except subprocess.TimeoutExpired:
        duration = round(time.monotonic() - start, 1)
        return {
            "study": study_num,
            "name": info["name"],
            "status": "TIMEOUT",
            "error": f"Timed out after {timeout}s",
            "duration_s": duration,
            "stdout": "",
            "stderr": "",
        }
    except Exception as exc:
        duration = round(time.monotonic() - start, 1)
        return {
            "study": study_num,
            "name": info["name"],
            "status": "ERROR",
            "error": str(exc),
            "duration_s": duration,
            "stdout": "",
            "stderr": "",
        }


def print_result(result: Dict[str, Any]) -> None:
    """Print a single study result."""
    status = result["status"]
    icon = {
        "PASS": "OK",
        "FAIL": "FAIL",
        "TIMEOUT": "TIMEOUT",
        "ERROR": "ERROR",
        "SKIP": "SKIP",
    }[status]
    print(f"\n{'=' * 70}")
    print(f"  Study {result['study']}: {result['name']}")
    print(f"  Status: {icon}  ({result['duration_s']}s)")
    print(f"{'=' * 70}")
    if result.get("error"):
        print(f"  Error: {result['error']}")
    if result.get("stderr"):
        # Show last few lines of stderr
        lines = result["stderr"].strip().split("\n")
        for line in lines[-5:]:
            print(f"  | {line}")
    if result.get("stdout"):
        # Show Sobol indices if present
        for line in result["stdout"].split("\n"):
            if "Sobol" in line or "sobol" in line.lower() or "FIRST-ORDER" in line:
                print(f"  >> {line}")


def main() -> int:
    """Run UQ studies sequentially and report results."""
    parser = argparse.ArgumentParser(description="Run UQ studies sequentially")
    parser.add_argument(
        "--studies",
        nargs="+",
        type=int,
        default=None,
        help="Study numbers to run (default: all)",
    )
    parser.add_argument(
        "--easyvvuq-dir",
        type=str,
        default=None,
        help="Path to EasyVVUQ installation",
    )
    parser.add_argument(
        "--homepot-path",
        type=str,
        default=None,
        help="Path to homepot-client root",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=600,
        help="Per-study timeout in seconds (default: 600)",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="Write JSON results to this file",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List available studies and exit",
    )
    parser.add_argument(
        "--remote",
        type=str,
        default=None,
        help="Run on a remote host via SSH",
    )
    args = parser.parse_args()

    if args.list:
        list_studies()
        return 0

    homepot_root = Path(args.homepot_path) if args.homepot_path else find_homepot_root()
    easyvvuq_dir = Path(args.easyvvuq_dir) if args.easyvvuq_dir else None

    if easyvvuq_dir is None and args.remote is None:
        easyvvuq_dir = find_easyvvuq_dir(homepot_root)

    studies_to_run = args.studies if args.studies else sorted(STUDIES.keys())
    # Validate
    for s in studies_to_run:
        if s not in STUDIES:
            print(f"Unknown study: {s}")
            return 1

    print(f"Running {len(studies_to_run)} UQ studies sequentially")
    print(f"Homepot root: {homepot_root}")
    if easyvvuq_dir:
        print(f"EasyVVUQ dir: {easyvvuq_dir}")
    if args.remote:
        print(f"Remote host: {args.remote}")
    print()

    results: List[Dict[str, Any]] = []
    for study_num in studies_to_run:
        info = STUDIES[study_num]
        timeout = max(args.timeout, STUDY_MIN_TIMEOUT.get(study_num, 0))
        print(f"\n>>> Starting Study {study_num}: {info['name']}...")

        if args.remote:
            result = run_study_remote(
                study_num,
                args.remote,
                str(easyvvuq_dir) if easyvvuq_dir else None,
                timeout,
            )
        else:
            result = run_study_local(study_num, homepot_root, easyvvuq_dir, timeout)

        results.append(result)
        print_result(result)

    # Summary
    print("\n" + "=" * 70)
    print("SUMMARY")
    print("=" * 70)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    errored = sum(1 for r in results if r["status"] in ("ERROR", "TIMEOUT"))
    skipped = sum(1 for r in results if r["status"] == "SKIP")
    print(f"  Passed:  {passed}")
    print(f"  Failed:  {failed}")
    print(f"  Errors:  {errored}")
    print(f"  Skipped: {skipped}")
    print(f"  Total:   {len(results)}")
    for r in results:
        print(
            f"    Study {r['study']}: {r['status']} ({r['duration_s']}s) — {r['name']}"
        )

    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w") as f:
            json.dump(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "results": results,
                    "summary": {
                        "passed": passed,
                        "failed": failed,
                        "errored": errored,
                        "skipped": skipped,
                        "total": len(results),
                    },
                },
                f,
                indent=2,
            )
        print(f"\nResults written to {args.output}")

    return 0 if (failed == 0 and errored == 0) else 1


if __name__ == "__main__":
    sys.exit(main())
