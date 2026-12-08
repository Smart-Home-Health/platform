# Smart Home Health

Smart Home Health is a home‑care monitoring system for families and caregivers who
need to track the health and daily care of a loved one. It brings medications,
vitals, equipment, nutrition, scheduling, and clinical records together in one place,
with a focus on being simple to set up and use while still able to grow into more
complex care needs, from supporting several people at home to monitoring a ventilator
or importing health records.

Built with a modern web stack — **FastAPI + React (Vite), backed by PostgreSQL /
TimescaleDB** — and an event‑driven backend that fans real‑time updates out to the
browser over WebSockets and bridges to MQTT / home‑automation systems.

> **For contributors:** architecture details (the event bus, models‑vs‑schemas split,
> auth middleware, migrations, integration registry) live in [`CLAUDE.md`](CLAUDE.md).
> This README covers what the app does and how to run it.

## Features

**Care tracking**
- **Vitals** — blood pressure, temperature, pulse oximetry (SpO₂), heart rate, weight,
  and custom vital definitions, with real‑time monitoring and historical trends
- **Medications** — schedules, administration logging, adherence history, and overdue/
  grace‑period handling
- **Care tasks** — categorized recurring tasks with scheduling and completion logs
- **Care calendar** — appointments, linked nursing shifts and time-based caregiver assignments in one calendar for each care profile
- **Equipment & DME** — equipment tracking with change logs, plus durable medical
  equipment (DME) shipment tracking and alerts
- **Nutrition** — intake, output, goals, and scheduled targets
- **Symptoms** — symptom logging over time

**Clinical records**
- **Diagnoses, implants, and providers** for each care profile
- **Lab & imaging results** ingested from EHRs (see FHIR / Epic below)

**Monitoring & alerts**
- **Real‑time alerts** when vitals fall outside configured thresholds
- **Ventilator monitoring** — device info, parameters, samples, and alert parsing from
  uploaded vent logs
- **Reports** — overnight, weekly, and day‑over‑day summaries

