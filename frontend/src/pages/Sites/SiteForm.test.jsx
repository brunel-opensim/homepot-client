import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  formatError: vi.fn(),
}));

vi.mock('@/services/api', () => ({
  default: {
    sites: {
      get: (...args) => mocks.get(...args),
      create: (...args) => mocks.create(...args),
      update: (...args) => mocks.update(...args),
    },
    get apiHelpers() {
      return { formatError: mocks.formatError };
    },
  },
}));

import SiteForm from './SiteForm';

function renderForm(path = '/sites/new') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/sites/new" element={<SiteForm />} />
        <Route path="/sites/:id/edit" element={<SiteForm />} />
        <Route path="/sites" element={<div>Sites route</div>} />
      </Routes>
    </MemoryRouter>
  );
}

beforeEach(() => {
  mocks.get.mockReset();
  mocks.create.mockReset();
  mocks.update.mockReset();
  mocks.formatError.mockReset();
  mocks.create.mockResolvedValue({});
  mocks.update.mockResolvedValue({});
  mocks.formatError.mockReturnValue('Formatted error');
});

describe('SiteForm', () => {
  it('creates a site and navigates back to the sites list', async () => {
    const { container } = renderForm();
    expect(screen.getByRole('heading', { name: 'Create New Site' })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Site Name/), { target: { value: 'Main Office' } });
    fireEvent.change(screen.getByLabelText('Location'), { target: { value: 'London' } });
    fireEvent.change(screen.getByLabelText('Latitude'), { target: { value: '51.5' } });
    fireEvent.change(screen.getByLabelText('Longitude'), { target: { value: '-0.1' } });
    fireEvent.change(screen.getByLabelText('Description'), {
      target: { value: 'Headquarters' },
    });
    fireEvent.submit(container.querySelector('form'));

    await waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith({
        name: 'Main Office',
        site_id: '',
        location: 'London',
        latitude: '51.5',
        longitude: '-0.1',
        description: 'Headquarters',
      })
    );
    expect(await screen.findByText('Sites route')).toBeInTheDocument();
  });

  it('shows formatted and fallback errors when creation fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const { container } = renderForm();
    mocks.create.mockRejectedValueOnce(new Error('nope'));
    fireEvent.submit(container.querySelector('form'));

    expect(await screen.findByText('Formatted error')).toBeInTheDocument();
    expect(mocks.formatError).toHaveBeenCalledWith(expect.any(Error));
    expect(errorSpy).toHaveBeenCalledWith('Failed to save site:', expect.any(Error));
    errorSpy.mockRestore();
  });

  it('loads an existing site in edit mode and updates it', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.get.mockResolvedValue({
      name: 'Old Site',
      site_id: 'SITE-OLD',
      location: 'Paris',
      latitude: 48.8,
      longitude: 2.3,
      description: 'Existing',
    });
    const { container } = renderForm('/sites/SITE-OLD/edit');

    expect(await screen.findByRole('heading', { name: 'Edit Site' })).toBeInTheDocument();
    expect(screen.getByLabelText(/Site Name/)).toHaveValue('Old Site');
    expect(screen.getByLabelText('Site ID')).toHaveValue('SITE-OLD');
    expect(screen.getByLabelText('Site ID')).toBeDisabled();
    expect(screen.getByLabelText('Location')).toHaveValue('Paris');

    fireEvent.change(screen.getByLabelText(/Site Name/), { target: { value: 'New Site' } });
    fireEvent.submit(container.querySelector('form'));

    await waitFor(() =>
      expect(mocks.update).toHaveBeenCalledWith('SITE-OLD', {
        name: 'New Site',
        site_id: 'SITE-OLD',
        location: 'Paris',
        latitude: 48.8,
        longitude: 2.3,
        description: 'Existing',
      })
    );
    expect(await screen.findByText('Sites route')).toBeInTheDocument();
    errorSpy.mockRestore();
  });

  it('shows a load error in edit mode and supports back/cancel navigation', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.get.mockRejectedValue(new Error('not found'));
    renderForm('/sites/missing/edit');

    expect(await screen.findByText('Failed to load site details.')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith('Failed to fetch site:', expect.any(Error));

    fireEvent.click(screen.getByRole('button', { name: /Back to Sites/i }));
    expect(await screen.findByText('Sites route')).toBeInTheDocument();
    errorSpy.mockRestore();
  });
});
