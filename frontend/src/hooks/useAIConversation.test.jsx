import { describe, it, expect, vi, beforeEach, afterEach, beforeAll } from 'vitest';
import { renderHook, act, waitFor } from '@testing-library/react';

const mocks = vi.hoisted(() => ({
  ai: {
    query: vi.fn(),
    cancel: vi.fn(),
    getProvider: vi.fn(),
    setProvider: vi.fn(),
  },
  investigations: {
    create: vi.fn(),
    createRun: vi.fn(),
    updateRun: vi.fn(),
  },
  aiProposals: {
    get: vi.fn(),
  },
  authState: {
    user: { role: 'Admin', isAdmin: true },
  },
  runEventsState: {
    events: [],
  },
}));

vi.mock('@/services/api', () => ({
  default: {
    ai: mocks.ai,
    investigations: mocks.investigations,
    aiProposals: mocks.aiProposals,
  },
}));

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => mocks.authState,
}));

vi.mock('@/hooks/useRunEvents', () => ({
  useRunEvents: () => ({
    events: mocks.runEventsState.events,
    latest: null,
    connected: false,
    error: null,
    close: vi.fn(),
  }),
}));

import { useAIConversation } from './useAIConversation';

const provider = { current: 'ollama', model: 'llama3.2' };

function baseQueryResult(overrides = {}) {
  return {
    response: 'All devices are online.',
    trust: {
      trust_mode: 'grounded',
      gates: [{ name: 'A' }],
    },
    routing: {
      requested: 'auto',
      resolved: 'diagnostic',
      reason: 'status query',
    },
    sources: ['docs/device-status.md'],
    proposal: {
      plan_id: 'plan-1',
      status: 'succeeded',
    },
    agentic: {
      tools_called: [
        { tool: 'get_device_status', iteration: 1 },
        { tool: 'custom_tool', iteration: 2 },
      ],
    },
    ...overrides,
  };
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function askEvent() {
  return { preventDefault: vi.fn() };
}

async function ask(result, text = 'How are devices doing?') {
  act(() => {
    result.current.setQuery(text);
  });
  await act(async () => {
    await result.current.handleAsk(askEvent());
  });
}

async function startPendingAsk(result, text = 'How are devices doing?') {
  const pendingQuery = deferred();
  mocks.ai.query.mockReturnValue(pendingQuery.promise);
  act(() => {
    result.current.setQuery(text);
  });
  let pending;
  await act(async () => {
    pending = result.current.handleAsk(askEvent());
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(mocks.ai.query).toHaveBeenCalled();
  return { pendingQuery, pending };
}

beforeAll(() => {
  Object.defineProperty(navigator, 'clipboard', {
    value: { writeText: vi.fn() },
    configurable: true,
  });
});

beforeEach(() => {
  localStorage.clear();
  mocks.ai.query.mockReset();
  mocks.ai.cancel.mockReset();
  mocks.ai.getProvider.mockReset();
  mocks.ai.setProvider.mockReset();
  mocks.investigations.create.mockReset();
  mocks.investigations.createRun.mockReset();
  mocks.investigations.updateRun.mockReset();
  mocks.aiProposals.get.mockReset();
  mocks.authState.user = { role: 'Admin', isAdmin: true };
  mocks.runEventsState.events = [];
  navigator.clipboard.writeText.mockReset();

  // Default to an unresolved provider lookup unless a test needs the response,
  // so background state updates do not leak past the assertions.
  mocks.ai.getProvider.mockReturnValue(new Promise(() => {}));
  mocks.ai.cancel.mockResolvedValue({ cancelled: true });
  mocks.investigations.create.mockResolvedValue({ data: { session_id: 'session-1' } });
  mocks.investigations.createRun.mockResolvedValue({ data: { run_id: 'run-1' } });
  mocks.investigations.updateRun.mockResolvedValue({});
  mocks.aiProposals.get.mockResolvedValue({
    data: { status: 'succeeded', risk_tier: 'low' },
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('useAIConversation initialization', () => {
  it('hydrates draft, thread, provider, and persisted settings', async () => {
    mocks.ai.getProvider.mockResolvedValue({ data: provider });
    localStorage.setItem('homepot_ai_query', 'stored question');
    localStorage.setItem('homepot_ai_response', 'stored answer');
    localStorage.setItem('homepot_ai_trust', JSON.stringify({ trust_mode: 'informational' }));
    localStorage.setItem('homepot_ai_mode', 'diagnostic');
    localStorage.setItem('homepot_ai_sources', JSON.stringify(['docs/a.md']));
    localStorage.setItem('homepot_ai_proposal', JSON.stringify({ plan_id: 'stored-plan' }));
    localStorage.setItem(
      'homepot_ai_thread',
      JSON.stringify([{ role: 'user', content: 'earlier message' }])
    );
    localStorage.setItem('homepot_ai_session', 'session-stored');

    const { result } = renderHook(() => useAIConversation());

    expect(result.current.query).toBe('stored question');
    expect(result.current.response).toBe('stored answer');
    expect(result.current.trust).toEqual({ trust_mode: 'informational' });
    expect(result.current.mode).toBe('diagnostic');
    expect(result.current.sources).toEqual(['docs/a.md']);
    expect(result.current.proposal).toEqual({ plan_id: 'stored-plan' });
    expect(result.current.messages).toEqual([{ role: 'user', content: 'earlier message' }]);
    expect(result.current.isKnowledge).toBe(true);

    await waitFor(() => expect(result.current.llmProvider).toEqual(provider));
    expect(mocks.ai.getProvider).toHaveBeenCalledTimes(1);
  });

  it('exposes compact and workspace variants and the routing mode list', () => {
    const { result, rerender } = renderHook(({ variant }) => useAIConversation(variant), {
      initialProps: { variant: 'workspace' },
    });

    expect(result.current.variant).toBe('workspace');
    expect(result.current.isWorkspace).toBe(true);
    expect(result.current.aiModes.map((mode) => mode.id)).toEqual([
      'auto',
      'knowledge',
      'fleet_summary',
      'diagnostic',
    ]);
    expect(result.current.suggestedPrompts).toContain('Show recent anomalies');

    rerender({ variant: 'compact' });
    expect(result.current.variant).toBe('compact');
    expect(result.current.isWorkspace).toBe(false);
  });

  it('falls back to empty values when persisted JSON is invalid', () => {
    localStorage.setItem('homepot_ai_thread', '{bad json');
    localStorage.setItem('homepot_ai_sources', '[broken');

    const { result } = renderHook(() => useAIConversation());

    expect(result.current.messages).toEqual([]);
    expect(result.current.sources).toEqual([]);
  });

  it('persists draft and mode changes to localStorage', () => {
    const { result } = renderHook(() => useAIConversation());

    act(() => {
      result.current.setQuery('new draft');
      result.current.setMode('knowledge');
    });

    expect(localStorage.getItem('homepot_ai_query')).toBe('new draft');
    expect(localStorage.getItem('homepot_ai_mode')).toBe('knowledge');
  });
});

describe('useAIConversation handleAsk', () => {
  it('creates an investigation session/run and forwards history, role, mode, and agentic flag', async () => {
    const history = Array.from({ length: 6 }, (_, index) => ({
      role: index % 2 === 0 ? 'user' : 'assistant',
      content: `message ${index}`,
    }));
    localStorage.setItem('homepot_ai_thread', JSON.stringify(history));
    const proposalListener = vi.fn();
    window.addEventListener('ai:proposal-created', proposalListener);
    mocks.ai.getProvider.mockResolvedValue({ data: provider });
    mocks.ai.query.mockResolvedValue(baseQueryResult());

    const { result } = renderHook(() => useAIConversation());
    await waitFor(() => expect(result.current.llmProvider).toEqual(provider));

    await ask(result, 'What is online?');

    expect(mocks.investigations.create).toHaveBeenCalledWith(null, null, null);
    expect(mocks.investigations.createRun).toHaveBeenCalledWith('session-1', null, 'running');
    expect(mocks.ai.query).toHaveBeenCalledWith(
      'What is online?',
      null,
      'Admin',
      null,
      expect.any(AbortSignal),
      expect.any(String),
      history.slice(-5).map((message) => ({
        role: message.role,
        content: message.content,
      })),
      'session-1',
      'run-1',
      true
    );

    expect(result.current.response).toBe('All devices are online.');
    expect(result.current.trust).toEqual({
      trust_mode: 'grounded',
      gates: [{ name: 'A' }],
    });
    expect(result.current.routing).toEqual({
      requested: 'auto',
      resolved: 'diagnostic',
      reason: 'status query',
    });
    expect(result.current.sources).toEqual(['docs/device-status.md']);
    expect(result.current.proposal).toEqual({ plan_id: 'plan-1', status: 'succeeded' });
    expect(result.current.toolCalls).toEqual([
      { key: 'tool-get_device_status-1', label: 'Checking device status' },
      { key: 'tool-custom_tool-2', label: 'custom_tool' },
    ]);
    expect(result.current.replaying).toBe(true);
    expect(result.current.query).toBe('');
    expect(result.current.loading).toBe(false);
    expect(result.current.messages).toHaveLength(8);
    expect(result.current.messages[6]).toEqual({
      role: 'user',
      content: 'What is online?',
    });
    expect(result.current.messages[7]).toMatchObject({
      role: 'assistant',
      content: 'All devices are online.',
      provider: 'ollama',
      model: 'llama3.2',
      proposal: { plan_id: 'plan-1', status: 'succeeded' },
      toolCalls: expect.arrayContaining([
        { key: 'tool-get_device_status-1', label: 'Checking device status' },
      ]),
    });
    expect(typeof result.current.messages[7].elapsedMs).toBe('number');
    expect(mocks.investigations.updateRun).toHaveBeenCalledWith('session-1', 'run-1', {
      status: 'completed',
    });
    expect(proposalListener).toHaveBeenCalledTimes(1);
    expect(proposalListener.mock.calls[0][0].detail).toEqual({
      plan_id: 'plan-1',
      status: 'succeeded',
    });
    expect(localStorage.getItem('homepot_ai_query')).toBe('');
    expect(JSON.parse(localStorage.getItem('homepot_ai_thread'))).toHaveLength(8);
    window.removeEventListener('ai:proposal-created', proposalListener);
  });

  it('reuses an existing investigation session and skips session creation', async () => {
    localStorage.setItem('homepot_ai_session', 'session-existing');
    mocks.ai.query.mockResolvedValue(baseQueryResult());

    const { result } = renderHook(() => useAIConversation());

    await ask(result);

    expect(mocks.investigations.create).not.toHaveBeenCalled();
    expect(mocks.investigations.createRun).toHaveBeenCalledWith(
      'session-existing',
      null,
      'running'
    );
    expect(mocks.ai.query.mock.calls[0][7]).toBe('session-existing');
    expect(mocks.ai.query.mock.calls[0][8]).toBe('run-1');
  });

  it('falls back to Client role and forwards an explicit mode', async () => {
    mocks.authState.user = {};
    mocks.ai.query.mockResolvedValue(baseQueryResult());

    const { result } = renderHook(() => useAIConversation());
    act(() => {
      result.current.setMode('diagnostic');
    });

    await ask(result, 'Investigate');

    expect(mocks.ai.query.mock.calls[0][2]).toBe('Client');
    expect(mocks.ai.query.mock.calls[0][3]).toBe('diagnostic');
  });

  it('derives the Admin role from isAdmin when the user has no role', async () => {
    mocks.authState.user = { isAdmin: true };
    mocks.ai.query.mockResolvedValue(baseQueryResult());

    const { result } = renderHook(() => useAIConversation());

    await ask(result);

    expect(mocks.ai.query.mock.calls[0][2]).toBe('Admin');
    expect(mocks.ai.query.mock.calls[0][3]).toBeNull();
  });

  it('ignores an empty query without calling the API', async () => {
    const { result } = renderHook(() => useAIConversation());

    await act(async () => {
      await result.current.handleAsk(askEvent());
    });

    expect(mocks.investigations.create).not.toHaveBeenCalled();
    expect(mocks.ai.query).not.toHaveBeenCalled();
  });

  it('ignores a second submission while a query is already loading', async () => {
    const { result } = renderHook(() => useAIConversation());
    const { pendingQuery, pending } = await startPendingAsk(result);

    expect(result.current.loading).toBe(true);
    await act(async () => {
      await result.current.handleAsk(askEvent());
    });
    expect(mocks.ai.query).toHaveBeenCalledTimes(1);

    await act(async () => {
      pendingQuery.resolve(baseQueryResult());
      await pending;
    });
  });

  it('continues the query when investigation session creation fails', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    mocks.investigations.create.mockRejectedValue(new Error('session failed'));
    mocks.ai.query.mockResolvedValue(baseQueryResult());

    const { result } = renderHook(() => useAIConversation());

    await ask(result);

    expect(warn).toHaveBeenCalledWith('Failed to create investigation session:', expect.any(Error));
    expect(mocks.investigations.createRun).not.toHaveBeenCalled();
    expect(mocks.ai.query.mock.calls[0][7]).toBeNull();
    expect(mocks.ai.query.mock.calls[0][8]).toBeNull();
    expect(mocks.investigations.updateRun).not.toHaveBeenCalled();
  });

  it('continues the query when investigation run creation fails', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    mocks.investigations.createRun.mockRejectedValue(new Error('run failed'));
    mocks.ai.query.mockResolvedValue(baseQueryResult());

    const { result } = renderHook(() => useAIConversation());

    await ask(result);

    expect(warn).toHaveBeenCalledWith('Failed to create investigation run:', expect.any(Error));
    expect(mocks.ai.query.mock.calls[0][7]).toBe('session-1');
    expect(mocks.ai.query.mock.calls[0][8]).toBeNull();
    expect(mocks.investigations.updateRun).not.toHaveBeenCalled();
  });

  it('marks a cancelled query without setting an error', async () => {
    mocks.ai.query.mockRejectedValue({ code: 'ERR_CANCELED' });

    const { result } = renderHook(() => useAIConversation());

    await ask(result);

    expect(result.current.cancelled).toBe(true);
    expect(result.current.error).toBeNull();
    expect(result.current.loading).toBe(false);
    expect(mocks.investigations.updateRun).toHaveBeenCalledWith('session-1', 'run-1', {
      status: 'cancelled',
    });
  });

  it('records a non-cancel query failure with a friendly message', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const failure = { response: { status: 503, data: {}, headers: { 'retry-after': '5' } } };
    mocks.ai.query.mockRejectedValue(failure);

    const { result } = renderHook(() => useAIConversation());

    await ask(result);

    expect(errorSpy).toHaveBeenCalledWith('AI Query failed:', failure);
    expect(result.current.error).toContain('The AI assistant is busy answering another question');
    expect(result.current.error).toContain('5 seconds');
    expect(result.current.cancelled).toBe(false);
    expect(result.current.loading).toBe(false);
    expect(mocks.investigations.updateRun).toHaveBeenCalledWith('session-1', 'run-1', {
      status: 'failed',
      error: result.current.error,
    });
  });
});

describe('useAIConversation controls', () => {
  it('cancels the server query and aborts the request', async () => {
    const { result } = renderHook(() => useAIConversation());
    const { pendingQuery, pending } = await startPendingAsk(result);
    const queryId = mocks.ai.query.mock.calls[0][5];
    const signal = mocks.ai.query.mock.calls[0][4];

    await act(async () => {
      result.current.handleCancel();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(mocks.ai.cancel).toHaveBeenCalledWith(queryId);
    expect(signal.aborted).toBe(true);
    expect(result.current.cancelConfirmed).toBe(true);

    await act(async () => {
      pendingQuery.resolve(baseQueryResult());
      await pending;
    });
  });

  it('sets cancelConfirmed false when the server reports nothing was cancelled', async () => {
    mocks.ai.cancel.mockResolvedValue({ cancelled: false });
    const { result } = renderHook(() => useAIConversation());
    const { pendingQuery, pending } = await startPendingAsk(result);

    await act(async () => {
      result.current.handleCancel();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(result.current.cancelConfirmed).toBe(false);

    await act(async () => {
      pendingQuery.resolve(baseQueryResult());
      await pending;
    });
  });

  it('sets cancelConfirmed false when the cancel request fails', async () => {
    mocks.ai.cancel.mockRejectedValue(new Error('offline'));
    const { result } = renderHook(() => useAIConversation());
    const { pendingQuery, pending } = await startPendingAsk(result);

    await act(async () => {
      result.current.handleCancel();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(result.current.cancelConfirmed).toBe(false);

    await act(async () => {
      pendingQuery.resolve(baseQueryResult());
      await pending;
    });
  });

  it('cancels an in-flight query on unmount', async () => {
    const { result, unmount } = renderHook(() => useAIConversation());
    const { pendingQuery, pending } = await startPendingAsk(result);
    const queryId = mocks.ai.query.mock.calls[0][5];
    const signal = mocks.ai.query.mock.calls[0][4];

    await act(async () => {
      unmount();
      await Promise.resolve();
    });

    expect(mocks.ai.cancel).toHaveBeenCalledWith(queryId);
    expect(signal.aborted).toBe(true);

    await act(async () => {
      pendingQuery.resolve(baseQueryResult());
      await pending;
    });
  });

  it('switches the LLM provider and updates the loading flag', async () => {
    const nextProvider = { current: 'openai', model: 'gpt-4o-mini' };
    mocks.ai.getProvider.mockResolvedValue({ data: provider });
    mocks.ai.setProvider.mockResolvedValue({ data: nextProvider });

    const { result } = renderHook(() => useAIConversation());
    await waitFor(() => expect(result.current.llmProvider).toEqual(provider));

    await act(async () => {
      await result.current.handleSwitchProvider('openai');
    });

    expect(mocks.ai.setProvider).toHaveBeenCalledWith('openai');
    expect(result.current.llmProvider).toEqual(nextProvider);
    expect(result.current.llmSwitching).toBe(false);
  });

  it('keeps the current provider and logs when switching fails', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const failure = new Error('provider rejected');
    mocks.ai.getProvider.mockResolvedValue({ data: provider });
    mocks.ai.setProvider.mockRejectedValue(failure);

    const { result } = renderHook(() => useAIConversation());
    await waitFor(() => expect(result.current.llmProvider).toEqual(provider));

    await act(async () => {
      await result.current.handleSwitchProvider('openai');
    });

    expect(errorSpy).toHaveBeenCalledWith('Failed to switch LLM provider:', failure);
    expect(result.current.llmProvider).toEqual(provider);
    expect(result.current.llmSwitching).toBe(false);
  });

  it('clears conversation state and persisted keys', async () => {
    mocks.ai.query.mockResolvedValue(baseQueryResult());
    const { result } = renderHook(() => useAIConversation());
    await ask(result);

    act(() => {
      result.current.handleGateReplayDone();
    });
    expect(result.current.replaying).toBe(false);

    act(() => {
      result.current.clearHistory();
    });

    expect(result.current.query).toBe('');
    expect(result.current.response).toBeNull();
    expect(result.current.trust).toBeNull();
    expect(result.current.routing).toBeNull();
    expect(result.current.sources).toEqual([]);
    expect(result.current.proposal).toBeNull();
    expect(result.current.messages).toEqual([]);
    expect(result.current.replaying).toBe(false);
    expect(result.current.error).toBeNull();
    expect(result.current.cancelled).toBe(false);
    expect(localStorage.getItem('homepot_ai_query')).toBeNull();
    expect(localStorage.getItem('homepot_ai_response')).toBeNull();
    expect(localStorage.getItem('homepot_ai_trust')).toBeNull();
    expect(localStorage.getItem('homepot_ai_sources')).toBeNull();
    expect(localStorage.getItem('homepot_ai_proposal')).toBeNull();
    expect(localStorage.getItem('homepot_ai_thread')).toBeNull();
    expect(localStorage.getItem('homepot_ai_session')).toBeNull();
  });

  it('copies the response and resets copied after two seconds', () => {
    localStorage.setItem('homepot_ai_response', 'Copy me');
    const { result } = renderHook(() => useAIConversation());
    expect(result.current.response).toBe('Copy me');

    vi.useFakeTimers();
    act(() => {
      result.current.handleCopy();
    });
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('Copy me');
    expect(result.current.copied).toBe(true);

    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(result.current.copied).toBe(false);
  });

  it('does nothing when copying without a response', () => {
    const { result } = renderHook(() => useAIConversation());

    act(() => {
      result.current.handleCopy();
    });

    expect(navigator.clipboard.writeText).not.toHaveBeenCalled();
    expect(result.current.copied).toBe(false);
  });
});

describe('useAIConversation SSE activity and proposal polling', () => {
  it('maps lifecycle events into activity steps and accumulates streamed text', async () => {
    mocks.runEventsState.events = [
      { seq: 1, type: 'run_started', data: {} },
      { seq: 2, type: 'gates_complete', data: { failed_gate: 'C' } },
      { seq: 3, type: 'gates_complete', data: {} },
      { seq: 4, type: 'llm_started', data: { mode: 'agentic' } },
      { seq: 5, type: 'llm_started', data: { mode: 'standard' } },
      { seq: 6, type: 'response_delta', data: { text: 'Hello ' } },
      { seq: 7, type: 'response_delta', data: { text: 'world' } },
      { seq: 8, type: 'unknown_event', data: {} },
      { id: 'event-9', data: { event: 'llm_complete' } },
    ];

    const { result } = renderHook(() => useAIConversation());

    await waitFor(() => expect(result.current.activity).toHaveLength(6));
    expect(result.current.activity).toEqual([
      { key: 'run_started-1', label: 'Starting investigation' },
      { key: 'gates_complete-2', label: 'Validation gate C did not pass' },
      { key: 'gates_complete-3', label: 'Validation gates passed' },
      { key: 'llm_started-4', label: 'Running agentic investigation' },
      { key: 'llm_started-5', label: 'Generating answer' },
      { key: 'llm_complete-event-9', label: 'Answer generated' },
    ]);
    expect(result.current.loadingMessage).toBe('Answer generated');
    expect(result.current.streamText).toBe('Hello world');
  });

  it('polls open proposals and updates the conversation thread', async () => {
    localStorage.setItem(
      'homepot_ai_thread',
      JSON.stringify([
        {
          role: 'assistant',
          content: 'Proposed a restart',
          proposal: { plan_id: 'plan-1', status: 'pending', risk_tier: 'high' },
        },
      ])
    );

    const { result } = renderHook(() => useAIConversation());

    await waitFor(() =>
      expect(result.current.messages[0].proposal).toEqual({
        plan_id: 'plan-1',
        status: 'succeeded',
        risk_tier: 'low',
      })
    );
    expect(mocks.aiProposals.get).toHaveBeenCalledWith('plan-1');
  });
});
