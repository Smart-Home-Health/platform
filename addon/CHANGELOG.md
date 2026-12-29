# Changelog

## 0.8.6

- **Reports → Overnight → Build PDF** opens the selected night in the new **Report builder**. See unacknowledged alerts and gaps in sensor coverage, choose sections and a time window up to seven days, and show readings as charts, tables or both.
- Download a PDF without email, or send a copy now or daily to a profile provider, an account business, or an active user on the same account with access to this profile. Confirm the address before sharing. Daily delivery pauses if the address changes or the recipient loses access or becomes unavailable.
- Unlocked system administrators can save an SMTP server and send a test message under **Configuration → Email**. No email is sent automatically after updating. Clearing an email on a user now removes it.
- Only unlocked system administrators can change roles or care profile assignments. Expired administrator roles no longer grant access. Removing a profile assignment also clears any duplicate grants.
- Overnight, Weekly and Day over Day check access to the selected care profile. When you switch profiles or dates, the previous report and its sharing controls disappear while the new report loads.
- Overnight, Weekly and PDF reports keep separate care entries and scheduled times seconds apart distinct. Calendar coverage no longer counts as completed care.
- If equally matching entries say both **skipped** and **done**, reports flag the dose or task once as **Needs review**. It counts as neither completed nor missed.
- Disabling a schedule no longer shifts older local-time entries to another night. New backups preserve log order and the original database’s clock interpretation when moving between time zones.
- Skips stay in the period when care was due. Reports keep older doses and skips that can be matched to a schedule after deactivation. Deleting a schedule after this update no longer makes mismatched medication or task entries count.
- Recording a dose or skip now checks medication permissions, care profile access and the selected schedule before saving the entry or changing stock. Existing records and inventory are not rewritten.

Migrations 067 and 068 add account email settings and opt-in schedules. Neither is included in care profile exports. Migration 069 tracks medication timing changes separately and preserves matching information when a schedule is deleted. It cannot recover links lost before the update. The email attachment contains private health data and is not password-protected.

## 0.8.5

- Setup, profile pickers, care screens, and reports now use family-friendly wording. Choose **Add care profile** to start tracking someone’s care.
- The **People** dashboard shows due totals in one row and stacks compact profile cards on phones. Tap a count to open that section, or tap a name or **⋯** for Details, Diary, Calendar, and Schedule. Each card shows available readings, the time they were taken, alerts, and a shortcut to its camera.
- The care calendar opens directly on the month and selected week.

Migration 066 updates built-in labels and setup notes on existing installations. Notes and labels that families have edited keep their wording.

## 0.8.4

- Track appointments, nursing shifts, and timed care assignments together under **Care → Calendar**. The floating **+** adds an entry on the selected day. Nutrition and care tasks can be marked **Calendar covered** during a delegated window, with the assignment visible on the daily schedule.
- Set up a nurse’s read-only iCal subscription from their user profile or the navigation menu. Each subscription uses a separate revocable password. One-time events appear within the next 14 days. The setup dialog includes instructions for Apple Calendar on iPhone and Google Calendar on Android.
- Agents can use MCP to create, update, and delete calendar entries and providers for a care profile, along with businesses in its account. Deleting a directory record deactivates it and preserves its history. Directory and calendar writes appear in the audit log.

## 0.8.3

- Choose **Remind me later** on a scheduled medication, nutrition entry or care task. The occurrence moves to the selected time on the daily timeline and Live Board. Home Assistant pauses its reminders until then. The next regular occurrence keeps its scheduled time.
- Set **Mark missed after** on a schedule, or set a care profile default for new schedules. The window runs from the original due time. If a reminder crosses the next occurrence of the same item, the hub shows both times and asks for confirmation. If the chosen time falls beyond the window, you can request a final reminder when it ends.
- Open recent history from the arrow on a Nutrition Items or Care Tasks card, as on the medication Overview. Each modal shows the selected profile’s last ten records for that item. The daily timeline no longer has a history button on each row.
- Re-import the **Late care reminder** Home Assistant blueprint to receive a notification at the selected time or at the end of the window, including when another item is already late.

## 0.8.2

