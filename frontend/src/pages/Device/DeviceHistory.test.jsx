import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  getDeviceById: vi.fn(),
  getCommands: vi.fn(),
  getCommand: vi.fn(),
  cancelCommand: vi.fn(),
  auth: { current: { email: 'me@example.com' } },
}));

vi.mock('@/services/api', () => ({
  default: {
    devices: {
      getDeviceById: mocks.getDeviceById,
      getCommands: mocks.getCommands,
      getCommand: mocks.getCommand,
      cancelCommand: mocks.cancelCommand,
    },
  },
}));

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ user: mocks.auth.current }),
}));

import { DEVICE_POLL_MS } from '@/config/polling';
import DeviceHistory from './DeviceHistory';

const DEVICE = { device_id: 'dev-1', name: 'Alpha POS' };

function command(overrides = {}) {
  return {
    command_id: 'abcdef1234567890',
    command_type: 'health_check',
    status: 'completed',
    issued_by: 'me@example.com',
    created_at: '2026-12-26T10:00:00Z',
    ...overrides,
  };
}

function LocationProbe() {
  const location = useLocation();
  return (
    <pre data-testid="route-state">
      {JSON.stringify({ pathname: location.pathname, state: location.state })}
    </pre>
  );
}

function renderPage(initialPath = '/device/dev-1/history') {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route path="/device/:id/history" element={<DeviceHistory />} />
        <Route path="/device/:id" element={<div>Device overview route</div>} />
        <Route path="/device/:id/push-review" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>
  );
}

async function renderLoaded(commands = []) {
  mocks.getCommands.mockResolvedValue(commands);
  const view = renderPage();
  await screen.findByRole('heading', { name: 'Push History' });
  return view;
}

function rowFor(title) {
  return screen.getByText(title).closest('div.group');
}

async function openDetails(result, extraCommand = {}) {
  const cmd = command({
    command_id: 'details-12345678',
    command_type: 'run_command',
    sent_at: '2026-12-26T10:00:01Z',
    executed_at: '2026-12-26T10:00:02Z',
    result: {},
    ...extraCommand,
  });
  mocks.getCommands.mockResolvedValue([cmd]);
  mocks.getCommand.mockResolvedValue({ ...cmd, result });
  renderPage();
  await screen.findByRole('heading', { name: 'Push History' });

  await act(async () => {
    screen.getByRole('button', { name: 'Details' }).click();
  });
  await screen.findByRole('heading', { name: 'Command Details' });
  await waitFor(() => expect(screen.queryByText('Loading full output...')).not.toBeInTheDocument());
}

