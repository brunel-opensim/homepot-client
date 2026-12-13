import { describe, it, expect, vi } from 'vitest';
import { render } from '@testing-library/react';

// DeviceInfoWidget pulls the device catalog on mount; these tests only look at
// device-level rows, so the fetch is left pending to avoid a state update after
// the assertions run.
vi.mock('@/services/api', () => ({
  default: { getDeviceCatalog: vi.fn(() => new Promise(() => {})) },
}));

import { DeviceInfoWidget, PostureWidget } from './DeviceWidgets';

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
});
