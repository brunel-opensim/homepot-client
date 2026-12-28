import { describe, it, expect, vi } from 'vitest';
import { render } from '@testing-library/react';

// DeviceInfoWidget pulls the device catalog on mount; these tests only look at
// device-level rows, so the fetch is left pending to avoid a state update after
// the assertions run.
vi.mock('@/services/api', () => ({
  default: { getDeviceCatalog: vi.fn(() => new Promise(() => {})) },
}));

import { DeviceInfoWidget, MAX_POSTURE_ROWS, PostureWidget } from './DeviceWidgets';

const history = [
  {
    timestamp: '2026-12-13T10:17:25Z',
    level: 'warning',
    summary:
      'Security check: antivirus enabled | real-time protection enabled | definitions 0d | threats 0 | firewall enabled | secure boot disabled',
  },
  {
    timestamp: '2026-12-13T10:02:08Z',
    level: 'info',
    summary: 'Security check: antivirus enabled | firewall enabled | secure boot enabled',
  },
];

describe('PostureWidget', () => {
  it('renders each check as one pipe-separated sentence', () => {
    const { container } = render(<PostureWidget postureHistory={history} />);

    expect(
      container.textContent.includes(
        'antivirus enabled | real-time protection enabled | definitions 0d | threats 0 | firewall enabled | secure boot disabled'
      )
    ).toBe(true);
    expect(container.textContent).toContain('2 CHECKS');
  });

  it('drops the log-style prefix so the row reads as the posture sentence', () => {
    const { container } = render(<PostureWidget postureHistory={history} />);

    expect(container.textContent).not.toContain('Security check:');
  });

  it('no longer renders the duplicated current-value grid', () => {
    const { container } = render(<PostureWidget postureHistory={history} />);

    // Labels from the removed grid. Only the sentence remains.
    for (const label of [
      'Antivirus',
      'Real-time protection',
      'Definitions age',
      'Secure Boot',
      'Disk encryption',
      'Service health',
      'Clock skew',
      'OS support',
      'Credential expiry',
    ]) {
      expect(container.textContent).not.toContain(label);
    }
  });

  it('keeps the check level on each row', () => {
    const { container } = render(<PostureWidget postureHistory={history} />);

    expect(container.textContent).toContain('warning');
    expect(container.textContent).toContain('info');
  });

  it('shows the empty state when no checks have been recorded', () => {
    const { container } = render(<PostureWidget postureHistory={[]} />);

    expect(container.textContent).toContain('No posture checks recorded yet');
    expect(container.textContent).toContain('0 CHECKS');
  });

  it('renders only the most recent checks and names the total', () => {
    const many = Array.from({ length: 27 }, (_, i) => ({
      timestamp: `2026-12-13T10:${String(i).padStart(2, '0')}:00Z`,
      level: 'info',
      summary: `Security check: check number ${i}`,
    }));

    const { container } = render(<PostureWidget postureHistory={many} />);

    expect(container.textContent).toContain(`LATEST ${MAX_POSTURE_ROWS} OF 27`);
    // Newest first, so the kept rows are 0..N-1 and the older ones are dropped.
    expect(container.textContent).toContain('check number 0');
    expect(container.textContent).toContain(`check number ${MAX_POSTURE_ROWS - 1}`);
    expect(container.textContent).not.toContain(`check number ${MAX_POSTURE_ROWS}`);
    expect(container.textContent).not.toContain('check number 26');
  });

  it('does not claim a limit when every check fits', () => {
    const { container } = render(<PostureWidget postureHistory={history} />);

    expect(container.textContent).toContain('2 CHECKS');
    expect(container.textContent).not.toContain('LATEST');
  });
});

