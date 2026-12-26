import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import AskAIWidget from './AskAIWidget';
import api from '@/services/api';

vi.mock('@/services/api', () => ({
  default: {
    ai: {
      query: vi.fn(),
      cancel: vi.fn(),
      getProvider: vi
        .fn()
        .mockResolvedValue({ data: { current: 'ollama', healthy: true, model: 'llama3.2' } }),
      setProvider: vi
        .fn()
        .mockResolvedValue({ data: { current: 'ollama', healthy: true, model: 'llama3.2' } }),
    },
  },
}));

let mockUser = { role: 'Admin' };
vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ user: mockUser }),
}));

function modeGroup() {
  return screen.getByRole('combobox', { name: /ai query mode/i });
}

const knowledgeResult = {
  response: 'To enroll a device, ...',
  trust: {
    trust_mode: 'informational',
    trust_mode_label: 'Informational',
    trust_score: null,
    actionable: false,
    passed_gates: [],
    failed_gate: null,
    gates: [],
  },
  routing: {
    requested: 'knowledge',
    resolved: 'knowledge',
    reason: "how-to signal: 'how do'",
  },
  sources: ['docs/device-registration.md'],
};

const fleetSummaryResult = {
  response: 'There are 3 active devices, of which 1 is online.',
  trust: {
    trust_mode: 'grounded',
    trust_mode_label: 'Grounded LLM Interface',
    trust_score: 1,
    actionable: true,
    passed_gates: ['A', 'B', 'C'],
    failed_gate: null,
    gates: [],
  },
  routing: {
    requested: 'fleet_summary',
    resolved: 'fleet_summary',
    reason: "fleet summary signal: 'how many'",
  },
};

const diagnosticResult = {
  response: 'No devices are currently connected.',
  trust: {
    trust_mode: 'mode_1',
    trust_mode_label: 'Status Only',
    trust_score: 0,
    actionable: false,
    passed_gates: [],
    failed_gate: null,
    gates: [],
  },
  routing: {
    requested: 'auto',
    resolved: 'diagnostic',
    reason: "operational signal: 'status'",
  },
};

beforeEach(() => {
  vi.clearAllMocks();
  // The server reports whether it still had the query in flight to cancel.
  api.ai.cancel.mockResolvedValue({ cancelled: true });
  localStorage.clear();
});

