# User App Releases & Versioning

How a User App build becomes an installer a technician can download, and the
one rule that keeps it honest: **a version number identifies one set of bytes.**

## 1. The rule

```
one version number  ==  one set of bytes
```

The version number is the identity of a build. Three separate things key on it:

| Consumer | How it uses the version |
|---|---|
| The auto-updater in a packaged app | Polls GitHub, compares against its own version, downloads anything newer |
| The dashboard Downloads page | Renders the version and the SHA-256 of each installer |
| A technician reading the page | Compares the displayed digest against the file they downloaded |

If one version number could mean two different builds, all three disagree — and
the failure is silent. A technician cannot tell which installer is which, and an
updater may believe it already has a version whose bytes it has never seen.

This happened once: `v0.3.0` existed as two byte-sets, because installers were
copied to the server by hand from whichever build happened to be nearby. The
mirror and the guard below exist to make that impossible.

## 2. Where the version lives

`user_app/package.json`, in one place:

```json
{
  "name": "homepot-agent",
  "version": "0.3.2"
}
```

**Nothing increments it automatically.** CI reads it; nobody writes it. A new
version is a deliberate commit:

```bash
npm --prefix user_app version 0.3.2 --no-git-tag-version
```

That updates `package.json` and `package-lock.json`. Commit both.

Because the version is manual, an ordinary merge does **not** produce a release.
Frontend, docs and script changes get built and tested, but no release is
created, because the number did not move.

## 3. What triggers a build

`.github/workflows/user-app-build.yml` runs on:

- a push to `main` touching `user_app/**`, `packaging/**`, `backend/**`, or the workflow itself;
- a pull request touching the same paths (build and test, no publish);
- a manual dispatch with **`publish=true`** (build, upload, and publish) or
  **`publish=false`** (build and upload, leaving a draft for review).

A push only ever *builds*. Publishing is always a manual dispatch:

```bash
gh workflow run user-app-build.yml --ref main \
  -f publish=true \
  -f api_base_url='https://homepot.cabera.com/api/v1'
```

`api_base_url` is baked into the packaged app. Get it wrong and every installer
points at the wrong backend — the renderer has no `.env` in CI, so without this
the bundle falls back to `http://localhost:8000` and points at the technician's
own machine.

## 4. What a publish run produces

The `publish` job assembles a release with **16 assets**:

| Kind | Files | Notes |
|---|---|---|
| Installers | 8 | `.exe`, `.msi`, `.dmg`, `.zip`, `.AppImage`, `.deb`, `.rpm`, `.apk` |
| Blockmaps | 3 | `.exe`, `.zip`, `.dmg` only — see below |
| Update feeds | 4 | `latest.yml`, `latest-mac.yml`, `latest-linux.yml`, `latest-android.yml` |
| Manifest | 1 | `checksums.json` — SHA-256 and SHA-512 per installer |

`checksums.json` is built per platform during packaging, merged by the publish
job, and gated: the build fails if a file a feed references has no checksum
entry, or if the feed's `sha512` disagrees with the file. The Downloads page
shows its `sha256` values; the updater uses the feeds' `sha512`.

**Artifact naming.** Desktop installers follow
`homepot-agent-<version>-<platform>-<arch>.<ext>`: for example
`homepot-agent-0.3.59-windows-x64.exe`,
`homepot-agent-0.3.59-macos-arm64.dmg`, and
`homepot-agent-0.3.59-linux-x86_64.AppImage`. The Android APK is currently a
universal debug build, so it uses `homepot-agent-<version>-android.apk` without
an architecture token; a future per-ABI APK would add one.

**Android artifact.** The Android job builds the Capacitor debug APK only after
Android lint and JVM unit tests pass, verifies its package name, version
name/code, launchable activity, and debug signature, then stages it as
`homepot-agent-<version>-android.apk` with `latest-android.yml` and a
`checksums.android.json` fragment. The publish job merges that fragment into
`checksums.json` and uploads the APK with the other installers.

