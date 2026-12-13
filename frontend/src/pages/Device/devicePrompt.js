/**
 * The Remote Shell prompt (PS1) shown in the Device Detail terminal.
 *
 * Derived from the device record, never from a fixed name: the host part is the
 * device's display name lowercased with spaces turned into dashes, and the user
 * part follows the device's elevation state (`root` with `#` when root access
 * is granted, `user` with `$` otherwise). Anything that renders a prompt - the
 * input line and the echoed command history - goes through here, so all prompts
 * stay consistent when a device is renamed or replaced.
 */

/**
 * Build the PS1 for a device.
 *
 * @param {string} [deviceName] Display name from the device record.
 * @param {{elevated?: boolean}} [options] Elevation state.
 * @returns {string} Prompt such as `root@example-device:~#`.
 */
export function shellPrompt(deviceName, { elevated = false } = {}) {
  const host =
    String(deviceName ?? '')
      .trim()
      .toLowerCase()
      .replace(/\s+/g, '-') || 'device';

  return elevated ? `root@${host}:~#` : `user@${host}:~$`;
}

/**
 * Format the echoed command history entry.
 *
 * The command goes on the line under its prompt, so the text reads like a real
 * shell transcript and a multi-line script is not glued to the prompt on its
 * first line.
 *
 * @param {string} prompt Prompt the command was submitted at.
 * @param {string} command Submitted command or script.
 * @returns {string} Two-line transcript entry.
 */
export function commandEcho(prompt, command) {
  return `${prompt}\n${command}`;
}