describe('AskAIWidget mode selector (docs/ai-query-routing.md §6.1)', () => {
  it('defaults to Auto', () => {
    render(<AskAIWidget />);
    expect(modeGroup()).toHaveValue('auto');
  });

  it('sends an Auto query with no mode override', async () => {
    api.ai.query.mockResolvedValue(diagnosticResult);
    const user = userEvent.setup();
    render(<AskAIWidget />);

    await user.type(screen.getByRole('textbox'), 'What is the system status?');
    await user.click(screen.getByRole('button', { name: 'Send' }));

    expect(api.ai.query).toHaveBeenCalledWith(
      'What is the system status?',
      null,
      'Admin',
      null,
      expect.any(AbortSignal),
      expect.any(String),
      [],
      null,
      null,
      // Ask AI opts into the agent loop so action requests become proposals.
      true
    );
  });

  it('forwards the chosen mode and remembers it per session', async () => {
    api.ai.query.mockResolvedValue(knowledgeResult);
    const user = userEvent.setup();
    render(<AskAIWidget />);

    await user.selectOptions(modeGroup(), 'knowledge');
    await user.type(screen.getByRole('textbox'), 'How do I enroll a device?');
    await user.click(screen.getByRole('button', { name: 'Send' }));

    expect(api.ai.query).toHaveBeenCalledWith(
      'How do I enroll a device?',
      null,
      'Admin',
      'knowledge',
      expect.any(AbortSignal),
      expect.any(String),
      [],
      null,
      null,
      // Ask AI opts into the agent loop so action requests become proposals.
      true
    );
    expect(localStorage.getItem('homepot_ai_mode')).toBe('knowledge');
  });

  it('forwards an explicit Diagnostic override', async () => {
    api.ai.query.mockResolvedValue(diagnosticResult);
    const user = userEvent.setup();
    render(<AskAIWidget />);

    await user.selectOptions(modeGroup(), 'diagnostic');
    await user.type(screen.getByRole('textbox'), 'How do I enroll a device?');
    await user.click(screen.getByRole('button', { name: 'Send' }));

    expect(api.ai.query).toHaveBeenCalledWith(
      'How do I enroll a device?',
      null,
      'Admin',
      'diagnostic',
      expect.any(AbortSignal),
      expect.any(String),
      [],
      null,
      null,
      // Ask AI opts into the agent loop so action requests become proposals.
      true
    );
  });

  it('forwards an explicit Fleet summary override', async () => {
    api.ai.query.mockResolvedValue(fleetSummaryResult);
    const user = userEvent.setup();
    render(<AskAIWidget />);

    await user.selectOptions(modeGroup(), 'fleet_summary');
    await user.type(screen.getByRole('textbox'), 'How many devices are online?');
    await user.click(screen.getByRole('button', { name: 'Send' }));

    expect(api.ai.query).toHaveBeenCalledWith(
      'How many devices are online?',
      null,
      'Admin',
      'fleet_summary',
      expect.any(AbortSignal),
      expect.any(String),
      [],
      null,
      null,
      true
    );
  });

  it('shows a Fleet summary chip for inventory answers', async () => {
    api.ai.query.mockResolvedValue(fleetSummaryResult);
    const user = userEvent.setup();
    render(<AskAIWidget />);

    await user.type(screen.getByRole('textbox'), 'How many devices are online?');
    await user.click(screen.getByRole('button', { name: 'Send' }));

    const answer = await screen.findByRole('article', {
      name: 'HOMEPOT AI response',
    });
    expect(within(answer).getByText('Fleet summary')).toBeInTheDocument();
    expect(within(answer).queryByText('fleet_summary')).toBeNull();
  });

  it('shows a Knowledge chip (not the gate UI) for documentation answers', async () => {
    api.ai.query.mockResolvedValue(knowledgeResult);
    const user = userEvent.setup();
    render(<AskAIWidget />);

    await user.type(screen.getByRole('textbox'), 'How do I enroll a device?');
    await user.click(screen.getByRole('button', { name: 'Send' }));

    expect(await screen.findByText('Knowledge')).toBeInTheDocument();
    // The informational trust must not be rendered as a gate banner.
    expect(screen.queryByText('Informational')).toBeNull();
  });

  it('shows the real retrieved doc sources for knowledge answers', async () => {
    api.ai.query.mockResolvedValue(knowledgeResult);
    const user = userEvent.setup();
    render(<AskAIWidget />);

    await user.type(screen.getByRole('textbox'), 'How do I enroll a device?');
    await user.click(screen.getByRole('button', { name: 'Send' }));

    expect(await screen.findByText('docs/device-registration.md')).toBeInTheDocument();
    expect(localStorage.getItem('homepot_ai_sources')).toBe(
      JSON.stringify(['docs/device-registration.md'])
    );
  });

  it('does not show doc sources for diagnostic answers', async () => {
    api.ai.query.mockResolvedValue(diagnosticResult);
    const user = userEvent.setup();
    render(<AskAIWidget />);

    await user.type(screen.getByRole('textbox'), 'What is the system status?');
    await user.click(screen.getByRole('button', { name: 'Send' }));

    expect(await screen.findByText('Status Only')).toBeInTheDocument();
    expect(screen.queryByText('docs/device-registration.md')).toBeNull();
  });

  it('shows the gate trust banner for diagnostic answers', async () => {
    api.ai.query.mockResolvedValue(diagnosticResult);
    const user = userEvent.setup();
    render(<AskAIWidget />);

    await user.type(screen.getByRole('textbox'), 'What is the system status?');
    await user.click(screen.getByRole('button', { name: 'Send' }));

    expect(await screen.findByText('Status Only')).toBeInTheDocument();
    expect(screen.queryByText(/answered from documentation/i)).toBeNull();
  });
});