- Medications, Nutrition and Care Tasks now use the same daily timeline as the combined Schedule. Opening a section or its Live Board panel shows just that category. Use the arrows or date picker to review yesterday or another day, and **Today** to return.
- Opening a schedule link for a particular care profile now uses that profile even when the browser last viewed someone else. Schedule reads, recording and undo respect the caregiver's profile and category permissions.
- The Home Assistant **Schedule details** sensor includes names, due times and counts only for reminder categories enabled in that care profile. Turning a category off removes its entries from the next published update.
- Updated application and build dependencies to address published security advisories, and removed unused dependencies.

## 0.8.1

- The medication board and daily Schedule now count a scheduled dose consistently when it is recorded after midnight for the previous day. The dose stays linked to its original scheduled time, and the board shows when it was given.
- The medication Overview shows the **Last given** time for entries with a negative UTC offset.

## 0.8.0

- Open **Schedule → Manage routines** to enable feed timing for a care profile. Choose which feeds and scheduled water share a minimum gap between starts. After a late feed, the schedule and Home Assistant reminders use the adjusted times and allow for the previous feed’s run time.
- Preview the rest of the day, set a preferred start for an overnight feed, or choose **Move this feed** to change one occurrence. The schedule flags an overnight start that would miss its target.
- Bathroom checks can be logged manually, scheduled at fixed times, or suggested after a selected feed when no recent change is recorded. Choose which caregivers see in-app suggestions and during which hours. Caregivers can record a dry check or diaper change, snooze a suggestion, or dismiss it.
- To hear overdue care reminders through Home Assistant, re-import the **Late care reminder** blueprint and select **Voice satellites** in the automation. **Speak overdue item names** optionally includes up to three names in the announcement.

Feed adjustments and bathroom suggestions start switched off for each profile. Migrations 058–061 add the scheduling rules, one-time feed changes, bathroom check history, and suggestion recipients. Health Hub backups include these records.

## 0.7.4

- Completing or skipping a scheduled care task on the Live Board updates that occurrence on the care profile’s Schedule and in overdue reminders.
- Care task **Completion history** shows the recorded status in its totals and labels. Scheduled completions show whether they were early, on time, or late. Skipped tasks are labeled **Skipped**.
- To send late care reminders to more phones on Home Assistant 2026.5 or later, re-import the **Late care reminder** blueprint, open the existing automation, and select **Additional caregiver phones**.

During the upgrade, migration 057 reconnects earlier Live Board completions when their recorded details identify a single scheduled occurrence.

## 0.7.3

- Diary medication entries show the concentration saved on the medication record alongside the administered dose, including in printouts and saved PDFs.
- The diary dates the first entry of each local hour and shows just the time and timezone on later entries in that hour. All timestamps line up at the right edge of the column.
- The Home Assistant **Schedule details** sensor displays care item names and due times. Long schedules show a preview. Use its `details` attribute for the full notification text and `late_count` for numeric triggers. If you imported the 0.7.2 **Late care reminder** blueprint, re-import it to use the updated trigger condition.

## 0.7.2

- Diary printouts and PDFs open with a full-page overview of the study. SpO₂ and heart rate show the high, low and average for each 15-minute interval. The activity grid below marks which categories had entries in each interval.
- Enable **Schedule details (names and due times)** under **Care profile → Home Assistant → Reminders** to publish late, due-now and upcoming medications, nutrition, care tasks and equipment over MQTT. The included **Late care reminder** blueprint can send recurring phone notifications.
- **Profile → Connections → Frigate NVR** detects a Frigate recorder installed on the same Home Assistant system. Choose the camera for the care profile for a video-only live preview, snapshots and recorded clips through the internal connection.
- On the Live Board, a shared Home Assistant device with the extra account password disabled prompts for the caregiver when verification is due. After verification, the requested panel opens.

## 0.7.1

- Open **Suggested events** on the diary day timeline to review paired oxygen dips and heart-rate rises, including those below alarm thresholds. Each suggestion shows the time span, lowest SpO₂, heart-rate range, and any movement flagged by the monitor. Save it to include it in the diary and printout.
- Custom observations show the entered text, and diary rows and printouts omit source labels. Diaries with nutrition enabled include recorded outputs, with mixed diaper changes grouped into one entry.
- Completed schedule items appear under the hour they were performed.
- Alert detail charts show available readings from 30 seconds before the event through 30 seconds after it ends. Event statistics use the event interval.

