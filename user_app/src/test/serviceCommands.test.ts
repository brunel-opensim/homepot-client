import { describe, expect, it } from 'vitest'

import {
  DEFAULT_NOTIFY_TITLE,
  SERVICE_APP_COMMAND_TYPES,
  extractPendingCommands,
  isServiceAppCommandType,
  pendingCommandId,
  planServiceCommand,
} from '../../electron/serviceCommands'

describe('SERVICE_APP_COMMAND_TYPES', () => {
  it('contains exactly the app-executed commands', () => {
    expect([...SERVICE_APP_COMMAND_TYPES]).toEqual([
      'update_app',
      'rollback_app',
      'notify_user',
      'lock_screen',
      'start_program',
      'stop_program',
      'run_command_unprivileged',
    ])
  })

  it('recognises only the app-executed commands', () => {
    for (const commandType of SERVICE_APP_COMMAND_TYPES) {
      expect(isServiceAppCommandType(commandType)).toBe(true)
    }
    for (const commandType of ['run_command', 'health_check', 'status_request', 42, null, undefined]) {
      expect(isServiceAppCommandType(commandType)).toBe(false)
    }
  })
})

describe('extractPendingCommands', () => {
  it('returns the commands from an array payload', () => {
    const body = [
      { command_id: 'a', command_type: 'update_app' },
      { command_id: 'b', command_type: 'notify_user', payload: { message: 'hi' } },
    ]
    expect(extractPendingCommands(body)).toHaveLength(2)
  })

  it('treats a non-array payload as nothing to do', () => {
    expect(extractPendingCommands(null)).toEqual([])
    expect(extractPendingCommands({ detail: 'Unauthorized' })).toEqual([])
    expect(extractPendingCommands('[]')).toEqual([])
  })

  it('drops entries that are not objects', () => {
    expect(extractPendingCommands([{ command_id: 'a' }, 'junk', 7, null])).toEqual([
      { command_id: 'a' },
    ])
  })
})

describe('pendingCommandId', () => {
  it('returns a trimmed string id', () => {
    expect(pendingCommandId({ command_id: '  abc  ' })).toBe('abc')
  })

  it('stringifies non-string ids', () => {
    expect(pendingCommandId({ command_id: 17 })).toBe('17')
  })

  it('returns an empty string when there is no id', () => {
    expect(pendingCommandId({})).toBe('')
    expect(pendingCommandId({ command_id: null })).toBe('')
    expect(pendingCommandId({ command_id: '   ' })).toBe('')
  })
})

describe('planServiceCommand', () => {
  it('plans an update', () => {
    expect(planServiceCommand('update_app', {})).toEqual({ kind: 'update' })
  })

  it('plans a rollback', () => {
    expect(planServiceCommand('rollback_app', undefined)).toEqual({ kind: 'rollback' })
  })

  it('plans a notification from the command payload', () => {
    expect(planServiceCommand('notify_user', { title: ' Kitchen ', message: ' Order ready ' })).toEqual({
      kind: 'notify',
      title: 'Kitchen',
      message: 'Order ready',
    })
  })

  it('falls back to the default title when none is given', () => {
    const plan = planServiceCommand('notify_user', { message: 'hello' })
    expect(plan).toEqual({ kind: 'notify', title: DEFAULT_NOTIFY_TITLE, message: 'hello' })
  })

  it('fails a notification without a message, like the agent does', () => {
    expect(planServiceCommand('notify_user', {})).toEqual({
      kind: 'failed',
      error: "A 'message' value is required",
    })
    expect(planServiceCommand('notify_user', { message: '   ' })).toEqual({
      kind: 'failed',
      error: "A 'message' value is required",
    })
    expect(planServiceCommand('notify_user', { message: 42 })).toEqual({
      kind: 'failed',
      error: "A 'message' value is required",
    })
    expect(planServiceCommand('notify_user', null)).toEqual({
      kind: 'failed',
      error: "A 'message' value is required",
    })
  })

  it('plans a lock-screen command', () => {
    expect(planServiceCommand('lock_screen', {})).toEqual({ kind: 'lock' })
  })

  it('plans start_program from nested and top-level payloads', () => {
    expect(
      planServiceCommand('start_program', {
        data: { path: ' /usr/bin/app ', args: ['--flag', 'value'], working_dir: '/tmp' },
      }),
    ).toEqual({
      kind: 'start_program',
      path: '/usr/bin/app',
      args: ['--flag', 'value'],
      workingDir: '/tmp',
    })
    expect(planServiceCommand('start_program', { program: 'app.exe', arguments: '--a --b' })).toEqual({
      kind: 'start_program',
      path: 'app.exe',
      args: ['--a', '--b'],
      workingDir: null,
    })
    expect(planServiceCommand('start_program', { path: '   ' })).toEqual({
      kind: 'failed',
      error: "'path' is required",
    })
  })

  it('plans stop_program by pid or name', () => {
    expect(planServiceCommand('stop_program', { data: { pid: '1234', force: true } })).toEqual({
      kind: 'stop_program',
      pid: 1234,
      name: null,
      force: true,
    })
    expect(planServiceCommand('stop_program', { data: { program: ' app.exe ' } })).toEqual({
      kind: 'stop_program',
      pid: null,
      name: 'app.exe',
      force: false,
    })
    expect(planServiceCommand('stop_program', { data: {} })).toEqual({
      kind: 'failed',
      error: "'pid' or 'name' is required",
    })
  })

  it('plans an unprivileged shell command from nested and top-level payloads', () => {
    expect(
      planServiceCommand('run_command_unprivileged', {
        data: { command: ' id ', timeout_seconds: 5 },
      }),
    ).toEqual({ kind: 'run_command_unprivileged', command: ' id ', timeoutSeconds: 5 })
    expect(planServiceCommand('run_command_unprivileged', { command: 'whoami' })).toEqual({
      kind: 'run_command_unprivileged',
      command: 'whoami',
      timeoutSeconds: 30,
    })
    expect(
      planServiceCommand('run_command_unprivileged', {
        data: { command: 'id', timeout_seconds: '12' },
      }),
    ).toEqual({ kind: 'run_command_unprivileged', command: 'id', timeoutSeconds: 12 })
    expect(
      planServiceCommand('run_command_unprivileged', {
        data: { command: 'id', timeout_seconds: 999 },
      }),
    ).toEqual({ kind: 'run_command_unprivileged', command: 'id', timeoutSeconds: 300 })
  })

  it('rejects an unprivileged shell command without a command', () => {
    for (const payload of [{}, { data: { command: '   ' } }, { command: 42 }, null]) {
      expect(planServiceCommand('run_command_unprivileged', payload)).toEqual({
        kind: 'failed',
        error: "A non-empty 'command' value is required",
      })
    }
  })

  it('ignores command types the app does not execute', () => {
    const plan = planServiceCommand('run_command', { command: 'whoami' })
    expect(plan.kind).toBe('ignore')
  })
})