**Platform**
- Support for **multiple care profiles and businesses**
- **MCP tools for agents** to manage medications, calendars, and providers for a care profile, along with the account’s shared business directory through Keywright.
  [Setup and agent workflows](addon/DOCS.md#calendar-and-medication-plan-tools-for-keywright)
- **Role‑based access control** — users, roles, and fine‑grained permissions
- **Care profile backup & restore** of care records and stored attachments, with
  relationship remapping and attachment integrity checks. See the
  [backup guide](backend/BACKUP.md) for scope and migration requirements.
- **Modern responsive web UI**, accessible from a phone or other LAN device
- **Home Assistant friendly** — runs behind HA ingress, works embedded in an iframe,
  and publishes state to MQTT. **Accessing the app through HA ingress is the
  preferred setup**: HA's own HTTPS gives the app a real trusted certificate with
  no certificate warnings

## Integrations

Third‑party data sources self‑register through an integration registry and are managed
under **Settings → Integrations** in the web UI:

- **Epic / FHIR R4 (EHR)** — _experimental / work in progress._ Pulls blood work
  (lab Observations) and imaging narratives through the SMART‑on‑FHIR API with the person’s authorization.
  Internal vital/unit types are mapped to standard **LOINC** and **UCUM** codes
  ("FHIR at the edges, native core"). The connector is built but not yet validated
  against a live Epic endpoint.
- **Withings** — vitals from Withings devices via their cloud API
- **MQTT** — generic MQTT‑enabled devices and home‑automation systems
- **Frigate** — NVR / camera event integration
- **Manual entry** — REST‑based manual vital entry

> Reader/edge devices (serial & GPIO medical devices such as pulse oximeters) are
> handled by the **separate `shh-reader` app**, which connects back over a dedicated
> authenticated WebSocket channel. Direct serial/GPIO device access has been moved
> out of this repo — the device mappings in `docker-compose.yml` are commented out
> for that reason.

## Prerequisites

- **Docker** and **Docker Compose**
- **Git**

The app requires a **TimescaleDB** database (it uses hypertables — plain PostgreSQL
will fail migrations). Both methods below provision the right database container for
you; the database always runs separately from the app.

## Run it in Home Assistant (recommended)

The **Home Assistant add-on** is the primary way to install: a one-container
appliance (database included) with a sidebar panel for every household member
and **automatic sign-in from the HA login** (link HA users to app profiles under
Configuration → Users). Add this repo as an add-on repository
(`https://github.com/Smart-Home-Health/platform`) in **Settings → Add-ons →
Add-on Store → ⋮ → Repositories** and install "Smart Home Health" — see the
[add-on documentation](addon/DOCS.md).

## Run it standalone

Runs the published **single image** — the backend API and the built web UI served
together on one port — alongside a TimescaleDB container. It pulls
[`ghcr.io/smart-home-health/platform`](https://github.com/Smart-Home-Health/platform/pkgs/container/platform)
from GitHub Container Registry (multi‑arch: amd64 + arm64), so there's nothing to build.

```bash
git clone https://github.com/Smart-Home-Health/platform.git
cd platform

cp .env.example .env          # then set JWT_SECRET_KEY and POSTGRES_PASSWORD
docker compose -f docker-compose.prod.yml up -d
```

`JWT_SECRET_KEY` is **required** (`openssl rand -hex 32`) — the app refuses to start
on an insecure default. Pin a version with `APP_IMAGE=ghcr.io/smart-home-health/platform:<tag>`.

**Access the application:**
- **Web app + API**: http://localhost:8000
- **API docs (Swagger)**: http://localhost:8000/docs

On first launch you'll be guided through admin **first‑run setup**. It also works
from a phone or other LAN device (e.g. `http://192.168.1.184:8000`). For publishing
and deployment details, see [`docs/unified-image.md`](docs/unified-image.md).

> **Want an encrypted connection? Set up HTTPS.** The app ships with a guided
> setup under **Configuration → Security** (also offered at the end of
> first‑run). The recommended path gets you a free `*.duckdns.org` name and an
> auto‑renewing Let's Encrypt certificate in ~5 minutes, with no port forwarding;
> there are also paths for an existing reverse proxy (Traefik/nginx/Caddy) or your
> own certificate. See [`docs/installation/https-setup.md`](docs/installation/https-setup.md).
> Home Assistant ingress works too and needs no setup at all. Plain‑HTTP LAN
> access keeps working either way.

## Develop it (hot reload)

The development stack runs the frontend (Vite) and backend (uvicorn `--reload`) as
**two containers** with live reload, for working on the code.

```bash
docker compose up -d
```

On startup the stack creates the database, runs Alembic migrations
(`alembic upgrade head`), and starts both dev servers.

**Access the application:**
- **Web interface**: http://localhost:5173
- **API**: http://localhost:8000
- **API docs (Swagger)**: http://localhost:8000/docs

The web UI works from a phone or other LAN device too (e.g.
`https://192.168.1.184:5173` — note **https**); it reaches the backend on the same
origin via the Vite dev proxy. Integration credentials and other optional settings
go in `backend/.env` for dev — see [`.env.example`](.env.example) for the
recognized variables.

### Useful commands

```bash
docker compose logs -f backend     # Tail backend logs
docker compose logs -f frontend    # Tail frontend logs
docker compose up -d --build backend  # Rebuild after changing Python dependencies

# Database migrations (run inside the backend container)
docker compose exec backend alembic revision --autogenerate -m "description"
docker compose exec backend alembic upgrade head
```

## Usage

### Initial setup

1. Open the web app (http://localhost:8000 for the single‑image run, or
   http://localhost:5173 in dev) and sign in (or create the first user).
2. Open **Configuration → Directory → Care profiles** to review the profile created during setup.
   Choose **Add care profile** to track care for someone else.
3. Review the alert thresholds in Settings, then start recording vitals manually or connect a device.

### Recording vitals

- **Manual entry** — enter blood pressure, temperature, SpO₂, and other measurements
- **Integrations** — connect Withings, Epic/FHIR, or MQTT sources for automatic data
- **Edge devices** — the external `shh-reader` app streams readings from serial/GPIO
  devices over the readers WebSocket channel
- **Real‑time monitoring** — watch live data update on the dashboard

### Care calendar

Open **Care → Calendar** for a care profile, select a day and tap the floating **+** to add an entry. Use **Appointment** for a visit, **Nursing shift** to link a nurse’s user profile, or **Care assignment** to give someone specific care categories. Entries can repeat daily or on selected weekdays. For an overnight shift, set the end on the following date.

The nurse picker lists active account administrators and users with access to the selected care profile. Grant the nurse access from their user profile if they need to appear in the picker.

For example, assign morning medications to Natasha and morning care tasks to John, then create an evening medication assignment for John. At a handoff, the next window takes effect at its start time. For overlapping windows, an individual task category takes precedence over all care tasks. Among equally specific windows, a one-time entry takes precedence over a repeating entry, then the latest start wins.

For school or nursing hours, select the nutrition or task categories handled there and enable **Automatic coverage** for those categories. As each item comes due, the Daily Schedule marks it **Calendar covered**. A caregiver can record the actual care separately, and calendar managers can reopen a covered occurrence. Calories, fluids and medication administration require an actual log.

The calendar API exposes the responsible user at a specified instant through `GET /api/patients/{patient_id}/calendar/responsibility`.

Agents can use the configured MCP endpoint to create, edit, and delete appointments, nursing shifts, and care assignments. `get_calendar` returns the care profile, calendar entries, eligible caregivers, care categories, and the revision needed for a write. Editing or deleting a recurring entry affects its whole series. [MCP setup and calendar tools](addon/DOCS.md#calendar-and-medication-plan-tools-for-keywright)

#### Subscribe a nurse’s calendar app

Open Health Hub over HTTPS. Under **Configuration → Directory → Users**, open the nurse’s profile and choose **iCal subscriptions**. Select the care profile and choose **Create calendar password**. Nurses can also open **iCal subscriptions** from the navigation menu to set up their own phones. The password is shown once and grants read-only access to that profile’s feed. Give the nurse the HTTPS calendar URL, generated username and password. Older link-only subscriptions need to be set up again.

- **iPhone** — In **Settings → Apps → Calendar → Calendar Accounts**, tap **Add Account → Other → Add Subscribed Calendar**. Paste the HTTPS calendar URL into **Server**, tap **Next**, enter the calendar username and password when prompted, then save. Events appear in Apple Calendar. [Apple’s calendar account guide](https://support.apple.com/guide/iphone/ipha0d932e96/ios)
- **Android with Google Calendar** — Open **ICSx⁵**, tap **+**, enter the URL and credentials, and save the subscription. In the Google Calendar app, open the menu and turn on the calendar name you chose in ICSx⁵. ICSx⁵ handles refreshes on the phone. Google Calendar’s web **From URL** option accepts public feeds. [ICSx⁵ setup](https://icsx5.bitfire.at/usage/) · [Google Calendar subscriptions](https://support.google.com/calendar/answer/37100?hl=en)

The feed includes appointments for that care profile and the nurse’s own shifts and care assignments. A one-time event appears when it is underway or starts within the next 14 days. For example, you can book a visit six months ahead in Health Hub, and the nurse will see it on the first refresh inside that two-week window. A recurring series first appears when an occurrence falls in the window. The calendar app can then show later repeats, up to two years ahead or the series end date.

Use an HTTPS address the nurse’s phone can reach, with a certificate the phone trusts. From Home Assistant’s sidebar or an HTTP LAN preview, enter your HTTPS reverse-proxy address. To expose only the feed, forward `/api/calendar-feed/care.ics` to the app’s IP and port. Pass the `Authorization` header through to Health Hub and disable shared caching for this route. A browser-based proxy sign-in page would interrupt the phone’s background refresh.

To replace a lost password or revoke a calendar login, return to **iCal subscriptions**. Deactivating the nurse or removing their access to the care profile also stops future downloads. Calendar apps may keep events already on the phone.

### Device integration via MQTT

The system integrates with **Home Assistant** and other MQTT‑enabled devices.

1. Set your MQTT broker address under **Settings → MQTT** in the web UI.
2. Configure the topics to publish/subscribe (vitals, nutrition, alarm states).
3. The system publishes vital signs, nutrition (intake/scheduled/target), and alarm
   states, and ingests incoming readings — with loop‑prevention so MQTT‑sourced
   updates are not re‑published.

#### Care schedule reminders

In **Care profile → Home Assistant → Reminders**, set the **Due/Late** categories you want to share to **Get only**. To include names and due times for those categories, also set **Schedule details (names and due times)** to **Get only**. The sensor lists late items first, followed by due-now and upcoming items. When the list exceeds Home Assistant’s state length limit, the sensor shows the first item and the number of additional items. The `details` attribute lists each shared item on a separate line using Home Assistant’s local time. Equipment replacements show their due date.

For a notification message, use `{{ state_attr('sensor.your_schedule_details', 'details') }}` with your profile’s entity ID. For numeric triggers, select the sensor’s `late_count` attribute. The `late`, `due_now`, and `upcoming` lists also contain each item’s category, name, and `due_at` timestamp or `due_date`. If you imported the 0.7.2 reminder blueprint, re-import the updated version so it reads `late_count`.

The hub publishes the snapshot on `<base>/patient/<id>/schedule` every minute and on care log changes. Timed items become late after one hour. Upcoming covers the next hour for timed care and the next seven days for equipment. Each snapshot includes `generated_at`. Home Assistant marks the sensor unavailable after three minutes without an update.

To get phone reminders, import the blueprint under **Settings → Automations & scenes → Blueprints**, create an automation from it, and select the sensor and caregiver phone. It sends the first reminder when an item becomes late and repeats every 30 minutes by default while items are still late. Re-import the 0.8.3 blueprint to receive **Remind me later** notifications when they come due. These use the sensor’s `reminder_alerts` attribute and can arrive during the regular repeat interval. [Late care reminder blueprint](examples/late-care-reminder.yaml)

On the daily timeline or Live Board, open a scheduled medication, nutrition entry or care task and choose **Remind me later**. Enter the time in the device time zone shown in the dialog. The occurrence moves to that time and keeps its original due time in its details. A confirmation appears when the reminder would cross another occurrence of the same item. Recording or skipping the occurrence clears its reminder.

Set **Mark missed after** on an individual schedule to choose how long it can remain due. The window starts at the original due time. A reminder requested beyond the window can be moved to the end instead, when the hub marks the occurrence missed. The care profile’s Schedule Manager can provide a default for newly created schedules.

## License

This project is licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)** —
see the [`LICENSE`](LICENSE) file for the full text.

In plain terms: the software is free and always stays free. Anyone may use, run, study,
and modify it, but **every distributed or network‑hosted version must remain open under
this same license** — no one can take it, make it proprietary, and sell it as their own
product. Charging for services around it (setup, installation, support) is fine; the
software itself cannot be locked up or resold. Because AGPL covers network use, anyone
who runs a modified version as a hosted service must also offer its source to users.
