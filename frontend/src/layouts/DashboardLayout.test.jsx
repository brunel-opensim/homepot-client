import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

vi.mock('./Sidebar', () => ({
  default: () => <div>Sidebar contents</div>,
}));

import DashboardLayout from './DashboardLayout';

function renderAt(path) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="*" element={<DashboardLayout />}>
          <Route path="*" element={<div>Child route</div>} />
        </Route>
      </Routes>
    </MemoryRouter>
  );
}

describe('DashboardLayout', () => {
  it.each([
    '/',
    '/dashboard',
    '/sites',
    '/sites/site-1',
    '/device/dev-1',
    '/data-collection',
    '/ai-proposals',
    '/useractivity',
    '/agents',
    '/downloads',
  ])('uses the full-screen shell at %s', (path) => {
    const { container, unmount } = renderAt(path);
    expect(container.querySelector('.fixed.inset-0')).toBeInTheDocument();
    expect(container.querySelector('main')).toHaveClass('overflow-hidden', 'p-3');
    expect(screen.getByText('Sidebar contents')).toBeInTheDocument();
    expect(screen.getByText('Child route')).toBeInTheDocument();
    unmount();
  });

  it('uses the padded layout for other routes', () => {
    const { container } = renderAt('/settings');
    expect(container.querySelector('.fixed.inset-0')).not.toBeInTheDocument();
    expect(container.querySelector('main')).toHaveClass('p-8');
  });
});
