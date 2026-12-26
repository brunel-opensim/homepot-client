# Fallow Follow-up Tasks

**Status**: Complete
**Source**: Fallow 4.0.1 analysis of `frontend/` and `user_app/` on 2026-12-25
**Goal**: Work through dead code, duplication, complexity, test coverage, and CI guardrails reported by Fallow.

Run the analysis from each JavaScript project:

```bash
cd frontend && npx --yes fallow@4.0.1
cd user_app && npx --yes fallow@4.0.1
```

Project config lives in `frontend/.fallowrc.json` and `user_app/.fallowrc.json`.

Coverage-guided health checks:

```bash
cd frontend && npm run test:coverage
cd user_app && npm run test:coverage
cd frontend && npx --yes fallow@4.0.1 health --coverage coverage/coverage-final.json
cd user_app && npx --yes fallow@4.0.1 health --coverage coverage/coverage-final.json
```

## P1: Low-risk cleanup and verification

### Frontend

- Done: F1 - removed 11 dead files (Signup flow, old layouts, old site/device dialogs, unused styles, unused debounce helper). Retained `public/sw.js`, `src/services/pushNotifications.js`, and `src/components/Settings/NotificationSettings.jsx` as intentional Web Push entry points.
- Done: F2 - removed unused exports; kept intentional shadcn/ui exports through `ignoreExports` in `frontend/.fallowrc.json`.
- Done: F3 - resolved duplicate export aliases in `AuthContext`, `useAuth`, `aiErrorMessage`, and `aiQueryId`.
- Done: F4 - added Fallow config for intentional shadcn/ui exports and Web Push entry points.

### User App

- Done: U1 - removed unused exports and the unused Android battery optimization wrapper.
- Done: U2 - removed unused type exports.
- Done: U3 - verified `@capacitor/android` and `@capacitor/preferences` are required by the native Android platform/plugin and retained them through `ignoreDependencies`.
- Done: U4 - added `schtasks` to `ignoreBinaries` in `user_app/.fallowrc.json`.

## P2: Duplication cleanup

### Frontend

- Done: F5 - extracted shared logic from repeated blocks:
  - removed redundant map-metrics observer in `src/pages/Dashboard.jsx`
  - shared `PageShell` for `src/pages/Agents.jsx` and `src/pages/Downloads.jsx`
  - shared `useDeviceForm` for `src/pages/Device/DeviceRegistration.jsx` and `src/pages/Device/DeviceSettings.jsx`
  - shared `useCopySiteId` for `src/pages/Sites/SiteDetail.jsx` and `src/pages/Sites/SitesList.jsx`
  - shared navigation helper in `src/pages/Device/DeviceDetail.jsx`
  - shared `useCommandCancel` for `src/pages/Device/DeviceHistory.jsx` and `src/pages/Device/DeviceWidgets.jsx`

### User App

- Done: U5 - consolidated repeated request/helper blocks in `src/services/api.ts`.
- Done: U6 - consolidated duplicated credential storage and update types in `src/services/credentialStorage.ts`, `electron/main.ts`, and `src/types/update.ts`.
- Done: U7 - extracted shared UI/setup helpers:
  - `AppFrame` and `CenterScreen` for `src/views/DeviceInfo.tsx`, `src/views/Logs.tsx`, `src/views/Permissions.tsx`, and `src/views/HomeDashboard.tsx`
  - shared elevation grant/install/rollback helper for `src/components/PermissionConsentPrompt.tsx` and `src/views/Permissions.tsx`
  - shared `useDeviceCatalog` hook for `src/views/ClaimDevice.tsx` and `src/views/SetupWizard.tsx`

## P3: High-impact and complexity refactors

### Frontend