**Blockmaps.** electron-updater uses these for differential (delta) updates, so
without them every update downloads the full ~130–165 MB. electron-builder emits
them only for the Windows NSIS installer and the macOS zip/dmg, so exactly three
exist. Note that `latest-linux.yml` advertises a `blockMapSize` for the AppImage
even though no AppImage blockmap is ever written — that is upstream
electron-builder behaviour, it is harmless (the updater falls back to a full
download), and it must **not** be gated on, or every build fails forever.

## 5. The guard: no republishing different bytes

The publish job creates (or reuses) a **draft** release and uploads with
`--clobber`. Without a check, this sequence would silently corrupt a release:

1. merge a change that alters what goes inside the installers;
2. run a build — `package.json` still says `0.3.2`;
3. it reuses the existing `v0.3.2` release and **overwrites** the assets.

The tag would then describe two builds. A rebuild of an *unchanged* tree is
byte-identical, so re-runs look harmless right up until the day they are not.

Before uploading, the job hashes the freshly built assets and compares them
against the release's own per-asset digests:

| Situation | Result |
|---|---|
| Re-run of the same tree (digests match) | passes |
| Rebuild after a change, version not bumped | **fails**, naming the differing files |
| First publish (no release, or no assets yet) | passes |

The failure tells you what to do:

```
ERROR: 1 file(s) differ from the bytes already published under this version.
       The version number is the identity of the bytes: ...
       Bump the version in user_app/package.json and rebuild.
```

Two implementation details worth knowing if you edit this step:

- The release is looked up from the release **list**, not `releases/tags/<tag>`.
  The tag endpoint returns **404 for drafts**, and a draft is the normal case.
- `gh release view --json assets` cannot be used: it does not surface `digest`.

## 6. Publishing vs. leaving a draft

The `publish` input controls what happens after the assets are uploaded:

- **`publish=true`** — the workflow promotes the release at the end
  (`gh release edit <tag> --draft=false --latest`). The run has already verified
  every checksum and refused to overwrite a published version with different
  bytes, so this is the normal release path.
- **`publish=false`** — the workflow uploads the assets to a **draft** and stops.
  Nothing is visible to devices until you promote it deliberately:

  ```bash
  gh release edit v0.3.2 --draft=false --latest
  ```

The mirror (`mirror-downloads.sh`) refuses to mirror a draft, so a draft never
reaches `/downloads` — and thus never reaches a device. Whether the workflow
publishes directly or you promote a draft by hand, that promotion is what makes
devices see the new version. If you want a look first, dispatch with
`publish=false` and inspect:

```bash
gh release view v0.3.2 --json tagName,isDraft --jq '"tag=\(.tagName) draft=\(.isDraft)"'
gh release view v0.3.2 --json assets --jq '.assets[] | "\(.size)\t\(.name)"' | sort -k2
```

## 7. One source, one destination

The GitHub release is the single source of truth, and both the dashboard and
the devices read from the same verified mirror:

```
GitHub release  ──>  dashboard /downloads  ──>  packaged devices (auto-updater polls /downloads/latest.yml)
                         │
                         └──────────>  technicians (Downloads page)
```

