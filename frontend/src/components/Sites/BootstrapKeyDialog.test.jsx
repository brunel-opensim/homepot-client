import { describe, it, expect, vi, beforeEach, beforeAll, afterEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const mocks = vi.hoisted(() => ({
  getBootstrapKey: vi.fn(),
  generateBootstrapKey: vi.fn(),
  revokeBootstrapKey: vi.fn(),
  emailBootstrapKey: vi.fn(),
}));

vi.mock('@/services/api', () => ({
  default: {
    sites: {
      getBootstrapKey: (...args) => mocks.getBootstrapKey(...args),
      generateBootstrapKey: (...args) => mocks.generateBootstrapKey(...args),
      revokeBootstrapKey: (...args) => mocks.revokeBootstrapKey(...args),
      emailBootstrapKey: (...args) => mocks.emailBootstrapKey(...args),
    },
  },
}));

import BootstrapKeyDialog from './BootstrapKeyDialog';

beforeAll(() => {
  Object.defineProperty(navigator, 'clipboard', {
    value: { writeText: vi.fn() },
    configurable: true,
  });
});

beforeEach(() => {
  mocks.getBootstrapKey.mockReset();
  mocks.generateBootstrapKey.mockReset();
  mocks.revokeBootstrapKey.mockReset();
  mocks.emailBootstrapKey.mockReset();
  mocks.getBootstrapKey.mockRejectedValue({ response: { status: 404 } });
  Object.defineProperty(navigator, 'clipboard', {
    value: { writeText: vi.fn().mockResolvedValue(undefined) },
    configurable: true,
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

const baseProps = {
  isOpen: true,
  onClose: vi.fn(),
  siteId: 'site-1',
  siteName: 'Head Office',
};

describe('BootstrapKeyDialog', () => {
  it('renders nothing when closed', () => {
    const { container } = render(<BootstrapKeyDialog {...baseProps} isOpen={false} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('loads and displays an existing key, copies it, regenerates it, and revokes it', async () => {
    mocks.getBootstrapKey.mockResolvedValue({ data: { bootstrap_key: 'KEY-OLD' } });
    mocks.generateBootstrapKey.mockResolvedValue({ data: { bootstrap_key: 'KEY-NEW' } });
    mocks.revokeBootstrapKey.mockResolvedValue({});
    render(<BootstrapKeyDialog {...baseProps} />);

    expect(await screen.findByText('KEY-OLD')).toBeInTheDocument();
    expect(mocks.getBootstrapKey).toHaveBeenCalledWith('site-1');

    const copyButton = screen.getByText('KEY-OLD').parentElement.querySelector('button');
    fireEvent.click(copyButton);
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith('KEY-OLD'));
    expect(copyButton.querySelector('.lucide-check')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Regenerate' }));
    expect(await screen.findByText('KEY-NEW')).toBeInTheDocument();
    expect(mocks.generateBootstrapKey).toHaveBeenCalledWith('site-1');

    fireEvent.click(screen.getByRole('button', { name: /Revoke/ }));
    expect(await screen.findByText(/No bootstrap key configured/)).toBeInTheDocument();
    expect(mocks.revokeBootstrapKey).toHaveBeenCalledWith('site-1');
  });

  it('shows the empty state when no key exists and generates one', async () => {
    mocks.generateBootstrapKey.mockResolvedValue({ data: { bootstrap_key: 'KEY-GEN' } });
    render(<BootstrapKeyDialog {...baseProps} />);

    expect(await screen.findByText(/No bootstrap key configured/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Generate Bootstrap Key/ }));
    expect(await screen.findByText('KEY-GEN')).toBeInTheDocument();
  });

  it('reports errors while loading a key', async () => {
    mocks.getBootstrapKey.mockRejectedValue({
      response: { data: { detail: 'Key service unavailable' } },
    });
    render(<BootstrapKeyDialog {...baseProps} />);

    expect(await screen.findByText('Key service unavailable')).toBeInTheDocument();
  });

  it('reports generation failures and empty key responses', async () => {
    mocks.generateBootstrapKey.mockRejectedValue({ message: 'generation failed' });
    render(<BootstrapKeyDialog {...baseProps} />);
    await screen.findByText(/No bootstrap key configured/);

    fireEvent.click(screen.getByRole('button', { name: /Generate Bootstrap Key/ }));
    expect(await screen.findByText('generation failed')).toBeInTheDocument();

    mocks.generateBootstrapKey.mockResolvedValue({ data: {} });
    fireEvent.click(screen.getByRole('button', { name: /Generate Bootstrap Key/ }));
    expect(
      await screen.findByText('The backend did not return a key. Please try again.')
    ).toBeInTheDocument();
  });

  it('reports revoke failures and keeps the key visible', async () => {
    mocks.getBootstrapKey.mockResolvedValue({ data: { bootstrap_key: 'KEY-1' } });
    mocks.revokeBootstrapKey.mockRejectedValue({
      response: { data: { detail: 'Cannot revoke' } },
    });
    render(<BootstrapKeyDialog {...baseProps} />);
    await screen.findByText('KEY-1');

    fireEvent.click(screen.getByRole('button', { name: /Revoke/ }));

    expect(await screen.findByText('Cannot revoke')).toBeInTheDocument();
    expect(screen.getByText('KEY-1')).toBeInTheDocument();
  });

  it('reports clipboard failures', async () => {
    mocks.getBootstrapKey.mockResolvedValue({ data: { bootstrap_key: 'KEY-1' } });
    navigator.clipboard.writeText.mockRejectedValue(new Error('denied'));
    render(<BootstrapKeyDialog {...baseProps} />);
    await screen.findByText('KEY-1');

    const copyButton = screen.getByText('KEY-1').parentElement.querySelector('button');
    fireEvent.click(copyButton);

    expect(
      await screen.findByText('Could not copy to clipboard. Select the key manually.')
    ).toBeInTheDocument();
  });

  it('closes from Done or Cancel after resetting state', async () => {
    const onClose = vi.fn();
    mocks.getBootstrapKey.mockResolvedValue({ data: { bootstrap_key: 'KEY-1' } });
    render(<BootstrapKeyDialog {...baseProps} onClose={onClose} />);
    await screen.findByText('KEY-1');

    fireEvent.click(screen.getByRole('button', { name: 'Done' }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('renders the cancel action when no key exists', async () => {
    const onClose = vi.fn();
    render(<BootstrapKeyDialog {...baseProps} onClose={onClose} />);
    await screen.findByText(/No bootstrap key configured/);

    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('opens the email enrolment dialog when a key exists', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({ ok: false, status: 404, text: async () => '' }))
    );
    mocks.getBootstrapKey.mockResolvedValue({ data: { bootstrap_key: 'KEY-1' } });
    render(<BootstrapKeyDialog {...baseProps} />);
    await screen.findByText('KEY-1');

    fireEvent.click(screen.getByRole('button', { name: /Email enrolment details/i }));

    expect(
      await screen.findByRole('heading', { name: /Email Enrolment Details/i })
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/Device owner email/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Send Enrolment Email/i })).toBeDisabled();
  });
});
