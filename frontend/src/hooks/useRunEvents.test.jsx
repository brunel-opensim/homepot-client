import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';

let sources = [];

class MockEventSource {
  constructor(url) {
    this.url = url;
    this.listeners = {};
    this.closed = false;
    sources.push(this);
  }

  addEventListener(type, listener) {
    this.listeners[type] = listener;
  }

  emit(type, event) {
    const listener = this.listeners[type];
    if (listener) listener(event);
  }

  close() {
    this.closed = true;
  }
}

vi.stubGlobal('EventSource', MockEventSource);

import { useRunEvents } from './useRunEvents';

beforeEach(() => {
  sources = [];
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.stubGlobal('EventSource', MockEventSource);
});

describe('useRunEvents', () => {
  it('does not open a stream without a session and run id', () => {
    const { result } = renderHook(() => useRunEvents(null, null));

    expect(sources).toHaveLength(0);
    expect(result.current.events).toEqual([]);
    expect(result.current.latest).toBeNull();
    expect(result.current.connected).toBe(false);
    expect(result.current.error).toBeNull();

    act(() => {
      result.current.close();
    });
  });

  it('connects, parses events, tracks errors, and closes cleanly', async () => {
    const { result, unmount } = renderHook(() => useRunEvents('sess 1', 'run/2'));

    expect(sources).toHaveLength(1);
    const es = sources[0];
    expect(es.url).toContain('/api/v1/investigations/sess%201/runs/run%2F2/events');

    act(() => {
      es.onopen();
    });
    expect(result.current.connected).toBe(true);
    expect(result.current.error).toBeNull();

    act(() => {
      es.onmessage({
        type: 'message',
        data: JSON.stringify({ seq: 2, text: 'hello' }),
        lastEventId: 'evt-2',
      });
    });

    await waitFor(() => expect(result.current.events).toHaveLength(1));
    expect(result.current.events[0]).toEqual({
      id: 'evt-2',
      type: 'message',
      data: { seq: 2, text: 'hello' },
      seq: 2,
    });
    expect(result.current.latest).toEqual(result.current.events[0]);

    act(() => {
      es.emit('run_started', { type: 'run_started', data: 'not-json', lastEventId: '' });
    });

    await waitFor(() => expect(result.current.events).toHaveLength(2));
    expect(result.current.events[1]).toEqual({
      id: '3',
      type: 'run_started',
      data: { raw: 'not-json' },
      seq: 3,
    });

    act(() => {
      es.emit('cancelled', {
        type: 'cancelled',
        data: JSON.stringify({ seq: 1 }),
        lastEventId: 'late-1',
      });
    });
    await waitFor(() => expect(result.current.events).toHaveLength(3));
    expect(result.current.events[2].seq).toBe(1);

    act(() => {
      es.emit('completed', {
        type: 'completed',
        data: JSON.stringify({}),
        lastEventId: 'late-2',
      });
    });
    await waitFor(() => expect(result.current.events).toHaveLength(4));
    expect(result.current.events[3].seq).toBe(4);

    act(() => {
      es.onerror();
    });
    expect(result.current.connected).toBe(false);
    expect(result.current.error).toBe('Connection lost; retrying...');

    act(() => {
      result.current.close();
    });
    expect(es.closed).toBe(true);
    expect(result.current.connected).toBe(false);

    unmount();
  });

  it('closes the stream on unmount', () => {
    const { unmount } = renderHook(() => useRunEvents('session', 'run'));
    const es = sources[0];

    unmount();

    expect(es.closed).toBe(true);
  });
});
