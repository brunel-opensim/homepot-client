/**
 * Remote Shell input handling.
 *
 * The terminal used to be a single-line input, so a pasted script had its
 * newlines stripped and every statement merged into one line. On Windows that
 * arrives as one PowerShell statement and fails to parse ("A positional
 * parameter cannot be found that accepts argument 'System.Object[]'").
 *
 * The terminal is now a textarea, and multi-line input is sent as `run_script`:
 * the agent pipes the text into `powershell -NoProfile -NonInteractive -Command -`
 * (or `/bin/sh -s`) over stdin, so the script block survives intact.
 */

// Built-in terminal commands handled in the browser, never sent to a device.
export const LOCAL_TERMINAL_COMMANDS = ['exit', 'clear', 'help', 'status'];

/**
 * Return the local terminal command for an input, or null when it must run on
 * the device.
 *
 * Multi-line input never matches: a script that happens to start with `help`
 * is still a script and belongs on the device.
 *
 * @param {string} input Raw terminal input.
 * @returns {string|null} One of LOCAL_TERMINAL_COMMANDS, or null.
 */
export function localTerminalCommand(input) {
  const trimmed = String(input ?? '').trim();
  if (!trimmed || trimmed.includes('\n')) return null;
  const lowered = trimmed.toLowerCase();
  return LOCAL_TERMINAL_COMMANDS.includes(lowered) ? lowered : null;
}

/**
 * Build the device command for a terminal entry.
 *
 * Single-line input uses `run_command` (elevated) or `run_command_unprivileged`
 * (Monitor tier). Multi-line input uses `run_script` when the owner granted
 * root_access, because that is the only path that preserves newlines all the
 * way to the shell. Without root_access the unprivileged runner still receives
 * the whole text as a single argument, so its newlines survive too.
 *
 * @param {string} input Raw terminal input.
 * @param {{elevated?: boolean}} options Owner grants for this device.
 * @returns {{commandType: string, data: object}|null} Command, or null when empty.
 */
export function buildRemoteShellRequest(input, { elevated = false } = {}) {
  const trimmed = String(input ?? '').trim();
  if (!trimmed) return null;
  const timeout_seconds = 300;
  if (!elevated) {
    return {
      commandType: 'run_command_unprivileged',
      data: { command: trimmed, timeout_seconds },
    };
  }
  if (trimmed.includes('\n')) {
    return { commandType: 'run_script', data: { script: trimmed, timeout_seconds } };
  }
  return { commandType: 'run_command', data: { command: trimmed, timeout_seconds } };
}