describe('AskAIWidget failure messages (frontend/src/utils/aiErrorMessage.js)', () => {
  async function ask() {
    const user = userEvent.setup();
    render(<AskAIWidget />);
    await user.type(screen.getByRole('textbox'), 'What is the system status?');
    await user.click(screen.getByRole('button', { name: 'Send' }));
  }

  it('explains a busy assistant (503) instead of failing generically', async () => {
    api.ai.query.mockRejectedValue({
      response: { status: 503, data: {}, headers: { 'retry-after': '5' } },
    });
    await ask();

    expect(await screen.findByText(/busy answering another question/i)).toBeInTheDocument();
    expect(screen.queryByText(/Failed to get a response/i)).toBeNull();
  });

  it('explains a timeout while the model is still thinking', async () => {
    api.ai.query.mockRejectedValue({ code: 'ECONNABORTED' });
    await ask();

    expect(await screen.findByText(/timed out/i)).toBeInTheDocument();
    expect(screen.queryByText(/Failed to get a response/i)).toBeNull();
  });

  it('explains a dropped connection', async () => {
    api.ai.query.mockRejectedValue({ request: {} });
    await ask();

    expect(await screen.findByText(/could not reach the server/i)).toBeInTheDocument();
  });
});

describe('AskAIWidget cancelling a query in flight', () => {
  /** A query that only settles when its AbortSignal fires, like axios does. */
  function pendingUntilAborted() {
    return vi.fn(
      (query, deviceId, role, mode, signal) =>
        new Promise((resolve, reject) => {
          signal.addEventListener('abort', () =>
            reject(Object.assign(new Error('canceled'), { code: 'ERR_CANCELED' }))
          );
        })
    );
  }

  async function startQuery() {
    const user = userEvent.setup();
    render(<AskAIWidget />);
    await user.type(screen.getByRole('textbox'), 'What is the system status?');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByRole('button', { name: /^stop$/i });
    return user;
  }

  it('stops the query with the Stop button and shows a cancelled state', async () => {
    api.ai.query.mockImplementation(pendingUntilAborted());
    const user = await startQuery();

    await user.click(screen.getByRole('button', { name: /^stop$/i }));

    expect(await screen.findByText(/query cancelled/i)).toBeInTheDocument();
    // A cancel is the user's own action, not a failure: no error panel.
    expect(screen.queryByText(/couldn't answer that/i)).toBeNull();
    expect(screen.queryByText(/Failed to get a response/i)).toBeNull();
  });

  it('stops the query with the Escape key', async () => {
    api.ai.query.mockImplementation(pendingUntilAborted());
    const user = await startQuery();

    await user.keyboard('{Escape}');

    expect(await screen.findByText(/query cancelled/i)).toBeInTheDocument();
  });

  it('aborts the underlying request, not just the UI', async () => {
    api.ai.query.mockImplementation(pendingUntilAborted());
    const user = await startQuery();

    const signal = api.ai.query.mock.calls[0][4];
    expect(signal.aborted).toBe(false);

    await user.keyboard('{Escape}');

    expect(signal.aborted).toBe(true);
  });

  it('reports the query id to the server, not just the abort', async () => {
    api.ai.query.mockImplementation(pendingUntilAborted());
    const user = await startQuery();

    // The browser abort alone is swallowed by Apache and the analytics
    // middleware, so the id is what actually cancels the query server-side.
    const queryId = api.ai.query.mock.calls[0][5];
    expect(queryId).toBeTruthy();

    await user.click(screen.getByRole('button', { name: /^stop$/i }));

    expect(api.ai.cancel).toHaveBeenCalledWith(queryId);
  });

  it('confirms the answer was discarded when the server had it in flight', async () => {
    api.ai.query.mockImplementation(pendingUntilAborted());
    api.ai.cancel.mockResolvedValue({ cancelled: true });
    const user = await startQuery();

    await user.keyboard('{Escape}');

    expect(await screen.findByText(/nothing was saved/i)).toBeInTheDocument();
  });

  it('does not claim a discard when nothing was left to cancel', async () => {
    api.ai.query.mockImplementation(pendingUntilAborted());
    // The answer had already finished server-side: it was stored, so the panel
    // must not say otherwise.
    api.ai.cancel.mockResolvedValue({ cancelled: false });
    const user = await startQuery();

    await user.keyboard('{Escape}');

    expect(await screen.findByText(/may have finished server-side/i)).toBeInTheDocument();
    expect(screen.queryByText(/nothing was saved/i)).toBeNull();
  });

  it('does not claim a discard when the cancel report itself fails', async () => {
    api.ai.query.mockImplementation(pendingUntilAborted());
    api.ai.cancel.mockRejectedValue(new Error('offline'));
    const user = await startQuery();

    await user.keyboard('{Escape}');

    expect(await screen.findByText(/may have finished server-side/i)).toBeInTheDocument();
    expect(screen.queryByText(/nothing was saved/i)).toBeNull();
  });
});

describe('AskAIWidget Stage F (UI regression)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.ai.getProvider.mockResolvedValue({
      data: { current: 'ollama', healthy: true, model: 'llama3.2' },
    });
    api.ai.cancel.mockResolvedValue({ cancelled: true });
    localStorage.clear();
  });

  it('renders per-turn metadata (resolved mode) for diagnostic answers', async () => {
    api.ai.query.mockResolvedValue(diagnosticResult);
    const user = userEvent.setup();
    render(<AskAIWidget />);
    await user.type(screen.getByRole('textbox'), 'What is the system status?');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByText('Status Only');
    // resolved-mode metadata line is rendered for diagnostic answers
    expect(screen.getAllByText(/diagnostic/i).length).toBeGreaterThanOrEqual(2);
  });

  it('renders a Details control for diagnostic answers', async () => {
    api.ai.query.mockResolvedValue(diagnosticResult);
    const user = userEvent.setup();
    render(<AskAIWidget />);
    await user.type(screen.getByRole('textbox'), 'What is the system status?');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByText('Status Only');
    expect(screen.getByText('Details')).toBeInTheDocument();
  });

  it('renders suggested prompts in the empty state', () => {
    render(<AskAIWidget />);
    expect(
      screen.getByRole('button', { name: /How are devices performing today\?/i })
    ).toBeInTheDocument();
  });

  it('clears the active thread without calling a delete API', async () => {
    api.ai.query.mockResolvedValue(diagnosticResult);
    const user = userEvent.setup();
    render(<AskAIWidget />);
    await user.type(screen.getByRole('textbox'), 'What is the system status?');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByText('Status Only');
    // clear
    const clearBtn = screen.getByTitle('New conversation (keeps prior transcripts)');
    await user.click(clearBtn);
    // empty state returns
    expect(await screen.findByText(/Ask about system status/i)).toBeInTheDocument();
    // no delete endpoint was called (api has no delete method in mock)
    expect(api.ai.cancel).not.toHaveBeenCalled();
  });

  it('workspace variant renders empty state with safety footer', () => {
    render(<AskAIWidget variant="workspace" />);
    expect(
      screen.getByText(/Ask about system status, anomalies, or how to perform a task/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/Device actions require review/i)).toBeInTheDocument();
  });
});

