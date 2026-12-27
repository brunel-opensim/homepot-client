# Onboarding a Device (Technician Guide)

Step-by-step guide for a **Technician** account to see sites and enrol a device
into the demo server. Written for the two Windows laptops being onboarded.

Server: `https://homepot.cabera.com`
Dashboard: `https://homepot.cabera.com` (same host)

---

## 1. Log in via the **Client** tab

The login page has two tabs, **Engineer** and **Client**. Log in using the
**Client** tab.

The Engineer tab requires the login response to report `is_admin: true`,
and technician accounts report `is_admin: false`. Logging in through the
Engineer tab returns:

> This account does not have Engineer access. Please use the Client tab to login.

A technician account still has full fleet **visibility** (see §2) — the tab
choice only affects which login form the frontend accepts, not what the account
can see afterwards.

| Account | Tab to use |
| --- | --- |
| Admin | either tab |
| Technician | **Client** |

> **Note for maintainers.** The login response reports the stored
> `User.is_admin` column, while the issued JWT's `is_admin` claim is derived
> from `is_privileged()`, which returns `True` for every role while
> `HOMEPOT_DEV_UNIFIED_ACCESS` is on. The two disagree for technicians, so the
> response says `false` while the token says `true`. Admin-only endpoints
> resolve from the stored role (see `require_role`), so the token claim does not
> grant access. Aligning the response, the claim and the stored column is worth
> a follow-up; the tab check is the only place this currently bites.

---

## 2. Check the sites are visible

After logging in, open **Sites**. You should see all three demo sites:

| Site ID | Name |
| --- | --- |
| `SITE-TTD2-4CFB` | Dealdio Site 1 |
| `SITE-W545-2BK3` | Brunel Site 1 |
| `SITE-GS2F-NBJ8` | GetFudo Site 1 |

If the list is empty, see §6.

Technicians see and can work on every site for device testing. Admin-only
functions (role assignment, tenant administration) are not available to
technician accounts, by design.

---

## 3. Get the Site ID and Bootstrap Key

1. Open **Sites** and select the site the device belongs to.
2. Open the **Bootstrap Key** dialog.
3. If no key is stored, click **Generate Bootstrap Key**.
4. Copy and keep both:
   - the **Site ID** (e.g. `SITE-TTD2-4CFB`), shown on the site page; and
   - the **Bootstrap Key**.

The key is stored encrypted and can be re-displayed, so the same key works for
additional devices. **Regenerating replaces the current key and invalidates it
for devices not yet enrolled** — do not regenerate once devices are live.

> Anyone holding the bootstrap key can enrol devices into that site. Treat it as
> a secret.

### Email the enrolment details to the device owner

From the same **Bootstrap Key** dialog, click **Email enrolment details**:

1. Enter the device owner's email address.
2. Choose the installer to include. The dropdown is populated from the same
   published `/downloads` feeds as the Downloads page, with the preferred
   installer for each platform listed first.
3. Optionally add a device or owner label and a short message for the owner.
4. Review the preview and click **Send Enrolment Email**.

The email carries the site's current **Site ID**, **bootstrap key**, the selected
installer link, and setup steps. For now the package is intended for one device
and one User App installation, but the bootstrap key itself is site-wide and
reusable until it is regenerated or revoked. Treat the email as confidential.

Sending requires SMTP to be configured on the backend (the `EMAIL__*` settings
in `.env.example`, for example `EMAIL__ENABLED=true`, `EMAIL__SMTP_HOST`,
`EMAIL__SMTP_USERNAME`, `EMAIL__SMTP_PASSWORD`, and `EMAIL__SMTP_FROM`). If SMTP
is not configured, the dialog reports **Email delivery is not configured**.

For the full request contract, security controls, SMTP settings, and
troubleshooting table, see
[Bootstrap Key Email Workflow](site-bootstrap-email-workflow.md).

Current state of the demo server: **no bootstrap keys exist yet** for any site,
so every site will show "Generate Bootstrap Key".

---

## 4. Install the User App on the device

Open **Downloads** in the dashboard sidebar (under *Actions*). It shows the
current version, the installer size, a Download button, and the **SHA-256** of
each file with a **Copy** button — and always reflects what is actually
published on the server.

The direct link is:

```
https://homepot.cabera.com/downloads/homepot-agent-<version>-windows-x64.exe
```

> Use the exact filename. `https://homepot.cabera.com/downloads` on its own
> returns **403** (directory listing is disabled), so the link cannot be
> shortened to the folder.

An `.msi` build of the same version is also staged at
`https://homepot.cabera.com/downloads/homepot-agent-<version>-windows-x64.msi`.

### Verify the download before running it

A partial or tampered download would look exactly like a working one, and the
installers are unsigned (see *First run* below), so the operating system will
not check them for you. Verify the file first. The expected **SHA-256** is shown
on the **Downloads** page (click **Copy**), and is also published
machine-readably at:

```
https://homepot.cabera.com/downloads/checksums.json
```

`checksums.json` is generated by the release build from the exact bytes that
are uploaded, and the build fails if it ever disagrees with the update feed — so
the digest on the page, in the manifest, and in the file you downloaded are all
the same value.

Hash the file you downloaded and compare. On the OS you are installing on:

**Windows** (PowerShell or Command Prompt):