describe('DeviceInfoWidget device-level signals', () => {
  it('surfaces peripheral health with the error count', () => {
    const { container } = render(
      <DeviceInfoWidget
        device={{ peripheral_health_status: 'degraded', peripheral_error_count: 2 }}
      />
    );

    expect(container.textContent).toContain('Peripherals');
    expect(container.textContent).toContain('degraded (2)');
  });

  it('surfaces OS end-of-life status with its date', () => {
    const { container } = render(
      <DeviceInfoWidget device={{ os_eol_status: 'eol', os_eol_date: '2025-10-14' }} />
    );

    expect(container.textContent).toContain('OS support');
    expect(container.textContent).toContain('eol (2025-10-14)');
  });

  it('hides both rows when the device reports nothing', () => {
    const { container } = render(
      <DeviceInfoWidget
        device={{ peripheral_health_status: 'unknown', os_eol_status: 'unknown' }}
      />
    );

    expect(container.textContent).not.toContain('Peripherals');
    expect(container.textContent).not.toContain('OS support');
  });

  it('shows source version and network identity fields', () => {
    const { container } = render(
      <DeviceInfoWidget
        device={{
          enrollment_method: 'self-enrolled',
          device_source: 'physical',
          agent_version: '0.3.67',
          local_ip: '192.168.1.218',
          wan_ip: '86.165.35.161',
          hostname: 'Mac.lan',
          mac_address: '27:c4:f1:7c:64:b5',
          firmware_version: 'Darwin Kernel Version 27.3.0',
        }}
      />
    );

    expect(container.textContent).toContain('REAL v0.3.67');
    expect(container.textContent).toContain('192.168.1.218');
    expect(container.textContent).toContain('86.165.35.161');
    expect(container.textContent).toContain('Mac.lan');
    expect(container.textContent).toContain('27:c4:f1:7c:64:b5');
  });

  it('uses one left-label and right-value row layout across OS families', () => {
    const devices = [
      {
        os_family: 'macos',
        os_details: 'macOS 27.3.1',
        hardware: { cpu_count: 12, total_memory_gb: 24, arch: 'arm64' },
        hostname: 'Mac.lan',
        local_ip: '192.168.1.218',
        firmware_version: 'Darwin Kernel Version 27.3.0',
        agent_version: '0.3.68',
      },
      {
        os_family: 'windows',
        os_details: 'Windows 11',
        hardware: { cpu_count: 12, total_memory_gb: 31.8, arch: 'AMD64' },
        hostname: 'Workstation',
        local_ip: '192.168.1.50',
        firmware_version: '1.44.0',
        agent_version: '0.3.67',
      },
      {
        os_family: 'android',
        os_details: 'Android 14',
        hostname: 'localhost',
        local_ip: '192.168.2.118',
        firmware_version: 'Android 14',
        push_channel: 'fcm',
        push_token: 'token-abc',
      },
    ];
    const { container, rerender } = render(<DeviceInfoWidget device={devices[0]} />);

    for (const device of devices) {
      rerender(<DeviceInfoWidget device={device} />);
      const rows = container.querySelectorAll('[data-testid="device-info-row"]');
      expect(rows.length).toBeGreaterThan(5);
      for (const row of rows) {
        expect(row.className).toContain('text-xs');
        const [label, value] = row.children;
        expect(label.className).toContain('text-left');
        expect(value.className).toContain('text-right');
        expect(label.className).not.toMatch(/text-(sm|base|lg|xl)/);
        expect(value.className).not.toMatch(/text-(sm|base|lg|xl)/);
      }
    }
  });

  it('surfaces push channel status from the device record', () => {
    const { container, rerender } = render(
      <DeviceInfoWidget device={{ push_channel: 'fcm', push_token: 'token-abc' }} />
    );
    expect(container.textContent).toContain('Push');
    expect(container.textContent).toContain('FCM ready');

    rerender(<DeviceInfoWidget device={{ push_channel: 'fcm', push_token: null }} />);
    expect(container.textContent).toContain('FCM token pending');

    rerender(<DeviceInfoWidget device={{ os_family: 'android', push_channel: null }} />);
    expect(container.textContent).toContain('Unavailable - polling fallback');
  });
});
