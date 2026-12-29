# UK Consortium Progress Report — ITEA Review

> **Project:** HOMEPOT Client Demonstrator
> **Reporting period:** December 2026
> **Platform version:** 0.3.59
> **UK Consortium lead:** Brunel University London
> **Status:** Draft for ITEA review
> **UK demonstrator:** Food Industry use case

This report documents what the UK Consortium has delivered in the HOMEPOT
project across six frontlines, states the Technology Readiness Level (TRL)
achieved for each, and lists the remaining milestones. Every claim cites
reproducible evidence held in this repository.

---

## 1. Executive summary

The UK Consortium leads **WP2** with three tasks (T2.1, T2.2, T2.3) and five
deliverables (D2.1–D2.5). Four deliverables are submitted; **D2.3 (Use Case and
KPI Evaluation)** is in progress. The UK Food Industry demonstrator is running
on the production platform, launched on the Dealdio server, with four enrolled
Windows devices. Industry partners and Brunel have tested partner and
demonstrator devices; testing continues with more demo devices and will move
to real devices once the security review findings and their implementations
are in place.

Key headline results:

- An integrated, deployed platform (backend, frontend, user app, agent, AI)
  at version 0.3.59, with **35 database tables**, **224 API endpoints**, and
  **2,118 automated tests** (1,957 backend, 161 frontend).
- A **boot-resilient Windows agent** that runs as a SYSTEM service from a
  second frozen PyInstaller binary, with no Python runtime and no NSSM/WinSW on
  the device.
- An **AI-assisted operations layer** with five validation gates, an
  approval-gated delegation pipeline (propose, approve, execute, verify,
  rollback), and multi-step task delegation.
- **Anonymised consortium data sharing** via a versioned KPI export endpoint
  with provenance, raw evidence tables, a guest/reviewer role, and
  token-based access.
- **Nine UQ/SA studies** executed with EasyVVUQ, including a 38,400-sample
  security posture study and a documented correction to the sampling method.

**TRL statement:** TRL 5 is met across all six frontlines. TRL 6 is met for the
integrated platform and partial for AI assistance and KPI evaluation. The TRL 7
path is defined and scheduled in section 5.

---

## 2. WP2 deliverables

| Deliverable | Title | Task | Status |
|---|---|---|---|
| D2.1 | Use Cases Specification | T2.1 | Submitted |
| D2.2 | Requirement Specification | T2.1 | Submitted |
| D2.3 | Use Case and KPI Evaluation | T2.3 | In progress |
| D2.4 | State-of-the-Art Analysis | T2.2 | Submitted |
| D2.5 | Identification of Support Technologies Classification | T2.3 | Submitted |

D2.3 is the only open WP2 deliverable. Its remaining work is the controlled
rehearsal, the real pilot execution, and the independent evidence review —
see section 3.5 and section 5. The architecture is also coherent with D3.1
(see `docs/architecture-compliance-matrix.md`).

---

## 3. Progress by frontline

Each frontline follows the same template: objective, delivered capability,
evidence, limitations, TRL contribution, and remaining work.

### 3.1 Frontend

**Objective:** Give site operators and IT staff a single dashboard to monitor
devices, review telemetry and anomalies, manage commands, and interact with
the AI assistant.

**Delivered:**
- React/Vite web dashboard deployed at the production site.
- Device management: sites, devices, lifecycle state, live telemetry, security
  posture history (capped at 10 rows, polled every 60 s), peripherals and OS
  support.
- Remote command composition with payload transparency (exact `action` /
  `command_type` preview) and multi-line script support.
- Push-review workflow with command lifecycle polling (up to 50 commands,
  180 s).
- AI assistant chat with validation-gate trust modes and command-proposal
  review.
- KPI views backed by the versioned export endpoint.
- Device detail navigation, stacked status bar, and setup wizard UX fixes.

