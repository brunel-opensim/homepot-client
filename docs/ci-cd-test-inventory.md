# CI/CD Test Inventory

This page classifies the automated checks that run on pull requests and merges.
Use it to understand which workflow owns a failure and how to reproduce it
locally before pushing.

## Workflow inventory

| Workflow | Trigger | Purpose |
|---|---|---|
| `CI/CD Pipeline` (`ci-cd.yml`) | Push/PR to `main`/`develop` for backend, AI, UQ, emulator, docs paths | Backend code quality, test matrix, build, Docker build, consortium notification |
| `Frontend Checks` (`frontend-checks.yml`) | Push/PR touching `frontend/**` | Frontend lint, formatting, build, tests, security audit |
| `User App Build & Package` (`user-app-build.yml`) | Push/PR touching `user_app/**`, `packaging/**`, `backend/**`, workflow | User app quality, Android APK/tests, desktop packaging, release publishing |
| `POSDummy Integration Test` (`pos-dummy.yml`) | Push/PR touching backend, emulator, packaging | End-to-end POS dummy integration scenario |
| `Docs Check` (`docs-check.yml`) | Push/PR touching `docs/**` or MkDocs config | Strict MkDocs build |
| `Security Audit` (`security-audit.yml`) | Push/PR and schedule | Secret scanning and dependency/security checks |
| `Dependency Health Check` (`dependency-check.yml`) | Push/PR and schedule | Dependency freshness and health |
| `Repository Health Check` (`repository-health.yml`) | Push/PR and schedule | Repository structure and metadata checks |
| `Workflow Performance Metrics` (`workflow-metrics.yml`) | Scheduled/manual | Workflow timing and failure metrics |

## Test classes

### 1. Code quality and type safety

- **Workflow:** `CI/CD Pipeline` -> `code-quality`
- **Scope:** `backend/src/homepot/`, `backend/tests/`, `ai/`, `uq/`, `emulators/`
- **Checks:** Black, isort, flake8, mypy, essential documentation file presence
- **Local reproduction:**

```bash
cd backend
../.venv/bin/black --check <touched files>
../.venv/bin/isort --check-only <touched files>
../.venv/bin/flake8 <touched files>
../.venv/bin/mypy --config-file=backend/mypy.ini backend/src/homepot/
```

### 2. Backend test suite

- **Workflow:** `CI/CD Pipeline` -> `test`
- **Scope:** `backend/tests/`
- **Matrix:** Ubuntu/Windows/macOS with Python 3.11 and 3.12; Windows tests are sharded
- **Checks:** pytest, database and model tests, OS-specific behaviour
- **Local reproduction:**

```bash
cd backend
../.venv/bin/python -m pytest <relevant test files> -n 0 -p no:cacheprovider --no-cov -q
```

### 3. Frontend quality and tests

- **Workflow:** `Frontend Checks` and `User App Build & Package` -> `quality`
- **Scope:** `frontend/src/` and `user_app/`
- **Checks:** ESLint, Prettier, production build, Vitest tests, bundle reporting
- **Local reproduction:**

```bash
cd frontend
npm run format:check
npm run lint
npm test
npm run build
```

### 4. Android tests

- **Workflow:** `User App Build & Package` -> `android` (Android Build & APK Checks (debug-signed)) and `android-tests` (Android Instrumented Tests (API 37 emulator))
- **Scope:** `user_app/android/`
- **Checks:** Android lint, Gradle JVM unit tests, debug and unsigned release APK builds, debug APK package/version/metadata and signature validation, APK web asset/resource/permission checks (expected backend URL, launcher icons, splash, INTERNET plus the AndroidX app-scoped dynamic-receiver permission), instrumented launch and bundled WebView load tests on an API 37 emulator
- **Local reproduction:**

```bash
cd user_app/android
./gradlew lintDebug testDebugUnitTest assembleDebug assembleRelease
./gradlew connectedDebugAndroidTest
```

Requires JDK 21 and Android SDK API 37.

### 5. User app packaging and smoke tests

- **Workflow:** `User App Build & Package` -> `smoke`, `package`, `sign-windows`
- **Scope:** packaged Electron app and frozen Python binaries
- **Checks:** PyInstaller boot smoke, packaged binary presence, tray icon and elevation helper presence, update feed/checksum consistency, Windows signing when configured
- **Local reproduction:** see `packaging/README.md` and `scripts/package-userapp.sh`

### 6. POS dummy integration

- **Workflow:** `POSDummy Integration Test`
- **Scope:** backend plus POS dummy emulator flow
- **Checks:** end-to-end device simulation against the backend
- **Local reproduction:** see `scripts/run-pos-dummy.sh` and `backend/tests/` POS dummy tests

### 7. Documentation checks

- **Workflow:** `Docs Check` and `CI/CD Pipeline` -> `code-quality`
- **Scope:** `docs/` and MkDocs configuration
- **Checks:** `mkdocs build --strict`, essential documentation file presence
- **Local reproduction:**

```bash
mkdocs build --strict
```

### 8. Security and repository health

- **Workflows:** `Security Audit`, `Dependency Health Check`, `Repository Health Check`
- **Scope:** repository metadata, dependencies, secrets, security posture
- **Checks:** secret scanning, dependency audit, repository health rules
- **Local reproduction:** see `scripts/check-repo-health.sh` and the workflow definitions

### 9. Workflow performance metrics

- **Workflow:** `Workflow Performance Metrics`
- **Scope:** GitHub Actions run history
- **Checks:** timing and failure summaries for workflow runs
- **Local reproduction:** not applicable; view Actions run history

## Release and deployment checks

The User App release pipeline adds checks that are not ordinary unit tests:

- version bytes must not change under an existing version
- every feed-referenced installer must have a checksum entry
- feed SHA-512 values must match the published files
- release assets are uploaded only after all required jobs succeed
- Android lint runs and APK metadata/signature are validated before `latest-android.yml` and its checksum fragment are staged and merged into `checksums.json`

## Pre-PR checklist

Run the relevant subset before opening a pull request:

```bash
# Backend
cd backend
../.venv/bin/black --check <touched files>
../.venv/bin/isort --check-only <touched files>
../.venv/bin/flake8 <touched files>
../.venv/bin/mypy --config-file=backend/mypy.ini backend/src/homepot/
../.venv/bin/python -m pytest <relevant tests> -n 0 -p no:cacheprovider --no-cov -q

# Frontend
cd frontend
npm run format:check
npm run lint
npm test
npm run build

# Docs
mkdocs build --strict
```