- Done: F6 - all listed large components split or simplified: `SiteDetail`, `DeviceDetail`, `DeviceHistory`, `Dashboard`, and `PushReview` (header, command configuration sections, payload preview, payload builders, and queue-button state extracted).
- Done: F7 - cyclomatic/cognitive complexity findings cleared for all listed targets (`DeviceInfoWidget`, `AskAIWidget`, `useAIConversation` `handleAsk`, `PlanCard`, `AIReliabilityPanel`, `ActiveAlertsTicker`, `SiteDetail`, `DeviceHistory`, and `DeviceDetail` `Device`); remaining high-CRAP evidence matters are tracked under P4.
- Done: F8 - reviewed Fallow hotspots, targets, and change-coupling candidates:
  - `DeviceWidgets.jsx`, `AskAIWidget.jsx`, `DeviceDetail.jsx`, and `PushReview.jsx` have 0 health findings after F6/F7; remaining follow-up is test coverage under P4.
  - `src/services/api.js` remains a high fan-in/churn hotspot (32 dependents, 55 commits) but is a thin axios facade with 0 health findings and low complexity density (0.14); do not split now, revisit if domain logic grows.
  - The strong hidden coupling between `AskAIWidget.css` and `ProposalCard.jsx` (59% shared changes without an import) was resolved by moving proposal styles into `ProposalCard.css`, imported by `ProposalCard.jsx`. Remaining coupling pairs are expected feature co-changes across Sites and Device UI and need no dependency change.

### User App

- Done: U8 - split `electron/main.ts` from 3307 lines into focused modules and cleared the remaining complexity findings:
  - `updater.ts`: update-check, one-shot update, rollback, and source-update flows
  - `managedElevation.ts`: elevation install/deprovision/repair and Windows elevation operations
  - `agentService.ts`: service query/install, agent IPC command executor, and `executeServiceCommand`/`pollServiceCommands`
  - `agentRuntime.ts`: agent config, child process lifecycle including stdout markers and `child.on("exit")`, crash-loop restarts, and hang watcher
  - `ipcHandlers.ts`: `registerIpcHandlers`
  - `emulator.ts`, `deviceLogs.ts`, `credentials.ts`, `appPaths.ts`, and `appLog.ts` shared helpers
- Done: U9 - refactored and complexity findings cleared for:
  - `src/views/HomeDashboard.tsx`: `HomeDashboard`
  - `src/views/DeviceInfo.tsx`: `DeviceInfo`, `build`, `handleUnpair`
  - `src/views/Permissions.tsx`: `Permissions`, `syncGroup`, `fetchPermissions`
  - `src/views/SetupWizard.tsx`: `handleComplete`, `Step1`, `ReviewStep`
  - `src/components/PermissionConsentPrompt.tsx`: `respond`
  - `src/utils/deviceIdentity.ts`: `nativeOSDetails` (also fixed `darwin` being classified as Windows)
  - `electron/serviceCommands.ts`: `planServiceCommand`

## P4: Tests and coverage

- Done: F9 - added tests for all listed frontend areas:
  - `AuthContext`: session restore, role normalization, login/signup/logout/clearAuth, and 401 interceptor handling.
  - `useAIConversation`: persistence, investigations, query outcomes/failures/cancellation, provider switching, SSE activity, proposal polling, and controls.
  - `Agents`: loading, stats, badges, sorting, refresh, errors, empty state, and navigation.
  - `DeviceHistory`: rows, banners, cancel/reuse/details flows, structured/nested/log/flat results, pagination, polling, and errors.
  - `DeviceDetail`: loading/error states, metrics/tabs/merged alerts, header navigation/copy/monitor toggle, suspend/resume/unpair/status/reuse actions, command cancellation, direct connect, terminal local/status/streamed commands, and failure handling.
- Done: U10 - added/expanded User App tests for the listed areas:
  - Electron managed elevation: platform support/status probes, POSIX and Windows install/verification/failure paths, deprovision preconditions/removal/failures, Windows elevation request/result/timeout handling, and repair early exits (26 tests).
  - Electron IPC handlers: credentials, identity, device DNA, version, launch-at-login (Electron and Linux), update/log handlers, emulator start/stop/cleanup/status, agent start/status/stop/cleanup, and elevation install/deprovision resume rules (12 tests).
  - Existing suites cover `HomeDashboard`, `DeviceInfo`, `Permissions`, `SetupWizard`, `PermissionConsentPrompt`, and `serviceCommands`.