beforeEach(() => {
  mocks.getDeviceById.mockReset();
  mocks.getCommands.mockReset();
  mocks.getCommand.mockReset();
  mocks.cancelCommand.mockReset();
  mocks.auth.current = { email: 'me@example.com' };
  mocks.getDeviceById.mockResolvedValue(DEVICE);
  mocks.getCommands.mockResolvedValue([]);
  mocks.getCommand.mockResolvedValue(null);
  mocks.cancelCommand.mockResolvedValue({});
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('DeviceHistory page loading and header', () => {
  it('loads the device and first page of commands, then renders the empty state', async () => {
    renderPage();

    await screen.findByRole('heading', { name: 'Push History' });

    expect(mocks.getDeviceById).toHaveBeenCalledWith('dev-1');
    expect(mocks.getCommands).toHaveBeenCalledWith('dev-1', 50);
    expect(screen.getByText('Alpha POS')).toBeInTheDocument();
    expect(screen.getByText(/auto-refreshing every 5s/)).toBeInTheDocument();
    expect(screen.getByText('No commands have been sent to this device yet.')).toBeInTheDocument();
  });

  it('navigates back to the device and to the composer', async () => {
    const user = userEvent.setup();
    await renderLoaded([command()]);

    await user.click(screen.getByRole('button', { name: /Back to Device/i }));
    expect(screen.getByText('Device overview route')).toBeInTheDocument();

    renderPage();
    await screen.findByRole('heading', { name: 'Push History' });
    await user.click(screen.getByRole('button', { name: 'Compose New' }));
    const route = JSON.parse(screen.getByTestId('route-state').textContent);
    expect(route.pathname).toBe('/device/dev-1/push-review');
  });

  it('shows an error toast and logs when loading history fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const failure = new Error('history failed');
    mocks.getCommands.mockRejectedValue(failure);

    renderPage();

    expect(await screen.findByText('Failed to load command history')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith('Failed to load command history:', failure);
    expect(screen.getByText('Error')).toBeInTheDocument();
  });
});

describe('DeviceHistory rows', () => {
  it('renders command titles, stages, status, result summaries, actors, and action buttons', async () => {
    await renderLoaded([
      command({
        command_id: 'own-completed-1',
        command_type: 'update_config',
        payload: { title: 'Apply Configuration', data: { foo: 'bar' } },
        result: { message: 'Applied successfully' },
        created_at: '2026-12-26T10:00:00Z',
        sent_at: '2026-12-26T10:00:01Z',
        executed_at: '2026-12-26T10:00:02Z',
      }),
      command({
        command_id: 'own-failed-2',
        command_type: 'restart',
        status: 'failed',
        result: { error: 'boom' },
      }),
      command({
        command_id: 'colleague-pending-3',
        command_type: 'update_config',
        status: 'pending',
        issued_by: 'other@example.com',
        payload: { title: 'Update Firmware', data: { version: '2.0' } },
      }),
      command({
        command_id: 'ai-sent-4',
        command_type: 'run_command',
        status: 'sent',
        issued_by: 'ai:assistant',
        payload: { data: { command: 'id' } },
      }),
      command({
        command_id: 'cancelled-5',
        command_type: 'shutdown',
        status: 'cancelled',
      }),
    ]);

    const ownRow = within(rowFor('Apply Configuration'));
    expect(ownRow.getByText('COMPLETED')).toBeInTheDocument();
    expect(ownRow.getByText('own-comp')).toBeInTheDocument();
    expect(ownRow.getByText('Applied successfully')).toBeInTheDocument();
    expect(ownRow.getByText('Queued')).toBeInTheDocument();
    expect(ownRow.getByText('Acknowledged')).toBeInTheDocument();
    expect(ownRow.getByText('Executed')).toBeInTheDocument();
    expect(ownRow.getByRole('button', { name: 'Reuse' })).toBeInTheDocument();
    expect(ownRow.getByRole('button', { name: 'Details' })).toBeInTheDocument();
    expect(ownRow.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument();
    expect(ownRow.queryByText('AI')).not.toBeInTheDocument();

    const failedRow = within(rowFor('Restart'));
    expect(failedRow.getByText('FAILED')).toBeInTheDocument();
    expect(failedRow.getByText('boom')).toBeInTheDocument();
    expect(failedRow.queryByRole('button', { name: 'Reuse' })).not.toBeInTheDocument();
    expect(failedRow.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument();

    const colleagueRow = within(rowFor('Update Firmware'));
    expect(colleagueRow.getByText('QUEUED')).toBeInTheDocument();
    expect(colleagueRow.getByText('other@example.com')).toBeInTheDocument();
    expect(colleagueRow.getByText('Queued for the device')).toBeInTheDocument();
    expect(colleagueRow.getByRole('button', { name: 'Cancel' })).toBeInTheDocument();
    expect(colleagueRow.getByRole('button', { name: 'Reuse' })).toBeInTheDocument();

    expect(screen.getByText(/sent a/)).toBeInTheDocument();
    expect(screen.getByText('update_config')).toBeInTheDocument();

    const aiRow = within(rowFor('Run Command'));
    expect(aiRow.getByText('ACKNOWLEDGED')).toBeInTheDocument();
    expect(aiRow.getByText('AI')).toBeInTheDocument();
    expect(aiRow.getByText('AI (assistant)')).toBeInTheDocument();
    expect(aiRow.getByRole('button', { name: 'Cancel' })).toBeInTheDocument();

    const cancelledRow = within(rowFor('Shutdown'));
    expect(cancelledRow.getByText('CANCELLED')).toBeInTheDocument();
    expect(cancelledRow.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument();
  });

  it('shows the last-actor banner when the only history is the current user', async () => {
    await renderLoaded([command({ issued_by: 'me@example.com' })]);

    expect(screen.getByText(/Last commanded by/)).toBeInTheDocument();
    expect(screen.getByText('me@example.com')).toBeInTheDocument();
  });
});

describe('DeviceHistory cancel flow', () => {
  it('opens the cancel dialog, cancels the command, shows a toast, and refreshes', async () => {
    const user = userEvent.setup();
    const cmd = command({
      command_id: 'cancel-me-1',
      command_type: 'update_config',
      status: 'pending',
      payload: { title: 'Update Config', data: {} },
    });
    await renderLoaded([cmd]);

    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    const dialog = screen.getByRole('dialog');
    expect(screen.getByRole('heading', { name: 'Cancel Command' })).toBeInTheDocument();
    expect(within(dialog).getByText('Update Config')).toBeInTheDocument();
    expect(within(dialog).getByText('cancel-me-1')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Keep Command' }));
    expect(screen.queryByRole('heading', { name: 'Cancel Command' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    await user.click(screen.getByRole('button', { name: 'Cancel Command' }));

    await waitFor(() => expect(mocks.cancelCommand).toHaveBeenCalledWith('dev-1', 'cancel-me-1'));
    expect(await screen.findByText('Command cancelled')).toBeInTheDocument();
    expect(screen.getByText('Cancelled')).toBeInTheDocument();
    await waitFor(() => expect(mocks.getCommands).toHaveBeenCalledTimes(2));
  });

  it('shows the cancel error when cancellation fails', async () => {
    const user = userEvent.setup();
    mocks.cancelCommand.mockRejectedValue(new Error('Cannot cancel'));
    await renderLoaded([
      command({
        command_id: 'cancel-fail-1',
        status: 'sent',
        payload: { data: {} },
      }),
    ]);

    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    await user.click(screen.getByRole('button', { name: 'Cancel Command' }));

    expect(await screen.findByText('Cannot cancel')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Cancel Command' })).toBeInTheDocument();
  });
});

describe('DeviceHistory reuse flow', () => {
  it.each([
    [
      'apply configuration',
      command({
        command_type: 'update_config',
        payload: {
          title: 'Apply Configuration',
          data: {
            foo: 'bar',
            timestamp: 'old',
            config_url: 'http://old',
            config_version: '1',
            command: 'ignored',
          },
        },
      }),
      'APPLY_CONFIG',
      { foo: 'bar' },
    ],
    [
      'update firmware by title',
      command({
        command_type: 'update_config',
        payload: { title: 'Update Firmware', data: { version: '2.0' } },
      }),
      'UPDATE_FIRMWARE',
      { version: '2.0' },
    ],
    [
      'update firmware by data fields',
      command({
        command_type: 'update_config',
        payload: { title: 'Other', data: { url: 'https://example.com/fw' } },
      }),
      'UPDATE_FIRMWARE',
      { url: 'https://example.com/fw' },
    ],
    [
      'run command preserves shell command',
      command({
        command_type: 'run_command',
        payload: { data: { command: 'systeminfo', timestamp: 'old' } },
      }),
      'RUN_COMMAND',
      { command: 'systeminfo' },
    ],
    [
      'unknown command type fallback',
      command({
        command_type: 'custom_thing',
        payload: { data: { key: 'value' } },
      }),
      'custom_thing',
      { key: 'value' },
    ],
  ])('navigates with reused %s data', async (_label, cmd, expectedCommand, expectedData) => {
    const user = userEvent.setup();
    await renderLoaded([cmd]);

    await user.click(screen.getByRole('button', { name: 'Reuse' }));

    const route = JSON.parse(screen.getByTestId('route-state').textContent);
    expect(route.pathname).toBe('/device/dev-1/push-review');
    expect(route.state).toEqual({
      initialCommand: expectedCommand,
      initialData: expectedData,
    });
  });

  it('does not navigate when reuse payload has no object data', async () => {
    const user = userEvent.setup();
    await renderLoaded([command({ payload: { title: 'No Data' } })]);

    await user.click(screen.getByRole('button', { name: 'Reuse' }));

    expect(screen.getByRole('heading', { name: 'Push History' })).toBeInTheDocument();
    expect(screen.queryByTestId('route-state')).not.toBeInTheDocument();
  });
});

describe('DeviceHistory details dialog', () => {
  it('shows loading, fetches the full command, and renders result details', async () => {
    const cmd = command({
      command_id: 'details-12345678',
      command_type: 'run_command',
      payload: { title: 'Run Command', data: { command: 'systeminfo' } },
      result: { message: 'summary' },
    });
    let resolveFull;
    const fullPromise = new Promise((resolve) => {
      resolveFull = resolve;
    });
    mocks.getCommands.mockResolvedValue([cmd]);
    mocks.getCommand.mockReturnValue(fullPromise);
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole('heading', { name: 'Push History' });

    await user.click(screen.getByRole('button', { name: 'Details' }));

    expect(screen.getByRole('heading', { name: 'Command Details' })).toBeInTheDocument();
    expect(screen.getByText('Loading full output...')).toBeInTheDocument();
    expect(mocks.getCommand).toHaveBeenCalledWith('dev-1', 'details-12345678');

    await act(async () => {
      resolveFull({
        ...cmd,
        sent_at: '2026-12-26T10:00:01Z',
        executed_at: null,
        result: {
          command_executed: 'systeminfo',
          error: 'err line',
          exit_code: 1,
          truncated: true,
          message: 'done',
          download_url: 'https://example.com/bundle.zip',
          bundle_id: 'bundle-9',
          stdout: 'line1\r\nline2',
          stderr: 'warn line',
        },
      });
    });

    await waitFor(() =>
      expect(screen.queryByText('Loading full output...')).not.toBeInTheDocument()
    );
    expect(screen.getByText('Command executed')).toBeInTheDocument();
    expect(screen.getAllByText('systeminfo').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('err line').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('Exit code:')).toBeInTheDocument();
    expect(screen.getAllByText('1').length).toBeGreaterThanOrEqual(1);
    expect(
      screen.getByText('(truncated — only part of the output is available)')
    ).toBeInTheDocument();
    expect(screen.getAllByText('done').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole('link', { name: 'Download Support Bundle' })).toHaveAttribute(
      'href',
      'https://example.com/bundle.zip'
    );
    expect(screen.getAllByText('bundle-9').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/line1\s+line2/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('warn line').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/"command": "systeminfo"/)).toBeInTheDocument();
  });

  it('shows the status description when an in-flight command has no result', async () => {
    const cmd = command({
      command_id: 'pending-no-result',
      status: 'pending',
      command_type: 'health_check',
    });
    mocks.getCommands.mockResolvedValue([cmd]);
    mocks.getCommand.mockResolvedValue(cmd);
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole('heading', { name: 'Push History' });

    await user.click(screen.getByRole('button', { name: 'Details' }));

    const dialog = screen.getByRole('dialog');
    expect(await within(dialog).findByText('Queued for the device')).toBeInTheDocument();
    expect(within(dialog).queryByText('Result')).not.toBeInTheDocument();
  });

  it('logs and toasts when fetching the full result fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const failure = new Error('details failed');
    const cmd = command({ result: { message: 'summary' } });
    mocks.getCommands.mockResolvedValue([cmd]);
    mocks.getCommand.mockRejectedValue(failure);
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole('heading', { name: 'Push History' });

    await user.click(screen.getByRole('button', { name: 'Details' }));

    expect(await screen.findByText('Failed to load the full command result')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith('Failed to load full command result:', failure);
    expect(screen.queryByText('Loading full output...')).not.toBeInTheDocument();
  });

  it.each([
    [
      'processes',
      { processes: [{ pid: 1, name: 'python', cpu: 2.5, memory: null }] },
      ['PID', 'python', '2.5', '—'],
    ],
    [
      'connections',
      {
        connections: [
          { pid: 2, status: 'ESTABLISHED', laddr: '127.0.0.1:80', raddr: '10.0.0.1:22' },
        ],
      },
      ['ESTABLISHED', '127.0.0.1:80', '10.0.0.1:22'],
    ],
    [
      'drives',
      {
        drives: [
          {
            mountpoint: 'C:',
            device: 'sda1',
            fstype: 'ntfs',
            total: 2048,
            free: 0,
            percent: null,
          },
        ],
      },
      ['C:', '2.0 KB', '0 B', '—'],
    ],
    [
      'sessions',
      { sessions: [{ user: 'alice', terminal: 'pts/0', host: 'box', started: 'today' }] },
      ['alice', 'pts/0', 'box', 'today'],
    ],
    [
      'entries',
      {
        entries: [
          { type: 'file', path: '/tmp/a', size: null },
          { type: 'dir', path: '/tmp', size: 12 },
        ],
      },
      ['/tmp/a', '—', '/tmp', '12'],
    ],
    [
      'programs',
      {
        programs: [{ name: 'Agent', version: '1.0', publisher: 'Homepot', location: 'C:/Program' }],
      },
      ['Agent', '1.0', 'Homepot', 'C:/Program'],
    ],
  ])('renders structured %s results as a table', async (_label, result, expectedTexts) => {
    await openDetails(result, { result: {} });

    for (const text of expectedTexts) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
  });

  it('renders nested verification results and log events', async () => {
    await openDetails({
      results: {
        stepOne: {
          status: 'applied',
          value: 'ready',
          message: 'first message',
          verification: { before: '0', after: '1', target: '1', verified: true },
          error: 'step error',
          stdout: 'step out',
          stderr: 'step err',
          extraObject: { nested: true },
          extraString: 'extra text',
        },
        stepTwo: { status: 'failed' },
        stepThree: { status: 'pending' },
      },
      events: [
        { level: 'error', source: 'syslog', time: '10:00', message: 'bad event' },
        { level: 'warn', source: 'agent', time: '10:01', message: 'warn event' },
        { level: 'info', source: 'daemon', time: '10:02', message: 'info event' },
      ],
    });

    expect(screen.getByText('stepOne')).toBeInTheDocument();
    expect(screen.getByText('applied')).toBeInTheDocument();
    expect(screen.getByText(/Value:/)).toBeInTheDocument();
    expect(screen.getByText('ready')).toBeInTheDocument();
    expect(screen.getByText('first message')).toBeInTheDocument();
    expect(screen.getByText(/before: 0 → after: 1 \(target: 1\) Yes/)).toBeInTheDocument();
    expect(screen.getByText('step error')).toBeInTheDocument();
    expect(screen.getByText('step out')).toBeInTheDocument();
    expect(screen.getByText('step err')).toBeInTheDocument();
    expect(screen.getByText(/"nested":true/)).toBeInTheDocument();
    expect(screen.getByText(/extraString: extra text/)).toBeInTheDocument();
    expect(screen.getByText('pending')).toBeInTheDocument();
    expect(screen.getByText('bad event')).toBeInTheDocument();
    expect(screen.getByText('warn event')).toBeInTheDocument();
    expect(screen.getByText('info event')).toBeInTheDocument();
    expect(screen.getByText('syslog')).toBeInTheDocument();
  });

  it('renders nested verification failures without the verified marker', async () => {
    await openDetails({
      results: {
        stepOne: {
          status: 'ok',
          verification: { before: 'a', after: 'b', target: 'c', verified: false },
        },
      },
    });

    expect(screen.getByText(/before: a → after: b \(target: c\) No/)).toBeInTheDocument();
  });

  it('renders flat scalar results as key/value rows', async () => {
    await openDetails({ status: 'ok', count: 3, missing: null });

    expect(screen.getByText('status')).toBeInTheDocument();
    expect(screen.getByText('ok')).toBeInTheDocument();
    expect(screen.getByText('count')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
    expect(screen.getByText('missing')).toBeInTheDocument();
    expect(screen.getByText('—')).toBeInTheDocument();
  });

  it('falls back to JSON for unrecognized result shapes', async () => {
    await openDetails({ nested: { value: true } });

    expect(screen.getByText(/"nested": \{/)).toBeInTheDocument();
  });
});

describe('DeviceHistory pagination and polling', () => {
  it('loads older commands in the configured page size', async () => {
    const user = userEvent.setup();
    const commands = Array.from({ length: 50 }, (_, index) =>
      command({
        command_id: `cmd-${String(index).padStart(3, '0')}`,
        status: 'completed',
      })
    );
    await renderLoaded(commands);

    const loadOlder = screen.getByRole('button', { name: 'Load older commands' });
    await user.click(loadOlder);

    await waitFor(() => expect(mocks.getCommands).toHaveBeenCalledWith('dev-1', 100));
    expect(screen.queryByRole('button', { name: 'Load older commands' })).not.toBeInTheDocument();
  });

  it('polls for new commands and warns when a colleague acts on the device', async () => {
    vi.useFakeTimers();
    const own = command({ command_id: 'own-1', issued_by: 'me@example.com' });
    const colleague = command({
      command_id: 'colleague-2',
      issued_by: 'other@example.com',
      command_type: 'update_config',
      payload: { title: 'Update Config', data: {} },
      status: 'pending',
    });
    mocks.getCommands.mockResolvedValueOnce([own]).mockResolvedValueOnce([colleague, own]);
    renderPage();

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByRole('heading', { name: 'Push History' })).toBeInTheDocument();
    expect(screen.queryByText(/sent a/)).not.toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(DEVICE_POLL_MS);
    });

    expect(mocks.getCommands).toHaveBeenCalledTimes(2);
    expect(screen.getByText(/sent a/)).toBeInTheDocument();
    expect(screen.getByText('update_config')).toBeInTheDocument();
  });
});
