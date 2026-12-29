# Smart Home Health — Home Assistant add-on

A self-contained appliance: this add-on bundles **PostgreSQL + TimescaleDB** and
the unified FastAPI/SPA app in one container, and is reached through the Home
Assistant sidebar via **ingress**. A direct LAN port (8000) is also published
for shared-device iframes — see "Sign in with Home Assistant" below.

## What's inside / how data is stored

- PostgreSQL (with the TimescaleDB extension) runs **inside the add-on**. Its data
  directory lives at `/data/pgdata`, and uploaded artifacts at `/data/appdata` —
  both on the add-on's auto-persistent `/data`, so they survive restarts and
  updates.
- The app serves itself on internal port `8000`; HA's ingress proxies to it
  same-origin under a per-token path prefix. The app is base-path aware (the
  backend injects HA's `X-Ingress-Path` into the SPA shell), so assets, the
  client-side router, and the live-data WebSocket all resolve under the prefix.

## Installation

**Option A — local add-on (quickest for testing).** Copy this `addon/` folder to
`/addons/smart_home_health/` on the HA host (Samba/SSH add-on), then
**Settings → Add-ons → Add-on Store → ⋮ → Check for updates**. The store will pull
the prebuilt image referenced in `config.yaml`.

**Option B — add-on repository.** Add this repo's URL under **Add-on Store → ⋮ →
Repositories**, then install "Smart Home Health".

Open it from the sidebar once started (the "Health Hub" panel).

## Configuration options

| Option | Default | Notes |
| --- | --- | --- |
| `jwt_secret` | _(blank)_ | Token signing secret. Leave blank to auto-generate one (persisted to `/data/jwt_secret`). |
| `account_password_enabled` | `false` | Require an extra app account password through HA ingress. By default HA authenticates the account. Direct LAN access keeps its account-password flow. |
| `skip_account_password` | `false` | Skip the account-password screen and start in restricted quick-entry mode when HA is not authenticating the account. See below. |
| `ha_identity_login` | `true` | Sign users in from their Home Assistant login when the app is opened through ingress. See below. |
| `min_spo2` / `max_spo2` | `90` / `100` | SpO₂ alarm thresholds. |
| `min_bpm` / `max_bpm` | `55` / `155` | Heart-rate alarm thresholds. |
| `log_level` | `info` | Add-on log verbosity. |

<a id="medication-plan-tools-for-keywright"></a>
<a id="calendar-and-medication-plan-tools-for-keywright"></a>
<a id="patient-administration-tools-for-keywright"></a>

### Care profile tools for Keywright

The optional MCP endpoint lets a broker manage the calendar, providers, and medications for one
care profile, along with the business directory shared by its account. The medication tools are `get_medication_plan`,
`add_medication`, `retire_medication`, `set_medication_schedule`, and
`replace_medications`. Caregivers continue to record doses, care tasks and
food in Health Hub.

| Add-on option | Standalone environment variable | Value |
| --- | --- | --- |
| Care profile ID for MCP tools (`mcp_patient_id`) | `SHH_MCP_PATIENT_ID` | Choose the care profile in Medications and use the numeric `patient` parameter in the page URL. |
| `mcp_host` | `SHH_MCP_HOST` | HTTP Host received by the backend, including any non-default port. For `https://health.example.net/mcp` behind a proxy that preserves Host, use `health.example.net`. |
| `mcp_token` | `SHH_MCP_TOKEN` | A dedicated random bearer token. Generate one with `openssl rand -hex 32`. |

1. Set the three options and restart the add-on. With standalone Compose,
   set the three environment variables and recreate the app container.
2. In Keywright, add a generic MCP server resource named `health-hub`.
   Use the broker-reachable HTTPS URL ending in `/mcp`. For the add-on,
   point your TLS reverse proxy at the direct port (8000) and preserve the Host
   header. Store `Authorization: Bearer <mcp_token>` in the resource headers.
3. Discover the tools and read the directory, calendar, or medication plan you want to change.

   ```sh
   kw tool health-hub --list -r "Inspect care profile tools"
   kw tool health-hub get_calendar -r "Read this week's care calendar"
   kw tool health-hub get_medication_plan -r "Read the medication plan before editing"
   kw tool health-hub get_providers -r "Read the care team for this profile"
   kw tool health-hub get_businesses -r "Read the household business directory"
   ```

`get_calendar` opens the current week. Supply `start` and `end` as local dates to
read another period of up to 93 days, including dates months ahead. The end date
is exclusive. The response includes the care profile ID, calendar revision, eligible
caregiver IDs, care category keys, and occurrences with their underlying entry IDs.

- Use `create_calendar_entry` with the returned `patient_id` and `revision` plus an `entry`.
  For example, an appointment entry can be
  `{"kind":"appointment","title":"Clinic visit","starts_at":"2027-06-10T09:00","ends_at":"2027-06-10T10:00"}`.
  Times are local to the household or the entry’s supplied IANA timezone. Use `kind: "nursing"`
  for a shift, or `kind: "responsibility"` for a care assignment.
- To edit, pass the `patient_id`, current calendar `revision`, `entry_id`, and only the fields to change
  in `changes` to `update_calendar_entry`. To delete, send the same identifiers to
  `delete_calendar_entry`. Both operations affect the whole entry, including every occurrence of a recurring series.

After a calendar change or a lost response, read the calendar again. The revision
covers the entire care profile calendar, including entries outside the requested period.

For directory writes, pass the `patient_id` and `revision` from the corresponding read tool.

| Directory | Create | Edit | Delete |
| --- | --- | --- | --- |
| `get_providers` | `create_provider` with `provider` | `update_provider` with `provider_id` and `changes` | `delete_provider` with `provider_id` |
| `get_businesses` | `create_business` with `business` | `update_business` with `business_id` and `changes` | `delete_business` with `business_id` |

Send only the fields to change when editing. To associate a provider with a practice, use its active business ID.
Deleting a provider or business deactivates it and preserves existing references. Business changes apply across the
account that owns the care profile. Read the affected directory again before the next write or after a stale-revision response.
On upgrades, businesses on single-account installations become available automatically. On multi-account installations,
MCP includes legacy businesses whose existing links identify a single owner. Shared or unassigned legacy records
remain accessible from the app’s business directory.

For a supplement swap, identify both outgoing IDs and supply the new products'
label details, on-hand quantities, start dates and schedules. Send the pairs in
one `replace_medications` call with the returned `patient_id` and `revision`.
Retirement takes effect immediately. Each new product gets a fresh medication
ID and its own schedule rows. The old records keep their dose history. Supply
an explicit schedule list for each new product, including `[]` for no schedule.
The app stores five-field cron expressions in UTC and returns the household
timezone for interpreting local times.

Reread the plan after a change or a lost response. A stale revision rejects the
whole edit. Shared household medications remain managed in the UI. Successful
MCP writes appear in the app audit log under `mcp.<tool name>`. Clear
`mcp_token` and restart to disable access. To rotate it, set a new token in
the app and the Keywright resource.

### Sign in with Home Assistant (`ha_identity_login`)

When the app is opened from the HA sidebar (ingress), Home Assistant forwards
who is logged in. With the default options, the app uses that two ways:

- **Linked HA user** → signed in as their app profile immediately: no account
  password, no user picker, and no daily password re-prompt (the HA login
  counts as a full login). Link users under **Configuration → Users → Home
  Assistant users** — anyone who has opened the panel once appears there.
- **Unlinked HA user** → the account password is skipped (HA already
  authenticated them) and the normal user picker is shown.

With `account_password_enabled: false`, locking, signing out, or choosing
**Switch user** clears only the selected app user. HA keeps the account
authenticated even when app session cookies expire. The picker stays until a
profile is chosen — reopening from the sidebar in a *new* tab signs the linked
user in again.

Set `ha_identity_login: false` to always choose an app user on ingress. HA still
authenticates the account. Set `account_password_enabled: true` to require an
additional account password before HA identity sign-in; make sure an app
account password has been set first. Neither option allows direct LAN clients
to use HA authentication.

### On-screen keyboard

Focus a text field and tap **Show keyboard** to open the in-app keyboard.
**Hide keyboard** turns it off, and the browser remembers the choice. These
buttons work through ingress without a `vkb` URL parameter. Phones and tablets
continue to use their native keyboard by default.

**Reader devices (shh-reader pulse-ox bridges):** these also use the LAN port —
pair them from the app and they connect back to `ws://<ha-host>:8000/api/readers/ws/…`
automatically (the pairing flow handles this even when you're browsing via the
sidebar). Ingress URLs are never usable by headless devices.

**Shared devices (wall tablet, med-station Pi):** use the direct LAN address
(port `8000`, e.g. `http://<ha-host>:8000`) in a dashboard iframe card instead
of ingress. That path always shows the user picker, so a shared screen never
inherits anyone's identity. Ingress URLs also rotate on reinstall — never
hardcode an ingress URL in an iframe card.

**Security:** identity headers are only trusted when the request's TCP peer is
the Supervisor's ingress proxy (`172.30.32.2`). Requests on the LAN port that
carry forged identity headers are rejected. Requires Home Assistant Core
≥ 2023.9 (older versions simply fall back to the picker flow).

### Home Assistant user directory

**Configuration → Users → Home Assistant users** lists everyone with an HA
login (fetched through the Supervisor API), each marked *Linked*, *Opened the
app*, or *Never opened the app*. For anyone not yet linked you can:

- **Link** them to an existing app profile,
- **Set up sign-in** — choose their roles and the care profiles they can access.
  Their Home Assistant login signs them in. A password or PIN can
  be added later for shared devices.
- **Add care profile** — create a care profile or link an existing one to their Home Assistant identity.

Running outside Home Assistant (Docker Compose), the Supervisor API isn't
available; the list falls back to HA users who have opened the app at least
once. The directory needs the `hassio_api`/`homeassistant_api` permissions in
this add-on's manifest — on upgrades from 0.1.0 they only take effect after a
full uninstall + reinstall (back up `/data` first).

### `skip_account_password`

When enabled, the app skips the account-password screen and goes straight to user
selection in **restricted quick-entry mode**. This permits recording care without
viewing protected history; choosing a user does not remove the account's read
restriction. The account password unlocks full read access. This option is
separate from trusted HA ingress, which provides normal account access by default.

### MQTT

If you run the Mosquitto add-on, this add-on requests its connection info
(`services: mqtt:want`) so the broker host can be seeded automatically. MQTT
topics are still managed in the app's own settings.

### Email a report

As an unlocked system administrator, open **Configuration → Email**. Use a
trusted connection to the app. Enter your provider’s SMTP host, encryption
(STARTTLS or TLS), port, sender and sign-in details. Save, then **Send test
email** and check the sender’s inbox. The test contains no care data. No SMTP
environment variables or add-on options are needed. The password is encrypted
with a key derived from the installation’s signing secret. Re-enter it if the
secret changes or you change the server or login.

1. Add an email address to an active user on the same account, a provider
   for this profile, or an account business. Users must be system administrators
   or have direct access to this profile. View-only access is enough. Saving an
   address **does not** grant access or sign anyone up for reports.
2. On **Reports → Overnight**, choose the night and **Build PDF**, or open
   **Reports → Report builder**. Adjust the local time window (up to seven
   days), sections and numeric display. **Download PDF** works without email.
   If the window is still in progress, the report ends at generation time.
3. Check the profile and recipient’s address. Choose **Send now** for one copy,
   or tick **Send daily** to repeat the window relative to each delivery date.
   For example, select 8 pm the previous evening to 7 am and deliver at 7:05 am.
   Confirm to start. Daily delivery uses the account time zone, not the browser’s.

The add-on must be running to send. It can catch up later the same day, but
does not retry uncertain deliveries that day. Check **Daily reports** for the
last result or remove a schedule there. The add-on checks the recipient and the
administrator who set up the schedule before each daily delivery. It pauses the
schedule if the recipient’s address changes, the recipient loses access, or the
person who set it up is no longer an administrator. To resume, remove the schedule
and confirm a new one with an eligible recipient. Removing the SMTP settings also
removes all daily schedules for this account.

**Needs review** means the same scheduled dose or task has conflicting entries:
one says skipped, another says given or completed. Overnight, Weekly and PDF
reports count it once and leave it out of completion percentages and missed
counts. Check the original entries. Reports do not change logs or inventory.

Email is not an alarm service. Missing sensor readings are identified in the
report. TLS protects the connection to the mail server, **not** the PDF in
someone’s inbox. Share only with authorized recipients.

### Frigate cameras

Open **Profile → Connections → Frigate NVR** and tap **+**. Health Hub detects
Frigate recorder add-ons installed on the same Home Assistant system. Select a
running recorder, then choose the camera for this care profile. The live preview is
video-only. Snapshots and available recording clips use the same internal
connection, so you can leave Frigate's web port unpublished.

## Building the image

The image is **not** built by the add-on folder alone — it needs both `backend/`
and `frontend/`, so it's built from the repo root with buildx:

```bash
REGISTRY=ghcr.io/smart-home-health VERSION=0.2.0 bash scripts/build-addon.sh
```

This publishes per-arch images (`amd64-addon`, `aarch64-addon`) that
`config.yaml` references.
