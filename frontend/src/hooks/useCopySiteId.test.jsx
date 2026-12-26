import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import useCopySiteId from './useCopySiteId';

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('useCopySiteId', () => {
  it('ignores sites without an id and leaves the clipboard untouched', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    });
    const { result } = renderHook(() => useCopySiteId());

    await act(async () => {
      await result.current.copySiteId(null);
      await result.current.copySiteId({});
    });

    expect(writeText).not.toHaveBeenCalled();
    expect(result.current.copiedSiteId).toBeNull();
  });

  it('copies the canonical site id, stops propagation, and clears feedback', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    });
    const { result } = renderHook(() => useCopySiteId());
    const event = { stopPropagation: vi.fn() };

    await act(async () => {
      await result.current.copySiteId({ site_id: 'SITE-1', id: 'fallback' }, event);
    });

    expect(event.stopPropagation).toHaveBeenCalledTimes(1);
    expect(writeText).toHaveBeenCalledWith('SITE-1');
    expect(result.current.copiedSiteId).toBe('SITE-1');

    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(result.current.copiedSiteId).toBeNull();
  });

  it('falls back to id and logs clipboard failures', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const writeText = vi.fn().mockRejectedValue(new Error('denied'));
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    });
    const { result } = renderHook(() => useCopySiteId());

    await act(async () => {
      await result.current.copySiteId({ id: 'SITE-FALLBACK' });
    });

    expect(writeText).toHaveBeenCalledWith('SITE-FALLBACK');
    expect(errorSpy).toHaveBeenCalledWith('Failed to copy site ID');
    expect(result.current.copiedSiteId).toBeNull();
  });
});