**Evidence:**
- 161 frontend tests; `npm run format:check`, `npm run lint`, `npm test`,
  `npm run build` in CI.
- Production build deployed and verifiable via
  `https://homepot.cabera.com/build-info.json`.
- Documentation: `docs/accessing-dashboard.md`,
  `docs/dashboard-performance-optimization.md`,
  `docs/dashboard-testing-guide.md`, `docs/ai-ui-design.md`.

**Limitations:** No accessibility audit or browser matrix yet; Content
Security Policy headers not yet enforced.

**TRL contribution:** Contributes to TRL 6 as the operator-facing half of the
integrated platform demonstration.

**Remaining:** Accessibility audit, browser compatibility matrix, CSP
headers, guest/reviewer user-management UI.

### 3.2 Backend

**Objective:** Provide a secure, observable, and scalable API and data layer
for device management, telemetry ingestion, command distribution, AI
delegation, and KPI export.

**Delivered:**
- FastAPI backend on PostgreSQL with 35 tables, 224 endpoints, and 32 alembic
  migrations.
- Authentication and RBAC: JWT via HttpOnly cookies, bcrypt password hashing,
  Google OAuth SSO, roles `admin`, `manager`, `installer`, `viewer`, `guest`,
  with site-level and device-level permissions.
- Device enrollment: pre-provisioned and self-enrolled paths, bootstrap key
  verification, scoped OS elevation provisioned on `root_access` grant.
- Telemetry, anomaly scans, error logs, API request logs, and command
  history with bounded retention loops (7 d, 3 d, 30 d, 30 d, 90 d).
- Versioned KPI export with filters, provenance separation (REAL, CONTROLLED,
  SIMULATED), raw evidence from 8 tables, anonymisation, guest role, and
  share-token access.
- Security hardening: slowapi rate limiting on auth/bootstrap/registration,
  secret scanning, pip-audit and npm audit in CI, SignPath-signed Windows
  artifacts.
- Tests and quality gates: 1,957 backend test functions; black, isort,
  flake8, mypy in CI on Python 3.11 and 3.12 across Linux, Windows, and macOS.

**Evidence:**
- `docs/database-review.md`, `docs/security-review.md`,
  `docs/consortium-data-sharing.md`, `docs/kpi-export.md`,
  `docs/api-testing-guide.md`.
- Live health endpoint: `GET /api/v1/health` returns
  `{"status":"healthy","client_connected":true,"version":"0.3.59"}`.

**Limitations:** MFA is not implemented; JWT expiry is long
(87,600 h); `COOKIE_SECURE` is not enforced in production; device-facing
endpoints (heartbeat, pending, telemetry, logs) have no rate limits; no
per-device command queue cap; no request size limits; 19 gaps recorded in
`docs/security-review.md`.

**TRL contribution:** TRL 6 for the integrated backend demonstration.

**Remaining:** Security criticals (MFA, token expiry and refresh rotation,
`COOKIE_SECURE`, CSP), DoS protections (device rate limits, queue cap, AI
per-user limit), SBOM generation, container scanning, TimescaleDB integration.

### 3.3 AI / LLM

**Objective:** Provide trustworthy natural-language diagnosis and
approval-gated device actions that do not let an LLM bypass operational
control.

**Delivered:**
- Multi-provider AI layer: local Ollama (default for production and real device
  data) plus OpenAI and Anthropic as runtime choices.
- Context builder integrating 10+ telemetry and operational data sources.
- Five sequential validation gates (A–E: contract, data integrity, context
  readiness, permissions, lifecycle integrity) that fail into named, capped-
  trust modes rather than allowing unqualified narratives.
- Delegation pipeline: AI proposes a complete action, a technician reviews and
  approves, the system executes deterministically, verifies, and records the
  outcome with rollback support.
- Multi-step delegation roadmap Phases 0–3, Phase 4, and Phases A–E implemented:
  durable task graph, dependency-aware execution, retry and backoff, autonomy
  controller, reliability analytics, and delegation UI.