## 0.7.0

- Connect Keywright to one care profile’s medication plan through the optional MCP endpoint. Agents can read the plan, add or retire medications, and edit schedules. Caregivers continue to record doses, care tasks, and food in Health Hub.
- Replace multiple medications in one operation. If any replacement fails, the whole swap rolls back. Prior doses stay linked to their original medications.
- MCP access defaults off. See **Medication plan tools for Keywright** in the add-on documentation for setup.

## 0.6.3

- **All entries** includes care tasks already logged during the diary. Each task shows its actual completion time and notes. Partial completions are labeled, and undoing a task removes it from the diary.
- Entries of the same type recorded in the same second share one time row. Each medication, dose, or task stays visible in **All entries**, print preview, and the downloaded PDF.

## 0.6.2

- The diary opens with the study and timeline in view. Tap the floating **+** to record a preset event or choose **Custom** to write an observation. The **•••** menu contains diary settings and print controls.
- **Print diary** opens a preview of the full study. Use **Print** or **Save PDF**, including when the embedded browser suppresses the print dialog. **Share PDF** is available on supported devices.

## 0.6.1

- Open a diary to see its observations alongside SpO₂, heart rate, alerts, care events, and room conditions. Choose a day, zoom in, or tap an observation to inspect and edit it. **All entries** and **Print diary** cover the full study.
- Monitoring and Diary now break each signal’s graph when more than 60 seconds pass between valid readings. Isolated readings stay visible, and inspecting a gap shows that the signal has no reading there.

## 0.6.0

- Edit an existing medication schedule to change its dose, time, recurrence, or grace period.
- Open **Diary** on a person’s dashboard card to record timestamped events. Start with the Home EEG preset or choose your own event types. The printable diary can also include recorded medications and nutrition.
- The monitoring timeline now covers the full day in the care profile’s time zone, including midnight through 5 AM. Readings and events use the same time axis on daylight saving transition days.

Migration 056 creates the diary tables automatically on upgrade. Backups include diaries and their entries, and older backups can still be restored.

## 0.5.3

Migration 055 records when confirmed alert recovery began. It runs automatically on upgrade.

- Tap a person’s SpO₂ reading on the dashboard to open their Live View. The live dashboard also has a 12/24-hour clock switch.
- Monitoring alert cards and Inspect show the lowest SpO₂ and the heart-rate range during each event. Older alerts use the readings recorded for that person where available.
- The Undo log is under **Vitals → Undo**. Schedule now opens directly to the date controls.
- Schedule matches completions to the intended item and refreshes completion status, recorded time, and Undo after saving. The nutrition timeline and Last intake use the actual recorded intake time.

## 0.5.1

Home Assistant account authentication and on-screen keyboard fixes. No database
migrations beyond 0.5.0.

- HA ingress now keeps account access when a caregiver locks, signs out,
  switches users, or their session expires. Only the selected app user is
  cleared, including when cookies are unavailable or the page is reloaded.
- An extra account password is optional through ingress and defaults off with
  `account_password_enabled: false`. Set it to `true` to require the extra
  password. Direct LAN access retains its existing authentication flow.
- Disabling `ha_identity_login` now reliably opens the user picker while HA
  continues to authenticate the account. First-run setup honors the separate
  account and user password settings.
- Editable fields offer **Show keyboard** and **Hide keyboard** buttons, with
  a remembered browser preference. No `vkb` URL parameter is needed through
  ingress. Phones and tablets keep their native keyboard by default.
- Autofocused sign-in fields show the keyboard control immediately. PIN and
  password fields remain visible above the keyboard, and typing in dialogs
  preserves focus without closing them.

**Upgrade notes**

- Existing HA installs default the new account-password option off. To opt in,
  set an app account password before enabling `account_password_enabled`.
- The add-on identity, data storage, ingress configuration, and cold-backup
  behavior are unchanged. This update does not require a reinstall.

## 0.5.0

Care profile backup migration and overdue medication scheduling. Migration 054 applies
automatically on first start.

