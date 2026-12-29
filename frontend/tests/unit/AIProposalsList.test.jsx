import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api, { apiHelpers } from '@/services/api';
import AIProposalsList from '@/pages/AIProposals/AIProposalsList';

vi.mock('@/services/api');

const mockPlans = [
  {
    plan_id: '550e8400-e29b-41d4-a716-446655440001',
    status: 'pending_approval',
    risk_tier: 'T2',
    reversible: true,
    rationale: 'Device is reporting elevated temperature; restart the collector.',
    created_at: new Date().toISOString(),
    created_by: 'ai',
    trust: { mode: 'assisted', score: 0.82, passed_gates: [], failed_gate: null },
    steps: [
      {
        seq: 1,
        action: 'restart',
        target_device_id: 'sensor-temp-01',
        params: {},
        status: 'pending',
      },
    ],
    approvals: [],
  },
  {
    plan_id: '550e8400-e29b-41d4-a716-446655440002',
    status: 'approved',
    risk_tier: 'T2',
    reversible: true,
    rationale: 'Apply updated reporting interval.',
    created_at: new Date().toISOString(),
    created_by: 'ai',
    trust: { mode: 'assisted', score: 0.9, passed_gates: [], failed_gate: null },
    steps: [
      {
        seq: 1,
        action: 'update_config',
        target_device_id: 'sensor-temp-02',
        params: { interval: 30 },
        status: 'pending',
      },
    ],
    approvals: [{ actor: 'tech@example.com', decision: 'approved', reason: null }],
  },
];

let eventSources;

class MockEventSource {
  constructor(url) {
    this.url = url;
    this.listeners = {};
    this.closed = false;
    eventSources.push(this);
  }

  addEventListener(type, listener) {
    this.listeners[type] = listener;
  }

  close() {
    this.closed = true;
  }

  emit(type, data) {
    const listener = this.listeners[type];
    if (listener) listener({ data: JSON.stringify(data) });
  }
}

function renderPage(route = '/ai-proposals') {
  return render(
    <MemoryRouter initialEntries={[route]}>
      <AIProposalsList />
    </MemoryRouter>
  );
}

