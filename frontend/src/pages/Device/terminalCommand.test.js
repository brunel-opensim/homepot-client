import { describe, it, expect } from 'vitest';

import { buildRemoteShellRequest, localTerminalCommand } from './terminalCommand';

describe('localTerminalCommand', () => {
  it('matches built-ins case-insensitively and ignores padding', () => {
    expect(localTerminalCommand('help')).toBe('help');
    expect(localTerminalCommand('  CLEAR  ')).toBe('clear');
    expect(localTerminalCommand('status')).toBe('status');
    expect(localTerminalCommand('exit')).toBe('exit');
  });

  it('does not treat a multi-line script as a built-in', () => {
    expect(localTerminalCommand('help\nGet-Process')).toBeNull();
  });

  it('returns null for empty input and for device commands', () => {
    expect(localTerminalCommand('')).toBeNull();
    expect(localTerminalCommand('   ')).toBeNull();
    expect(localTerminalCommand('ipconfig /all')).toBeNull();
  });
});

describe('buildRemoteShellRequest', () => {
  it('sends a single-line elevated entry as run_command with a command field', () => {
    expect(buildRemoteShellRequest('ipconfig /all', { elevated: true })).toEqual({
      commandType: 'run_command',
      data: { command: 'ipconfig /all', timeout_seconds: 300 },
    });
  });

  it('sends a multi-line elevated entry as run_script, preserving newlines', () => {
    const script = "Write-Output 'a'\nGet-Process\nWrite-Output 'b'";
    const request = buildRemoteShellRequest(script, { elevated: true });

    expect(request.commandType).toBe('run_script');
    expect(request.data.script).toBe(script);
    expect(request.data.script.split('\n')).toHaveLength(3);
    expect(request.data.command).toBeUndefined();
    expect(request.data.timeout_seconds).toBe(300);
  });

  it('keeps the unprivileged path for single-line input', () => {
    expect(buildRemoteShellRequest('ipconfig', { elevated: false })).toEqual({
      commandType: 'run_command_unprivileged',
      data: { command: 'ipconfig', timeout_seconds: 300 },
    });
  });

  it('always keeps Android on the app-sandbox unprivileged path', () => {
    expect(
      buildRemoteShellRequest('id\nuname -a', { elevated: true, osFamily: 'android' })
    ).toEqual({
      commandType: 'run_command_unprivileged',
      data: { command: 'id\nuname -a', timeout_seconds: 300 },
    });
  });

  it('keeps newlines when only the Monitor tier is granted', () => {
    const script = 'Get-Service HomepotAgent\nGet-Process homepot-agent';
    const request = buildRemoteShellRequest(script, { elevated: false });

    expect(request.commandType).toBe('run_command_unprivileged');
    expect(request.data.command).toBe(script);
  });

  it('trims surrounding whitespace but keeps interior newlines', () => {
    const request = buildRemoteShellRequest('  Get-Process\nGet-Service  \n', { elevated: true });

    expect(request.data.script).toBe('Get-Process\nGet-Service');
  });

  it('returns null for empty input', () => {
    expect(buildRemoteShellRequest('', { elevated: true })).toBeNull();
    expect(buildRemoteShellRequest('   \n  ', { elevated: true })).toBeNull();
  });
});
