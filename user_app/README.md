# HOMEPOT Agent — User App

Desktop client for the HOMEPOT device management platform. Runs as a
browser-based SPA during development and as a native Electron shell in
production.

## Quick start

```bash
npm install
npm run dev              # browser-only SPA at http://localhost:5174
VITE_ELECTRON=true npm run dev   # launch Electron with HMR
```

## Scripts

| Command | Description |
|---|---|
| `npm run dev` | Vite dev server (browser only) |
| `npm run electron:dev` | Electron + Vite HMR |
| `npm run build` | TypeScript check + production build |
| `npm run electron:build` | Build + package with electron-builder |
| `npm run android:sync` | Build the web bundle and sync it into `android/` |
| `npm run android:build:debug` | Build a sideloadable debug APK (needs Android SDK + JDK 21) |
| `npm run android:open` | Open the Capacitor project in Android Studio |
| `npm run preview` | Preview production build |

## Routes

| Path | View | Description |
|---|---|---|
| `/` | redirect | → `/home` if provisioned, → `/setup` if not |
| `/setup` | Step 1 | Device details (Site ID, hostname, type, OS) |
| `/signin` | Step 2 | Bootstrap key entry — site-level enrolment token |
| `/setup/review` | Step 3 | Review details and complete setup |
| `/home` | Dashboard | Status, gauges, heartbeat (post-provisioning) |
| `/claim` | Claim device | Enter intent ID + claim token |
| `/permissions` | Permissions | Toggle data collection access |
| `/settings` | Device Info | Identity DNA table, unpair |

## Architecture

### Technology stack

- **React 19** + **TypeScript** with Vite
- **react-router-dom** for URL-based routing
- **Electron** (optional, via `VITE_ELECTRON=true`) for native desktop
- **electron-builder** for packaging

### Credential storage

Credentials are stored through a `CredentialStorage` abstraction:

| Environment | Implementation | Storage location |
|---|---|---|
| Browser | `SimulationStorage` (fallback) | `localStorage` + `sessionStorage` |
| Electron | `ElectronStorage` (IPC bridge) | `~/.homepot/credentials` (mode 0600) |
| Capacitor Android | `AndroidPreferencesStorage` | Android SharedPreferences via `@capacitor/preferences` |

Detection order: `window.electronAPI` → Capacitor native Android →
`SimulationStorage`.

### Electron features (VITE_ELECTRON=true)

| Feature | Implementation |
|---|---|
| Window | Preferred 420×740, clamped to display work area, non-resizable, centred |
| System tray | Emerald icon, context menu (Show / Update available / Quit) |
| Hide on close | Minimises to tray instead of quitting |
| Credential storage | IPC to main process, filesystem-backed |
| Device identity | `os.hostname()`, `os.networkInterfaces()`, `os.cpus()` via IPC |
| App version | `app.getVersion()` via IPC |
| Dev-mode bypass | In-app skip buttons for testing without backend |

### Development mode

When `VITE_ELECTRON` is not set, the app runs as a normal browser SPA.
All Electron-specific code is hidden behind `window.electronAPI` detection,
so the same codebase works in both modes.

In dev mode, each flow provides a bypass:
- **/signin**: "Dev: Skip Bootstrap Key" fills in a key and advances
- **/setup/review**: "Dev: Complete Setup" generates a fake API key and
  device ID without calling the backend

## Building for distribution

The packaged app ships the **on-device agent** and the **emulator** as frozen
PyInstaller binaries (no Python/repo checkout needed on the target device):

```bash
# 1. Build the frozen binaries (must run before packaging; outputs land in pyinstaller-dist/)
PYTHONPATH=backend/src python -m PyInstaller packaging/agent.spec --distpath user_app/pyinstaller-dist --workpath /tmp/pyinstaller-agent
python -m PyInstaller packaging/emulator.spec --distpath user_app/pyinstaller-dist --workpath /tmp/pyinstaller-emulator

# 2. Package the app (copies pyinstaller-dist/ → resources/bin in the bundle)
npm run electron:build
```

`pyinstaller-dist/` stays **outside** `user_app/dist` because the frontend
`vite build` empties `dist/` on every run and would otherwise wipe the
binaries before electron-builder copies them into the app. See
[`packaging/README.md`](../packaging/README.md) for the full packaging
workings. In CI the `.github/workflows/user-app-build.yml` `package` job runs
the PyInstaller step per OS and electron-builder publishes **draft GitHub
releases** (drives auto-update on real devices).

Output goes to `release/`:

| Platform | Format |
|---|---|
| Linux | `.deb`, `.rpm`, `.AppImage` |
| macOS | `.dmg`, `.zip` |
| Windows | `.nsis` (installer), `.msi` |

Artifact names follow `homepot-agent-<version>-<platform>-<arch>.<ext>`, for
example `homepot-agent-0.3.59-windows-x64.exe` or
`homepot-agent-0.3.59-macos-arm64.dmg`. Releases up to `v0.3.58` keep their
legacy names (`homepot-agent-setup-<version>.exe` on Windows, no platform token
on macOS/Linux); the convention applies from the next publish.

### Linux desktop runtime

- Packaged Linux builds keep device logs and app events alongside the agent
  data directory: `~/Homepot/logs/` (`agent-*.log`, `emulator-*.log`,
  `agent.log`) and `~/Homepot/app-events.json`. This directory is writable
  under AppImage and `/opt` installs and is collected by `collect_support_bundle`.
