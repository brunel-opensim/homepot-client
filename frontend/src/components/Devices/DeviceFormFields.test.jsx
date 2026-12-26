import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

const mocks = vi.hoisted(() => ({ catalog: null }));

vi.mock('@/hooks/useDeviceCatalog', () => ({
  default: () => mocks.catalog,
}));

import DeviceFormFields from './DeviceFormFields';

const SITES = [
  { id: 'site-1', site_id: 'SITE-1', name: 'North' },
  { id: 'site-2', site_id: 'SITE-2', name: 'South' },
];

beforeEach(() => {
  mocks.catalog = {
    roles: [
      {
        key: 'pos',
        label: 'POS Terminal',
        platforms: { windows: true, linux: true },
        capabilities: {},
      },
      {
        key: 'phone',
        label: 'Phone',
        platforms: { android: true },
        capabilities: {},
      },
    ],
    legacy_device_types: {},
  };
});

function formData(overrides = {}) {
  return {
    site_id: '',
    name: '',
    device_id: '',
    os_details: '',
    device_role: '',
    ip_address: '',
    mac_address: '',
    firmware_version: '',
    ...overrides,
  };
}

describe('DeviceFormFields', () => {
  it('renders site/role options and reports changes', () => {
    const handleChange = vi.fn();
    const data = formData({ site_id: 'SITE-1', name: 'Alpha' });
    render(<DeviceFormFields formData={data} handleChange={handleChange} sites={SITES} />);

    expect(screen.getByLabelText(/Assign to Site/)).toHaveValue('SITE-1');
    expect(screen.getByRole('option', { name: 'North (SITE-1)' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'South (SITE-2)' })).toBeInTheDocument();
    expect(screen.getByLabelText(/Device Name/)).toHaveValue('Alpha');
    expect(screen.getByRole('option', { name: 'POS Terminal' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Phone' })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Device Name/), {
      target: { name: 'name', value: 'Beta' },
    });
    expect(handleChange).toHaveBeenCalledTimes(1);
    fireEvent.change(screen.getByLabelText(/Operating System/), {
      target: { name: 'os_details', value: 'android' },
    });
    expect(handleChange).toHaveBeenCalledTimes(2);
  });

  it('shows the no-sites warning and filters roles by OS family', () => {
    const data = formData({ os_details: 'android' });
    render(<DeviceFormFields formData={data} handleChange={vi.fn()} sites={[]} />);

    expect(screen.getByText('No sites available. Please create a site first.')).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Phone' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'POS Terminal' })).not.toBeInTheDocument();
  });

  it('renders read-only fields disabled without required markers', () => {
    const data = formData({
      site_id: 'SITE-2',
      name: 'Fixed',
      device_id: 'dev-1',
      device_role: 'pos',
      ip_address: '10.0.0.1',
      mac_address: '00:11:22:33:44:55',
      firmware_version: '1.0',
    });
    render(<DeviceFormFields formData={data} handleChange={vi.fn()} sites={SITES} readOnly />);

    expect(screen.getByText('Assigned Site')).toBeInTheDocument();
    expect(screen.getByLabelText('Assigned Site')).toBeDisabled();
    expect(screen.getByLabelText(/Device ID/)).toBeDisabled();
    expect(screen.getByLabelText('Operating System')).toBeDisabled();
    expect(screen.getByLabelText(/Device Role/)).toBeDisabled();
    expect(screen.getByLabelText('IP Address')).toHaveValue('10.0.0.1');
    expect(screen.getByLabelText('MAC Address')).toHaveValue('00:11:22:33:44:55');
    expect(screen.getByLabelText('Firmware Version')).toHaveValue('1.0');
    expect(screen.queryByText('No sites available')).not.toBeInTheDocument();
  });
});
