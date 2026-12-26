import { describe, it, expect, vi, afterEach } from 'vitest';

const mocks = vi.hoisted(() => ({ execFileSync: vi.fn() }));

vi.mock('node:child_process', () => ({
  default: { execFileSync: mocks.execFileSync },
  execFileSync: mocks.execFileSync,
}));

import { buildInfoPlugin } from '../../build-info-plugin.js';

function runPlugin() {
  const emitFile = vi.fn();
  const warn = vi.fn();
  const plugin = buildInfoPlugin();
  plugin.generateBundle.call({ emitFile, warn });
  const source = emitFile.mock.calls[0][0].source;
  return { info: JSON.parse(source), warn, emitFile };
}

afterEach(() => {
  vi.unstubAllEnvs();
  mocks.execFileSync.mockReset();
});

describe('build-info plugin', () => {
  it('emits commit, branch, dirty state, and CI metadata', () => {
    vi.stubEnv('GITHUB_RUN_ID', 'run-123');
    vi.stubEnv('GITHUB_REPOSITORY', 'org/repo');
    mocks.execFileSync.mockImplementation((_cmd, args) => {
      if (args[0] === 'rev-parse' && args[1] === 'HEAD') return 'abcdef1234567\n';
      if (args.includes('--abbrev-ref')) return 'main\n';
      if (args.includes('--porcelain')) return ' M file.js\n';
      return '';
    });

    const { info, warn } = runPlugin();

    expect(info).toEqual({
      commit: 'abcdef1234567',
      commitShort: 'abcdef1',
      branch: 'main',
      dirty: true,
      runId: 'run-123',
      repository: 'org/repo',
      builtAt: expect.any(String),
    });
    expect(warn).toHaveBeenCalledWith('build-info.json: commit=abcdef1 (working tree dirty)');
  });

  it('reports a clean tree and omits unset CI environment values', () => {
    vi.stubEnv('GITHUB_RUN_ID', '');
    vi.stubEnv('GITHUB_REPOSITORY', '');
    mocks.execFileSync.mockImplementation((_cmd, args) => {
      if (args[0] === 'rev-parse' && args[1] === 'HEAD') return 'abcdef1234567\n';
      if (args.includes('--abbrev-ref')) return 'feature\n';
      if (args.includes('--porcelain')) return '';
      return '';
    });

    const { info, warn } = runPlugin();

    expect(info.commit).toBe('abcdef1234567');
    expect(info.dirty).toBe(false);
    expect(info.runId).toBeNull();
    expect(info.repository).toBeNull();
    expect(warn).toHaveBeenCalledWith('build-info.json: commit=abcdef1');
  });

  it('omits git provenance when git is unavailable', () => {
    mocks.execFileSync.mockImplementation(() => {
      throw new Error('git not found');
    });

    const { info, warn } = runPlugin();

    expect(info.commit).toBeNull();
    expect(info.commitShort).toBeNull();
    expect(info.branch).toBeNull();
    expect(info.dirty).toBeNull();
    expect(warn).toHaveBeenCalledWith('build-info.json: commit=unknown');
  });
});
