# Site Bootstrap Key Email Workflow

This document describes the end-to-end workflow for emailing a device owner the
**Site ID**, the site's **current bootstrap key**, and a selected HOMEPOT Agent
installer link from the Site page.

Related docs:

- [Onboarding a Device (Technician)](device-onboarding-technician.md)
- [Server Deployment](server-deployment.md)
- [Enrolment Intents](enrolment-intents.md)

---

## 1. Scope and behaviour

- The action lives on the Site page inside the **Bootstrap Key** dialog.
- It is available to **Admin** and **Technician** accounts that can manage the
  site's bootstrap key. **Viewer** and guest accounts are rejected.
- The email is intended for one device owner and one User App installation.
- The recipient email is entered per send and is not stored on the Site.
- The technician chooses one installer from the currently published
  `/downloads` feeds.
- The bootstrap key is always read and decrypted server-side at send time. A
  client-supplied key is never accepted, so the recipient receives the key that
  is current when the request is processed.
- If the site has no bootstrap key, the request returns HTTP `409`. The
  endpoint does not auto-generate a key, because doing so would silently
  invalidate a key that may already have been shared.
- The key is never returned in the email API response or written to logs or
  audit metadata.

### Current limitation

The emailed key is still the site-wide reusable bootstrap key. The workflow
enforces one recipient, one device label, and one installer per send as a
process convention, but the key itself can enrol multiple devices until the
site's key is regenerated or revoked. Binding one credential to one device
requires the pre-provisioned enrolment-intent flow.

---

## 2. End-to-end workflow

1. A technician opens **Sites**, selects a site, and opens the **Bootstrap Key**
   dialog.
2. The dialog loads the current key from
   `GET /api/v1/sites/{site_id}/bootstrap-key`.
3. If no key exists, the technician generates one first with
   `POST /api/v1/sites/{site_id}/bootstrap-key`.
4. The technician clicks **Email enrolment details**.
5. The email dialog loads the published installer feeds from `/downloads`.
6. The technician enters:
   - Device owner email (required)
   - Installer to include (required, populated from the published feeds)
   - Device or owner label (optional, up to 100 characters)
   - Short message from the technician (optional, up to 1000 characters)
7. The dialog previews the Site ID, current bootstrap key, selected installer
   path, label, and message, and warns that the key is site-wide and reusable.
8. Submitting calls
   `POST /api/v1/sites/{site_id}/bootstrap-key/email`.
9. The backend validates the request, checks site access, loads the site,
   decrypts the stored key, builds the message server-side, sends it over the
   configured SMTP relay, and records an audit event.
10. The dialog shows a success message or a clear error. After sending, the
    technician can close the email dialog; the Bootstrap Key dialog remains
    open.

### Installer dropdown source

The dropdown reuses the same feed reader as the Downloads page
(`frontend/src/lib/downloads.js`):

| Platform | Feed | Preferred installer |
| --- | --- | --- |
| Windows | `latest.yml` | `.exe` (NSIS installer), then `.msi` |
| macOS | `latest-mac.yml` | `.dmg`, then `.zip` |
| Linux | `latest-linux.yml` | `.AppImage`, then `.deb`, `.rpm` |
| Android | `latest-android.yml` | `.apk` |

The preferred installer for each available platform is listed first. If no
feed can be read, the dialog disables sending and shows **No installers are
published yet**.

---

## 3. API contract

### Request

`POST /api/v1/sites/{site_id}/bootstrap-key/email`

Authentication: Bearer token or session cookie for an Admin or Technician with
access to the site.

```json
{
  "recipient_email": "owner@example.com",
  "download_path": "/downloads/homepot-agent-0.3.67-windows-x64.exe",
  "device_label": "Front counter tablet",
  "custom_message": "Install after 5pm."
}
```

| Field | Required | Rules |
| --- | --- | --- |
| `recipient_email` | Yes | Valid email address |
| `download_path` | Yes | Single relative file path matching `^/downloads/[A-Za-z0-9][A-Za-z0-9._+-]*$`; no URLs, subdirectories, query strings, traversal, or spaces |
| `device_label` | No | Trimmed; blank values are omitted; maximum 100 characters |
| `custom_message` | No | Trimmed; blank values are omitted; maximum 1000 characters |

