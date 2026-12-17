import type { CapacitorConfig } from '@capacitor/cli'

const config: CapacitorConfig = {
  appId: 'com.homepot.agent',
  appName: 'HOMEPOT Agent',
  webDir: 'dist',
  server: {
    // Capacitor serves the bundled web app from https://localhost on Android.
    // The backend CORS allowlist must include that origin.
    androidScheme: 'https',
  },
}

export default config
