# Fallow Follow-up Tasks

**Status**: In progress
**Source**: Fallow 4.0.1 analysis of `frontend/` and `user_app/` on 2026-12-25
**Goal**: Work through dead code, duplication, complexity, test coverage, and CI guardrails reported by Fallow.

Run the analysis from each JavaScript project:

```bash
cd frontend && npx --yes fallow
cd user_app && npx --yes fallow
```

Project config lives in `frontend/.fallowrc.json` and `user_app/.fallowrc.json`.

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

- Partial: F6 - `src/pages/Sites/SiteDetail.jsx` split into header, stats, devices section, and device row components; `src/pages/Dashboard.jsx` data/map/anomaly logic extracted into focused helpers; `src/pages/Device/DeviceHistory.jsx` split into row, banner, details dialog, result view, and nested result components; remaining large components Open:
  - `src/pages/Device/DeviceDetail.jsx` (`Device`)
  - `src/pages/Device/PushReview.jsx` (`PushReview`)
- Partial: F7 - refactored and complexity findings cleared for `DeviceWidgets.jsx` `DeviceInfoWidget`, `AskAIWidget.jsx` `AskAIWidget`, `useAIConversation.js` `handleAsk`, `AIProposalsList.jsx` `PlanCard`, `AIReliabilityPanel.jsx` `AIReliabilityPanel`/`fetchAll`, `ActiveAlertsTicker.jsx` `ActiveAlertsTicker`, `SiteDetail.jsx` `SiteDetail`, and `DeviceHistory.jsx` `DeviceHistory`; remaining functions Open:
  - `DeviceDetail.jsx`: `Device`, `handleTerminalSubmit`, `handleDirectConnect`
- Open: F8 - review hotspot/change-coupling candidates before large refactors, especially:
  - `src/pages/Device/DeviceWidgets.jsx`
  - `src/components/Dashboard/AskAIWidget.jsx`
  - `src/pages/Device/DeviceDetail.jsx`
  - `src/pages/Device/PushReview.jsx`
  - `src/services/api.js`

### User App

- Open: U8 - split `electron/main.ts` into smaller modules, starting with:
  - `registerIpcHandlers`
  - `installManagedElevation`
  - `child.on("exit")`
  - `executeServiceCommand`
  - update-check and source-update flows
- Done: U9 - refactored and complexity findings cleared for:
  - `src/views/HomeDashboard.tsx`: `HomeDashboard`
  - `src/views/DeviceInfo.tsx`: `DeviceInfo`, `build`, `handleUnpair`
  - `src/views/Permissions.tsx`: `Permissions`, `syncGroup`, `fetchPermissions`
  - `src/views/SetupWizard.tsx`: `handleComplete`, `Step1`, `ReviewStep`
  - `src/components/PermissionConsentPrompt.tsx`: `respond`
  - `src/utils/deviceIdentity.ts`: `nativeOSDetails` (also fixed `darwin` being classified as Windows)
  - `electron/serviceCommands.ts`: `planServiceCommand`

## P4: Tests and coverage

- Open: F9 - add or expand tests for untested frontend areas, especially:
  - `src/contexts/AuthContext.jsx`
  - `src/hooks/useAIConversation.js`
  - `src/pages/Device/DeviceHistory.jsx`
  - `src/pages/Device/DeviceDetail.jsx`
  - `src/pages/Agents.jsx`
- Open: U10 - add or expand tests for untested User App areas, especially:
  - `electron/main.ts` elevation and IPC flows
  - `src/views/HomeDashboard.tsx`
  - `src/views/DeviceInfo.tsx`
  - `src/views/Permissions.tsx`
  - `src/views/SetupWizard.tsx`
  - `src/components/PermissionConsentPrompt.tsx`
  - `electron/serviceCommands.ts`
- Open: F10/U11 - generate frontend and User App coverage JSON and rerun Fallow with `--coverage` so CRAP scores are measured rather than estimated.

## P5: Guardrails in CI

- Done: C1 - added Fallow config files for `frontend/` and `user_app/` with intentional ignores.
- Open: C2 - decide whether to pin Fallow as a dev dependency or run it through `npx` in CI.
- Open: C3 - add a non-blocking or changed-files-only Fallow check to CI, for example `fallow audit`.
- Done: C4 - documented the cleanup commands and intentional exceptions in the repository.
- Open: C5 - re-run Fallow after each phase and confirm findings decrease without adding new complexity.

## P1 Verification Snapshot

- Frontend: 0 dead-code findings; 272 tests passed; lint, format check, and build passed.
- User App: 0 dead-code findings; 248 tests passed; lint and build passed.
- Fallow dead-code gate passes in both projects after P1.

## P2 Verification Snapshot

- Frontend: 0 duplication findings (0.0% duplicated); dead-code remains 0; 272 tests passed; lint, format check, and build passed.
- User App: 0 duplication findings (0.0% duplicated); dead-code remains 0; 248 tests passed; lint and build passed.
- Fallow dead-code and duplication gates pass in both projects after P2.

## P3 Progress Snapshot

- Frontend: cyclomatic/cognitive complexity findings reduced from 45 to 14 (high cognitive 25 to 8, high cyclomatic 20 to 6); complexity findings cleared for `DeviceInfoWidget`, Agents sort, `AskAIWidget`, `useAIConversation` `handleAsk`, `PlanCard`, `AIReliabilityPanel`, `ActiveAlertsTicker`, `SiteDetail`, `Dashboard`, and `DeviceHistory`. Added `agentSort` unit tests. Estimated high-CRAP findings rose because refactors split complex functions into smaller helpers; P4 coverage will measure these accurately.
- User App: complexity findings reduced from 110 to 85 (high cognitive 25 to 11, high cyclomatic 10 to 1); `deviceIdentity` has 0 findings; complexity findings cleared for all U9 targets including `HomeDashboard`, `DeviceInfo`, `Permissions`, `SetupWizard`, `PermissionConsentPrompt`, and `planServiceCommand`. Added Windows/macOS identity tests and start/stop program tests.
- Remaining P3 findings are mostly estimated high-CRAP coverage items (tracked under P4) and larger refactors (F6, remaining F7, F8, U8).