- Care profile exports and restores preserve care records, attachments, relationships,
  legacy document paths and explicit empty values. Restore validates referenced
  files and avoids leaking records across accounts.
- A missed scheduled dose remains actionable during its grace period, with an
  optional per-schedule override. Overdue doses appear in their own band, separate
  from today's scheduled doses, and show when they were originally due.
- Native amd64 and aarch64 appliance candidates are smoke-tested with fresh data
  and a restart. Releases promote the accepted image archives without rebuilding
  them or moving latest.

**Upgrade notes**

- Take a complete Home Assistant backup of the add-on and retain its matching
  image before updating. Keep this appliance backup in addition to any individual care profile exports.
- Home Assistant backups now stop the add-on while copying its bundled database,
  then restart it if it was running. Ingress and reader ingestion pause during
  that backup interval.
- The existing add-on identity, ingress URL and persistent /data are unchanged.
- Rollback requires the matching old data backup and old image; an image-only
  downgrade does not undo database migrations.

## 0.4.0

Appearance. The light theme is back, now in the same bedside-monitor
language as dark, and there is a separate high-contrast switch (WCAG AAA
text, solid lines, stronger state colours). The live dashboard follows your
choice too — it is no longer pinned dark. No database migrations.

**Upgrade notes**

- **Nothing changes until you pick.** With no saved choice the app stays
  dark. A theme saved before 0.3.0 (Light or System) is honoured again on
  sign-in, so those users will see the new light theme; the sidebar's
  Appearance control or Account Settings → Appearance switches back.
- Contrast is its own setting (Normal / High) and combines with either
  theme. Saved to your profile when signed in, and on the device for the
  wall unit's quick-entry board.

**Appearance**

- Four palettes — dark, light, and a high-contrast version of each — defined
  once as design tokens; every screen, chart, dropdown and sheet reads them.
- Theme: Light / Dark / System. System follows the OS setting live.
- Pickers: an Appearance button in the sidebar footer, an Appearance card in
  Account Settings, and an Appearance view in the live dashboard's Settings
  panel.
- The browser/PWA chrome colour follows the palette.

**Fixed**

- Dropdowns and sheets opened from the live dashboard no longer disagree
  with the board's colours.
- Report charts were drawing their axes and grid in off-palette fallback
  colours; they read the design tokens now.
- Small text (captions, hints, stat labels, nav group labels) sat just under
  the WCAG AA contrast floor in dark and light; the tertiary text colour is
  lifted so every palette passes an automated axe contrast pass across the
  app (AAA in the high-contrast palettes).
- Button text on accent fills used the page colour, which was nearly
  invisible in light.

## 0.3.0

The interface release. Every screen — the live dashboard, the admin, the
sign-in flow, the phone capture surface — now shares one bedside-monitor
design language, and a long list of bugs surfaced by the rebuild are fixed
underneath it. Migrations 041–053 apply automatically on first start.

**Upgrade notes**

- **The admin is dark-only now.** The Light / System appearance choice is
  gone (there is no longer a second palette for it to switch to). A stored
  theme preference is simply ignored.
- **Permissions are enforced where they were only implied.** Ten nutrition
  write endpoints, every equipment endpoint, and care-task complete/skip now
  require the permission their buttons always claimed (`nutrition.*`,
  `equipment.*`, `care_tasks.perform`). Shipments and equipment are also
  scoped to the caller's account. A role that could only *read* one of these
  areas loses buttons that never actually worked for it.
- On the wall unit, the in-app on-screen keyboard is on by default for
  `/live`; phones and tablets keep their own keyboard. `?vkb=0` turns it off
  persistently.

**Live dashboard**

- Rebuilt end to end: range tabs on the charts, stable time and value axes
  that no longer jump between samples, a docked side panel (narrow or
  expanded) for medications, care tasks, nutrition, alerts, equipment,
  settings and the camera, a navigation drawer, and phone-sized tiles.
- **Capture Vitals** from the dashboard or the phone flow at `/capture`,
  with a number pad, personalized expected ranges and hard limits, and
  provenance recorded on every reading.
- The nutrition panel completes a feed from a side-pane form (mix
  prefilled, amounts adjustable) and runs post-feed flushes from their own
  pane. Every docked panel scrolls independently.