- Done: F10/U11 - generated coverage JSON and reran Fallow with `--coverage`:
  - Frontend: `npm run test:coverage` produced Istanbul JSON; measured health has 92 findings (6 high cognitive, 4 high cyclomatic, 82 measured high-CRAP) versus 111 estimated (101 high-CRAP), with 466/2044 functions matched across 89 files.
  - User App: added `@vitest/coverage-v8`, a `test:coverage` script, and vitest coverage config; initial `npm run test:coverage` reported 81.75% statements and 85.06% lines, with 62 measured high-CRAP findings versus 81 estimated; after U10 tests coverage is 82.81% statements and 85.66% lines with 15 measured high-CRAP findings.

## P5: Guardrails in CI

- Done: C1 - added Fallow config files for `frontend/` and `user_app/` with intentional ignores.
- Done: C2 - pinned Fallow through `npx --yes fallow@4.0.1` in CI and the documented commands instead of adding a dev dependency to both package trees; this keeps one version matching the 4.0.1 baseline without platform-specific binary dependency churn.
- Done: C3 - added `.github/workflows/fallow-check.yml` for pull requests touching `frontend/` or `user_app/`: a matrix job runs changed-files-only `fallow audit --base origin/<base_ref>` for each project (warnings report, error-severity new findings fail).
- Done: C4 - documented the cleanup and coverage commands and intentional exceptions in the repository.
- Done: C5 - re-ran Fallow after each phase and confirmed findings decreased without adding new cyclomatic/cognitive complexity; final state is 0 dead-code and 0 duplication in both projects, frontend 10 cyclomatic/cognitive findings (82 measured high-CRAP), and User App 0 cyclomatic/cognitive findings (33 estimated / 15 measured high-CRAP items).
- Done: C6 - removed the `pull_request.branches: [ main ]` filter from PR workflows (`ci-cd`, `docs-check`, `fallow-check`, `frontend-checks`, `pos-dummy`, `repository-health`, `security-audit`, and `user-app-build`) so stacked PRs targeting intermediate branches run the same checks as PRs to `main`; `paths` filters and branch-scoped `push` triggers remain unchanged.
- Done: C7 - streamlined PR workflows without dropping core safety gates: code quality now runs once (3.11) while tests cover both Python versions; coverage-guided Fallow health runs inside existing frontend/user-app quality jobs instead of a separate job; removed the non-gating frontend dependency-audit/status jobs; User App package and release/arm64 instrumented jobs run only on main/dispatch, with PR paths narrowed to packaging-relevant backend inputs; security vulnerability audit is main/scheduled only and PR secret scanning scans PR commits instead of the full repository; the Python Test Suite now depends on Code Quality so formatting, lint, and type failures stop the test matrix before it starts.

## P1 Verification Snapshot

- Frontend: 0 dead-code findings; 272 tests passed; lint, format check, and build passed.
- User App: 0 dead-code findings; 248 tests passed; lint and build passed.
- Fallow dead-code gate passes in both projects after P1.

## P2 Verification Snapshot

- Frontend: 0 duplication findings (0.0% duplicated); dead-code remains 0; 272 tests passed; lint, format check, and build passed.
- User App: 0 duplication findings (0.0% duplicated); dead-code remains 0; 248 tests passed; lint and build passed.
- Fallow dead-code and duplication gates pass in both projects after P2.

## P3 Progress Snapshot

- Frontend: cyclomatic/cognitive complexity findings reduced from 45 to 10 (high cognitive 25 to 6, high cyclomatic 20 to 4); F6 and F7 listed targets are cleared (`DeviceInfoWidget`, Agents sort, `AskAIWidget`, `useAIConversation`, `PlanCard`, `AIReliabilityPanel`, `ActiveAlertsTicker`, `SiteDetail`, `DeviceHistory`, `DeviceDetail`, `Dashboard`, and `PushReview`). Added `agentSort` unit tests. Estimated high-CRAP findings rose because refactors split complex functions into smaller helpers; P4 coverage will measure these accurately.
- User App: total health findings reduced from 110 to 81, with cyclomatic/cognitive complexity findings cleared (high cognitive 25 to 0, high cyclomatic 10 to 0); `deviceIdentity` has 0 findings; complexity findings cleared for all U9 targets including `HomeDashboard`, `DeviceInfo`, `Permissions`, `SetupWizard`, `PermissionConsentPrompt`, and `planServiceCommand`, and all remaining `electron/main.ts` findings cleared by the U8 module split. Added Windows/macOS identity tests and start/stop program tests. Remaining 81 findings are estimated high-CRAP coverage items tracked under P4.
- All P3 refactors are complete; next is P4 measured coverage/tests and P5 CI guardrails.

