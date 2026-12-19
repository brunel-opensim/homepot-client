// Shared UI note for the Android app shell. It must stay factual: the shell
// handles onboarding, provisioning, and credential storage, but there is no
// on-device agent sending heartbeats or telemetry yet.
export const ANDROID_SHELL_NO_AGENT_NOTE =
  'Android app shell: device enrolment works, but this shell does not run an on-device agent yet. It does not send heartbeats or telemetry, so the device stays offline until an agent connects.'
