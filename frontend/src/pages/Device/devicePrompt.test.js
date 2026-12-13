import { describe, it, expect } from 'vitest';

import { commandEcho, shellPrompt } from './devicePrompt';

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
