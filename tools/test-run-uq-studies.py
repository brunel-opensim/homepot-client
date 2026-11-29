"""Tests for tools/run-uq-studies.py.

The tool is a hyphenated script, not an importable module, so it is loaded by
path. Everything here is hermetic: subprocess calls are mocked, so no real
studies are executed and no network access is needed.
"""

import importlib.util
from pathlib import Path
import sys
from typing import Any

import pytest

TOOL = Path(__file__).with_name("run-uq-studies.py")


@pytest.fixture(scope="module")
def runner():
    """Load the run-uq-studies script as a module."""
    spec = importlib.util.spec_from_file_location("run_uq_studies", TOOL)
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_uq_studies"] = module
    spec.loader.exec_module(module)
    return module


def test_studies_registry(runner):
    """STUDIES dict contains all 8 studies with required keys."""
    assert len(runner.STUDIES) == 8
    for num in range(1, 9):
        assert num in runner.STUDIES
        assert "name" in runner.STUDIES[num]
        assert "script" in runner.STUDIES[num]
        assert "doc" in runner.STUDIES[num]


def test_studies_scripts_exist(runner):
    """Every study script path exists on disk."""
    root = runner.find_homepot_root()
    for num, info in runner.STUDIES.items():
        script = root / info["script"]
        assert script.exists(), f"Study {num} script missing: {script}"


def test_find_homepot_root(runner):
    """find_homepot_root returns a valid directory."""
    root = runner.find_homepot_root()
    assert root.is_dir()
    assert (root / "uq").is_dir()
    assert (root / "ai").is_dir()


def test_list_studies(runner, capsys):
    """--list prints all studies."""
    # Simulate --list by calling list_studies directly
    runner.list_studies()
    captured = capsys.readouterr()
    assert "Study 1" in captured.out or "Anomaly" in captured.out
    assert "Study 8" in captured.out or "LLM" in captured.out


def test_run_study_local_missing_script(runner, tmp_path):
    """run_study_local returns SKIP when script is missing."""
    # Create a fake homepot root without the study script
    fake_root = tmp_path / "fake_homepot"
    fake_root.mkdir()
    (fake_root / "uq").mkdir()
    (fake_root / "ai").mkdir()

    result = runner.run_study_local(
        study_num=99,  # non-existent
        homepot_root=fake_root,
        easyvvuq_dir=None,
        timeout=10,
    )
    assert result["status"] == "SKIP"
    assert "Unknown study" in result["error"] or "not found" in result["error"].lower()


def test_run_study_local_subprocess_failure(runner, tmp_path, monkeypatch):
    """run_study_local captures subprocess failure."""
    fake_root = tmp_path / "fake_homepot"
    fake_root.mkdir()
    (fake_root / "uq").mkdir()
    (fake_root / "ai").mkdir()
    # Create a fake study script that exits with error
    study_dir = fake_root / "uq" / "study_test"
    study_dir.mkdir()
    script = study_dir / "run_test.py"
    script.write_text("import sys; sys.exit(1)\n")

    # Register a fake study
    original_studies = runner.STUDIES.copy()
    runner.STUDIES[99] = {
        "name": "Test Study",
        "script": "uq/study_test/run_test.py",
        "doc": "docs/test.md",
    }

    try:
        result = runner.run_study_local(
            study_num=99,
            homepot_root=fake_root,
            easyvvuq_dir=None,
            timeout=10,
        )
        assert result["status"] == "FAIL"
        assert result["returncode"] == 1
    finally:
        runner.STUDIES = original_studies


def test_run_study_local_subprocess_success(runner, tmp_path):
    """run_study_local captures subprocess success."""
    fake_root = tmp_path / "fake_homepot"
    fake_root.mkdir()
    (fake_root / "uq").mkdir()
    (fake_root / "ai").mkdir()
    study_dir = fake_root / "uq" / "study_test"
    study_dir.mkdir()
    script = study_dir / "run_test.py"
    script.write_text("print('hello')\n")

    original_studies = runner.STUDIES.copy()
    runner.STUDIES[99] = {
        "name": "Test Study",
        "script": "uq/study_test/run_test.py",
        "doc": "docs/test.md",
    }

    try:
        result = runner.run_study_local(
            study_num=99,
            homepot_root=fake_root,
            easyvvuq_dir=None,
            timeout=10,
        )
        assert result["status"] == "PASS"
        assert result["returncode"] == 0
        assert "hello" in result["stdout"]
    finally:
        runner.STUDIES = original_studies


