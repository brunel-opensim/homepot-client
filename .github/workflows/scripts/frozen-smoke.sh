#!/usr/bin/env bash
# Smoke-test the frozen agent + emulator binaries on the build OS.
#
# Runs from user_app/ (the workflow's working-directory). The frozen agent's
# entry point executes the full runtime loop, so "boots and stays alive" proves
# the PyInstaller bundle imports the complete module graph (agent_api router ->
# SQLAlchemy etc.) and finds its bundled data files without crashing. The
# emulator entry ends in argparse, so `--help` forces every bundled emulator
# module to load and exits cleanly.
set -euo pipefail

os="$1"

case "${os}" in
  windows-latest)
    agent="pyinstaller-dist/homepot-agent/homepot-agent.exe"
    emulator="pyinstaller-dist/homepot-emulator/homepot-emulator.exe"
    ;;
  *)
    agent="pyinstaller-dist/homepot-agent/homepot-agent"
    emulator="pyinstaller-dist/homepot-emulator/homepot-emulator"
    ;;
esac

"${agent}" >/tmp/homepot-agent-smoke.log 2>&1 &
agent_pid=$!
sleep 8
if kill -0 "${agent_pid}" 2>/dev/null; then
  kill "${agent_pid}" 2>/dev/null || true
  wait "${agent_pid}" 2>/dev/null || true
  echo "frozen homepot-agent smoke OK"
else
  wait "${agent_pid}" || true
  echo "frozen homepot-agent crashed during boot" >&2
  echo "--- homepot-agent log ---" >&2
  cat /tmp/homepot-agent-smoke.log >&2
  exit 1
fi

if [ "${os}" != "windows-latest" ]; then
  # The macOS LaunchDaemon runs the frozen binary in supervisor mode; make sure
  # that entry point is bundled and can spawn the real agent child.
  "${agent}" --service-supervisor >/tmp/homepot-agent-supervisor-smoke.log 2>&1 &
  supervisor_pid=$!
  sleep 6
  if kill -0 "${supervisor_pid}" 2>/dev/null; then
    kill -TERM "${supervisor_pid}" 2>/dev/null || true
    wait "${supervisor_pid}" 2>/dev/null || true
    echo "frozen homepot-agent supervisor smoke OK"
  else
    wait "${supervisor_pid}" || true
    echo "frozen homepot-agent supervisor crashed during boot" >&2
    echo "--- homepot-agent supervisor log ---" >&2
    cat /tmp/homepot-agent-supervisor-smoke.log >&2
    exit 1
  fi
fi

"${emulator}" --help >/dev/null
echo "frozen homepot-emulator smoke OK"

if [ "${os}" = "windows-latest" ]; then
  # The service host is windowed (no console) and only runs meaningfully under
  # the SCM, so this checks the build artefact rather than booting it. The PyInstaller
  # build above already fails if pywin32's hidden imports cannot be resolved, and
  # the real SCM start is covered by the Windows device test plan.
  service="pyinstaller-dist/homepot-agent-service/homepot-agent-service.exe"
  if [ ! -f "${service}" ]; then
    echo "frozen homepot-agent-service is missing (boot-time agent host)" >&2
    exit 1
  fi
  echo "frozen homepot-agent-service present"
fi