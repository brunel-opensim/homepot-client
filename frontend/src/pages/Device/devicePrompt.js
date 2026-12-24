/**
 * The Remote Shell prompt (PS1) shown in the Device Detail terminal.
 *
 * Derived from the device record, never from a fixed name: the host part is the
 * device's display name lowercased with spaces turned into dashes, and the user
 * part follows the device's elevation state (`root` with `#` when root access
 * is granted, `user` with `$` otherwise). Android uses the app-sandbox prompt
 * `app@<device>$`, because it runs as the HOMEPOT app UID with no root shell.
 */

/**
 * Return the canonical OS family from a device record.
 *
 * Prefers the explicit `os_family` field and falls back to `os_details`.
 *
 * @param {object} [device] Device record.
 * @returns {string|null} OS family such as `android` or `windows`, or null.
 */
export function deviceOsFamily(device) {
  const explicit =
    typeof device?.os_family === 'string' ? device.os_family.trim().toLowerCase() : '';
  if (explicit) return explicit;
  const details = String(device?.os_details ?? '').toLowerCase();
  if (!details) return null;
  if (['windows', 'win32', 'win64'].some((token) => details.includes(token))) return 'windows';
  if (details.includes('android')) return 'android';
  if (['ios', 'ipados', 'iphone os', 'ipad'].some((token) => details.includes(token))) return 'ios';
  if (
    ['linux', 'ubuntu', 'debian', 'fedora', 'centos', 'raspberry pi'].some((token) =>
      details.includes(token)
    )
  ) {
    return 'linux';
  }
  if (['macos', 'mac os', 'darwin', 'os x', 'mac'].some((token) => details.includes(token)))
    return 'macos';
  return null;
}

/**
 * Whether Direct Connect is allowed for this device.
 *
 * Shell access is part of the Manage grant: `manage_access` on Android and
 * `root_access` on desktop/server. Monitor-only devices do not get a shell.
 *
 * @param {object} [device] Device record.
 * @returns {boolean} True when Manage access is granted.
 */
export function hasDirectConnectAccess(device) {
  const family = deviceOsFamily(device);
  const key = family === 'android' ? 'manage_access' : 'root_access';
  return device?.device_permissions?.[key] === true;
}

/**
 * Build the PS1 for a device.
 *
 * @param {string} [deviceName] Display name from the device record.
 * @param {{elevated?: boolean, osFamily?: string|null}} [options] Elevation state and OS family.
 * @returns {string} Prompt such as `root@example-device:~#` or `app@android-device$`.
 */
export function shellPrompt(deviceName, { elevated = false, osFamily = null } = {}) {
  const host =
    String(deviceName ?? '')
      .trim()
      .toLowerCase()
      .replace(/\s+/g, '-') || 'device';

  if (String(osFamily ?? '').toLowerCase() === 'android') {
    return `app@${host}$`;
  }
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
