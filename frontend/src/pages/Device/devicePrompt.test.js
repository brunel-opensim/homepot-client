import { describe, it, expect } from 'vitest';

import { commandEcho, deviceOsFamily, hasDirectConnectAccess, shellPrompt } from './devicePrompt';

/**
 * The Remote Shell prompt is derived from the device record so a rename or a
 * swapped demo device cannot leave a stale name in the terminal. These tests
 * pin the derivation (the user part follows elevation, the host part is the
 * slugged display name) and the echoed-command layout.
 */

describe('shellPrompt', () => {
  it('uses root and # when the device has root access', () => {
    expect(shellPrompt('Example Device', { elevated: true })).toBe('root@example-device:~#');
  });

  it('uses user and $ without root access', () => {
    expect(shellPrompt('Example Device', { elevated: false })).toBe('user@example-device:~$');
  });

  it('uses the Android app-sandbox prompt', () => {
    expect(shellPrompt('Brunel Device 013', { osFamily: 'android', elevated: false })).toBe(
      'app@brunel-device-013$'
    );
    expect(shellPrompt('Brunel Device 013', { osFamily: 'android', elevated: true })).toBe(
      'app@brunel-device-013$'
    );
  });

  it('defaults to the unprivileged prompt', () => {
    expect(shellPrompt('Example Device')).toBe('user@example-device:~$');
  });

  it('slugifies any device name, not just one known device', () => {
    for (const [name, host] of [
      ['Reception PC', 'reception-pc'],
      ['WAREHOUSE-TERMINAL-07', 'warehouse-terminal-07'],
      ['  Spaced   Out  ', 'spaced-out'],
      ['Shop Floor Kiosk 3', 'shop-floor-kiosk-3'],
    ]) {
      expect(shellPrompt(name, { elevated: true })).toBe(`root@${host}:~#`);
    }
  });

  it('falls back to a generic host when the device record has no name yet', () => {
    expect(shellPrompt(undefined, { elevated: true })).toBe('root@device:~#');
    expect(shellPrompt('', { elevated: false })).toBe('user@device:~$');
    expect(shellPrompt('   ', { elevated: true })).toBe('root@device:~#');
  });
});

describe('deviceOsFamily and Direct Connect Manage gate', () => {
  it('classifies explicit and details-only device records', () => {
    expect(deviceOsFamily({ os_family: 'android', os_details: 'Android 17' })).toBe('android');
    expect(deviceOsFamily({ os_details: 'Windows 11' })).toBe('windows');
    expect(deviceOsFamily({ os_details: 'macOS 14' })).toBe('macos');
    expect(deviceOsFamily({ os_details: 'Ubuntu 24.04' })).toBe('linux');
    expect(deviceOsFamily({ os_details: 'Plan9' })).toBeNull();
  });

  it('requires manage_access on Android and root_access on desktop', () => {
    expect(
      hasDirectConnectAccess({
        os_family: 'android',
        device_permissions: { manage_access: true, command_execution: true },
      })
    ).toBe(true);
    expect(
      hasDirectConnectAccess({
        os_family: 'android',
        device_permissions: { manage_access: false, command_execution: true },
      })
    ).toBe(false);
    expect(
      hasDirectConnectAccess({
        os_family: 'windows',
        device_permissions: { root_access: true },
      })
    ).toBe(true);
    expect(
      hasDirectConnectAccess({
        os_family: 'linux',
        device_permissions: { root_access: false, command_execution: true },
      })
    ).toBe(false);
  });
});

describe('commandEcho', () => {
  it('puts the command on the line under the prompt', () => {
    expect(commandEcho('root@example-device:~#', 'sc.exe qc HomepotAgent')).toBe(
      'root@example-device:~#\nsc.exe qc HomepotAgent'
    );
  });

  it('keeps a multi-line script intact under the prompt', () => {
    const script = 'sc.exe qc HomepotAgent\nGet-Service HomepotAgent';

    expect(commandEcho('user@reception-pc:~$', script)).toBe(`user@reception-pc:~$\n${script}`);
  });
});