## P4 Progress Snapshot

- Frontend: F9 complete with 108 tests added for `AuthContext` (24), `useAIConversation` (25), `Agents` (9), `DeviceHistory` (28), and `DeviceDetail` actions/terminal flows (22). Measured coverage via `npm run test:coverage`: 82 measured high-CRAP findings, 466/2044 functions matched.
- User App: U10 complete with 38 new Electron elevation/IPC tests (290 total tests). `npm run test:coverage` enabled with v8 coverage: 82.81% statements and 85.66% lines; measured Fallow results show 15 high-CRAP findings (531/1409 functions matched across 39 files), down from 81 estimated.

## Post-tracker cleanup

- Frontend complexity: cleared all remaining cyclomatic/cognitive hotspots by extracting helpers/components in `SitesList`, `ProfileModal`, `Sidebar`, `DataCollection`, `NotificationSettings`, `SiteDeleteDialog`, `AIProposalsList`, and `updateFeed`; fallow health now reports only estimated high-CRAP coverage items.
- User App high-CRAP coverage: added tests for `SignIn`, Electron credential storage and platform selection, managed-elevation repair paths, and the `DeviceInfo` update-state refresh interval/status events; extracted smaller helpers in `electron/main.ts` startup, launch-at-login, tray, and window code, `electron/agentRuntime.ts` agent config building, `electron/agentService.ts` command dispatch, `electron/emulator.ts` emulator adoption, `electron/updater.ts` git source info, and the `ipcHandlers.test.ts` setup hooks. User App suite is 301 tests passing; lint and build pass. Measured `fallow health --coverage`: 0 high-CRAP findings (down from 15), 0 cyclomatic/cognitive, 531/1462 functions matched across 39/39 files.
- Frontend high-CRAP coverage: added targeted tests for `Dashboard`, `Sidebar`, `ProfileModal`, `DataCollection`, `NotificationSettings`, `BootstrapKeyDialog`, `ActiveAlertsTicker`, `Login`, `UserActivity`, `DeviceList`, `MetricCard`, `DashboardLayout`, `DeviceFormFields`, `SiteForm`, `DeviceRegistration`, `DeviceSettings`, `AIProposalsList` (load-more, execute-and-wait, dry-run, outcome variants), `PushReview` (command picker, lifecycle tracker, queueing errors), `SiteDetail` (restore and purge device), `AskAIWidget` prompt history, `useCopySiteId`, `useRunEvents`, `api` (`query`, interceptor, helpers), `pushNotifications`, `build-info` plugin, and `public/deviceId.js`, plus removed unused map-marker code from `Dashboard.jsx`. Extracted inline arrow callbacks in `MetricCard`, `DeviceList`, `DeviceWidgets`, `Agents`, `Downloads`, `EnrolmentIntentsList`, `BootstrapKeyDialog`, `useAIConversation`, `AIProposalsList`, `api.js`, and `public/sw.js` into named functions so Istanbul can measure them, and added tests for the `JobHistoryWidget`, `AuditWidget`, `CommandHistoryWidget`, and service-worker push handler. Frontend suite is 538 tests passing. Measured `fallow health --coverage`: 0 high-CRAP findings (down from 86), 0 cyclomatic/cognitive, 641/2522 Istanbul covered statements across 89/89 matched files.
- Coverage breadth: frontend suite is 568 tests with 92.54% statements, 85.26% branches, 73.37% functions, and 92.54% lines; added coverage for the app shell, routes, Home, NotFound, AuthLayout, ProtectedRoute, ProposalCard, and push-notification lifecycle helpers. User App suite is 314 tests with 90.71% statements, 81.33% branches, 91.25% functions, and 93.39% lines; added coverage for the Android bridge, MetricsHistoryChart, ErrorBoundary, TabBar, AppProvider remote unpair, and LinuxFileStorage. Measured Fallow health remains 0 findings in both projects.

