# Android FCM Push Setup Runbook

This runbook records how to configure Firebase Cloud Messaging (FCM) for the
Android User App and the HOMEPOT backend so push wake-ups can be reproduced in
future test and production environments. Without FCM configuration, Android
devices still work using HTTP polling fallback.

**Related docs:** `docs/android-device-setup.md`,
`docs/android-embedded-agent.md`, `docs/android-device-validation.md`,
`docs/user-app-releases.md`.

## 1. How the pieces fit

One Firebase project serves an entire HOMEPOT environment (all Dashboard users
and all Android devices). Do not create a Firebase project or service account
per user or per device.

| Item | Where it goes | Scope | Secret? |
|---|---|---|---|
| Firebase project | Firebase / Google Cloud project | One per environment (test or production) | No |
| `google-services.json` | Android build (`user_app/android/app/google-services.json` or CI secret `GOOGLE_SERVICES_JSON_BASE64`) | One per Android package (`com.homepot.agent`), shared by every installed device | Client config; keep out of git |
| FCM device token | Generated on each Android device and stored in backend `devices.push_token` | Unique per installed device | Treat as credential |
| FCM service-account JSON | HOMEPOT backend server only | One per Firebase project/backend environment | Yes; never commit, package in the APK, or paste in chat |

Dashboard users continue to sign in to HOMEPOT normally; they do not need
Google or Firebase accounts.

## 2. Current `homepot-client-test` configuration

This is the configuration verified on 2026-12-23 for the test environment:

| Field | Value |
|---|---|
| Firebase project | `homepot-client-test` |
| Project number | `344289907331` |
| Android app display name | `HOMEPOT Agent` |
| Android package name | `com.homepot.agent` |
| Firebase Android app ID | `1:344289907331:android:696ef180f5b6e56549c1b6` |
| Local client config | `user_app/android/app/google-services.json` (git-ignored) |
| GitHub Actions secret | `GOOGLE_SERVICES_JSON_BASE64` on `brunel-opensim/homepot-client` |
| Server service account | `firebase-adminsdk-fbsvc@homepot-client-test.iam.gserviceaccount.com` |
| Server key path | `/var/www/homepot.cabera.com/backend/secrets/fcm-service-account.json` |
| Server key permissions | `640`, owner `demouser`, group `homepot` |
| Server settings file | `/var/www/homepot.cabera.com/backend/.env.local` |
| Server settings keys | `PUSH__FCM_SERVICE_ACCOUNT_PATH`, `PUSH__FCM_PROJECT_ID=homepot-client-test` |

The server was restarted and verified on 2026-12-23. APKs built before the
GitHub secret was added still use polling fallback. A new release built after
the secret is present is required before a device can register an FCM token.

## 3. Create or select the Firebase project

Use a dedicated test project for testing and a separate production project if
needed later. Do not point tests at a customer production project.

