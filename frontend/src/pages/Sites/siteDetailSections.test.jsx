import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { SiteDevicesSection } from './siteDetailSections';

const DEVICE = {
  id: 1,
  device_id: 'DEVICE-1',
  name: 'Brunel Device 016',
  device_type: 'desktop',
  os_details: 'macOS 27.3.1',
  os_family: 'macos',
  lifecycle_state: 'active',
  connectivity_state: 'online',
  health_state: 'healthy',
  enrollment_method: 'self-enrolled',
  device_source: 'physical',
  agent_version: '0.3.67',
  is_active: true,
  active_alerts: 0,
  last_seen: '2026-12-27T14:00:00Z',
  last_heartbeat_at: '2026-12-27T14:00:00Z',
};

function renderSection(device) {
  return render(
    <MemoryRouter>
      <SiteDevicesSection
        devices={[device]}
        filteredDevices={[device]}
        healthFilter=""
        isArchived={false}
        siteId="site-1"
        onDeleteDevice={vi.fn()}
      />
    </MemoryRouter>
  );
}

describe('SiteDevicesSection source column', () => {
  it('shows REAL with the agent version for physical devices', () => {
    renderSection(DEVICE);

    expect(screen.getByText('REAL v0.3.67')).toBeInTheDocument();
  });

  it('shows EMU without a real-agent version for emulated devices', () => {
    renderSection({
      ...DEVICE,
      enrollment_method: 'emulated',
      device_source: 'emulator',
      agent_version: null,
    });

    expect(screen.getByText('EMU')).toBeInTheDocument();
    expect(screen.queryByText(/REAL/)).not.toBeInTheDocument();
  });
});