- The dashboard shows readings from the selected care profile, even when another
  reader has reported more recently.
- Caregiver PIN challenge on the shared number pad with masked entry; a
  wrong PIN now says so instead of doing nothing.

**Nutrition**

- **Feeds are a mix of items**: an item library, multi-item feed schedules
  with a feed rate, per-item logging, and barcode lookup against
  OpenFoodFacts with the Bluetooth wedge scanner.
- **Post-feed flush follow-ups** appear on the board when the feed's run
  time ends, timed from mix volume ÷ rate.
- **Dynamic water budget**: a hydration schedule flagged *Fills remaining
  fluid need* suggests whatever is left of the day's fluid target, and
  flushes participate the same way — a juice-heavy day suggests "goal met —
  skip?" instead of over-pouring. Computed on read; undoing a feed reshapes
  the next suggestion instantly.
- Fluid targets are combined on both sides: a water-only goal is lifted by
  the fluid the food schedules deliver, and every readout shows the parts.
- One adaptive bathroom sheet (Bristol scale, wetness for diapers, measured
  volume when weighed); one intake sheet with a full-screen item picker,
  Recent and All items tabs, and Save + Another.
- Plan tab = targets, coverage, then schedules behind an Active / Inactive
  sheet. Complete Now on the Schedule tab opens the pre-linked intake form.
- Fixed: tube feeds returned 422 and counted toward nothing; urine totals
  ignored anything not literally in `ml`; multi-time cron schedules counted
  as one event a day; a mixed diaper counted as two changes.

**Medications, care tasks, schedule**

- Medications: three-step add / grouped edit sheet, a days-of-supply stock
  bar that shares one low-stock definition with the alerts, per-medication
  history, and `end_date` finally reachable. Optional fields can now be
  cleared (prescriber, pharmacy, low-stock alert).
- Care tasks: one canonical day shape across all three views, schedules
  editable again (add / edit / pause / delete), adherence overview by task
  and by person, and completions credited to the signed-in user.
- Shared schedule board with a status pill instead of a colour stripe.

**Monitoring and alerts**

- **Alerts end when the readings say so.** The recovery countdown required
  no samples in between, so a probe that came off mid-recovery closed the
  alert hours later when the stream resumed (one 2-second desaturation was
  recorded as 381 minutes). Alerts now need continuous valid samples to
  close, a stream going quiet ends the alert at the last real reading, a
  5-minute sweep closes what the live path cannot, and each end records its
  provenance. 36 stranded and 29 mis-closed rows were corrected in place.
- Alert state is tracked **per care profile** and restored across restarts, so
  each person has a separate alarm when sharing a hub.
- Reports stop fabricating durations for unclosed alerts.
- Timeline rebuilt as two aligned charts with event lanes underneath; **room
  condition bounds** for each care profile (temperature, humidity, CO2, PM2.5) with
  caution and critical bands; ventilator day led by pinned parameters;
  environment view on the same chart stack with a trigger × outcome
  correlation grid.
- Alerts further back than the 200 most recent no longer vanish from the
  day view.

**Reports**

- Day over day, overnight and weekly summary rebuilt on one shared surface.
  The alarm line is the account's configured threshold; red is reserved for
  a reading that breached it.
- Overnight sensor coverage is **counted** (minutes with a reading) rather
  than assumed from sample count. Weekly charts draw each day's low–high
  band behind the average.
- Share handoff / summary as plain text; CSV export of what is on screen.

**Equipment and shipments**

- Equipment overview as a dashboard (attention list, readiness per
  category, incoming delivery, timeline), history as one timeline of
  changes, counts and deliveries, and Supplies as the list *and* the
  management surface — one stock rule instead of four.
- Shipments rebuilt as cards and a three-step detail page. Fixed: receiving
  outside the reconcile path never worked (every receipt 422'd yet the
  shipment was marked complete); follow-up orders landed on
  `/shipments/undefined`.
- Tracking level now offers the values the backend understands
  (`item` / `box` / `none`).

**Configuration**

- Care profile hub with sub-pages (edit, features, measurements, room
  conditions, Home Assistant sharing, context); user hub with access,
  security and a real activity log (`/api/users/{id}/activity`).
