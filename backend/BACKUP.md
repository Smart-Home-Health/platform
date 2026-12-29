# Care profile backup and restore

A care profile backup lets you move one person’s records into an existing account.
Every restore creates a new care profile with fresh record identifiers and keeps
existing profiles separate. Use a full database and file-store backup for recovery of
the entire installation.

The system-admin export and import endpoints are available under Configuration
→ Backup. New exports use format 4, with an explicit schema contract, record
counts, and checksummed attachment payloads. Use the same application build for
export and restore. Older applications cannot read format 4. This importer also
accepts formats 1–3, but reports omissions that those older archives cannot
recover.

Format 4, schema 8 preserves how the source database interpreted an older
medication entry’s local clock, even if the destination database uses a different
time zone. This is a possible due time, not a change to the original log. It
still has to match the timing rule and the evidence in the record. Explicit
UTC matches take priority over recovered times, then inferred times.

As in schema 7, the last change to a medication’s timing rule is tracked
separately from other schedule edits. As in schema 6, deleting a schedule
records whether it matched each medication or task log. Matching entries keep
an opaque grouping key and, for medications, the timing rule and its last edit
time. A mismatch carries no schedule details. Restore uses source ID order for
medication and care logs even when the archive lists them out of order.

Schemas 1–7 still import. Those archives do not carry the source database’s
clock interpretation. If the last timing change is unknown, the schedule’s
last update remains the conservative cutoff for interpreting old local-clock
entries. An earlier deletion may already have erased the information needed to
verify a match or recover a missing due time.

| Included | Handling |
| --- | --- |
| Medications, care tasks, schedules, completed and voided history | Preserve records and remap caregiver, schedule and task references. |
| Nutrition library, presets, schedule components, intake/output, goals and flush followups | Copy shared library entries into the restored profile without replacing the destination's shared library. Preserve grouped events with fresh group identifiers. |
| Vitals, pulse-ox samples, alerts and ventilator history | Preserve timestamps and remap relationships. Large sample tables use batched NDJSON import/export. |
| Equipment, stock counts, supplier aliases and shipment/template history | Preserve the profile’s records and their relationships. Shared business links need reconciliation. |
| Diagnoses, notes, allergies, implants, providers, clinical results | Preserve the links between records in the care profile, including referenced clinical documents. |
| Personal measurement ranges, ventilator display choices and profile photo | Preserve profile settings. Clear HA identity links for deliberate relinking. |
| Stored documents, packing slips and original ventilator uploads | Copy payloads into fresh destination paths, verify checksums, and clean newly created files if the database restore fails. |

Account credentials, users, roles, care profile access grants, reader registrations,
pairing keys, integration credentials, MQTT settings, HA entity mappings, SMTP
credentials and daily report schedules are configured separately. Restoring a
care profile never enables email delivery. Shared environmental history, operational messages,
acknowledgements, parser dictionaries and ingest deduplication ledgers are also
excluded. The archive manifest and restore response describe the exclusions.
Review integration deduplication before enabling live importers.

Supplier/pharmacy/provider-business and care-task-category references are
cleared because their shared directory records are not in the care profile backup.
Create the intended destination caregiver profiles before importing: historical
attribution matches by username within the destination account. Unmatched
caregivers map to an inactive Imported user and produce a restore warning.
Confirm that matching usernames identify the same people.

Missing source attachments, unsupported tables/fields, incomplete record
graphs, and dependencies across accounts or care profiles fail explicitly. A
missing stored file must be recovered or deliberately reconciled on the source
before exporting; a successful archive should not silently omit it. Format 4
requires every declared record member, exact schema fields and matching counts.
Archives cannot select arbitrary destination paths or overwrite existing files.

The obsolete `external_alarms` GPIO table was never created by the migration
chain. An installation without it exports an empty legacy-alarm member; an
older installation that has it exports the rows linked to the care profile. A destination
without that table explicitly rejects an archive containing those rows before
writing anything. Reconcile that legacy schema before importing such history;
restore does not create tables or discard the records. Other missing database
tables remain errors.

For a migration, pause source writers or export from a consistent isolated
database/files snapshot. The exporter reads multiple tables and does not itself
freeze ingestion. Although sensor rows stream in batches, the compressed
archive is held in memory, so measure memory, disk usage and transfer duration
with the actual dataset before scheduling the handoff.

Rehearse in a separate instance with live device and integration connections
blocked. Compare database counts, timestamps, relationships, caregiver
attribution and attachment checksums independently of the HTTP success response.
Keep a full recovery backup of both installations. If an import request loses
its connection, check whether the new care profile was created before retrying. Each
import creates a separate profile.

The portable table registry and intentional exclusions are maintained in
[backup_records.py](crud/backup_records.py). Its coverage guard fails export if a
new profile-related table has not been accounted for. New fields or relationships
also need roundtrip coverage. Run `test_backup.py`, `test_backup_migration.py`,
`test_backup_attachments.py`, `test_backup_blob_roundtrip.py`, and
`test_backup_concurrency.py` through the isolated TimescaleDB test stack described
in `docker-compose.test.yml` at the repository root.