- UK Food Industry demonstrator evidence: Brunel-001 delegation case study.

**Evidence:**
- `docs/ai-delegation-plan.md` (§17.7 as-built matrix),
  `docs/ai-validation-gates.md`, `docs/ai-context-builder.md`,
  `docs/ai-llm-providers.md`, `docs/ai-delegation-case-study-brunel-001.md`,
  `docs/ai-api-reference.md`.
- UQ Study 5 (validation gates), Study 7 (context budget), Study 8 (LLM
  sensitivity), and Study 4 (extended detector).

**Limitations:** Confidence calibration, per-step approval gates, and
per-step retry backoff remain open (§17.7). AI behaviour is validated through
gates, simulation, and UQ, not yet through sustained live operation. No
per-user AI query rate limit or cost budget cap.

**TRL contribution:** TRL 5 met through gate and UQ validation; **TRL 6
partial** — the capability runs in the deployed platform, but live operational
evidence is still being collected.

**Remaining:** Confidence calibration, per-step approval gates, per-step retry
backoff, per-user AI rate limit, live operational validation during the pilot.

### 3.4 User App

**Objective:** Deliver a packaged Windows/macOS application that enrolls a
device, supervises the agent, handles interactive commands, and keeps the
agent alive across reboots, crashes, and updates without requiring Python.

**Delivered:**
- Electron user app for Windows and macOS with signed Windows releases.
- Setup wizard with site enrollment, device-type fallback, and OS
  auto-detection.
- Scoped elevation via `homepot-ctl.ps1`, provisioned once on the first
  `root_access` grant and retained for seamless re-grant while revocation
  withdraws backend consent.
- Boot-resilient agent service: a second frozen PyInstaller binary
  (`homepot-agent-service.exe`) running as a SYSTEM service with auto-start and
  restart-on-failure, no Python runtime and no NSSM/WinSW.
- Command routing: the SYSTEM agent runs OS commands locally; `update_app`,
  `rollback_app`, `notify_user`, `lock_screen`, `start_program`, and
  `stop_program` route to the app via IPC.
- Agent hang-watcher, crash-loop budget, remote unpair detection, and
  single-agent enforcement.
- Auto-update with service stop before install.

**Evidence:**
- `docs/device-boot-resilience-review.md`,
  `docs/device-boot-resilience-service.md`,
  `docs/agent-packaging-and-identity.md`,
  `docs/agent-permissions-trust-model.md`.
- Deployment and partner testing: HOMEPOT Client has been launched on the
  Dealdio server and devices have been tested by industry partners and
  Brunel. Completed device test reports are stored in `docs/test-results/`:
  - GetFudo Device 001 (Windows 10, partner report, 2026-11-02): recorded
    summary of 59 of 66 checks passed; findings were concentrated in
    configuration verification and brightness handling.
  - Brunel Device 001 (Windows 11, 2026-11-02): recorded summary of 61 of 66
    checks passed, 5 blocked, 0 failed.
  - Dealdio Windows 11 report template (2026-10-29) is in
    `docs/test-results/` for completion.
- Boot-resilience 8-point test plan executed on Brunel Device 003 (boot at
  lock screen, crash recovery, no double agent, notify, lock, start/stop
  program).
- Device soak test: 23 of 24 command checks passed; the single failure
  (`stop_program`) was fixed.