From the [Firebase Console](https://console.firebase.google.com/), create a
project, or with the Firebase CLI:

```bash
firebase login
firebase projects:list
# Optional: firebase projects:create <project-id> --display-name "HOMEPOT Client Test"
firebase apps:list --project homepot-client-test
```

Ensure the Firebase Cloud Messaging API is enabled for the project:

- Firebase Console -> Project settings -> Cloud Messaging -> Firebase Cloud
  Messaging API (V1); or
- `gcloud services enable fcm.googleapis.com --project homepot-client-test` when
  `gcloud` is installed.

## 4. Create the Android app and download `google-services.json`

With the Firebase CLI logged in to the account that owns the project:

```bash
firebase apps:create android "HOMEPOT Agent" \
  --package-name com.homepot.agent \
  --project homepot-client-test

firebase apps:list --project homepot-client-test
```

Copy the Android app ID from the output and download its client configuration:

```bash
firebase apps:sdkconfig ANDROID <ANDROID_APP_ID> \
  --project homepot-client-test \
  > user_app/android/app/google-services.json
```

Validate the file without printing its contents:

```bash
python3 - <<'PY'
import json
with open("user_app/android/app/google-services.json", encoding="utf-8") as fh:
    data = json.load(fh)
print("project_id:", data["project_info"]["project_id"])
print("package:", [
    client["client_info"]["android_client_info"]["package_name"]
    for client in data["client"]
])
PY
git check-ignore -v user_app/android/app/google-services.json
```

The file is git-ignored and is only client configuration. No server private
key is embedded in it. The SHA-1 fingerprint is not required for FCM; add it
only if the project later uses Google Sign-In or App Check.

For local Android Studio builds, leave the file at
`user_app/android/app/google-services.json`. For CI builds, continue with the
next section.

## 5. Add the GitHub Actions secret

The Android workflow step **Materialize Firebase client config (optional)**
decodes `GOOGLE_SERVICES_JSON_BASE64` into
`user_app/android/app/google-services.json` for both the debug APK build and
the signed release APK job. When the secret is absent, builds still succeed and
use polling fallback.

Set the secret from the validated local file:

```bash
base64 < user_app/android/app/google-services.json | tr -d '\n' \
  | gh secret set GOOGLE_SERVICES_JSON_BASE64 \
      --repo brunel-opensim/homepot-client

gh secret list --repo brunel-opensim/homepot-client \
  | grep GOOGLE_SERVICES_JSON_BASE64
```

The secret value is the base64 encoding of the complete JSON file, not raw
JSON. Do not print the secret value or commit `google-services.json`.

## 6. Create the server service-account key

The backend uses this key to send silent command wake-ups through the FCM HTTP
v1 API. Never place this file in the repository, an APK, a PR, or chat.

### Option A: Firebase Console (recommended)

1. Open Firebase Console -> Project settings -> Service accounts.
2. Choose the Firebase Admin SDK service account, or create a dedicated
   service account with the Firebase Cloud Messaging API Admin role.
3. Click **Generate new private key** and save the JSON file locally with
   mode `600`.
4. Continue to section 7 to install it on the server.

### Option B: `gcloud` (when installed)

```bash
FCM_PROJECT_ID=homepot-client-test
gcloud iam service-accounts create homepot-fcm \
  --display-name "HOMEPOT FCM Sender" \
  --project "$FCM_PROJECT_ID"

# Assign the Firebase Cloud Messaging API Admin role in IAM for the new
# account, then create a JSON key:
gcloud iam service-accounts keys create /path/to/fcm-service-account.json \
  --iam-account="homepot-fcm@${FCM_PROJECT_ID}.iam.gserviceaccount.com" \
  --project "$FCM_PROJECT_ID"
```

### Option C: IAM REST API using an existing Firebase CLI login

This is how the current `homepot-client-test` key was created when `gcloud`
was unavailable. It uses the short-lived access token stored by `firebase
login` on a trusted workstation. Never echo the token.

```bash
# Refresh the CLI token if needed by running a Firebase CLI command first.
FIREBASE_TOKEN=$(python3 -c 'import json, os; print(json.load(open(os.path.expanduser("~/.config/configstore/firebase-tools.json")))["tokens"]["access_token"])')

FCM_PROJECT_ID=homepot-client-test
curl -sS -H "Authorization: Bearer $FIREBASE_TOKEN" \
  "https://iam.googleapis.com/v1/projects/${FCM_PROJECT_ID}/serviceAccounts"
```

Use the service account email from the response (the existing Firebase Admin
SDK account is `firebase-adminsdk-fbsvc@homepot-client-test.iam.gserviceaccount.com`)
and create a JSON key:

```bash
SA_EMAIL=firebase-adminsdk-fbsvc@homepot-client-test.iam.gserviceaccount.com
OUT=/path/to/fcm-service-account.json
umask 077

curl -sS -X POST \
  -H "Authorization: Bearer $FIREBASE_TOKEN" \
  -H "Content-Type: application/json" \
  "https://iam.googleapis.com/v1/projects/${FCM_PROJECT_ID}/serviceAccounts/${SA_EMAIL}/keys" \
  -d '{"keyAlgorithm":"KEY_ALG_RSA_2048","privateKeyType":"TYPE_GOOGLE_CREDENTIALS_FILE"}' \
  | python3 -c 'import base64, json, os, sys; data = json.load(sys.stdin); raw = base64.b64decode(data["privateKeyData"]); open(sys.argv[1], "wb").write(raw); os.chmod(sys.argv[1], 0o600); obj = json.loads(raw); print("created:", obj.get("client_email"), "| project:", obj.get("project_id"))' "$OUT"

unset FIREBASE_TOKEN
```

`KEY_ALG_RSA_2048` is required; algorithm names such as
`KEY_ALGORITHM_RSA_2048` are rejected by the IAM v1 API. If the token user
lacks `iam.serviceAccountKeys.create`, use Option A instead.

## 7. Install the key on the server

The server checkout is `/var/www/homepot.cabera.com`, the service runs as
user/group `homepot`, and `demouser` is in the `homepot` group.

```bash
ssh demouser@homepot.cabera.com \
  'install -d -m 750 -g homepot /var/www/homepot.cabera.com/backend/secrets'

scp /path/to/fcm-service-account.json \
  demouser@homepot.cabera.com:/var/www/homepot.cabera.com/backend/secrets/fcm-service-account.json

ssh demouser@homepot.cabera.com \
  'chmod 640 /var/www/homepot.cabera.com/backend/secrets/fcm-service-account.json && chgrp homepot /var/www/homepot.cabera.com/backend/secrets/fcm-service-account.json && ls -l /var/www/homepot.cabera.com/backend/secrets/fcm-service-account.json'
```

Delete the local temporary key copy after it is installed and verified.

Add the settings to `/var/www/homepot.cabera.com/backend/.env.local` (do not
commit this file):

```env
PUSH__FCM_SERVICE_ACCOUNT_PATH=/var/www/homepot.cabera.com/backend/secrets/fcm-service-account.json
PUSH__FCM_PROJECT_ID=homepot-client-test
```

Use the nested `PUSH__` names in `.env.local`. The API loads `.env` and then
`.env.local` through pydantic settings with `env_nested_delimiter="__"`;
top-level `FCM_*` keys placed only in `.env.local` are ignored. Direct
`FCM_SERVICE_ACCOUNT_PATH` / `FCM_PROJECT_ID` environment variables still work
when exported by systemd or the process environment, and the legacy
`FCM_CREDENTIALS_PATH` alias is accepted by command wake-up after PR #1335.

Restart the API and confirm health:

```bash
ssh demouser@homepot.cabera.com \
  'sudo -n /usr/bin/systemctl stop homepot-api && sudo -n /usr/bin/systemctl start homepot-api'

# The proxy can briefly return 503 while uvicorn starts; retry after a few seconds.
curl -sS https://homepot.cabera.com/api/v1/health
```

Expected response includes `"status":"healthy"` and the deployed version.

## 8. Verify server FCM configuration

Confirm the wake-up helper reads both settings:

```bash
ssh demouser@homepot.cabera.com 'bash -s' <<'EOF'
set -euo pipefail
cd /var/www/homepot.cabera.com/backend
../.venv/bin/python - <<'PY'
from homepot.push_notifications.wakeup import _fcm_provider_config
print(_fcm_provider_config())
PY
EOF
```

Expected output:

```text
{'service_account_path': '/var/www/homepot.cabera.com/backend/secrets/fcm-service-account.json', 'project_id': 'homepot-client-test'}
```

Confirm the service-account key can obtain an OAuth token and is accepted by
the FCM HTTP v1 API. An intentionally invalid device token should return
`400 INVALID_ARGUMENT` ("The registration token is not a valid FCM registration
token"), which proves auth works without messaging a real device:

```bash
ssh demouser@homepot.cabera.com 'bash -s' <<'EOF'
set -euo pipefail
cd /var/www/homepot.cabera.com/backend
../.venv/bin/python - <<'PY'
import json
import urllib.error
import urllib.request
from google.auth.transport.requests import Request
from google.oauth2 import service_account

path = "/var/www/homepot.cabera.com/backend/secrets/fcm-service-account.json"
creds = service_account.Credentials.from_service_account_file(
    path, scopes=["https://www.googleapis.com/auth/firebase.messaging"]
)
creds.refresh(Request())
print("service_account:", creds.service_account_email, "| project:", creds.project_id)
body = json.dumps(
    {"message": {"token": "invalid-token-for-auth-check", "data": {"type": "config_check"}}}
).encode()
req = urllib.request.Request(
    "https://fcm.googleapis.com/v1/projects/homepot-client-test/messages:send",
    data=body,
    method="POST",
    headers={"Authorization": "Bearer " + creds.token, "Content-Type": "application/json"},
)
try:
    urllib.request.urlopen(req, timeout=20)
except urllib.error.HTTPError as exc:
    err = json.loads(exc.read().decode()).get("error", {})
    print("fcm_auth_check:", exc.code, err.get("status"))
PY
EOF
```

Expected output has `oauth`/account details and `fcm_auth_check: 400 INVALID_ARGUMENT`.

## 9. Build, release, and verify a device

1. Merge the Android changes and bump/publish a new User App release as
   described in `docs/user-app-releases.md`. The release APK job only embeds
   `google-services.json` when the GitHub secret is present at build time, so
   an already-published APK does not gain FCM support retroactively.
2. Install the new APK on the device:

   ```bash
   adb install -r homepot-agent-<version>-android.apk
   ```

   If the installed build has a different signing key, uninstall first:

   ```bash
   adb uninstall com.homepot.agent
   adb install homepot-agent-<version>-android.apk
   ```

3. Open the app, allow notifications, and enroll or resume the device.
4. Check Dashboard Device Details for the **Push** row:
   - `FCM ready` and `push_channel=fcm` when the token is registered;
   - `FCM token pending` or `Unavailable - polling fallback` when the build
     did not include `google-services.json`.

   From the repo on the server or an authorized workstation:

   ```bash
   ./scripts/query-db.sh sql \
     "SELECT device_id, push_channel, push_token <> '' AS has_push_token FROM devices WHERE device_id = '<DEVICE-ID>';"
   ```

5. Queue a command from the Dashboard and confirm delivery. On a debuggable
   build, the native log marker is `FCM push payload received`:

   ```bash
   adb logcat | grep 'FCM push payload received'
   ```

   If no native FCM marker appears, check backend logs and the Dashboard Push
   row; the device still receives commands through HTTP polling fallback.

## 10. Rotation, security, and troubleshooting

- Keep `google-services.json`, the service-account JSON, and `.env.local` out
  of git. `.gitignore` excludes `google-services.json` and `backend/secrets/`.
- Restrict the server key to `640` owned by `demouser:homepot`; the API runs as
  `homepot`.
- For production, use a separate Firebase project and separate server
  service-account key from test. Rotate a key by creating a new key, updating
  the file and restarting `homepot-api`, then deleting the old key in Firebase
  Console / IAM.
- **Server config returns `{}`:** `.env.local` probably uses top-level `FCM_*`
  keys or the service was not restarted. Use `PUSH__FCM_*` names and restart.
- **FCM returns `401`/`403` or `PERMISSION_DENIED`:** the service-account key
  is invalid or lacks the Firebase Cloud Messaging API Admin role, or the FCM
  API is disabled for the project.
- **FCM returns `400 INVALID_ARGUMENT` for a real device token:** the token
  belongs to a different Firebase project than the server key, or the token is
  stale; reinstall/reopen the APK built with the matching
  `google-services.json`.
- **APK shows polling fallback:** confirm the build job had the
  `GOOGLE_SERVICES_JSON_BASE64` secret, the app package is
  `com.homepot.agent`, and the device has Google Play services available.
- **Local builds:** place `google-services.json` at
  `user_app/android/app/google-services.json` before building; CI materializes
  it from the secret automatically.