## Electron main-process coverage

- Done: added tests for `electron/appPaths.ts` (asset/source path resolution, packaged binary lookup, Python discovery, project-root walking), `electron/appLog.ts` (guarded logging, read/write/trim/failure paths, path selection), `electron/deviceLogs.ts` (sanitized log creation, dev/packaged directory resolution, cleanup/rotation), `electron/credentials.ts` (directory/file reads/writes, identity creation, backend URL resolution), and `electron/preload.ts` (prefill env values, IPC channel map, listener cleanup). All five modules are at 100% statements; User App suite is 335 tests passing with 91.43% statements, and measured Fallow health remains 0 findings across 44/44 matched files.
- Done: added tests for `electron/agentRuntime.ts` (config writing and legacy migration, child-process spawn/stdout/stderr handling, marker commands, crash-loop/restart exits, remote-unpair cleanup, kill escalation, service-mode start, and hang watcher). The module is at 195/196 statements; User App suite is 350 tests passing with 92.01% statements, and measured Fallow health remains 0 findings across 45/45 matched files.
- Done: added tests for `electron/agentService.ts` (Windows service state caching and install checks, IPC token creation, service-mode command executor across lock/start/stop/notify/update/rollback commands, IPC auth/failure/unpair cleanup, service install/remove/update stop flows). The module is at 226/235 statements; User App suite is 360 tests passing with 92.34% statements, and measured Fallow health remains 0 findings across 46/46 matched files.
- Done: added tests for `electron/emulator.ts` (credential adoption, start/resume lifecycle, packaged/script launch paths, process output and exit events, polling timeouts/errors, kill escalation, and cleanup). The module is at 178/179 statements; User App suite is 372 tests passing with 92.75% statements, and measured Fallow health remains 0 findings across 47/47 matched files.
- Done: added tests for `electron/updater.ts` (snapshots/modes, source git update checks and source one-shot updates, packaged checks with error mapping, auto-updater lifecycle events, one-shot update/command-result retries, rollback flows/channel reset, and auto-check scheduling/throttling). The module is at 334/348 statements; User App suite is 384 tests passing with 93.07% statements, and measured Fallow health remains 0 findings across 48/48 matched files.
- Done: added tests for `electron/main.ts` (startup/ready flow, window lifecycle and events, tray/menu/activation handlers, launch-at-login platform branches, hidden/first-launch behavior, tray/dock/Windows overlay indicators, updater/agent hooks, and single-instance-lock exit). The module is at 166/168 statements; User App suite is 391 tests passing with 93.34% statements, and measured Fallow health remains 0 findings across 49/49 matched files.
- All previously untested Electron main-process modules now have direct test coverage; remaining uncovered lines are defensive fallbacks.

## Final advisory cleanup

- Done: cleared all remaining Fallow refactoring targets:
  - Frontend: split `AuthContext` provider/session logic into `useAuthSession` and `authHelpers`; split `deviceTaxonomy` into role catalog, role-key, role-label, and payload helpers; made `ProposalCard` import the AI widget stylesheet it depends on explicitly.
  - User App: split `deviceIdentity` into type/OS detection/version/family helpers; split `AppProvider` into prefill, provisioned-check, and remote-unpair hooks; split the Android agent bridge into availability, lifecycle, update, and event modules; made the Electron API contract in `electron/preload.ts` the explicit shared type for `credentialStorage`; split the API unit tests into device, commands, and provisioning suites with shared HTTP mocks.
- Final verification: frontend 568 tests pass, 92.53% statements, measured Fallow health 0 findings and 0 refactoring targets; User App 391 tests pass, 93.34% statements, measured Fallow health 0 findings and 0 refactoring targets. Remaining hidden change-coupling pairs are historical/feature co-change advisory signals only, not refactoring targets.
