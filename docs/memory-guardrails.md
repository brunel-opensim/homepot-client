# Memory and Bundle Guardrails

Memory problems are runtime behavior, so full heap profiling is a poor fit for
every pull request. HOMEPOT uses two lightweight PR-safe checks instead:

1. Lifecycle cleanup tests in the existing Vitest suites.
2. Gzip bundle-size budgets for the frontend production build.

Heavier profiling and production memory limits are documented below as optional
follow-up work.

## PR-safe lifecycle cleanup tests

These tests do not measure RSS or heap size. They verify that long-lived UI
surfaces release the resources they create: polling intervals, timeouts,
SSE streams, DOM/window listeners, IPC subscriptions, and permission
subscriptions.

Frontend coverage includes:

- `frontend/tests/unit/AIProposalsList.test.jsx`: unmount closes the SSE stream,
  clears both polling intervals, and removes the `focus` and
  `visibilitychange` listeners.
- `frontend/src/pages/Dashboard.test.jsx`: unmount clears the pulse and
  dashboard polling intervals.
- `frontend/src/layouts/Sidebar.test.jsx`: unmount clears the pending-count
  interval and removes the `ai:proposal-created` listener.
- `frontend/src/pages/AIProposals/AIReliabilityPanel.test.jsx`: unmount removes
  the `ai:plan-updated` listener.
- Existing `useRunEvents` and `useAIConversation` tests also assert stream
  close and in-flight request cancellation on unmount.

User App coverage includes:

- `user_app/src/test/views.test.tsx`: `HomeDashboard` unmount clears polling
  intervals, removes `online`/`offline` listeners, and unsubscribes from
  permission-change events; `DeviceInfo` unmount clears its update-check
  interval and unsubscribes from update-status pushes.
- `user_app/src/test/logs.test.tsx`: unmount clears the application and device
  polling intervals and removes the `visibilitychange` listener.
- `user_app/src/test/permissionConsent.test.tsx`: unmount clears the consent
  polling interval.
- `user_app/src/test/setupWizard.test.tsx`: unmount removes the theme dropdown
  `pointerdown` and `keydown` document listeners.
- Existing `AppProvider` and preload tests assert remote-unpair and event
  listener cleanup.

When adding a page, provider, or hook with a timer, listener, stream, or
subscription, add a matching cleanup assertion to that component's existing
test suite.

## Frontend bundle-size budgets

The script `frontend/scripts/check-bundle-size.mjs` reads the production build
in `frontend/dist/assets`, computes gzip sizes, prints the largest chunks, and
fails when a budget is exceeded.

Run it locally:

```bash
cd frontend
npm run build
npm run check:bundle
```

The `Frontend Quality Checks (24.x)` workflow runs `npm run check:bundle` right
after the production build. It replaces the earlier informational `du` output
with an actual pass/fail gate.

Current budgets (gzip, measured with zlib level 9):

| Metric | Budget | Baseline on 2026-12-26 |
| --- | --- | --- |
| Total JavaScript | 320 KiB | 270.6 KiB |
| Total CSS | 20 KiB | 13.3 KiB |
| Largest JavaScript chunk | 140 KiB | 117.9 KiB (`index-*.js`) |

Budgets intentionally have headroom so normal small changes do not create
noise. If a budget is exceeded:

1. Inspect the largest chunks printed by the script.
2. Remove or lazy-load the new dependency/code if it was accidental.
3. Only raise the budget intentionally, and explain why in the pull request.

The bundle budget is not a memory measurement, but it catches accidental
dependency or bundle growth on every frontend PR without a second build.

## Optional scheduled memory checks

These are deliberately not on the PR path. Run them manually or on a nightly
schedule when needed:

- **Backend**: `pytest-memray` on representative AI proposal, polling, and
  command workloads. Keep thresholds generous and upload memray reports as
  artifacts.
- **Frontend**: MemLab on two flows only, such as AI proposals with SSE updates
  and Dashboard navigation, using repeated loops and relative growth checks.
- **Electron user app**: Playwright Electron or an Electron smoke harness that
  samples `app.getAppMetrics()` after repeated navigation and window cycles.

## Production memory boundary

Server memory limits are operator settings, not applied by this repository.
Measure the normal `homepot-api` RSS baseline first, then set a systemd ceiling
so a runaway process cannot destabilize the host:

```bash
systemctl show -p MemoryCurrent homepot-api
```

```ini
# systemctl edit homepot-api
[Service]
MemoryHigh=1G
MemoryMax=1536M
```

Tune both values against the observed production baseline before enabling
them. Track backend RSS over time where monitoring is available.
