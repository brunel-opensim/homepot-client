import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const mocks = vi.hoisted(() => ({
  emailBootstrapKey: vi.fn(),
}));

vi.mock('@/services/api', () => ({
  default: {
    sites: {
      emailBootstrapKey: (...args) => mocks.emailBootstrapKey(...args),
    },
  },
}));

import EmailBootstrapKeyDialog from './EmailBootstrapKeyDialog';

const WINDOWS_FEED = `version: 0.3.67
files:
  - url: homepot-agent-0.3.67-windows-x64.exe
    size: 128115209
  - url: homepot-agent-0.3.67-windows-x64.msi
    size: 128000000
path: homepot-agent-0.3.67-windows-x64.exe
`;

const MAC_FEED = `version: 0.3.67
files:
  - url: homepot-agent-0.3.67-macos-arm64.zip
    size: 151533029
  - url: homepot-agent-0.3.67-macos-arm64.dmg
    size: 151666822
path: homepot-agent-0.3.67-macos-arm64.zip
`;

function stubFetch({ feeds = {} } = {}) {
  return vi.fn(async (url) => {
    const target = String(url);
    for (const [name, body] of Object.entries(feeds)) {
      if (target.endsWith(`/${name}`)) {
        return { ok: true, status: 200, text: async () => body };
      }
    }
    return { ok: true, status: 200, text: async () => '<!doctype html><html></html>' };
  });
}

const baseProps = {
  isOpen: true,
  onClose: vi.fn(),
  siteId: 'SITE-TTD2-4CFB',
  siteName: 'Dealdio Site 1',
  bootstrapKey: 'KEY-CURRENT',
};

beforeEach(() => {
  mocks.emailBootstrapKey.mockReset();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('EmailBootstrapKeyDialog', () => {
  it('renders nothing when closed', () => {
    const { container } = render(<EmailBootstrapKeyDialog {...baseProps} isOpen={false} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('loads published installers and sends the selected download and message', async () => {
    vi.stubGlobal(
      'fetch',
      stubFetch({ feeds: { 'latest.yml': WINDOWS_FEED, 'latest-mac.yml': MAC_FEED } })
    );
    mocks.emailBootstrapKey.mockResolvedValue({ status: 'success' });

    render(<EmailBootstrapKeyDialog {...baseProps} />);

    const select = await screen.findByLabelText(/Installer to include/i);
    await waitFor(() => expect(select).not.toBeDisabled());

    // The preferred installer for each platform is listed first.
    const options = Array.from(select.options).map((option) => option.value);
    expect(options).toEqual([
      '/downloads/homepot-agent-0.3.67-windows-x64.exe',
      '/downloads/homepot-agent-0.3.67-windows-x64.msi',
      '/downloads/homepot-agent-0.3.67-macos-arm64.dmg',
      '/downloads/homepot-agent-0.3.67-macos-arm64.zip',
    ]);

    fireEvent.change(select, {
      target: { value: '/downloads/homepot-agent-0.3.67-macos-arm64.dmg' },
    });
    fireEvent.change(screen.getByLabelText(/Device owner email/i), {
      target: { value: 'owner@example.com' },
    });
    fireEvent.change(screen.getByLabelText(/Device or owner label/i), {
      target: { value: 'Front counter tablet' },
    });
    fireEvent.change(screen.getByLabelText(/Message from technician/i), {
      target: { value: 'Install after 5pm.' },
    });

    expect(screen.getByText('/downloads/homepot-agent-0.3.67-macos-arm64.dmg')).toBeInTheDocument();
    expect(screen.getByText(/Front counter tablet/)).toBeInTheDocument();
    expect(screen.getByLabelText(/Message from technician/i)).toHaveValue('Install after 5pm.');
    expect(screen.getByText(/Technician message:/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Send Enrolment Email/i }));

    await waitFor(() =>
      expect(mocks.emailBootstrapKey).toHaveBeenCalledWith('SITE-TTD2-4CFB', {
        recipient_email: 'owner@example.com',
        download_path: '/downloads/homepot-agent-0.3.67-macos-arm64.dmg',
        device_label: 'Front counter tablet',
        custom_message: 'Install after 5pm.',
      })
    );
    expect(await screen.findByText(/Enrolment details sent to/i)).toBeInTheDocument();
    expect(screen.getByText('owner@example.com')).toBeInTheDocument();
  });

  it('omits optional fields when they are left blank', async () => {
    vi.stubGlobal('fetch', stubFetch({ feeds: { 'latest.yml': WINDOWS_FEED } }));
    mocks.emailBootstrapKey.mockResolvedValue({ status: 'success' });

    render(<EmailBootstrapKeyDialog {...baseProps} />);
    const select = await screen.findByLabelText(/Installer to include/i);
    await waitFor(() => expect(select).not.toBeDisabled());
    fireEvent.change(screen.getByLabelText(/Device owner email/i), {
      target: { value: 'owner@example.com' },
    });
    fireEvent.change(screen.getByLabelText(/Device or owner label/i), {
      target: { value: '   ' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Send Enrolment Email/i }));

    await waitFor(() =>
      expect(mocks.emailBootstrapKey).toHaveBeenCalledWith('SITE-TTD2-4CFB', {
        recipient_email: 'owner@example.com',
        download_path: '/downloads/homepot-agent-0.3.67-windows-x64.exe',
      })
    );
  });

  it('shows backend errors and allows retrying', async () => {
    vi.stubGlobal('fetch', stubFetch({ feeds: { 'latest.yml': WINDOWS_FEED } }));
    mocks.emailBootstrapKey.mockRejectedValue({
      response: { data: { detail: 'Email delivery is not configured' } },
    });

    render(<EmailBootstrapKeyDialog {...baseProps} />);
    const select = await screen.findByLabelText(/Installer to include/i);
    await waitFor(() => expect(select).not.toBeDisabled());
    fireEvent.change(screen.getByLabelText(/Device owner email/i), {
      target: { value: 'owner@example.com' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Send Enrolment Email/i }));

    expect(await screen.findByText('Email delivery is not configured')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Send Enrolment Email/i })).not.toBeDisabled();
  });

  it('disables sending when no installers are published', async () => {
    vi.stubGlobal('fetch', stubFetch());

    render(<EmailBootstrapKeyDialog {...baseProps} />);

    expect(await screen.findByText(/No installers are published yet/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Send Enrolment Email/i })).toBeDisabled();
  });
});