- Care profiles, users and roles in one Directory.
- **Person avatars**: identicons for everyone, photos attachable with
  client-side cropping.
- Fixed: dates of birth rendered a day early anywhere west of UTC.

**Everywhere**

- Messages board shared by admin and dashboard; Messages always in the nav.
- Symptoms rebuilt; sign-in, first-run and password reset on one auth shell.
- Modals carry dialog roles, focus trapping and restore, and Escape handling.
- CSS bundle down ~16%; the shadcn/Tailwind component layer and well over
  15,000 lines of unreachable code and dead styles removed.

## 0.2.2

- **Home Assistant sensors as data sources.** Map any HA entity to a vital sign in a care profile (SpO2, blood pressure, temperature, …) or an environmental metric
  under **Configuration → Home Assistant**. Zero-config when running as the
  add-on (Supervisor connection); standalone installs use a long-lived access
  token. Units are converted automatically (°F, inHg, mg/m³, …), and the
  app's own MQTT-published entities are excluded so nothing loops back.
- **Room sensors on the monitoring timeline.** Room-scoped series
  (temperature, humidity, CO2, PM2.5) with a room picker; location
  suggestions come straight from your Home Assistant areas, so rooms stay
  consistent between the two platforms.
- **Care area.** Choose the room where the person receives care. MQTT discovery
  publishes it as the suggested area, so their entities appear in the right
  Home Assistant area automatically.
- **MQTT discovery polish.** Alarm-panel states are included in the combined
  state; disabling MQTT for a care profile (or single sections) now deletes the
  retained discovery entities instead of leaving orphans; temperature,
  weight, and pressure entities carry proper device classes; each paired
  reader gets a connectivity sensor in HA.
- **Better on phones.** Dialogs fit small screens, the Home Assistant mapping
  list becomes cards, and section navigation is a scrollable strip with
  scroll hints.
- Smaller image: removed 9 MB of dead vendored chart bundles.

## 0.2.1

- **Reader devices work correctly under ingress.** Pairing a pulse-ox reader
  while browsing from the HA sidebar now hands the device the hub's LAN
  address (`http://<host>:8000`) instead of an unreachable ingress URL; the
  backend also rejects ingress URLs outright as a backstop.
- **Reader connection protection.** A live reader's connection slot can no
  longer be taken over by an unauthenticated LAN peer — a reconnecting device
  must prove it holds the pairing key with its first encrypted message before
  the existing connection is replaced (replay-protected). Normal reconnects
  are unaffected.
- The reader data channel itself was audited and is untouched by the ingress
  work — already-paired readers keep streaming as before.

## 0.2.0

- **Home Assistant user directory.** Configuration → Users now lists *every*
  HA user (via the Supervisor API), not just those who have opened the app.
  Link them to existing profiles, **create a profile for them in one step**
  (no password — their HA login signs them in), or add a care profile for them.
- **Sign in with Home Assistant.** When the app is opened through ingress (the
  sidebar panel), it now knows which HA user is at the keyboard. Link an HA user
  to an app profile under **Configuration → Users → Home Assistant users** and
  they are signed in automatically — no password, no user picker. Unlinked HA
  users skip the account password and land on the user picker.
- **Direct LAN port (8000) for shared devices.** Wall tablets and shared
  stations can embed the app via a dashboard iframe card using the LAN address.
  That path always shows the user picker — identity auto-login works only
  through ingress, and the app verifies requests really came from the ingress
  proxy before trusting identity headers.
- **Sidebar entry for every HA user** (`panel_admin: false`) — the app enforces
  its own roles and permissions.
- New option `ha_identity_login` (default `true`) to turn identity login off.
- Add-on icon and logo.

> **⚠️ Upgrade note:** the new LAN port and Supervisor API permissions require
> a full **uninstall + reinstall** of the add-on to take effect (Home Assistant
> only applies port/permission changes on install). **Uninstalling deletes the
> add-on's `/data` — take a Home Assistant backup of the add-on first and
> restore it after reinstalling.** A plain update gets you identity login
> through ingress; the LAN port and the user directory stay off until you
> reinstall.

## 0.1.0

- Initial release: bundled PostgreSQL/TimescaleDB + unified app, ingress panel,
  MQTT auto-discovery, monitoring-mode option.