describe('AskAIWidget workspace variant', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.ai.getProvider.mockResolvedValue({
      data: { current: 'ollama', healthy: true, model: 'llama3.2' },
    });
    api.ai.cancel.mockResolvedValue({ cancelled: true });
    localStorage.clear();
  });

  it('renders the empty state with suggested prompts', () => {
    render(<AskAIWidget variant="workspace" />);
    expect(
      screen.getByText(/Ask about system status, anomalies, or how to perform a task/i)
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /How are devices performing today\?/i })
    ).toBeInTheDocument();
  });

  it('renders the safety footer', () => {
    render(<AskAIWidget variant="workspace" />);
    expect(screen.getByText(/Device actions require review/i)).toBeInTheDocument();
  });

  it('shows the multi-line composer', () => {
    render(<AskAIWidget variant="workspace" />);
    expect(screen.getByRole('textbox')).toBeInTheDocument();
  });
});

describe('AskAIWidget non-admin provider display', () => {
  beforeEach(() => {
    mockUser = { role: 'Client' };
    vi.clearAllMocks();
    api.ai.getProvider.mockResolvedValue({
      data: { current: 'ollama', healthy: true, model: 'llama3.2' },
    });
    api.ai.cancel.mockResolvedValue({ cancelled: true });
    localStorage.clear();
  });

  afterEach(() => {
    mockUser = { role: 'Admin' };
  });

  it('shows provider status as read-only instead of the switcher', async () => {
    render(<AskAIWidget />);
    expect(screen.queryByTitle('Switch LLM provider (admin only)')).toBeNull();
    expect(await screen.findByText(/ollama/i)).toBeInTheDocument();
  });
});