describe('AIProposalsList', () => {
  beforeEach(() => {
    eventSources = [];
    // jsdom does not implement scrollIntoView, which the deep-link highlight uses.
    Element.prototype.scrollIntoView = vi.fn();
    api.aiProposals.list.mockResolvedValue({ plans: mockPlans, count: mockPlans.length });
    // AIReliabilityPanel (rendered inside AIProposalsList) fetches these on mount.
    api.ai = {
      ...(api.ai || {}),
      getPlanSummary: vi.fn().mockResolvedValue({
        window_days: 30,
        total: 2,
        by_status: { pending_approval: 1, approved: 1 },
        needs_approval: 1,
        recent: [],
      }),
      getReliability: vi.fn().mockResolvedValue({ status: 'success', metrics: {} }),
      getAutonomy: vi.fn().mockResolvedValue({ mode: 'assisted' }),
      getCalibration: vi.fn().mockResolvedValue({ status: 'success' }),
    };
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    delete Element.prototype.scrollIntoView;
  });

  it('renders the header and plan rationale', async () => {
    renderPage();
    expect(await screen.findByText('AI Action Proposals')).toBeInTheDocument();
    expect(screen.getByText(/elevated temperature/)).toBeInTheDocument();
  });

  it('shows Approve/Reject only for reviewable plans', async () => {
    renderPage();
    await screen.findByText('AI Action Proposals');
    expect(screen.getAllByText('Approve')).toHaveLength(1);
    expect(screen.getAllByText('Reject')).toHaveLength(1);
  });

  it('approves a plan and refreshes the list', async () => {
    api.aiProposals.approve.mockResolvedValue({ ...mockPlans[0], status: 'approved' });

    renderPage();
    await screen.findByText('AI Action Proposals');
    await userEvent.click(screen.getByText('Approve'));
    // themed dialog confirm
    const approveButtons = await screen.findAllByText('Approve');
    await userEvent.click(approveButtons[approveButtons.length - 1]);

    await waitFor(() => {
      expect(api.aiProposals.approve).toHaveBeenCalledWith(mockPlans[0].plan_id, null);
    });
    expect(api.aiProposals.list).toHaveBeenCalledTimes(2);
  });

  it('rejects a plan with a prompted reason', async () => {
    api.aiProposals.reject.mockResolvedValue({ ...mockPlans[0], status: 'rejected' });

    renderPage();
    await screen.findByText('AI Action Proposals');
    await userEvent.click(screen.getByText('Reject'));
    // themed dialog: type reason and confirm
    const reasonInput = await screen.findByPlaceholderText('Reason (optional)');
    await userEvent.type(reasonInput, 'not now');
    const rejectButtons = screen.getAllByText('Reject');
    await userEvent.click(rejectButtons[rejectButtons.length - 1]);

    await waitFor(() => {
      expect(api.aiProposals.reject).toHaveBeenCalledWith(mockPlans[0].plan_id, 'not now');
    });
  });

  it('shows an empty state when there are no plans', async () => {
    api.aiProposals.list.mockResolvedValue({ plans: [], count: 0 });
    renderPage();
    expect(await screen.findByText(/No AI action proposals/)).toBeInTheDocument();
  });

  it('shows an Execute button only for approved plans', async () => {
    renderPage();
    await screen.findByText('AI Action Proposals');
    expect(screen.getAllByText('Execute')).toHaveLength(1);
  });

  it('executes an approved plan and refreshes the list', async () => {
    api.aiProposals.execute.mockResolvedValue({ ...mockPlans[1], status: 'executing' });

    renderPage();
    await screen.findByText('AI Action Proposals');
    await userEvent.click(screen.getByText('Execute'));
    const executeButtons = await screen.findAllByText('Execute');
    await userEvent.click(executeButtons[executeButtons.length - 1]);

    await waitFor(() => {
      expect(api.aiProposals.execute).toHaveBeenCalledWith(mockPlans[1].plan_id);
    });
    expect(api.aiProposals.list).toHaveBeenCalledTimes(2);
  });

  it('surfaces a policy block when execution is refused', async () => {
    api.aiProposals.execute.mockResolvedValue({
      ...mockPlans[1],
      status: 'blocked',
      policy: { allowed: false, reasons: ['Device is not active.'] },
    });

    renderPage();
    await screen.findByText('AI Action Proposals');
    await userEvent.click(screen.getByText('Execute'));
    const executeButtons = await screen.findAllByText('Execute');
    await userEvent.click(executeButtons[executeButtons.length - 1]);

    expect((await screen.findAllByText(/Device is not active/)).length).toBeGreaterThan(0);
  });

  it('shows a loading spinner while fetching', () => {
    api.aiProposals.list.mockImplementation(() => new Promise(() => {}));
    renderPage();
    expect(document.querySelector('.animate-spin')).toBeInTheDocument();
  });

  it('keeps a newer SSE status when an older REST response arrives late', async () => {
    const planId = '550e8400-e29b-41d4-a716-446655440003';
    let resolveList;
    api.aiProposals.list.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveList = resolve;
        })
    );
    api.aiProposals.list.mockResolvedValue({ plans: [], count: 0 });

    vi.stubGlobal('EventSource', MockEventSource);

    // The deep-link query param makes the page show all statuses, so a
    // 'succeeded' SSE update is not dropped by the default status filter.
    renderPage(`/ai-proposals?plan=${planId}`);

    await waitFor(() => expect(eventSources).toHaveLength(1));
    const es = eventSources[0];
    const ssePlan = {
      plan_id: planId,
      status: 'succeeded',
      risk_tier: 'T2',
      reversible: true,
      rationale: 'SSE reports the plan has succeeded.',
      created_at: new Date().toISOString(),
      created_by: 'ai',
      trust: { mode: 'assisted', score: 0.9, passed_gates: [], failed_gate: null },
      steps: [],
      approvals: [],
    };

    act(() => {
      es.emit('plan', ssePlan);
    });

    expect(await screen.findByText('Succeeded')).toBeInTheDocument();

    // The REST response that was already in flight still reports the old
    // status; it must not overwrite the fresher SSE update.
    await act(async () => {
      resolveList({ plans: [{ ...ssePlan, status: 'executing' }], count: 1 });
    });

    expect(screen.getByText('Succeeded')).toBeInTheDocument();
    expect(screen.queryByText('Executing')).not.toBeInTheDocument();
  });

  it('loads more plans and handles load-more failures', async () => {
    const firstPage = Array.from({ length: 100 }, (_, index) => ({
      ...mockPlans[0],
      plan_id: `page-1-plan-${index}`,
      rationale: `First page plan ${index}`,
    }));
    const secondPagePlan = {
      ...mockPlans[0],
      plan_id: 'page-2-plan',
      rationale: 'Loaded from the second page',
    };
    api.aiProposals.list.mockReset();
    api.aiProposals.list.mockResolvedValueOnce({ plans: firstPage, count: 101 });
    api.aiProposals.list.mockResolvedValueOnce({ plans: [secondPagePlan], count: 101 });
    // Stub EventSource so the 2s no-stream fallback poll does not refresh the
    // first page while the slow 100-card click is in flight.
    vi.stubGlobal('EventSource', MockEventSource);

    renderPage();
    await screen.findByText('AI Action Proposals');
    await waitFor(() =>
      expect(api.aiProposals.list).toHaveBeenCalledWith('pending_approval', 100, 0)
    );
    // Wait for the first page to finish rendering before querying the button;
    // under coverage the 100-card list can still be on the loading spinner
    // when the header text first appears.
    const loadMoreButton = await screen.findByRole('button', { name: 'Load more' });
    await userEvent.click(loadMoreButton);

    await waitFor(() =>
      expect(api.aiProposals.list).toHaveBeenLastCalledWith('pending_approval', 100, 100)
    );
    expect(await screen.findByText('Loaded from the second page')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument();

    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    apiHelpers.formatError.mockReturnValue('Could not load more');
    api.aiProposals.list.mockResolvedValue({ plans: firstPage, count: 101 });
    const second = renderPage('/ai-proposals?plan=missing');
    await screen.findAllByText('AI Action Proposals');
    const moreButtons = await screen.findAllByRole('button', { name: 'Load more' });
    api.aiProposals.list.mockRejectedValueOnce(new Error('network'));
    await userEvent.click(moreButtons[0]);
    expect(await screen.findByText('Could not load more')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith(
      'Failed to load more AI action plans:',
      expect.any(Error)
    );
    errorSpy.mockRestore();
    second.unmount();
  }, 15000);

  it('executes a plan and waits for success, timeout, and failure', async () => {
    const approved = { ...mockPlans[1], plan_id: 'wait-plan' };
    api.aiProposals.list.mockResolvedValue({ plans: [approved], count: 1 });
    api.aiProposals.executeAndWait
      .mockResolvedValueOnce({
        completed: true,
        elapsed_seconds: 4.2,
        plan: { status: 'succeeded' },
      })
      .mockResolvedValueOnce({
        completed: false,
        elapsed_seconds: 60,
        plan: { status: 'executing' },
      })
      .mockRejectedValueOnce(new Error('connection lost'));

    const { unmount } = renderPage('/ai-proposals?plan=wait-plan');
    await screen.findByText('AI Action Proposals');

    await userEvent.click(screen.getAllByText('Execute & wait')[0]);
    let confirmButtons = await screen.findAllByText('Execute & wait');
    await userEvent.click(confirmButtons[confirmButtons.length - 1]);
    expect(await screen.findByText('Delegated task succeeded in 4.2s.')).toBeInTheDocument();
    expect(api.aiProposals.executeAndWait).toHaveBeenCalledWith('wait-plan', 60);
    unmount();

    const second = renderPage('/ai-proposals?plan=wait-plan');
    await screen.findByText('AI Action Proposals');
    await userEvent.click(screen.getAllByText('Execute & wait')[0]);
    confirmButtons = await screen.findAllByText('Execute & wait');
    await userEvent.click(confirmButtons[confirmButtons.length - 1]);
    expect(
      await screen.findByText('Timed out after 60s; plan still executing.')
    ).toBeInTheDocument();
    second.unmount();

    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    apiHelpers.formatError.mockReturnValue('Wait failed');
    renderPage('/ai-proposals?plan=wait-plan');
    await screen.findByText('AI Action Proposals');
    await userEvent.click(screen.getAllByText('Execute & wait')[0]);
    confirmButtons = await screen.findAllByText('Execute & wait');
    await userEvent.click(confirmButtons[confirmButtons.length - 1]);
    expect(await screen.findByText('Wait failed')).toBeInTheDocument();
    expect(errorSpy).toHaveBeenCalledWith('Failed to execute-and-wait:', expect.any(Error));
    errorSpy.mockRestore();
  }, 15000);

  it('shows dry-run policy and per-step results with predicted changes', async () => {
    api.aiProposals.list.mockResolvedValue({ plans: [mockPlans[0]], count: 1 });
    api.aiProposals.dryRun.mockResolvedValue({
      policy: { allowed: true },
      steps: [
        {
          action: 'restart',
          target_device_id: 'sensor-temp-01',
          policy_allowed: true,
          predicted_change: { latency: 12 },
          command_preview: 'shutdown /r /t 0',
        },
        {
          action: 'notify',
          target_device_id: 'sensor-temp-02',
          policy_allowed: false,
        },
      ],
    });

    renderPage();
    await screen.findByText('AI Action Proposals');
    await userEvent.click(screen.getByRole('button', { name: 'Dry run' }));

    expect(await screen.findByText('policy OK')).toBeInTheDocument();
    expect(screen.getByText('allowed')).toBeInTheDocument();
    expect(screen.getByText('blocked')).toBeInTheDocument();
    expect(screen.getByText('{"latency":12}')).toBeInTheDocument();
    expect(screen.getByText('Generated command: shutdown /r /t 0')).toBeInTheDocument();
    expect(api.aiProposals.dryRun).toHaveBeenCalledWith(mockPlans[0].plan_id);

    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    api.aiProposals.dryRun.mockRejectedValueOnce(new Error('dry run down'));
    await userEvent.click(screen.getByRole('button', { name: 'Dry run' }));
    await waitFor(() =>
      expect(errorSpy).toHaveBeenCalledWith('Dry run failed:', expect.any(Error))
    );
    errorSpy.mockRestore();
  });

  it('renders every outcome line variant', async () => {
    const withOutcome = (suffix, outcome) => ({
      ...mockPlans[0],
      plan_id: `outcome-${suffix}`,
      rationale: `Outcome ${suffix}`,
      outcome,
    });
    api.aiProposals.list.mockResolvedValue({
      plans: [
        withOutcome('rollback-failed', { rolled_back: true, rollback_success: false }),
        withOutcome('rollback-ok', { rolled_back: true, rollback_success: true }),
        withOutcome('verified', { rollout: true, verified: true }),
        withOutcome('error', { error: 'device offline' }),
        withOutcome('empty', {}),
      ],
      count: 5,
    });

    renderPage();
    await screen.findByText('AI Action Proposals');

    expect(screen.getByText('Rolled back (rollback failed).')).toBeInTheDocument();
    expect(screen.getByText('Rolled back successfully.')).toBeInTheDocument();
    expect(screen.getByText('Verified against the device.')).toBeInTheDocument();
    expect(screen.getByText('Failed: device offline')).toBeInTheDocument();
  });

  it('cleans up polling timers, listeners, and the SSE stream on unmount', async () => {
    vi.stubGlobal('EventSource', MockEventSource);
    const setIntervalSpy = vi.spyOn(globalThis, 'setInterval');
    const clearIntervalSpy = vi.spyOn(globalThis, 'clearInterval');
    const windowAdd = vi.spyOn(window, 'addEventListener');
    const windowRemove = vi.spyOn(window, 'removeEventListener');
    const documentAdd = vi.spyOn(document, 'addEventListener');
    const documentRemove = vi.spyOn(document, 'removeEventListener');

    const view = renderPage();
    await screen.findByText('AI Action Proposals');
    await waitFor(() => expect(eventSources).toHaveLength(1));
    const intervalIds = setIntervalSpy.mock.results
      .filter((result) => result.type === 'return')
      .map((result) => result.value);
    const focusListener = windowAdd.mock.calls.find(([type]) => type === 'focus');
    const visibilityListener = documentAdd.mock.calls.find(([type]) => type === 'visibilitychange');
    expect(intervalIds.length).toBeGreaterThanOrEqual(2);
    expect(focusListener).toBeTruthy();
    expect(visibilityListener).toBeTruthy();

    view.unmount();

    for (const id of intervalIds) {
      expect(clearIntervalSpy).toHaveBeenCalledWith(id);
    }
    expect(eventSources[0].closed).toBe(true);
    expect(windowRemove).toHaveBeenCalledWith('focus', focusListener[1]);
    expect(documentRemove).toHaveBeenCalledWith('visibilitychange', visibilityListener[1]);
  });
});
