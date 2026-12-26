import { describe, it, expect, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  createRoot: vi.fn(),
  render: vi.fn(),
}));

vi.mock('react-dom/client', () => ({
  createRoot: (...args) => mocks.createRoot(...args),
}));

vi.mock('./index.css', () => ({}));

vi.mock('./App.jsx', () => ({
  default: () => null,
}));

describe('main entrypoint', () => {
  it('mounts the app into the root element', async () => {
    mocks.createRoot.mockReturnValue({ render: mocks.render });
    document.body.innerHTML = '<div id="root"></div>';

    await import('./main.jsx');

    expect(mocks.createRoot).toHaveBeenCalledWith(document.getElementById('root'));
    expect(mocks.render).toHaveBeenCalledTimes(1);
  });
});