describe('AskAIWidget conversation history forwarding', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.ai.getProvider.mockResolvedValue({
      data: { current: 'ollama', healthy: true, model: 'llama3.2' },
    });
    api.ai.cancel.mockResolvedValue({ cancelled: true });
    localStorage.clear();
  });

  it('sends prior turns as history on the second query', async () => {
    api.ai.query.mockResolvedValue({
      response: 'first answer',
      trust: null,
      routing: { resolved: 'diagnostic' },
      sources: [],
    });
    const user = userEvent.setup();
    render(<AskAIWidget />);
    await user.type(screen.getByRole('textbox'), 'first question');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByText('first answer');

    api.ai.query.mockResolvedValue({
      response: 'second answer',
      trust: null,
      routing: { resolved: 'diagnostic' },
      sources: [],
    });
    await user.type(screen.getByRole('textbox'), 'second question');
    await user.click(screen.getByRole('button', { name: 'Send' }));

    const calls = api.ai.query.mock.calls;
    expect(calls.length).toBe(2);
    // Every dashboard query opts into the agent loop.
    expect(calls[0][9]).toBe(true);
    const secondCallHistory = calls[1][6];
    expect(secondCallHistory).toEqual([
      { role: 'user', content: 'first question' },
      { role: 'assistant', content: 'first answer' },
    ]);
  });
});

describe('AskAIWidget embedded workspace', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.ai.getProvider.mockResolvedValue({
      data: { current: 'ollama', healthy: true, model: 'llama3.2' },
    });
    api.ai.cancel.mockResolvedValue({ cancelled: true });
    localStorage.clear();
  });

  it('renders the workspace variant without a separate open-workspace button', () => {
    render(<AskAIWidget variant="workspace" />);
    expect(screen.queryByTitle('Open full AI workspace')).toBeNull();
  });
});

describe('Dashboard conversation layout interactions', () => {
  it('keeps earlier turns visible while the next query is pending', async () => {
    api.ai.query.mockResolvedValueOnce(knowledgeResult).mockImplementationOnce(
      (query, device, role, mode, signal) =>
        new Promise((resolve, reject) => {
          signal.addEventListener('abort', () => reject({ code: 'ERR_CANCELED' }));
        })
    );
    const user = userEvent.setup();
    render(<AskAIWidget variant="workspace" />);
    await user.type(screen.getByRole('textbox'), 'First question');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByText(knowledgeResult.response);
    expect(screen.getByRole('textbox')).toHaveValue('');
    await user.type(screen.getByRole('textbox'), 'Follow-up');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    expect(screen.getByText(knowledgeResult.response)).toBeVisible();
    expect(screen.getByText('First question')).toBeVisible();
    expect(
      within(screen.getByRole('region', { name: 'Conversation' })).getByText('Follow-up')
    ).toBeVisible();
    expect(screen.getByRole('button', { name: 'New conversation' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Stop' }));
    await screen.findByText('Query cancelled');
  });

  it('puts response evidence inside independently expandable Details', async () => {
    localStorage.setItem(
      'homepot_ai_thread',
      JSON.stringify([
        { role: 'assistant', content: 'First reply', sources: ['first.md'] },
        { role: 'assistant', content: 'Second reply', sources: ['second.md'] },
      ])
    );
    const user = userEvent.setup();
    render(<AskAIWidget variant="workspace" />);
    const first = screen.getByText('first.md').closest('details');
    const second = screen.getByText('second.md').closest('details');
    expect(first).not.toHaveAttribute('open');
    await user.click(first.querySelector('summary'));
    expect(first).toHaveAttribute('open');
    expect(second).not.toHaveAttribute('open');
  });

  it('renders Markdown tables and copyable code within the transcript', () => {
    localStorage.setItem(
      'homepot_ai_thread',
      JSON.stringify([
        {
          role: 'assistant',
          content:
            '| Device | State |\n| --- | --- |\n| KDS | Offline |\n\n```sh\nhealth-check KDS\n```',
        },
      ])
    );
    render(<AskAIWidget variant="workspace" />);
    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy code' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy response' })).toBeInTheDocument();
  });

  it('keeps a newline on Shift+Enter and does not submit during IME composition', async () => {
    const { fireEvent } = await import('@testing-library/react');
    const user = userEvent.setup();
    render(<AskAIWidget variant="workspace" />);
    const input = screen.getByRole('textbox');
    await user.type(input, 'First line');
    await user.keyboard('{Shift>}{Enter}{/Shift}Second line');
    expect(input).toHaveValue('First line\nSecond line');
    fireEvent.keyDown(input, { key: 'Enter', isComposing: true, keyCode: 229 });
    expect(api.ai.query).not.toHaveBeenCalled();
  });
});