### Success response

HTTP `200`:

```json
{
  "status": "success",
  "message": "Enrolment email sent",
  "data": {
    "recipient_email": "owner@example.com",
    "download_path": "/downloads/homepot-agent-0.3.67-windows-x64.exe",
    "device_label": "Front counter tablet"
  }
}
```

The response never includes the bootstrap key.

### Error responses

| Status | Cause |
| --- | --- |
| `401` | Missing or invalid authentication |
| `403` | Viewer or guest account, or no operator access to the site |
| `404` | Site not found |
| `409` | Site has no current bootstrap key; generate one first |
| `422` | Invalid email, `download_path`, or field lengths |
| `429` | More than 5 send requests per minute from the same client |
| `502` | SMTP delivery failed |
| `503` | SMTP is disabled or not configured |

---

## 4. Email content

The message is built as plain text on the server by
`backend/src/homepot/app/services/bootstrap_email_service.py`.

Subject:

```text
HOMEPOT Agent enrolment details for <Site Name>[- <Device Label>]
```

Body contains:

- Site name
- Site ID
- Current bootstrap key
- Optional device or owner label
- Selected absolute installer download URL
- Optional technician message
- Setup steps:
  1. Install the HOMEPOT Agent using the download link above.
  2. Open the setup wizard.
  3. Enter the Site ID and Bootstrap Key shown above.
- One User App installation per device reminder
- Confidentiality warning about reusable site-wide bootstrap keys
- Downloads page and dashboard links

The subject line collapses all whitespace in the site name and device label so
newline characters cannot inject additional email headers.

---

## 5. Download link safety

The backend accepts only a relative file path under `/downloads/`. It rejects:

- Absolute URLs such as `https://...`
- Path traversal such as `/downloads/../secret`
- Nested paths such as `/downloads/sub/file.exe`
- Query strings or fragments
- Spaces or other unsupported characters

The absolute URL is built from `EMAIL__DASHBOARD_BASE_URL` when configured,
falling back to the origin of the incoming request.

---

## 6. SMTP configuration

Email delivery is disabled by default. Configure the backend environment (in
production, `backend/.env.local` or `backend/.env`):

```env
EMAIL__ENABLED=true
EMAIL__SMTP_HOST=smtp.example.com
EMAIL__SMTP_PORT=587
EMAIL__SMTP_USERNAME=your-account@example.com
EMAIL__SMTP_PASSWORD=your-app-password
EMAIL__SMTP_FROM=your-account@example.com
EMAIL__SMTP_FROM_NAME=HOMEPOT
EMAIL__USE_STARTTLS=true
EMAIL__USE_SSL=false
EMAIL__TIMEOUT_SECONDS=10
EMAIL__DASHBOARD_BASE_URL=https://homepot.cabera.com
```

| Setting | Default | Notes |
| --- | --- | --- |
| `EMAIL__ENABLED` | `false` | Must be `true` to send |
| `EMAIL__SMTP_HOST` | unset | SMTP relay hostname |
| `EMAIL__SMTP_PORT` | `587` | Usually `587` for STARTTLS or `465` for SSL |
| `EMAIL__SMTP_USERNAME` | unset | Used for SMTP login when a password is also set |
| `EMAIL__SMTP_PASSWORD` | unset | SMTP password or app password |
| `EMAIL__SMTP_FROM` | unset | Falls back to `EMAIL__SMTP_USERNAME` |
| `EMAIL__SMTP_FROM_NAME` | `HOMEPOT` | Sender display name |
| `EMAIL__USE_STARTTLS` | `true` | Upgrades a plaintext SMTP connection |
| `EMAIL__USE_SSL` | `false` | Uses SMTP over SSL; skips STARTTLS |
| `EMAIL__TIMEOUT_SECONDS` | `10` | SMTP connection timeout |
| `EMAIL__DASHBOARD_BASE_URL` | unset | Public dashboard origin for links; strongly recommended in production behind a proxy |

### Gmail example

