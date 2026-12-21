// Native Android shell guidance. The shell carries the embedded runtime, but
// the UI keeps guidance visible until real-device heartbeat and telemetry
// evidence is recorded.
export const ANDROID_SHELL_NOTE =
  'Android app shell: device enrolment works and the embedded agent runtime is included. Check heartbeat and push status on the Dashboard Device Details page; if the device stays offline, review Android battery optimization settings and reopen the app.'

// Browser sessions on Android cannot start the embedded native runtime.
export const ANDROID_BROWSER_NO_AGENT_NOTE =
  'Android browser: device enrolment works, but this browser session does not include the embedded agent runtime. Install the Android APK to run the agent and send heartbeats or telemetry.'

export const ANDROID_SHELL_NO_AGENT_NOTE = ANDROID_BROWSER_NO_AGENT_NOTE
