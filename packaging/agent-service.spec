# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the frozen Windows service that hosts the device agent.

Builds ``homepot-agent-service.exe``, a self-contained pywin32 service that
spawns the frozen ``homepot-agent`` binary (see
``backend/utils/homepot_agent_service_frozen.py``). The Electron User App ships
it alongside ``homepot-agent`` (extraResources -> resources/bin) and registers it
via the elevated ``homepot-ctl.ps1`` install-agent-service op.

This binary imports only pywin32 + stdlib, so it stays small; the agent itself
remains the separate frozen ``homepot-agent`` binary.

pywin32 + PyInstaller is finicky and must be verified on Windows after building:
``homepot-agent-service.exe install`` must register the ``HomepotAgent`` service
and the binary must import ``win32serviceutil``/``servicemanager`` under the SCM.
"""

from pathlib import Path

block_cipher = None

SPEC_DIR = Path(SPECPATH).resolve()
REPO_ROOT = SPEC_DIR.parent
ENTRY = REPO_ROOT / "backend" / "utils" / "homepot_agent_service_frozen.py"

a = Analysis(
    [str(ENTRY)],
    pathex=[str(REPO_ROOT / "backend" / "src")],
    binaries=[],
    datas=[],
    hiddenimports=[
        "win32service",
        "win32serviceutil",
        "servicemanager",
        "win32event",
        "win32api",
        "win32timezone",
        "pywintypes",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "pytest",
        "sqlalchemy",
        "fastapi",
        "httpx",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="homepot-agent-service",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="homepot-agent-service",
)