describe('AskAIWidget prompt history navigation', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.ai.getProvider.mockResolvedValue({
      data: { current: 'ollama', healthy: true, model: 'llama3.2' },
    });
    api.ai.cancel.mockResolvedValue({ cancelled: true });
    api.ai.query.mockResolvedValue({
      response: 'answer',
      trust: null,
      routing: { resolved: 'diagnostic' },
      sources: [],
    });
    localStorage.clear();
  });

  it('recalls previous prompts with ArrowUp and restores the draft with ArrowDown', async () => {
    const user = userEvent.setup();
    render(<AskAIWidget />);
    const textbox = screen.getByRole('textbox');

    // No history yet: ArrowUp is a no-op and must not throw.
    fireEvent.keyDown(textbox, { key: 'ArrowUp' });
    expect(textbox).toHaveValue('');

    await user.type(textbox, 'first prompt');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByText('answer');

    api.ai.query.mockResolvedValue({
      response: 'second answer',
      trust: null,
      routing: { resolved: 'diagnostic' },
      sources: [],
    });
    await user.type(textbox, 'second prompt');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByText('second answer');

    await user.type(textbox, 'my draft');
    textbox.setSelectionRange(0, 0);
    fireEvent.keyDown(textbox, { key: 'ArrowUp' });
    expect(textbox).toHaveValue('second prompt');

    textbox.setSelectionRange(0, 0);
    fireEvent.keyDown(textbox, { key: 'ArrowUp' });
    expect(textbox).toHaveValue('first prompt');

    textbox.setSelectionRange(0, 0);
    fireEvent.keyDown(textbox, { key: 'ArrowUp' });
    expect(textbox).toHaveValue('first prompt');

    fireEvent.keyDown(textbox, { key: 'ArrowDown' });
    expect(textbox).toHaveValue('second prompt');

    fireEvent.keyDown(textbox, { key: 'ArrowDown' });
    expect(textbox).toHaveValue('my draft');

    fireEvent.keyDown(textbox, { key: 'ArrowDown' });
    expect(textbox).toHaveValue('my draft');

    textbox.setSelectionRange(3, 3);
    fireEvent.keyDown(textbox, { key: 'ArrowUp' });
    expect(textbox).toHaveValue('my draft');
  });

  it('supports the Previous prompt and Next prompt buttons', async () => {
    const user = userEvent.setup();
    render(<AskAIWidget />);
    const textbox = screen.getByRole('textbox');

    await user.type(textbox, 'only prompt');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByText('answer');

    const previous = screen.getByRole('button', { name: 'Previous prompt' });
    const next = screen.getByRole('button', { name: 'Next prompt' });
    expect(next).toBeDisabled();

    await user.click(previous);
    expect(textbox).toHaveValue('only prompt');
    expect(next).toBeEnabled();

    await user.click(next);
    expect(textbox).toHaveValue('');
  });
});