**Android delivery (prepared for real-device testing):** The same React UI is
wrapped with Capacitor 9 in `user_app/capacitor.config.ts`
(`com.homepot.agent`). CI runs Android lint, JVM tests, API 37 x86_64 instrumented tests,
and arm64-v8a translated emulator tests; validates APK package/version metadata
and debug/release test signatures; and supports protected-main release signing
through the `android-release-signing` environment. When release signing
environment secrets are configured it publishes the release-signed APK as
`homepot-agent-<version>-android.apk` (v0.3.58 used the legacy
`homepot-agent-0.3.58-android-debug.apk` name) with `latest-android.yml` and
its checksum entry; otherwise it publishes the debug-signed fallback, whose
ephemeral CI keystore requires `adb uninstall com.homepot.agent` before
reinstalling over a differently signed build. The backend
classifies Android as its own OS family with `root_access` unsupported and `fcm`
as the push channel; a Python agent running under Termux is detected as Android
rather than Linux. Credential storage uses the Keystore-encrypted
`AgentConfigStore` (AES-GCM key in Android Keystore; legacy values migrate on
access). The APK embeds the staged Python agent runtime with a foreground
service, supervisor, FCM wake-up/token bridge, native action bridge, boot
gating, and battery-settings help; the React UI starts the agent after
provisioning, while Home and Settings match desktop UI parity and runtime status
(heartbeat, uptime, restarts, push) is shown on the Dashboard Device Details
page with battery optimization managed in Android system settings. APK self-update/rollback, the
separate `:agent` process with cross-process IPC, optional CI release signing
configuration with signed release-variant instrumentation (and debug-signed
fallback until production signing secrets are provisioned), and arm64-v8a
translated emulator instrumented tests are implemented. A read-only evidence
collector (`tools/android-device-evidence.py`) and phase runbook
(`docs/android-device-validation.md`) prepare the reboot, Doze, FCM, and
signed-update checks. Real-device validation follows
`docs/android-review-guide.md` and
`docs/test-results/android-device-template.md`; CORS must include
`https://localhost`.

**Limitations:** Device testing is currently on demo and partner devices;
testing continues with more demo devices, and the move to real devices is
gated on the security review findings and their implementations. Hung-agent
recovery, `update_app`/`rollback_app`, and remote unpair in service mode are
implemented but not yet tested end-to-end on a device. macOS parity is
unproven.

**TRL contribution:** TRL 6 for the device-side platform demonstration.

**Remaining:** Continue partner testing with more demo devices; transition to
real devices once the security review and implementations are in place.
Complete the 8-point device test plan for hung-agent recovery, update,
rollback, and remote unpair; decide macOS support (commit or descope).

### 3.5 KPIs (D2.3)

**Objective:** Evaluate the UK Food Industry use case with reproducible,
auditable KPIs backed by raw evidence, as required by D2.3.

**Delivered:**
- Two-level KPI structure agreed by the consortium partners: a small
  **consortium-level** set of six KPIs shared across all partners, and a
  larger **UK Demonstrator** register defining evidence-quality,
  platform/device, management-workflow, and AI-assistance KPIs. The UK
  HOMEPOT KPIs proved complex for the rest of the consortium, so the partners
  agreed on this split to keep cross-partner reporting tractable while
  preserving deeper evaluation for the UK demonstrator.
- Versioned KPI export API (`GET /api/v1/kpi/export`) and CLI
  (`./scripts/kpi-export.sh`) with start/end/site/device/type/provenance
  filters, numerator/denominator/exclusions/sample counts, p50/p95/max
  latencies, raw CSV/JSON, and calculation version, Git commit, units,
  timezone, and generation timestamp.
- Implemented KPIs: EQ-01 (provenance coverage), MW-01 (command completion
  rate), MW-02 (command round-trip time), MW-03 (configuration-change
  success), MW-04 (verified improvement rate), and the remaining register
  entries in `docs/kpi-export.md`.
- Provenance separation (REAL, CONTROLLED, SIMULATED) and claim-maturity
  labels.
- Anonymisation, 8 raw evidence tables, guest/reviewer role, and share-token
  access for consortium data sharing.
- UK Food Industry dataset export: Brunel Device 001, 9 CSVs, approximately
  90,000 rows, anonymised and packaged for sharing.
- Pilot operator protocol and evidence-bundle manifest.