A personal Gmail account works as the sender when two-step verification is
enabled and an app password is generated:

```env
EMAIL__ENABLED=true
EMAIL__SMTP_HOST=smtp.gmail.com
EMAIL__SMTP_PORT=587
EMAIL__SMTP_USERNAME=your-account@gmail.com
EMAIL__SMTP_PASSWORD=your-16-character-app-password
EMAIL__SMTP_FROM=your-account@gmail.com
EMAIL__USE_STARTTLS=true
EMAIL__DASHBOARD_BASE_URL=https://homepot.cabera.com
```

Restart `homepot-api` after changing the environment. No credentials belong in
the repository.

---

## 7. Security and audit

- **Access control:** Admin/Technician only; site access is checked with the
  same helper used by key generation and reveal. Viewer accounts are rejected
  even if they have no site memberships.
- **Server-side key retrieval:** `reveal_bootstrap_key(site)` decrypts
  `Site.bootstrap_key_enc` at send time. The request schema has no bootstrap key
  field.
- **No key leakage:** the key is not returned by the endpoint, not stored in
  audit metadata, and not logged by the endpoint or SMTP service.
- **Rate limiting:** `5/minute` per client IP.
- **Audit event:** a successful send writes an `audit_logs` row with
  `event_type = "bootstrap_key_emailed"`, the actor user ID, site database ID,
  IP address, user agent, and metadata containing site ID, recipient email,
  download path, device label, and whether a custom message was included.
  The plaintext key is never included.
- **Transport:** STARTTLS or SSL depending on configuration. Production should
  use STARTTLS/SSL with a trusted SMTP relay.
- **Header injection protection:** the email subject is collapsed to one line;
  the body is plain text.

Key rotation and revocation remain the control for invalidating a shared key.
Regenerating or revoking a site key immediately invalidates any outstanding
email that still contains the previous key.

---

## 8. Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| Dialog shows **Email delivery is not configured** | `EMAIL__ENABLED` is false or SMTP host/sender is missing. Configure the `EMAIL__*` settings and restart the backend. |
| Dialog shows **Failed to send enrolment email** | SMTP rejected the connection, credentials, or recipient. Check backend logs (they include host, port, recipient, and SMTP error, but never the message body or key). |
| Dialog shows **No installers are published yet** | No readable update feed exists under `/downloads`. Check the Downloads page and release mirror. |
| Dialog shows **No bootstrap key configured for this site** | The site has no current key. Generate a bootstrap key first; do not expect the email action to generate one. |
| Send button is disabled | Installers are still loading, no installer is published, or a send is already in progress. |
| Recipient cannot enrol | Confirm the Site ID and key in the email match the current site key and that the device can reach `/api/v1/health`. If the key was regenerated after sending, resend the details. |
| HTTP `429` from the endpoint | The client exceeded 5 send requests per minute. Wait a minute before retrying. |
| HTTP `403` from the endpoint | The account is a Viewer or guest, or it does not have operator access to the target site. |

---

## 9. Implementation reference

| Area | File |
| --- | --- |
| UI entry point | `frontend/src/components/Sites/BootstrapKeyDialog.jsx` |
| Email dialog | `frontend/src/components/Sites/EmailBootstrapKeyDialog.jsx` |
| Shared download feed reader | `frontend/src/lib/downloads.js` |
| API client method | `frontend/src/services/api.js` (`sites.emailBootstrapKey`) |
| API endpoint | `backend/src/homepot/app/api/API_v1/Endpoints/SitesBootstrapKeyEndpoint.py` |
| Request/response schemas | `backend/src/homepot/app/schemas/bootstrap.py` |
| Email template builder | `backend/src/homepot/app/services/bootstrap_email_service.py` |
| SMTP transport | `backend/src/homepot/app/services/email_service.py` |
| Email settings | `backend/src/homepot/config.py` (`EmailSettings`) |
| Audit event | `backend/src/homepot/audit.py` (`BOOTSTRAP_KEY_EMAILED`) |
| Backend tests | `backend/tests/test_bootstrap_key_email.py` |
| Frontend tests | `frontend/src/components/Sites/EmailBootstrapKeyDialog.test.jsx` |