```
certutil -hashfile "%USERPROFILE%\Downloads\homepot-agent-<version>-windows-x64.exe" SHA256
```

**macOS** (Terminal):

```
shasum -a 256 ~/Downloads/homepot-agent-<version>-macos-arm64.dmg
```

**Linux** (Terminal):

```
sha256sum ~/Downloads/homepot-agent-0.3.0-x86_64.AppImage
```

The printed hex string must match the SHA-256 shown on the Downloads page
exactly. If it does not, **do not run the installer** — delete it, download
again, and if it still mismatches, stop and report it; the uploaded file may
have been altered.

> The Downloads page shows SHA-256 rather than the release feed's SHA-512
> because `certutil`, `shasum` and `sha256sum` print SHA-256 by default. The
> feed's SHA-512 is still published (`latest.yml`, `latest-mac.yml`,
> `latest-linux.yml`) and is what the app's own auto-updater checks against.

After verifying, run the installer and launch the app. The packaged app is
pre-pointed at `https://homepot.cabera.com/api/v1`; no manual API configuration
is needed.

### First run: the installers are unsigned

The installers have **no code-signing certificate**, so the operating system
cannot vouch for their publisher and will warn on first run. This is expected,
not a sign of a problem — it is why the checksum above matters. Only continue
once the SHA-256 matches.

**Windows — "Windows protected your PC" (SmartScreen).** Click **More info**,
confirm the app is *HOMEPOT Agent*, then click **Run anyway**. The warning
appears because the `.exe`/`.msi` is unsigned; it does not by itself mean the
file is unsafe.

**macOS — "cannot be opened because the developer cannot be verified"**
(Gatekeeper). The macOS build is unsigned **and un-notarized**, so it is
blocked by default. After confirming the checksum, right-click the app and
choose **Open**, then confirm — macOS remembers the exception after the first
launch. If macOS still refuses, clear the quarantine flag on the installed app:

```
xattr -dr com.apple.quarantine "/Applications/HOMEPOT Agent.app"
```

**Linux** installers (`.deb`, `.rpm`, `.AppImage`) are unsigned too and typically
install without a warning; the `sha256sum` check above is your only guarantee,
so do not skip it.

> A signed build would remove these warnings but requires a paid certificate
> per platform. Until then, **verify the checksum** and treat any warning as
> normal — never as a reason to bypass verification.

Verify the device can reach the backend before enrolling:

```
curl https://homepot.cabera.com/api/v1/health
```

Expect HTTP `200`.

---

## 5. Enrol the device

In the User App setup wizard, supply:

- **Site ID** — from §3
- **Bootstrap Key** — from §3

The device self-enrols into the site. Once enrolled it appears in the dashboard
under **Devices**, and can be commanded from there.

To confirm enrolment server-side, open the site and check its device list, or
open **Devices**.

---

## 6. Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| "does not have Engineer access" on login | You used the **Engineer** tab. Use the **Client** tab (§1). |
| SHA-256 does not match the Downloads page | Do **not** run the installer. Delete it, download again (§4); if it still mismatches, report it — the file may have been altered in transit or on the server. |
| Windows SmartScreen blocks the installer | Expected — the installer is unsigned. Click **More info** → **Run anyway**, but only after the SHA-256 matches (§4). |
| macOS says "developer cannot be verified" | Expected — the build is unsigned and un-notarized. Right-click → **Open**, or `xattr -dr com.apple.quarantine "/Applications/HOMEPOT Agent.app"` (§4). |
| No SHA-256 shown on the Downloads page | `checksums.json` is missing from `/downloads`. Downloads still work, but verify against the feed's SHA-512 in `latest.yml` instead, and tell a maintainer to re-publish the manifest (see `docs/server-deployment.md` §9). |
| Sites list is empty | The account holds a tenant or site membership, which scopes it. Ask for the interim fleet visibility to be confirmed, or use an account with no memberships. |
| Bootstrap Key dialog shows "No bootstrap key configured" | Expected on a fresh site — click **Generate Bootstrap Key**. |
| Email enrolment dialog says "Email delivery is not configured" | SMTP is not configured on the backend; set the `EMAIL__*` settings (see §3). |
| Email enrolment dialog says "No installers are published yet" | No installer feeds are readable under `/downloads`; check the **Downloads** page and the release mirror. |
| Enrolment fails | Check the device reaches `https://homepot.cabera.com/api/v1/health`, and that the Site ID and bootstrap key were copied exactly. |
| Device does not appear after enrolling | The device list refreshes on load; reopen **Devices**. |

---

## 7. What a Technician can and cannot do

| Capability | Technician | Admin |
| --- | --- | --- |
| See all sites | Yes | Yes |
| See all devices | Yes | Yes |
| Generate / reveal / email a bootstrap key | Yes | Yes |
| Enrol devices, provision, command devices | Yes | Yes |
| Manage enrolment intents | Yes | Yes |
| Assign roles (`PUT /auth/users/{email}/role`) | No 403 | Yes |
| Tenant administration | No 403 | Yes |
| AI action approval / execution | No scoped to owned sites | Yes |

The AI action routes are deliberately **not** opened up, even for the fleet
visibility above: approving or executing an AI-proposed action stays restricted
to the sites the account belongs to.