def test_run_study_local_timeout(runner, tmp_path):
    """run_study_local handles timeout."""
    fake_root = tmp_path / "fake_homepot"
    fake_root.mkdir()
    (fake_root / "uq").mkdir()
    (fake_root / "ai").mkdir()
    study_dir = fake_root / "uq" / "study_test"
    study_dir.mkdir()
    script = study_dir / "run_test.py"
    script.write_text("import time; time.sleep(100)\n")

    original_studies = runner.STUDIES.copy()
    runner.STUDIES[99] = {
        "name": "Test Study",
        "script": "uq/study_test/run_test.py",
        "doc": "docs/test.md",
    }

    try:
        result = runner.run_study_local(
            study_num=99,
            homepot_root=fake_root,
            easyvvuq_dir=None,
            timeout=1,
        )
        assert result["status"] == "TIMEOUT"
    finally:
        runner.STUDIES = original_studies


def test_run_study_remote_success(runner, monkeypatch):
    """run_study_remote captures SSH success."""

    def fake_run(*args, **kwargs):
        class Result:
            returncode = 0
            stdout = "study completed"
            stderr = ""

        return Result()

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    result = runner.run_study_remote(
        study_num=6,
        host="testhost",
        easyvvuq_dir="/opt/easyvvuq",
        timeout=60,
    )
    assert result["status"] == "PASS"
    assert result["returncode"] == 0


def test_run_study_remote_failure(runner, monkeypatch):
    """run_study_remote captures SSH failure."""

    def fake_run(*args, **kwargs):
        class Result:
            returncode = 1
            stdout = ""
            stderr = "connection refused"

        return Result()

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    result = runner.run_study_remote(
        study_num=6,
        host="testhost",
        easyvvuq_dir="/opt/easyvvuq",
        timeout=60,
    )
    assert result["status"] == "FAIL"
    assert "connection refused" in result["stderr"]


def test_run_study_remote_timeout(runner, monkeypatch):
    """run_study_remote handles timeout."""

    def fake_run(*args, **kwargs):
        raise runner.subprocess.TimeoutExpired(cmd="ssh", timeout=60)

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    result = runner.run_study_remote(
        study_num=6,
        host="testhost",
        easyvvuq_dir="/opt/easyvvuq",
        timeout=60,
    )
    assert result["status"] == "TIMEOUT"


def test_print_result(runner, capsys):
    """print_result outputs study info."""
    result = {
        "study": 1,
        "name": "Test Study",
        "status": "PASS",
        "duration_s": 5.0,
        "stdout": "",
        "stderr": "",
    }
    runner.print_result(result)
    captured = capsys.readouterr()
    assert "Study 1" in captured.out
    assert "OK" in captured.out


def test_main_list(runner: Any, monkeypatch: Any, capsys: Any) -> None:
    """--list flag prints studies and exits 0."""
    monkeypatch.setattr("sys.argv", ["run-uq-studies.py", "--list"])
    rc = runner.main()
    assert rc == 0
    captured = capsys.readouterr()
    assert "Study 1" in captured.out or "Anomaly" in captured.out


def test_main_unknown_study(runner: Any, monkeypatch: Any) -> None:
    """Unknown study number returns 1."""
    monkeypatch.setattr("sys.argv", ["run-uq-studies.py", "--studies", "99"])
    rc = runner.main()
    assert rc == 1


def test_main_output_json(runner, tmp_path, monkeypatch):
    """--output writes JSON results."""
    fake_root = tmp_path / "fake_homepot"
    fake_root.mkdir()
    (fake_root / "uq").mkdir()
    (fake_root / "ai").mkdir()
    study_dir = fake_root / "uq" / "study_test"
    study_dir.mkdir()
    script = study_dir / "run_test.py"
    script.write_text("print('ok')\n")

    original_studies = runner.STUDIES.copy()
    runner.STUDIES[99] = {
        "name": "Test Study",
        "script": "uq/study_test/run_test.py",
        "doc": "docs/test.md",
    }

    output_file = tmp_path / "results.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "run-uq-studies.py",
            "--studies",
            "99",
            "--homepot-path",
            str(fake_root),
            "--output",
            str(output_file),
        ],
    )

    try:
        rc = runner.main()
        assert rc == 0
        assert output_file.exists()
        data = __import__("json").loads(output_file.read_text())
        assert data["summary"]["passed"] == 1
        assert data["summary"]["total"] == 1
    finally:
        runner.STUDIES = original_studies
