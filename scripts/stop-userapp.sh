#!/bin/bash

################################################################################
# HOMEPOT User App Stop Script
#
# This script stops the User App (Agent) server.
#
# Usage: ./scripts/stop-userapp.sh
################################################################################

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

# Get script directory and repository root
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
PID_FILE="$REPO_ROOT/logs/userapp.pid"
ELECTRON_BIN="$REPO_ROOT/user_app/node_modules/electron/dist/electron"

echo -e "${CYAN}Stopping HOMEPOT User App...${NC}\n"

if [ -f "$PID_FILE" ]; then
    USERAPP_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [[ "$USERAPP_PID" =~ ^[0-9]+$ ]] && ps -p "$USERAPP_PID" >/dev/null 2>&1; then
        USERAPP_PGID="$(ps -o pgid= -p "$USERAPP_PID" | tr -d ' ')"
        if [ "$USERAPP_PGID" = "$USERAPP_PID" ]; then
            kill -TERM -- "-$USERAPP_PGID" 2>/dev/null || true
            for _ in {1..20}; do
                ps -p "$USERAPP_PID" >/dev/null 2>&1 || break
                sleep 0.25
            done
            if ps -p "$USERAPP_PID" >/dev/null 2>&1; then
                kill -KILL -- "-$USERAPP_PGID" 2>/dev/null || true
            fi
            echo -e "${GREEN}OK${NC} Stopped User App process group (PID: $USERAPP_PID)"
        else
            kill "$USERAPP_PID" 2>/dev/null || true
            echo -e "${GREEN}OK${NC} Stopped legacy User App wrapper (PID: $USERAPP_PID)"
        fi
    else
        echo -e "${YELLOW}Warning${NC} User App was not running (stale PID file)"
    fi
    rm -f "$PID_FILE"
else
    echo -e "${YELLOW}Warning${NC} No PID file found for User App"
fi

# Compatibility cleanup for processes started before process-group tracking.
LEGACY_ELECTRON_PIDS="$(pgrep -f "^$ELECTRON_BIN --no-sandbox \\.$" || true)"
if [ -n "$LEGACY_ELECTRON_PIDS" ]; then
    kill $LEGACY_ELECTRON_PIDS 2>/dev/null || true
fi

# Compatibility cleanup for emulator/agent processes. Match any python
# interpreter running the emulator/agent scripts (earlier versions matched
# only .venv/bin/python3, but the User App may spawn the emulator with the
# system python — an unmatched process would survive the stop and keep
# heartbeating the device, leaving it "online").
LEGACY_EMULATOR_PIDS="$(pgrep -f "emulators/(linux_pos|android_pos|macos_pos|windows_pos|ios_pos)_emulator.py --config" || true)"
if [ -n "$LEGACY_EMULATOR_PIDS" ]; then
    kill $LEGACY_EMULATOR_PIDS 2>/dev/null || true
fi

# Match the bundled real agent by its module name (its config path is passed
# via HOMEPOT_AGENT_CONFIG env, not on the command line).
LEGACY_AGENT_PIDS="$(pgrep -f "homepot.agent.real_device_agent" || true)"
if [ -n "$LEGACY_AGENT_PIDS" ]; then
    kill $LEGACY_AGENT_PIDS 2>/dev/null || true
fi

# macOS: the Electron.app child is not in the tracked process group (no
# setsid) and its binary path differs from $ELECTRON_BIN, so it survives the
# wrapper kill above. Match the npm electron dist tree to fully quit it.
if [[ "$(uname)" == "Darwin" ]]; then
    pkill -f "$REPO_ROOT/user_app/node_modules/electron/dist" 2>/dev/null || true
fi

# Fallback: kill anything running on port 5174
if lsof -Pi :5174 -sTCP:LISTEN -t >/dev/null 2>&1; then
    lsof -ti:5174 | xargs kill 2>/dev/null
    echo -e "${GREEN}OK${NC} Killed remaining processes on port 5174"
fi

echo ""
echo -e "${GREEN}HOMEPOT User App stopped.${NC}"
