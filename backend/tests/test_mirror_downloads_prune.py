"""Retention of the installer backup sets written by ``mirror-downloads.sh``.

Every mirror renames the live directory to ``<target>.old.<timestamp>`` so the
previous release stays rollbackable. Nothing pruned those again, and at roughly
a gigabyte each they accumulated until the server filesystem was at 92% (25 GiB
of November sets plus the superseded ``downloads.old`` on 2026-12-12).

The script's ``--prune-backups`` mode exists so the retention rule can be
exercised without downloading a release; these tests drive that mode. They are
skipped on Windows, where the script is not used.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess  # noqa: S404 - runs the repo's own shell script
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "mirror-downloads.sh"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(
    os.name == "nt" or sys.platform == "win32" or BASH is None,
    reason="mirror-downloads.sh runs on the Linux server, not on Windows",
)

STAMPS = [
    "20260101T000000Z",
    "20260202T000000Z",
    "20260303T000000Z",
    "20260404T000000Z",
]


def _tree(tmp_path: Path) -> Path:
    """Create a live target and one ``.old.`` set per stamp, newest last."""
    target = tmp_path / "downloads"
    target.mkdir()
    (target / "latest.yml").write_text("version: 0.0.0\n", encoding="utf-8")
    for stamp in STAMPS:
        backup = tmp_path / f"downloads.old.{stamp}"
        backup.mkdir()
        (backup / "installer.exe").write_bytes(b"old")
    return target


def _prune(target: Path, keep: int | None = None) -> subprocess.CompletedProcess[str]:
    """Run the script in prune-only mode against ``target``."""
    env = dict(os.environ)
    env["TARGET_DIR"] = str(target)
    env.pop("KEEP_BACKUPS", None)
    if keep is not None:
        env["KEEP_BACKUPS"] = str(keep)
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        [str(BASH), str(SCRIPT), "--prune-backups"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _backups(tmp_path: Path) -> list[str]:
    return sorted(p.name for p in tmp_path.glob("downloads.old.*"))


def test_keeps_the_newest_sets_and_prunes_the_rest(tmp_path: Path):
    """`KEEP_BACKUPS` counts sets to keep; the rest go oldest first."""
    target = _tree(tmp_path)

    result = _prune(target, keep=2)

    assert result.returncode == 0, result.stderr
    assert _backups(tmp_path) == [
        f"downloads.old.{STAMPS[2]}",
        f"downloads.old.{STAMPS[3]}",
    ]
    # The live set is never a pruning candidate.
    assert (target / "latest.yml").is_file()


def test_default_keeps_two_sets(tmp_path: Path):
    """The default has to be safe when nobody sets the variable."""
    target = _tree(tmp_path)

    result = _prune(target)

    assert result.returncode == 0, result.stderr
    assert len(_backups(tmp_path)) == 2


def test_only_matching_sets_are_touched(tmp_path: Path):
    """A directory that merely looks similar must not be deleted."""
    target = _tree(tmp_path)
    (tmp_path / "downloads.keepme").mkdir()
    (tmp_path / "downloads2.old.20260101T000000Z").mkdir()

    result = _prune(target, keep=1)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "downloads.keepme").is_dir()
    assert (tmp_path / "downloads2.old.20260101T000000Z").is_dir()
    assert _backups(tmp_path) == [f"downloads.old.{STAMPS[3]}"]


def test_zero_removes_every_set_in_prune_mode(tmp_path: Path):
    """Explicit zero is the documented "clear the backlog" operation."""
    target = _tree(tmp_path)

    result = _prune(target, keep=0)

    assert result.returncode == 0, result.stderr
    assert _backups(tmp_path) == []
    assert (target / "latest.yml").is_file()


def test_non_integer_keep_fails_before_deleting_anything(tmp_path: Path):
    """A typo must fail fast, not after downloading a release."""
    target = _tree(tmp_path)

    result = _prune(target, keep="two")

    assert result.returncode != 0
    assert "KEEP_BACKUPS must be a non-negative integer" in result.stderr
    assert len(_backups(tmp_path)) == len(STAMPS)


def test_missing_target_is_an_error(tmp_path: Path):
    """The target is the anchor for the pattern; require it to exist."""
    target = tmp_path / "downloads"

    result = _prune(target)

    assert result.returncode != 0
    assert "target directory does not exist" in result.stderr
