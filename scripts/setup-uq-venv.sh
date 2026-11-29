#!/usr/bin/env bash
# Set up a separate virtual environment for the UQ studies.
#
# The UQ stack (EasyVVUQ, chaospy, scipy, matplotlib, ...) is kept out of the
# production .venv to avoid version conflicts and to keep the production
# deployment lightweight.  This script creates an isolated venv, clones the
# EasyVVUQ dev branch, installs its dependencies (with workarounds for
# environments that lack a C compiler), applies two small patches, and runs a
# smoke test.
#
# Usage:
#   scripts/setup-uq-venv.sh [EASYVVUQ_DIR]
#
# Defaults:
#   EASYVVUQ_DIR = /home/demouser/easyvvuq   (or /opt/easyvvuq if writable)
#
# Environment variables (override defaults):
#   EASYVVUQ_DIR  — where to clone EasyVVUQ (default: /home/demouser/easyvvuq)
#   HOMEPOT_PATH  — path to the homepot-client root (default: repo root)
#
# The script is idempotent: re-running it recreates the venv from scratch.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
EASYVVUQ_DIR="${EASYVVUQ_DIR:-/home/demouser/easyvvuq}"
HOMEPOT_PATH="${HOMEPOT_PATH:-$REPO_ROOT}"
PATCH_DIR="$REPO_ROOT/patches"

echo "=== UQ venv setup ==="
echo "  EasyVVUQ dir:  $EASYVVUQ_DIR"
echo "  Homepot root: $HOMEPOT_PATH"
echo "  Patch dir:    $PATCH_DIR"
echo ""

# ---------------------------------------------------------------------------
# 1. Clone EasyVVUQ (dev branch) if not already present
# ---------------------------------------------------------------------------
if [ ! -d "$EASYVVUQ_DIR/.git" ]; then
    echo "Cloning EasyVVUQ (dev branch) ..."
    git clone -b dev https://github.com/UCL-CCS/EasyVVUQ.git "$EASYVVUQ_DIR"
else
    echo "EasyVVUQ already cloned at $EASYVVUQ_DIR"
fi

# ---------------------------------------------------------------------------
# 2. Create a fresh virtual environment
# ---------------------------------------------------------------------------
VENV_DIR="$EASYVVUQ_DIR/.venv"
if [ -d "$VENV_DIR" ]; then
    echo "Removing existing venv ..."
    rm -rf "$VENV_DIR"
fi
echo "Creating virtual environment ..."
python3 -m venv "$VENV_DIR"
PYTHON="$VENV_DIR/bin/python"
PIP="$VENV_DIR/bin/pip"

# ---------------------------------------------------------------------------
# 3. Upgrade pip/setuptools/wheel
# ---------------------------------------------------------------------------
echo "Upgrading pip/setuptools/wheel ..."
$PIP install --upgrade pip setuptools wheel >/dev/null 2>&1

# ---------------------------------------------------------------------------
# 4. Install numpoly 1.2.14 (pure-Python wheel) BEFORE chaospy
#    numpoly 1.3.9 requires a C compiler (gcc) which may not be available.
#    chaospy 4.3.21 pins numpoly==1.3.9 but works with 1.2.14 in practice.
# ---------------------------------------------------------------------------
echo "Installing numpoly 1.2.14 (pure-Python wheel, no compiler needed) ..."
$PIP install numpoly==1.2.14 2>&1 | tail -1

# ---------------------------------------------------------------------------
# 5. Install EasyVVUQ's runtime deps from pyproject.toml (skip requirements.txt
#    which contains pycairo and other packages needing a C compiler)
# ---------------------------------------------------------------------------
echo "Installing EasyVVUQ runtime dependencies from pyproject.toml ..."
# Install the ones that have wheels; skip compilation-heavy packages
$PIP install \
    "numpy>=2.0" "scipy" "chaospy==4.3.21" "numpoly==1.2.14" \
    "SQLAlchemy" "dill" "cerberus" "tomli" "squarify" "SALib" \
    "dask" "distributed" "h5py" "scikit-learn" "setuptools_scm" "jinja2" \
    "tqdm" "pandas" "PyYAML" "psutil" "matplotlib" \
    2>&1 | tail -3

# ---------------------------------------------------------------------------
# 6. Install EasyVVUQ in editable mode (--no-deps since we installed manually)
# ---------------------------------------------------------------------------
echo "Installing EasyVVUQ in editable mode ..."
cd "$EASYVVUQ_DIR"
$PIP install -e . --no-deps 2>&1 | tail -3
cd "$REPO_ROOT"

# ---------------------------------------------------------------------------
# 7. Apply patches for environments without optional backends (qcg, kubernetes,
#    slurm) and for the action_statuses isinstance guard.
# ---------------------------------------------------------------------------
echo "Applying patches ..."
if [ -f "$PATCH_DIR/easyvvuq-optional-backends.patch" ]; then
    (cd "$EASYVVUQ_DIR" && patch -p1 < "$PATCH_DIR/easyvvuq-optional-backends.patch" 2>&1 | tail -2) || true
fi
if [ -f "$PATCH_DIR/easyvvuq-action-statuses-guard.patch" ]; then
    (cd "$EASYVVUQ_DIR" && patch -p1 < "$PATCH_DIR/easyvvuq-action-statuses-guard.patch" 2>&1 | tail -2) || true
fi

# ---------------------------------------------------------------------------
# 8. Smoke test
# ---------------------------------------------------------------------------
echo "Running smoke test ..."
HOMEPOT_PATH="$HOMEPOT_PATH" PYTHONPATH="$HOMEPOT_PATH" \
    "$PYTHON" -c 'import easyvvuq; print("EasyVVUQ", easyvvuq.__version__, "OK")' 2>&1 | tail -3

echo ""
echo "=== Setup complete ==="
echo "  Venv:     $VENV_DIR"
echo "  Python:   $PYTHON"
echo "  Run:      HOMEPOT_PATH=$HOMEPOT_PATH MPLBACKEND=Agg $PYTHON uq/study1_anomaly/run_anomaly_uq.py"
echo "  Or:       EASYVVUQ_DIR=$EASYVVUQ_DIR scripts/run-uq-study.sh study1_anomaly"