**Evidence:**
- `docs/kpi-evaluation-roadmap.md` (Phases 0–5, evidence principles, completion
  checklist), `docs/kpi-export.md`, `docs/consortium-data-sharing.md`,
  `docs/operator-protocol.md`.

**Limitations:** The UK Demonstrator register is only partially computed (for
example EQ-02 to EQ-05, PF-01 to PF-07, MW-06/07, AI-01 to AI-04 are defined
but not yet computed). The KPI set remains open for extension in the remaining
project time: the consortium-level six-KPI set and the UK Demonstrator
register can both be expanded as further evidence sources become available.
Phase 0 scope and thresholds are not frozen; Phase 3 controlled rehearsal,
Phase 4 real pilot, and Phase 5 analysis and independent review have not been
executed. D2.3 cannot be submitted until these complete.

**TRL contribution:** TRL 5–6 **partial** — instrumentation and reproducible
export exist, but the evaluation programme has not yet produced pilot evidence.

**Remaining:** Freeze Phase 0 protocol, run Phase 3 controlled rehearsal,
execute Phase 4 real pilot with agreed sample and duration, complete Phase 5
analysis and independent evidence review, produce the D2.3 evidence bundle
and section. The two-level KPI set stays open for extension: additional
consortium-level and UK Demonstrator KPIs may be introduced in the remaining
project time.

### 3.6 UQ / SA

**Objective:** Quantify uncertainty and parameter sensitivity across the
platform's models, detectors, gates, and security posture, so design decisions
and claims rest on systematic evidence rather than fixed-point tests.

**Delivered:**
- Nine UQ/SA studies using EasyVVUQ, each with model, runner, results, and
  documentation:
  1. Anomaly detection
  2. Simulator
  3. Push
  4. Extended detector
  5. Validation gates
  6. Failure predictor
  7. Context budget
  8. LLM sensitivity
  9. Security posture (38,400 samples, 15 December 2026)
- Shared results export harness (`uq/common/results_export.py`).
- Study 9 evidence on sampling and detector behaviour: documented that
  EasyVVUQ `rule="sobol"` produces correlated Saltelli halves and that Latin
  hypercube is the correct choice; identified that live scan never scores disk
  encryption, Linux without antivirus always reaches Level 2, and
  threats/integrity mismatch always produces Level 3.
- Sampling-method guidance: `docs/uq/easyvvuq-sampling-methods.md`.

**Evidence:**
- `docs/uq/overview.md`, `docs/uq/study1-anomaly.md` through
  `docs/uq/study9-security-posture.md`,
  `docs/uq/easyvvuq-sampling-methods.md`,
  `docs/uq/results-recommendations.md`.

**Limitations:** Studies 2, 4, 5, 6, 7, and 8 were run with the
`rule="sobol"` configuration found to be incorrect and must be re-run with
Latin hypercube (issue #1260). Two Study 9 detector findings (disk encryption
not scored; Linux antivirus gap) remain open.

**TRL contribution:** Supports TRL 6 verification and validation for the AI,
anomaly detection, and security posture components; TRL 5–6 partial until the
re-runs are complete.

