import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

import {
  AuditWidget,
  CapabilitiesMatrix,
  CommandHistoryWidget,
  DirectConnectWidget,
  JobHistoryWidget,
  Sparkline,
} from './DeviceWidgets';

function pathOf(container) {
  const path = container.querySelector('path[stroke]');
  if (!path) return null;
  return path.getAttribute('d');
}

function areaDOf(container) {
  const area = Array.from(container.querySelectorAll('path')).find(
    (p) => p.getAttribute('fill') !== 'none'
  );
  if (!area) return null;
  return area.getAttribute('d');
}

describe('Sparkline', () => {
  it('renders a visible horizontal line for a constant series', () => {
    const { container } = render(<Sparkline data={[4.6, 4.6, 4.6, 4.6]} height={40} />);
    expect(pathOf(container)).toBe('M0,20 L 48,20 L 96,20 L 144,20');
  });

  it('draws a constant series as a clean line, not a solid bar', () => {
    const { container } = render(<Sparkline data={[4.6, 4.6, 4.6, 4.6]} height={40} />);
    expect(areaDOf(container)).toBeNull();
  });

  it('spans the full height and fills an area for a varying series', () => {
    const { container } = render(<Sparkline data={[10, 20]} height={40} />);
    expect(pathOf(container)).toBe('M0,40 L 144,0');
    expect(areaDOf(container)).toBe('M0,40 L 144,0 L 144,40 L 0,40 Z');
  });

  it('ignores non-numeric samples', () => {
    const { container } = render(<Sparkline data={[1, null, undefined, NaN, 3]} height={40} />);
    expect(pathOf(container)).toBe('M0,40 L 144,0');
  });

  it('renders the empty svg when there are no numeric samples', () => {
    const { container } = render(<Sparkline data={[null, undefined]} height={40} />);
    expect(container.querySelector('path')).toBeNull();
  });

  it('uses userSpaceOnUse gradients so flat series remain visible', () => {
    const { container } = render(<Sparkline data={[4.6, 4.6, 4.6, 4.6]} height={40} />);
    const strokeGradient = container.querySelector('linearGradient');
    const strokePath = container.querySelector('path[stroke]');

    expect(strokeGradient.getAttribute('gradientUnits')).toBe('userSpaceOnUse');
    expect(strokeGradient.getAttribute('x2')).toBe('144');
    expect(strokePath.getAttribute('stroke')).toMatch(/^url\(#spark-stroke-.+\)$/);
  });

  it('uses unique gradient ids for each rendered sparkline', () => {
    const { container } = render(
      <div>
        <Sparkline data={[1, 2]} />
        <Sparkline data={[3, 4]} />
      </div>
    );
    const ids = Array.from(container.querySelectorAll('linearGradient')).map((node) =>
      node.getAttribute('id')
    );
    expect(new Set(ids).size).toBe(4);
  });
});

describe('CapabilitiesMatrix', () => {
  const capabilities = {
    root_access: false,
    manage_access: true,
    command_execution: true,
    process_monitoring: true,
    filesystem_access: true,
    network_monitoring: true,
  };
  const permissions = { ...capabilities };

  it('shows Managing Access granted for Android manage_access', () => {
    render(<CapabilitiesMatrix device={{ capabilities, device_permissions: permissions }} />);

    const row = screen.getByText('Managing Access').closest('div');
    expect(within(row).getByText('granted')).toBeInTheDocument();
  });

  it('treats root_access and manage_access as alternative Manage grants', () => {
    render(
      <CapabilitiesMatrix
        device={{
          capabilities: { ...capabilities, root_access: true },
          device_permissions: { ...permissions, root_access: false },
        }}
      />
    );

    const row = screen.getByText('Managing Access').closest('div');
    expect(within(row).getByText('granted')).toBeInTheDocument();
  });

  it('shows Managing Access none when manage_access is not granted', () => {
    render(
      <CapabilitiesMatrix
        device={{
          capabilities,
          device_permissions: { ...permissions, manage_access: false },
        }}
      />
    );

    const row = screen.getByText('Managing Access').closest('div');
    expect(within(row).getByText('none')).toBeInTheDocument();
  });
});

describe('DirectConnectWidget', () => {
  const baseProps = {
    isOpen: true,
    onClose: () => {},
    terminalOutput: [],
    terminalInput: 'sc.exe qc HomepotAgent',
    setTerminalInput: () => {},
    terminalEndRef: { current: null },
    terminalBusy: false,
    deviceName: 'Example Device',
    elevated: true,
  };

  it('renders a textarea so pasted scripts keep their newlines', () => {
    const { container } = render(
      <DirectConnectWidget {...baseProps} handleTerminalSubmit={vi.fn()} />
    );
    const field = container.querySelector('#terminal-input');

    expect(field.tagName).toBe('TEXTAREA');
  });

  it('submits on Enter', () => {
    const handleTerminalSubmit = vi.fn((event) => event?.preventDefault?.());
    const { container } = render(
      <DirectConnectWidget {...baseProps} handleTerminalSubmit={handleTerminalSubmit} />
    );

    fireEvent.keyDown(container.querySelector('#terminal-input'), { key: 'Enter' });

    expect(handleTerminalSubmit).toHaveBeenCalledTimes(1);
  });

  it('adds a newline instead of submitting on Shift+Enter', () => {
    const handleTerminalSubmit = vi.fn();
    const { container } = render(
      <DirectConnectWidget {...baseProps} handleTerminalSubmit={handleTerminalSubmit} />
    );

    fireEvent.keyDown(container.querySelector('#terminal-input'), {
      key: 'Enter',
      shiftKey: true,
    });

    expect(handleTerminalSubmit).not.toHaveBeenCalled();
  });

  it('renders multi-line output without collapsing the line breaks', () => {
    const { container } = render(
      <DirectConnectWidget
        {...baseProps}
        handleTerminalSubmit={vi.fn()}
        terminalOutput={[{ type: 'input', text: 'device > line one\nline two' }]}
      />
    );

    const rendered = container.querySelector('div.whitespace-pre-wrap');

    expect(rendered.textContent).toBe('device > line one\nline two');
  });

  it('puts the connection state and the key hint on separate lines', () => {
    const { container } = render(
      <DirectConnectWidget {...baseProps} handleTerminalSubmit={vi.fn()} />
    );

    const status = [...container.querySelectorAll('span')].find((span) =>
      span.textContent.includes('connected (command pipeline)')
    );
    const hint = [...container.querySelectorAll('span')].find((span) =>
      span.textContent.includes('Enter runs - Shift+Enter adds a line')
    );

    expect(status).toBeTruthy();
    expect(hint).toBeTruthy();
    // Two rows in one column, not two columns of one row.
    const bar = status.parentElement;
    expect(bar).toBe(hint.parentElement);
    expect(bar.className).toContain('flex-col');
    expect(bar.children).toHaveLength(2);
    expect(hint.className).toContain('self-end');
  });

  // Every PS1 the widget can show: root and user, on any device. The prompt is
  // built from the device name and the elevation flag, so the layout rule is
  // the same for all of them.
  const ps1Variants = [
    {
      name: 'root prompt',
      deviceName: 'Example Device',
      elevated: true,
      text: 'root@example-device:~#',
    },
    {
      name: 'user prompt',
      deviceName: 'Example Device',
      elevated: false,
      text: 'user@example-device:~$',
    },
    {
      name: 'root prompt, other device',
      deviceName: 'Reception PC',
      elevated: true,
      text: 'root@reception-pc:~#',
    },
    {
      name: 'user prompt, other device',
      deviceName: 'Reception PC',
      elevated: false,
      text: 'user@reception-pc:~$',
    },
    {
      name: 'prompt when the device name is missing',
      deviceName: undefined,
      elevated: true,
      text: 'root@device:~#',
    },
  ];

  it.each(ps1Variants)(
    'puts the $name on its own line above the input',
    ({ deviceName, elevated, text }) => {
      const { container } = render(
        <DirectConnectWidget
          {...baseProps}
          deviceName={deviceName}
          elevated={elevated}
          handleTerminalSubmit={vi.fn()}
        />
      );

      const form = container.querySelector('#terminal-input').closest('form');
      const prompt = [...form.querySelectorAll('span')].find((span) =>
        span.textContent.includes(text)
      );

      expect(prompt).toBeTruthy();
      // Stacked, prompt first, input below: not one row with the input squeezed
      // into the remaining width.
      expect(form.className).toContain('flex-col');
      expect(form.firstElementChild).toBe(prompt);
      expect(prompt.nextElementSibling).toBe(container.querySelector('#terminal-input'));
      expect(container.querySelector('#terminal-input').className).toContain('w-full');
    }
  );
});

describe('JobHistoryWidget', () => {
  it('shows the empty state when there are no jobs', () => {
    render(<JobHistoryWidget jobs={[]} />);
    expect(screen.getByText('No jobs executed recently')).toBeInTheDocument();
  });

  it('renders every job status variant and fallbacks', () => {
    const { container } = render(
      <JobHistoryWidget
        jobs={[
          {
            status: 'completed',
            action: 'restart',
            job_id: '1234567890',
            created_at: '2026-01-01T00:00:00Z',
          },
          {
            status: 'success',
            action: 'sync',
            job_id: 'abcdefghijk',
            created_at: '2026-01-01T00:00:00Z',
          },
          { status: 'failed', action: 'restart', job_id: 'f', created_at: null },
          { status: 'error', action: 'restart', job_id: null, created_at: null },
          { status: 'pending', action: 'restart', job_id: 'p', created_at: null },
          { status: 'running', action: 'restart', job_id: 'r', created_at: null },
          { status: 'unknown', action: '', job_id: null, created_at: null },
        ]}
      />
    );

    expect(screen.getByText('LATEST 7 TASKS')).toBeInTheDocument();
    expect(screen.getByText('Unknown Task')).toBeInTheDocument();
    expect(screen.getAllByText(/N\/A/)).toHaveLength(2);
    expect(screen.getByText('ID: 12345678')).toBeInTheDocument();
    expect(container.querySelector('.animate-spin')).toBeInTheDocument();
    expect(screen.getAllByText('restart')).toHaveLength(5);
    expect(screen.getByText('sync')).toBeInTheDocument();
  });
});

describe('AuditWidget', () => {
  it('shows the empty state when there are no audit records', () => {
    render(<AuditWidget audit={[]} />);
    expect(screen.getByText('No audit records found')).toBeInTheDocument();
  });

  it('renders every audit event type and field fallback', () => {
    render(
      <AuditWidget
        audit={[
          {
            event_type: 'error',
            description: 'Error happened',
            created_at: '2026-01-01T00:00:00Z',
          },
          { event_type: 'startup', title: 'Started', date: 'today' },
          { event_type: 'update', description: 'Updated' },
          { event_type: 'user', description: 'User login' },
          { event_type: 'config', description: 'Config changed' },
          { description: 'Other event' },
        ]}
      />
    );

    expect(screen.getByText('LATEST 6 EVENTS')).toBeInTheDocument();
    expect(screen.getByText('Error happened')).toBeInTheDocument();
    expect(screen.getByText('Started')).toBeInTheDocument();
    expect(screen.getByText('today')).toBeInTheDocument();
    expect(screen.getByText('Updated')).toBeInTheDocument();
    expect(screen.getByText('User login')).toBeInTheDocument();
    expect(screen.getByText('Config changed')).toBeInTheDocument();
    expect(screen.getByText('Other event')).toBeInTheDocument();
  });
});

describe('CommandHistoryWidget', () => {
  function renderHistory(props = {}) {
    return render(
      <MemoryRouter initialEntries={['/device/dev-1']}>
        <Routes>
          <Route
            path="/device/:id"
            element={<CommandHistoryWidget device={{ device_id: 'dev-1' }} {...props} />}
          />
          <Route path="/device/:id/history" element={<div>History route</div>} />
        </Routes>
      </MemoryRouter>
    );
  }

  it('shows the empty push history state', () => {
    renderHistory();
    expect(screen.getByText('No push commands sent yet')).toBeInTheDocument();
  });

  it('renders every command status, title fallback, AI badge, and cancel action', () => {
    const { container } = renderHistory({
      history: [
        {
          command_id: 'cmd-1',
          status: 'completed',
          payload: { title: 'Apply Configuration' },
          command_type: 'update_config',
          issued_by: 'ai:planner',
          result: { command_executed: 'config applied' },
          created_at: '2026-01-01T00:00:00Z',
        },
        { command_id: 'cmd-2', status: 'failed', action_type: 'custom_action' },
        { status: 'expired', command_type: 'health_check' },
        { status: 'cancelled', payload: { title: '' }, command_type: '', action_type: '' },
        { command_id: 'cmd-pending', status: 'pending', payload: { title: 'Pending task' } },
        { status: 'sent', command_type: 'restart_agent', issued_by: 'user@example.com' },
      ],
    });

    expect(screen.getByText('LATEST 6')).toBeInTheDocument();
    expect(screen.getByText('Apply Configuration')).toBeInTheDocument();
    expect(screen.getByText('AI')).toBeInTheDocument();
    expect(screen.getAllByText('Custom Command')).toHaveLength(2);
    expect(screen.getByText('Health Check')).toBeInTheDocument();
    expect(screen.getByText('Pending task')).toBeInTheDocument();
    expect(screen.getByText('Restart Agent')).toBeInTheDocument();
    expect(screen.getByTitle('Command executed: config applied')).toBeInTheDocument();
    expect(screen.getAllByTitle('Cancel this in-flight command')).toHaveLength(2);
    expect(container.querySelector('.lucide-ban')).toBeInTheDocument();

    fireEvent.click(screen.getByText('Apply Configuration'));
    expect(screen.getByText('History route')).toBeInTheDocument();
  });
});