The server's `downloads/` directory is a verified *mirror* of the GitHub
release, never a separate copy. Mirroring, verification and rollback are
covered in
[Server Deployment](server-deployment.md#mirroring-the-release-preferred).

Practical consequence: never hand-copy an installer into the server's
`downloads/` directory. Change the release, then re-mirror. Hand-copying is how
`v0.3.0` came to exist as two byte-sets.

## 8. Release checklist

1. Bump the version and commit it:
   ```bash
   npm --prefix user_app version 0.3.X --no-git-tag-version
   ```
2. Merge the bump to `main`.
3. Confirm the build for that commit succeeded.
4. Dispatch the publish run. Use `publish=true` to publish immediately, or
   `publish=false` to stage a draft and promote it after review
   (`gh release edit v0.3.X --draft=false --latest`).
5. Verify the release:
   - **16 assets**, including `checksums.json`, the Android APK (`homepot-agent-<version>-android.apk`), its feed, and the three blockmaps;
   - every manifest entry matches the release's own digests and sizes;
   - each feed's `sha512` matches the manifest, and its `version:` matches;
   - the Android APK contains the embedded agent runtime (for example
     `lib/arm64-v8a/libpython3.13.so`, `assets/chaquopy/`, and
     `HomepotAgentService`); the build job asserts this, and a missing runtime
     means devices will enrol but never send heartbeats.
6. Dry-run the mirror on the server, then install it (running the script from
   the deployed checkout, not from a `~/bin` copy):
   ```bash
   cd /var/www/homepot.cabera.com
   DRY_RUN=1 ./scripts/mirror-downloads.sh v0.3.X
   ./scripts/mirror-downloads.sh v0.3.X
   ```
7. Confirm the Downloads page shows the new version with digests, and that
   missing paths now 404 rather than returning the SPA page.

Note that the *dashboard* serving that page has its own independent version:
its commit comes from a frontend build, not from the app version above, and is
visible at `/build-info.json`
([Server Deployment §8](server-deployment.md#is-the-deployed-dashboard-current)).

## 9. Current releases

| Version | Notes |
|---|---|
| `v0.3.59` | Latest. First release of the embedded-agent Android APK (`homepot-agent-0.3.59-android.apk`, debug-signed fallback) with `latest-android.yml` and aligned desktop installer names (`homepot-agent-0.3.59-<platform>-<arch>.<ext>`); 16 assets total. |
| `v0.3.58` | Previous. First release that publishes the Android debug-signed APK (`homepot-agent-0.3.58-android-debug.apk`, legacy filename from before the Android naming alignment) plus `latest-android.yml` on the Downloads page; 16 assets total. |
| `v0.3.57` | Release before Android APK delivery; no Android asset. |
| `v0.3.2` | First release carrying blockmaps and `checksums.json`. |
| `v0.3.1` | Has `checksums.json`, no blockmaps. Never mirrored. |
| `v0.3.0` | Predates `checksums.json`; existed as two byte-sets. Superseded. |

Starting with `v0.3.59`, the Android asset is
`homepot-agent-<version>-android.apk` (matching the `app-version-platform`
pattern used by the desktop installers). The `v0.3.58` release keeps its
original `homepot-agent-0.3.58-android-debug.apk` filename.

Starting with `v0.3.59`, desktop artifacts use
`homepot-agent-<version>-<platform>-<arch>.<ext>`; `v0.3.58` retains the legacy
Windows name `homepot-agent-setup-0.3.58.exe`.

---

## 10. Auto-update behavior (end-user experience)

The packaged User App checks for updates automatically. This section documents
the behavior so technicians know what to expect.

### Update source

Packaged builds read the electron-builder feed (`latest.yml` /
`latest-mac.yml` / `latest-linux.yml`) served from the dashboard's
**`/downloads`** directory via a `generic` provider, not GitHub directly. The
server directory is a verified mirror of the GitHub release, so the Downloads
page and the auto-updater always read the same bytes.

### Check schedule
- **First check**: 5 seconds after app launch
- **Periodic check**: every 10 minutes thereafter
- **On demand**: when Settings opens and once a minute while it stays open,
  when the window regains focus (throttled to once every 2 minutes), and when
  the machine wakes from sleep

The background check is **check-only**: it notifies "update available" but never
downloads or restarts on its own.

### Update flow (one-shot)
A single "Update app" action in Settings performs the whole update:
1. **Check** — compares the app version against `/downloads/latest.yml`
2. **Download** — progress shown as a percentage
3. **Install & restart** — the app quits, the installer runs silently, and the
   app relaunches on the new version

There is no separate "Restart to Install" step — the update is one-shot.

### Rollback (previous release)

A broken release can be rolled back from the Dashboard or by the AI with the
`rollback_app` command, or by running the previous installer by hand from the
Downloads page. This is the one-step-back path.

- The mirror script publishes a `previous` channel next to `latest.yml`
  (`previous.yml`, `previous-mac.yml`, `previous-linux.yml`, ...). It carries
  the previously served release's feed and hard-links its installers, so the
  rollback copy costs no extra disk.
- The app switches to the `previous` channel with `allowDowngrade`, downloads
  the older installer in full, and restarts to install it.
- The channel is restored to `latest` (with downgrades disabled) if the
  rollback cannot start, so a later normal update never silently downgrades.
- After a rollback, publish a fixed release (or re-mirror the last-good one);
  otherwise the `latest` feed still points at the broken release.

### Linux runtime notes

- Packaged Linux builds store `app-events.json` under `~/Homepot/` and
  Electron-captured agent/emulator logs under `~/Homepot/logs/`, alongside the
  Python agent's `agent.log` and `submissions.jsonl`, so support bundles include
  them. Dev/source runs keep the repo `logs/` directory.
- Packaged builds register an XDG autostart entry at
  `~/.config/autostart/homepot-agent.desktop` (honoring `XDG_CONFIG_HOME`)
  that starts the app hidden in the tray (`--hidden`) at login and points at
  the persistent AppImage path when applicable. AppImage self-update refreshes
  the entry on the next startup if the image filename changes.
- Manage elevation runs `homepot-ctl-install.sh` through `pkexec` and installs
  the scoped helper/sudoers drop-in; verification uses `sudo -n homepot-ctl
  status` so it works where `/etc/sudoers.d` is not user-readable.

### Update modes
| Mode | Channel | Notes |
|------|---------|-------|
| Packaged app | Dashboard `/downloads` (`generic` provider) | Reads `latest.yml` / `latest-mac.yml` / `latest-linux.yml`; Linux AppImage updates silently, `.deb`/`.rpm` use the package manager via `pkexec`/`sudo` and may prompt |
| Source checkout (dev) | Git (`git fetch` + `git rev-parse`) | Shows commits behind `origin/main` |
| Neither | Disabled | Reports "Automatic updates are not enabled for this build" |

### What the Dashboard technician sees
- **Settings page**: "Last checked" timestamp + current version; opening the
  page refreshes the state immediately instead of waiting for the next poll
- **Tray icon**: tooltip and a clickable "Update vX.Y.Z available" menu item
  that opens Settings. On macOS the menu bar shows an "Update" title and the
  dock icon gets a badge; on Windows the taskbar icon gets an overlay
- **OS notifications**: Native toast when update available and when downloaded

### Important notes
- Updates are **one-shot** — a single "Update app" action downloads and installs.
- Devices only see **published** releases that have been **mirrored** to
  `/downloads`. A draft is never mirrored, so it never reaches a device.
- The agent binary inside the app is updated as part of the app update — no separate agent update needed.
- On Windows, the NSIS installer runs silently and replaces the app in `%LOCALAPPDATA%\Programs\homepot-agent\`.
- On macOS, the in-app updater removes the `com.apple.quarantine` extended attribute from the downloaded update before Squirrel.Mac installs it, so Gatekeeper does not require "Open Anyway" on every update. The running app bundle is also cleaned on startup. Developer ID signing and notarization (see [§11](#11-code-signing)) remain the permanent fix.
- On Linux, AppImage updates replace the image in place via `$APPIMAGE` and need no admin prompt. `.deb`/`.rpm` updates call `dpkg`/`apt` or `dnf`/`zypper`/`rpm` through `pkexec`/`sudo`, so unattended `update_app` should be validated on the AppImage package.
- Windows artifacts are **not code-signed**; macOS builds are ad-hoc signed unless Developer ID/notarization secrets are configured; see [§11](#11-code-signing).

## 11. Code signing

Status: **Partial** — no paid certificate is configured, so production builds
still ship unsigned by default. A zero-cost path via the
[SignPath Foundation](https://signpath.org/) open-source programme is wired into
the packaging workflow (`.github/workflows/user-app-build.yml`, `sign-windows`
job) and activates automatically once the project is approved and the
`SIGNPATH_API_TOKEN` / `SIGNPATH_ORGANIZATION_ID` / `SIGNPATH_PROJECT_SLUG`
secrets are set. Until then the workflow produces unsigned artefacts and the
workarounds in
[Windows Install and Uninstall Troubleshooting](user-app-windows-troubleshooting.md)
apply.

This is not cosmetic. An unsigned NSIS uninstaller copies itself to `%TEMP%` as
`Un_A.exe`, Windows Security refuses to start it, and the uninstall ends with
"Error launching installer" ([#1003](https://github.com/brunel-opensim/homepot-client/issues/1003)).
Workarounds for affected machines are in
[Windows Install and Uninstall Troubleshooting](user-app-windows-troubleshooting.md).

### What has to be signed

Three binaries, all produced by the same certificate:

| Binary | Produced by |
|---|---|
| `HOMEPOT Agent.exe` | electron-builder, app packaging |
| `homepot-agent-<version>-windows-x64.exe` | electron-builder, NSIS target |
| The embedded uninstaller | electron-builder, `NsisTarget.computeScriptAndSignUninstaller` |

electron-builder signs the uninstaller only when it generates the NSIS script
itself; a custom `nsis.script` disables uninstaller signing. We use the stock
script, so nothing blocks it.

### Options

| Option | Cost | Notes |
|---|---|---|
| OV Authenticode certificate | ~£200–400/yr | Simplest wiring: `CSC_LINK` + `CSC_KEY_PASSWORD` as CI secrets, no config change needed — electron-builder picks them up automatically. Publisher is confirmed immediately; SmartScreen reputation still accrues over weeks. |
| EV certificate | ~£300–500/yr | Instant SmartScreen reputation, but the key lives on a hardware token, which is awkward on hosted CI and usually needs a signing service. |
| Azure Trusted Signing | ~$10/mo | Native support via `win.azureSignOptions` in the electron-builder version we pin. CI-friendly. Requires roughly three years of verifiable organisation history. |
| SignPath Foundation | Free (OSS) | Zero-cost route for this Apache 2.0 project. Signs the Windows `.exe`, NSIS installer and embedded uninstaller via the `sign-windows` job in `user-app-build.yml`. Publisher shown is "SignPath Foundation"; SmartScreen reputation starts fresh. Requires project approval and a code-signing policy on the project home page (see README §Code signing policy). |

**Activating SignPath.** Once the project is approved by the SignPath Foundation,
add these repository secrets (Settings → Secrets and variables → Actions):
`SIGNPATH_API_TOKEN`, `SIGNPATH_ORGANIZATION_ID`, `SIGNPATH_PROJECT_SLUG`,
`SIGNPATH_SIGNING_POLICY_SLUG`. The `sign-windows` job then runs automatically
on every build and the publish job ships the signed artefacts; no further code
change is needed. Until then the job is skipped and builds stay unsigned.

### SignPath Foundation application (tracking)

- **Submitted:** 2026-11-24
- **Status:** Pending review (SignPath Foundation open-source programme).
- **What was submitted:** project name/URL, homepage, download URL, tagline,
  category (Application), build system (GitHub Actions), primary discovery
  channel (GitHub), reputation evidence (public repo, 45 releases, Read the Docs,
  ICCS 2026 paper, consortium backing), and the code-signing policy published in
  `README.md` § "Code signing policy".
- **Evidence links provided:** https://github.com/brunel-opensim/homepot-client,
  https://homepot-client.readthedocs.io/en/latest/, https://homepot.cabera.com/downloads
- **Expected response:** a few weeks; SignPath may request clarifications or
  changes.

**Post-approval checklist (do not start until approved):**

1. Receive `SIGNPATH_ORGANIZATION_ID`, `SIGNPATH_PROJECT_SLUG`,
   `SIGNPATH_SIGNING_POLICY_SLUG` and an API token from SignPath.
2. Add all four as repository secrets
   (`SIGNPATH_API_TOKEN`, `SIGNPATH_ORGANIZATION_ID`, `SIGNPATH_PROJECT_SLUG`,
   `SIGNPATH_SIGNING_POLICY_SLUG`).
3. Install the SignPath GitHub App on the repository and link the Trusted Build
   System (GitHub.com) to the SignPath project.
4. Dispatch a publish run (`publish=true`) and confirm the `sign-windows` job
   runs and uploads `release-windows-signed`.
5. Verify a signed build:
   `Get-AuthenticodeSignature .\homepot-agent-<version>-windows-x64.exe` → `Valid`.
6. Update status lines in this doc and in
   `docs/user-app-windows-troubleshooting.md` from **Partial** → **Done**.
7. Update `README.md` code-signing policy wording from "submitted for" to
   "signed through".

**If declined:** fall back to the unsigned posture (workarounds in
`user-app-windows-troubleshooting.md`) and revisit a paid certificate (OV) if
budget becomes available; the CI scaffolding stays dormant and harmless.

### Verifying a signed build

```powershell
Get-AuthenticodeSignature .\homepot-agent-<version>-windows-x64.exe | Format-List Status, SignerCertificate
```

`Status` must read `Valid`. Equivalently, the PE Authenticode directory must be
non-zero — it is `(0, 0)` on every build published to date.

### macOS signing and notarization

macOS artifacts are not currently Developer ID signed or notarized, because no
Apple `Developer ID Application` identity is configured in CI. Earlier builds
left the packaged app with Electron's original linker signature after the
bundle was modified, so `codesign --verify --deep --strict` failed and
Gatekeeper reported downloaded DMG copies as **damaged**.

The packaging workflow now has two paths:

- **No Developer ID credentials configured:** the macOS app is ad-hoc signed
  (`--config.mac.identity=- --config.mac.hardenedRuntime=false`) after
  packaging, then the main bundle is re-signed with a stable designated
  requirement (`designated => identifier "com.homepot.agent"`), and CI fails
  unless `codesign --verify --deep --strict` passes. This prevents the
  "damaged" error. First launch is still not notarized, so Gatekeeper may
  require **System Settings > Privacy & Security > Open Anyway** (or
  right-click Open). Users upgrading from an older build that already reports
  "damaged" can remove the stale quarantine flag once:
  `xattr -dr com.apple.quarantine "/Applications/HOMEPOT Agent.app"`.
  - **Why the stable requirement:** an ad-hoc signature defaults to a
    CDHash-based designated requirement, which changes on every build.
    Squirrel.Mac validates the downloaded app against the running app's
    requirement, so two ad-hoc builds cannot update each other without it.
    The requirement is applied to the main bundle by the `afterSign` hook
    (`scripts/after-sign.cjs`, using `resources/macos/requirements.txt`), before
    electron-builder creates the zip/DMG artifacts, so the published archives
    contain it. Only the main bundle is re-signed: electron-builder's
    `mac.requirements` option would apply the same requirement to nested helpers
    and frameworks, which fails verification because their bundle identifiers
    differ.
  - **Tradeoff:** with no Developer ID certificate the requirement pins the
    bundle identifier rather than a Team ID; update integrity still relies on
    the HTTPS feed and its SHA-512 digests. Configure Developer ID credentials
    when available for stronger identity and Gatekeeper/notarization.
  - **Upgrading older builds:** builds published before this fix (including
    `v0.3.68` through `v0.3.70`) carry the default per-build requirement and
    must be reinstalled once manually from the Downloads page. Builds produced
    after the fix can auto-update each other on macOS.
- **Developer ID credentials configured:** add repository secrets
  `MAC_CSC_LINK` (base64 `.p12` Developer ID Application certificate),
  `MAC_CSC_KEY_PASSWORD`, `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD`, and
  `APPLE_TEAM_ID`. On non-PR builds the workflow passes them to
  electron-builder for Developer ID signing and automatic notarization; CI
  then requires `Authority=Developer ID Application` in the verified
  signature. Pull-request builds never receive these secrets and use the
  ad-hoc fallback.

### Android APK signing

Android release signing is configured through a protected GitHub Environment
named `android-release-signing`. Configure its deployment branch policy to
allow only `main` (optionally with required reviewers) and add these four
**environment secrets** (not repository secrets, so pull-request workflows
cannot access production credentials):

- `ANDROID_KEYSTORE_BASE64` (base64-encoded PKCS12/JKS keystore)
- `ANDROID_KEYSTORE_PASSWORD`
- `ANDROID_KEY_ALIAS`
- `ANDROID_KEY_PASSWORD`

Pull-request CI never references production signing credentials; the `android`
job validates signing only with an ephemeral test certificate. A separate
`android-release` job runs for trusted `main` refs inside the protected
environment; when all four environment secrets are present it decodes a
temporary keystore, builds a **release-signed** APK, verifies its metadata and
signature, and stages it as the published `homepot-agent-<version>-android.apk`.

The Gradle build reads these as temporary env vars
`HOMEPOT_ANDROID_KEYSTORE_PATH`, `HOMEPOT_ANDROID_KEYSTORE_PASSWORD`,
`HOMEPOT_ANDROID_KEY_ALIAS`, and `HOMEPOT_ANDROID_KEY_PASSWORD`; keystores and
passwords are never committed, and password whitespace is preserved exactly.
The release job verifies the signed release APK and rejects debug or ephemeral
test certificates.

When the signing environment secrets are not configured, the `android-release`
job stages the **debug-signed** APK fallback. The debug keystore is generated on
each runner and is therefore ephemeral: two builds can be signed with different
keys, so `adb install -r` over an older install fails with
`INSTALL_FAILED_UPDATE_INCOMPATIBLE`. Uninstall first when that happens:

```bash
adb uninstall com.homepot.agent
adb install homepot-agent-<version>-android.apk
```

The debug-signed fallback remains available for pull-request builds and draft
(`publish=false`) staging, but a **published** release (`publish=true`) must be
release-signed: the publish job fails closed when the Android artifact is only
the debug-signed fallback.

Keep the production release keystore and credentials backed up securely outside
the repository: losing or rotating the key breaks upgrade installs across
existing devices.

**Activating production signing and validating updates:**

1. Create the GitHub Environment `android-release-signing` and restrict its
   deployment branch policy to `main` (optionally add required reviewers).
2. Add `ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`,
   `ANDROID_KEY_ALIAS`, and `ANDROID_KEY_PASSWORD` as environment secrets, not
   repository secrets.
3. Push/merge to `main` or run `workflow_dispatch` on `main`; confirm the
   `android-release` job logs `Android release artifact source: release-signed`
   and the uploaded `release-android` artifact contains the APK,
   `latest-android.yml`, and `checksums.android.json`.
4. Verify the published APK with `apksigner verify --print-certs`: it must use
   the production release certificate, not the Android debug or CI test
   certificate.
5. On a real device with the previous release-signed build installed, run
   `update_app` (or Settings → Update app) against the new feed, confirm the
   system install prompt, and verify the command reaches `completed` and the
   new version starts with credentials retained. Version code must increase
   (`0.x.y` maps to `0*10000 + x*100 + y`).
6. Repeat the update/offline/background confirmation checks from
   `docs/android-review-guide.md` and capture evidence with
   `docs/android-device-validation.md`; release builds intentionally reject
   lower-versionCode rollback, so rollback validation uses a debuggable build.

CI also runs black-box release smoke instrumentation against a signed
release-variant build with an ephemeral test certificate
(`android-tests-release`, `-PhomepotTestBuildType=release`) using production
R8 rules: it launches the WebView/Capacitor app, verifies non-debuggable
status, exercises credential/control provider IPC, checks the staged Python
runtime, and starts/stops the foreground service. The release test build keeps
only runner runtime dependency namespaces (`kotlin`, `androidx.tracing`) from
the shared app classpath; no application classes are kept, and shipping release
builds do not apply that harness file. It does not replace the real-device
signed-update validation.

#### Play Store distribution (future)

The self-managed keystore is the stable signing identity for Dashboard/GitHub
sideloaded releases and app-owned updates, and is the default distribution
model. If Play Store distribution is ever considered, plan the signing
transition before enrolling a large fleet:

- Google Play App Signing uses an upload key for developer uploads and a
  Google-managed app signing key for builds delivered by Play.
- A Play-installed build is therefore a separate signing channel from the
  sideloaded Dashboard APK: an APK signed with the self-managed keystore will
  not update over a Play-installed app, and a Play build will not update over a
  Dashboard-installed app unless the keys and migration are handled
  deliberately.
- Decide the primary channel (sideloaded Dashboard/GitHub releases vs Play),
  validate migration on a pilot device, and keep the production keystore backed
  up regardless.

Play distribution and a signed-release real-device update test remain future
steps; until then Android is distributed as a sideloaded real-device build.