**Remaining:** Re-run Studies 2, 4, 5, 6, 7, and 8 with Latin hypercube
(#1260); fix the two detector findings; publish the final results.

---

## 4. TRL assessment

The UK Consortium reports TRL per frontline rather than as a single number,
so each claim is traceable to evidence.

| Frontline | TRL 5 (relevant environment) | TRL 6 (prototype in relevant environment) | TRL 7 (operational environment) |
|---|---|---|---|
| Frontend | Met | Met (integrated platform, partner-tested on Dealdio server) | Path defined |
| Backend | Met | Met (integrated platform, partner-tested on Dealdio server) | Path defined |
| AI / LLM | Met | Partial (validated by gates and UQ, not live operation) | Path defined |
| User App | Met | Met (real Windows demo devices, boot-resilient, partner-tested) | Path defined |
| KPIs | Met | Partial (instrumentation and export, pilot not executed) | Path defined |
| UQ / SA | Met | Partial (re-runs pending) | Path defined |

**Basis for TRL 6:** The backend, frontend, user app, and agent run as one
integrated system launched on the Dealdio server and tested on real Windows
devices (Brunel Device 001, 002, 004 active; 003 currently unpaired after
testing), with partner testing recorded in `docs/test-results/`,
boot-resilient agent startup, real telemetry collection, real command
execution, AI assistance, and versioned data sharing.

**Effect of partner deployment on TRL 6:** Launching on the Dealdio server and
having independent partner test reports alongside Brunel's strengthens the
TRL 6 evidence: the integrated prototype is demonstrated in a relevant
environment on partner infrastructure with third-party validation.

**Why not TRL 7:** Demo and partner devices on the Dealdio server are still a
relevant, not operational, environment. Operational environment demonstration
requires real devices at a real UK Food Industry site with real operators, a
sustained operation window, the completed KPI pilot (Phase 4), and closure of
the security criticals. Transition to real devices is gated on the security
review implementations. Those are the gated milestones in section 5.

---

## 5. Remaining milestones

### 5.1 Completing D2.3 and the TRL 6 claim

| # | Milestone | Frontline | Status | Owner |
|---|---|---|---|---|
| 1 | Re-run UQ Studies 2, 4, 5, 6, 7, 8 with Latin hypercube | UQ / SA | Open (issue #1260) | UK Consortium |
| 2 | Fix Study 9 detector findings (disk encryption scoring, Linux AV) | UQ / SA | Open | UK Consortium |
| 3 | Freeze KPI Phase 0 protocol (scope, thresholds, sample, owners) | KPIs | Open | UK Consortium |
| 4 | Execute KPI Phase 3 controlled rehearsal | KPIs | Open | UK Consortium |
| 5 | Execute KPI Phase 4 real pilot (agreed sample and duration) | KPIs | Open | UK Consortium |
| 6 | Complete KPI Phase 5 analysis and independent review | KPIs | Open | UK Consortium |
| 7 | Complete 8-point device test plan: hung-agent, update, rollback, remote unpair | User App | Partial | UK Consortium |
| 8 | Decide macOS support (commit or descope) | User App | Open | UK Consortium |

### 5.2 Readiness for TRL 7

| # | Milestone | Frontline | Status |
|---|---|---|---|
| 9 | MFA / 2FA for admin accounts | Backend | Open |
| 10 | Reduce token expiry and add refresh rotation | Backend | Open |
| 11 | Enforce `COOKIE_SECURE` in production | Backend | Open |
| 12 | Add CSP headers | Frontend | Open |
| 13 | Device-endpoint rate limits (heartbeat, pending, telemetry, logs) | Backend | Open |
| 14 | Per-device command queue depth cap | Backend | Open |
| 15 | Per-user AI query rate limit | AI | Open |
| 16 | Security review findings implemented and verified (items 9–15) | Cross-cutting | Open |
| 17 | Continue partner testing with more demo devices | User App / Demo | In progress |
| 18 | Transition from demo devices to real devices | User App / Demo | Open (gated on security implementations) |
| 19 | Real Food Industry site pilot with real operators | KPIs / Demo | Open |
| 20 | Sustained operation soak (30-day window) | Demo | Open |
| 21 | Data-protection review for shared datasets | KPIs / Legal | Open |

### 5.3 Engineering housekeeping

| # | Milestone | Status |
|---|---|---|
| 22 | SBOM generation in CI | Open |
| 23 | Container image scanning | Open |
| 24 | `.gitignore` for support-bundles (removes `dirty: true` in build info) | Open |
| 25 | TimescaleDB for time-series aggregation | Open |
| 26 | Guest/reviewer user-management UI | Open |
| 27 | Per-field anonymisation granularity | Partial |

---

## 6. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| D2.3 pilot not executed before the reporting deadline | WP2 deliverable delayed | Freeze Phase 0 protocol now, schedule a short but compliant controlled rehearsal and pilot window |
| Demo devices seen as insufficient for TRL 7 | Reviewer challenges claim | Report TRL 6 with explicit evidence and partner test reports; expand demo testing, then transition to real devices after security implementations and plan a real-site pilot for TRL 7 |
| AI claims criticised as simulation-only | Credibility loss | Present gate and UQ validation as TRL 5–6 partial; do not claim live operational AI until pilot data exists |
| Security criticals raised by reviewer | Blocks TRL 7 | Close MFA, token expiry, `COOKIE_SECURE`, CSP and DoS protections before the pilot |
| UQ re-runs delay results | Weakens verification narrative | #1260 is assigned; re-runs reuse the existing harness |
| Device test gaps (hung-agent, update, unpair) | Boot-resilience claim unproven end-to-end | Complete the 8-point plan on Brunel devices before the review |

---

## 7. Key metrics

| Metric | Value | Source |
|---|---|---|
| Platform version | 0.3.59 | `backend/src/homepot/__init__.py`, `frontend/package.json`, `user_app/package.json` |
| Database tables | 35 | production database |
| Alembic migrations | 32 | `backend/src/homepot/migrations/versions/` |
| API endpoints | 224 | route decorators in `backend/src/homepot/app/api/` |
| Backend test functions | 1,957 | `backend/tests/` |
| Frontend tests | 161 | `frontend/src/` |
| Enrolled devices | 4 (3 active, 1 unpaired) | production database |
| Device test reports | 2 completed (GetFudo Windows 10, Brunel Windows 11); Dealdio Windows 11 template pending; partner testing continuing | `docs/test-results/` |
| UQ studies | 9 | `uq/study1_anomaly` to `uq/study9_security_posture` |
| Study 9 samples | 38,400 | `docs/uq/study9-security-posture.md` |
| Documentation pages | 167 Markdown files | `docs/` |
| Database size | 318 MB (from 509 MB) | production database after retention cleanup |
| Anonymised dataset | 9 CSVs, approximately 90,000 rows (Brunel Device 001) | `/downloads/datasets-001/` |

---

## 8. Evidence index

| Topic | Document |
|---|---|
| WP2 / use-case requirements alignment | `docs/architecture-compliance-matrix.md` |
| KPI evaluation roadmap | `docs/kpi-evaluation-roadmap.md` |
| KPI export contract | `docs/kpi-export.md` |
| Pilot operator protocol | `docs/operator-protocol.md` |
| Consortium data sharing | `docs/consortium-data-sharing.md` |
| Security review and DoS analysis | `docs/security-review.md` |
| Database review and retention | `docs/database-review.md` |
| Boot resilience | `docs/device-boot-resilience-review.md` |
| AI delegation plan and §17.7 matrix | `docs/ai-delegation-plan.md` |
| AI validation gates | `docs/ai-validation-gates.md` |
| UQ overview and studies | `docs/uq/overview.md` |
| UQ sampling methods | `docs/uq/easyvvuq-sampling-methods.md` |
| Platform health check | `docs/platform-health-check.md` |
| Device test results | `docs/test-results/` |

---

## 9. Conclusion

The UK Consortium has delivered a complete, integrated, deployed HOMEPOT
demonstrator for the UK Food Industry use case, launched on the Dealdio server
and tested with industry partners and Brunel on demo devices, with reproducible
evidence across all six frontlines. Four of five WP2 deliverables are
submitted, and the open D2.3 deliverable has a defined, executable path to
completion.

The platform stands at **TRL 6** for the integrated demonstration, with
explicit partial status for AI assistance and KPI evaluation. Reaching TRL 7
requires the controlled rehearsal and real pilot, closure of the security
criticals, and a real-site operational window — all of which are scheduled in
section 5.