- Launch at login uses an XDG autostart entry at
  `~/.config/autostart/homepot-agent.desktop` (honoring `XDG_CONFIG_HOME`). It
  uses the persistent AppImage path when running from an AppImage, passes
  `--hidden` to start in the tray, and is refreshed on startup after an
  AppImage self-update changes the filename.
- Manage elevation installs the scoped `homepot-ctl` helper and sudoers drop-in
  via `pkexec`, and verifies the layer through `sudo -n homepot-ctl status`.
- Auto-update is silent in place for AppImage; `.deb`/`.rpm` installs use the
  system package manager through `pkexec`/`sudo` and may prompt for admin
  authentication.

### Android (Capacitor)

The React renderer is wrapped with Capacitor 9 in `capacitor.config.ts` and
the checked-in `android/` project. The app id is `com.homepot.agent`; the
Android version name/code follows `package.json`.

```bash
cd user_app
npm run android:sync
cd android && ./gradlew assembleDebug
# output: android/app/build/outputs/apk/debug/app-debug.apk
```

Local builds need JDK 21 and the Android SDK (API 37). CI runs Android lint and
the same debug/release APK builds in the `android` job of
`.github/workflows/user-app-build.yml`, validates package/version metadata,
launchable activity, debug and release signing, and uploads the APK as the
`release-android` artifact with the `latest-android.yml` feed and
`checksums.android.json` fragment. If environment secrets
`ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS`,
and `ANDROID_KEY_PASSWORD` are configured in the protected
`android-release-signing` GitHub Environment (restricted to `main`), the
trusted-main `android-release` job publishes the release-signed variant;
otherwise it stages the debug-signed fallback. Pull-request CI validates
signing only with an ephemeral test certificate. Published
releases carry the APK on the Dashboard Downloads page as an Android test build
named `homepot-agent-<version>-android.apk` (v0.3.58 retains the legacy
`homepot-agent-0.3.58-android-debug.apk` name). The fallback debug keystore is
ephemeral, so uninstall `com.homepot.agent` before reinstalling if the signing
key changed. The backend CORS allowlist must include `https://localhost`, the
origin Capacitor serves the bundled web app from on Android.

The Android WebView uses the same bounded renderer shell: the card stays at a
maximum phone-like width and height on tablets and in landscape, and the
viewport respects system-bar safe areas with `viewport-fit=cover`.

Android tests:

```bash
cd user_app/android
./gradlew lintDebug                  # Android lint
./gradlew testDebugUnitTest          # JVM checks (app id, version mapping)
./gradlew connectedDebugAndroidTest  # instrumented launch checks on an emulator/device
```

CI runs the unit tests as part of the `android` job and the instrumented tests
on an API 37 emulator in the `android-tests` job of the same workflow. The
`android-tests-arm64` job builds an arm64-v8a-only debug APK
(`-PhomepotAbis=arm64-v8a`) and runs the same instrumented suite on an API 35
Google APIs emulator using ARM translation. The `android-tests-release` job
signs a release-variant build with an ephemeral test certificate and runs
black-box release smoke instrumentation (`-PhomepotTestBuildType=release`)
under production R8 rules for application classes (with harness-only keeps for
shared runner runtime dependencies), covering WebView/Capacitor loading,
provider IPC, staged Python runtime, and foreground service startup. All
instrumented jobs upload their test reports as artifacts. Production signing activation and signed-update validation steps are
documented in `docs/user-app-releases.md`.

The Android app embeds the same React UI and on-device Python agent runtime
described in
[`docs/android-embedded-agent.md`](../docs/android-embedded-agent.md): after
provisioning, the `HomepotAgent` plugin starts a foreground service in the
`:agent` process that sends registration, heartbeats, telemetry, live logs, and
polling/FCM wake-ups. Credential storage uses Android Keystore AES-GCM
encryption. Home and Settings match the desktop UI (no in-app Agent Runtime
card); runtime status is reported to the backend and shown on the Dashboard
Device Details page (heartbeat, uptime, restarts, push channel). Settings keeps
remote unpair handling, APK update, and a debuggable-build rollback action.
Native FCM delivery still depends on backend service-account configuration;
polling and the pending wake-up queue remain the fallback. See
[`docs/android-review-guide.md`](../docs/android-review-guide.md) for the
real-device validation checklist.

## Roadmap

| PR | Focus |
|---|---|
| **U1** | Standalone Electron desktop shell with routing, sign-in, and native storage |
| **U2** | Device-credential auth — bootstrap key replaces SSO cookie login |
| **U3** | Device permissions DB model + API (capabilities, admin-override) |
| **U4** | Wire Permissions UI to backend (fetch, debounced PATCH, loading/error states, capability-aware) |
| **U5** | Agent-side permission enforcement (fetch perms on poll, gate privileged commands, capability-aware DNA registration) |
| **U6** | Real device DNA — fetch MAC, local IP, OS via device-credential auth, fall back to Electron IPC or credential storage |
| **U7** | Error boundaries, API service layer, unit tests (credentialStorage, API, views), integration tests |

See [`docs/device-lifecycle-and-ownership.md`](../docs/device-lifecycle-and-ownership.md#user-app-prs) for details.

## Trust model

The User App governs **what** the backend is allowed to do on this device
via the Permissions page.  Every push notification command is checked
against the stored permissions before it is dispatched — see
[`docs/agent-permissions-trust-model.md`](../docs/agent-permissions-trust-model.md).
