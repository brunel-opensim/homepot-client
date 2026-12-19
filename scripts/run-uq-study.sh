#!/usr/bin/env bash
# Run a UQ study using the separate EasyVVUQ venv.
#
# Usage:
#   scripts/run-uq-study.sh <study_dir> [study_script]
#
# Examples:
#   scripts/run-uq-study.sh study1_anomaly
#   scripts/run-uq-study.sh study4_extended run_extended_uq.py
#
# Environment variables (override defaults):
#   EASYVVUQ_DIR  — path to the EasyVVUQ clone (default: /opt/easyvvuq)
#   HOMEPOT_PATH  — path to the homepot-client root (default: repo root)

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
EASYVVUQ_DIR="${EASYVVUQ_DIR:-/opt/easyvvuq}"
HOMEPOT_PATH="${HOMEPOT_PATH:-$REPO_ROOT}"

STUDY_DIR_ARG="${1:-}"
if [ -z "$STUDY_DIR_ARG" ]; then
    echo "Usage: $0 <study_dir> [study_script]" >&2
    echo "  study_dir:   one of the uq/study* folders, e.g. study1_anomaly ... study9_security_posture" >&2
    echo "  study_script: optional; known studies pick their own run_*_uq.py" >&2
    exit 1
fi

STUDY_DIR="$REPO_ROOT/uq/$STUDY_DIR_ARG"
if [ ! -d "$STUDY_DIR" ]; then
    echo "Error: study directory not found: $STUDY_DIR" >&2
    exit 1
fi

# Determine the runner script name
if [ -n "${2:-}" ]; then
    RUNNER="$2"
else
    # Derive from study dir: study1_anomaly -> run_anomaly_uq.py
    case "$STUDY_DIR_ARG" in
        study1_anomaly) RUNNER="run_anomaly_uq.py" ;;
        study2_simulator) RUNNER="run_simulator_uq.py" ;;
        study3_push) RUNNER="run_push_uq.py" ;;
        study4_extended) RUNNER="run_extended_uq.py" ;;
        study5_gates) RUNNER="run_gates_uq.py" ;;
        study6_failure_predictor) RUNNER="run_failure_predictor_uq.py" ;;
        study7_context_budget) RUNNER="run_context_budget_uq.py" ;;
        study8_llm_sensitivity) RUNNER="run_llm_sensitivity_uq.py" ;;
        study9_security_posture) RUNNER="run_security_uq.py" ;;
        *) echo "Error: unknown study '$STUDY_DIR_ARG'; pass the script name as arg 2" >&2; exit 1 ;;
    esac
fi

RUNNER_PATH="$STUDY_DIR/$RUNNER"
if [ ! -f "$RUNNER_PATH" ]; then
    echo "Error: runner script not found: $RUNNER_PATH" >&2
    exit 1
fi

VENV_PYTHON="$EASYVVUQ_DIR/.venv/bin/python"
if [ ! -x "$VENV_PYTHON" ]; then
    echo "Error: EasyVVUQ venv not found at $EASYVVUQ_DIR/.venv" >&2
    echo "  Run: cd $EASYVVUQ_DIR && bash install_EasyVVUQ.sh" >&2
    exit 1
fi

echo "Running $STUDY_DIR_ARG ($RUNNER) ..."
echo "  HOMEPOT_PATH=$HOMEPOT_PATH"
echo "  EASYVVUQ_DIR=$EASYVVUQ_DIR"
echo "  MPLBACKEND=Agg"
echo ""

HOMEPOT_PATH="$HOMEPOT_PATH" \
MPLBACKEND=Agg \
    "$VENV_PYTHON" "$RUNNER_PATH"