import { describe, it, expect } from 'vitest'
import { parsePosixCtlStatus, posixElevationState } from '../../electron/elevationState'

describe('POSIX elevation status parsing', () => {
  it('parses the helper status JSON', () => {
    expect(parsePosixCtlStatus('{"installed":"yes","provisioned":"yes","allowlist":"no"}')).toEqual({
      installed: true,
      provisioned: true,
      allowlist: false,
    })
    expect(parsePosixCtlStatus('{"installed":"no","provisioned":"no","allowlist":"no"}')).toEqual({
      installed: false,
      provisioned: false,
      allowlist: false,
    })
  })

  it('returns null for malformed or missing status output', () => {
    expect(parsePosixCtlStatus('')).toBeNull()
    expect(parsePosixCtlStatus(null)).toBeNull()
    expect(parsePosixCtlStatus('not json')).toBeNull()
  })

  it('trusts helper status even when the drop-in is not visible to the user', () => {
    expect(
      posixElevationState({
        ctlExists: true,
        statusOutput: '{"installed":"yes","provisioned":"yes","allowlist":"yes"}',
        dropinExists: false,
      }),
    ).toEqual({ installed: true, provisioned: true })
    expect(
      posixElevationState({
        ctlExists: true,
        statusOutput: '{"installed":"yes","provisioned":"no","allowlist":"no"}',
        dropinExists: true,
      }),
    ).toEqual({ installed: true, provisioned: false })
  })

  it('falls back to the visible marker when the status probe fails', () => {
    expect(
      posixElevationState({ ctlExists: true, statusOutput: null, dropinExists: true }),
    ).toEqual({ installed: true, provisioned: true })
    expect(
      posixElevationState({ ctlExists: true, statusOutput: null, dropinExists: false }),
    ).toEqual({ installed: true, provisioned: false })
  })

  it('reports not installed when the helper is absent', () => {
    expect(
      posixElevationState({
        ctlExists: false,
        statusOutput: '{"installed":"yes","provisioned":"yes","allowlist":"yes"}',
        dropinExists: true,
      }),
    ).toEqual({ installed: false, provisioned: false })
  })
})
