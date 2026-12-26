import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import ProfileModal from './ProfileModal';

vi.mock('@/components/ui/dialog', async () => {
  const actual = await vi.importActual('@/components/ui/dialog');
  return actual;
});

describe('ProfileModal', () => {
  it('returns nothing when there is no user', () => {
    const { container } = render(<ProfileModal open onOpenChange={vi.fn()} user={null} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('renders admin profile fields, role, status badge, and initials', () => {
    render(
      <ProfileModal
        open
        onOpenChange={vi.fn()}
        user={{
          fullName: 'Ada Lovelace',
          username: 'ada',
          email: 'ada@example.com',
          role: 'Admin',
          isAdmin: true,
        }}
      />
    );

    expect(screen.getByText('User Profile')).toBeInTheDocument();
    expect(screen.getAllByText('Ada Lovelace').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('ada@example.com').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('ADMIN')).toBeInTheDocument();
    expect(screen.getByText('A')).toBeInTheDocument();
    expect(screen.getByText('Account Verified')).toBeInTheDocument();
    expect(screen.getByText('Full Name')).toBeInTheDocument();
    expect(screen.getByText('ada')).toBeInTheDocument();
    expect(screen.getByText('Role Authorization')).toBeInTheDocument();
    expect(screen.queryByText('Not set')).not.toBeInTheDocument();
  });

  it('renders viewer theme and viewer label', () => {
    render(
      <ProfileModal
        open
        onOpenChange={vi.fn()}
        user={{ username: 'vera', email: 'vera@example.com', role: 'Viewer' }}
      />
    );

    expect(screen.getByText('VIEWER')).toBeInTheDocument();
    expect(screen.getByText('Viewer')).toBeInTheDocument();
    expect(screen.getAllByText('vera').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('Not set')).toBeInTheDocument();
  });

  it('falls back to technician role and placeholders for missing fields', () => {
    render(
      <ProfileModal
        open
        onOpenChange={vi.fn()}
        user={{ username: 'tech', role: '', email: 'tech@example.com' }}
      />
    );

    expect(screen.getByText('ACTIVE')).toBeInTheDocument();
    expect(screen.getByText('Technician')).toBeInTheDocument();
    expect(screen.getAllByText('Not set').length).toBeGreaterThanOrEqual(1);
  });

  it('falls back to username when full name is missing', () => {
    render(
      <ProfileModal
        open
        onOpenChange={vi.fn()}
        user={{ username: 'solo', email: 'solo@example.com' }}
      />
    );

    expect(screen.getAllByText('solo').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('Technician')).toBeInTheDocument();
  });
});
