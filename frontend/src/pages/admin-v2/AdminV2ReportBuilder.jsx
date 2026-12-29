/*
 * Smart Home Health
 * Copyright (C) 2026 John Carty
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU Affero General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU Affero General Public License for more details.
 *
 * You should have received a copy of the GNU Affero General Public License
 * along with this program.  If not, see <https://www.gnu.org/licenses/>.
 */
import { useEffect, useRef, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import SegmentedControl from '../../components/vc/SegmentedControl';
import ConfirmSheet from '../../components/vc/ConfirmSheet';
import { EmField, EmSelect } from '../../components/vc/EntityModal';
import { downloadReport, getReportOptions, removeSchedule, scheduleReport, sendReport } from '../../services/reportBuilder';
import { useAuth } from '../../contexts/AuthContext';
import { useAdminPatient } from '../../contexts/AdminPatientContext';
import AdminV2Layout from './AdminV2Layout';

import './reports/report-builder.css';

const PRESENTATIONS = [
  { value: 'charts', label: 'Charts' },
  { value: 'tables', label: 'Tables' },
  { value: 'both', label: 'Both' },
];

// The API uses profile-local wall clocks. Do calendar arithmetic without
// letting the browser zone (or a daylight-saving change there) shift them.
const DAY = 86_400_000;
function windowError(start, end) {
  const span = Date.parse(`${end}Z`) - Date.parse(`${start}Z`);
  if (!Number.isFinite(span)) return 'Choose a start and end time.';
  if (start.length !== 16 || end.length !== 16) return 'Choose start and end times to the minute.';
  if (span <= 0) return 'End must be after start.';
  if (span > 7 * DAY) return 'Choose a window of up to 7 days.';
  return '';
}

const recipientKey = ({ kind, id }) => `${kind}:${id}`;

function rollingWindow(startTime, endTime, daysBack) {
  if (!daysBack) return `${startTime} to ${endTime} on the delivery date`;
  const before = daysBack === 1 ? 'the day before' : `${daysBack} days before`;
  return `${startTime} ${before} to ${endTime} on the delivery date`;
}

// Both actions keep the confirmation open on failure, guard against a
// second submit and return focus to their own trigger after dismissal.
function useConfirmation(action) {
  const [pending, setPending] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const trigger = useRef(null);
  useEffect(() => {
    if (!pending && trigger.current) {
      trigger.current.focus({ preventScroll: true });
      trigger.current = null;
    }
  }, [pending]);

  function review(event, item) {
    trigger.current = event.currentTarget;
    setError('');
    setPending(item);
  }

  async function onConfirm() {
    setBusy(true);
    setError('');
    try {
      await action(pending);
      setPending(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  const sheet = {
    open: !!pending, busy, onConfirm,
    onOpenChange: open => { if (!open && !busy) setPending(null); },
    error: error && <span role="alert">{error}</span>,
  };
  return { pending, review, sheet };
}

function Delivery({ name, registry, report, disabled, refresh, setEnd, setNotice }) {
  const [daily, setDaily] = useState(false);
  const [sendTime, setSendTime] = useState('');
  const [selected, setSelected] = useState('');
  const recipient = registry.recipients.find(r => recipientKey(r) === selected);
  const labels = registry.sections.filter(s => report.sections.includes(s.key)).map(s => s.label);

  const [startDate, startTime] = report.start.split('T');
  const [endDate, endTime] = report.end.split('T');
  const daysBack = (Date.parse(endDate) - Date.parse(startDate)) / DAY;
  const wholeMinute = /^\d{2}:\d{2}$/.test(sendTime);
  const invalidTime = daily && (!wholeMinute || sendTime < endTime);
  const adjustedEnd = `${endDate}T${sendTime}`;
  const period = daily ? rollingWindow(startTime, endTime, daysBack)
    : `${startDate} ${startTime} to ${endDate} ${endTime}`;

  const { pending, review, sheet } = useConfirmation(async contact => {
    if (daily) {
      await scheduleReport(report, contact, sendTime);
      setNotice(`Daily report scheduled for ${contact.email} at ${sendTime}.`);
      setSelected('');
      setDaily(false);
      refresh();
    } else {
      const result = await sendReport(report, contact);
      if (!result.sent) throw new Error('Delivery was not confirmed.');
      setNotice(`Report sent to ${contact.email}.`);
    }
  });

  return (
    <div className="em-form">
      <EmField label="Recipient" htmlFor="rb-recipient">
        <EmSelect id="rb-recipient" value={selected} aria-describedby={recipient ? 'rb-address' : undefined}
          onChange={e => { setSelected(e.target.value); setNotice(''); }}>
          <option value="">Choose a user or contact</option>
          {registry.recipients.map(r => (
            <option key={recipientKey(r)} value={recipientKey(r)}>{r.name} · {r.kind} · {r.email}</option>
          ))}
        </EmSelect>
        {recipient && <p className="rb-hint" id="rb-address">{recipient.email}</p>}
      </EmField>
      <label className="em-check-row">
        <input type="checkbox" className="em-check" checked={daily} onChange={e => {
          setDaily(e.target.checked);
          setSendTime(endTime || '');
          setNotice('');
        }} />
        <span className="em-check-label">Send daily</span>
      </label>
      {daily && (
        <EmField label="Delivery time" htmlFor="rb-time">
          <input id="rb-time" type="time" className="em-input" value={sendTime} min={endTime}
            required aria-invalid={invalidTime} aria-describedby={invalidTime ? 'rb-time-error' : undefined}
            onChange={e => setSendTime(e.target.value)} />
          {invalidTime && (
            <div className="rb-time-error" id="rb-time-error" role="alert">
              {wholeMinute ? `Choose ${endTime} or later so the report is complete.`
                : 'Choose a delivery time to the minute.'}
              {wholeMinute && !windowError(report.start, adjustedEnd) && (
                <button type="button" className="rpt-btn" onClick={() => setEnd(adjustedEnd)}>
                  Set end to {sendTime}
                </button>
              )}
            </div>
          )}
          {!windowError(report.start, report.end) && (
            <p className="rb-hint">Each report covers {period} · {registry.timezone}.</p>
          )}
        </EmField>
      )}
      <div className="rpt-actions">
        <button type="button" className="rpt-btn" disabled={disabled || !recipient || sheet.busy || invalidTime}
          onClick={e => { setNotice(''); review(e, recipient); }}>
          {daily ? 'Schedule daily' : 'Send now'}
        </button>
      </div>
      {pending && (
        <ConfirmSheet {...sheet} title={daily ? 'Schedule a daily report?' : 'Send this report?'}
          confirmLabel={daily ? 'Confirm schedule' : 'Confirm send'}>
          <span className="rb-review">
            This PDF contains <strong>{name}’s health information</strong>. Only share it with an authorized recipient.
            <span><strong>{pending.name} · {pending.email}</strong></span>
            {daily && <span>Daily at {sendTime} until you remove this schedule.</span>}
            <span>{period} · {registry.timezone}</span>
            <span>{labels.join(', ')}</span>
          </span>
        </ConfirmSheet>
      )}
    </div>
  );
}

function ScheduleList({ registry, patientId, onRemoved, refreshing }) {
  const { pending, review, sheet } = useConfirmation(async schedule => {
    await removeSchedule(patientId, schedule.id);
    onRemoved(schedule.id);
  });
  const labels = new Map(registry.sections.map(s => [s.key, s.label]));
  if (!registry.schedules.length) return null;
  return (
    <section className="rpt-card">
      <div className="rpt-card-head">
        <h2 id="rb-schedules" className="rpt-card-title">Daily reports</h2>
      </div>
      <ul className="rb-schedules" aria-labelledby="rb-schedules">
        {registry.schedules.map(schedule => (
          <li key={schedule.id} className="rb-body">
            <div>
              <strong>
                {schedule.send_time} · {schedule.recipient
                  ? `${schedule.recipient.name} · ${schedule.recipient.email}` : 'Recipient unavailable'}
              </strong>
              <p className="rb-hint">{rollingWindow(schedule.start_time, schedule.end_time, schedule.days_back)}</p>
              <p className="rb-hint">
                {schedule.sections.map(key => labels.get(key) || key).join(', ')} · {schedule.presentation}
              </p>
              <p className="rb-hint">
                {schedule.last_status ? `Last delivery: ${schedule.last_status}` : 'Not sent yet'}
                {schedule.last_date && ` · ${schedule.last_date}`}
              </p>
            </div>
            <button type="button" className="rpt-btn" disabled={refreshing} onClick={e => review(e, schedule)}
              aria-label={`Remove schedule at ${schedule.send_time} for ${schedule.recipient?.email || 'unavailable recipient'}`}>
              Remove
            </button>
          </li>
        ))}
      </ul>
      {pending && (
        <ConfirmSheet {...sheet} title="Remove daily report?" confirmLabel="Confirm removal" tone="destructive">
          <span className="rb-review">
            Stop the daily report at {pending.send_time} · {registry.timezone}?
            <span><strong>{pending.recipient?.email || 'Recipient unavailable'}</strong></span>
          </span>
        </ConfirmSheet>
      )}
    </section>
  );
}

function ReportForm({ patient, registry, refresh, refreshing, setNotice, children }) {
  const name = [patient.first_name, patient.last_name].filter(Boolean).join(' ');
  const overnightKeys = registry.sections.filter(s => s.overnight).map(s => s.key);
  const { state } = useLocation();
  const preset = state?.patientId === patient.id && state.start && state.end ? state : registry;
  const [start, setStart] = useState(preset.start);
  const [end, setEnd] = useState(preset.end);
  const [sections, setSections] = useState(overnightKeys);
  const [presentation, setPresentation] = useState('both');
  const numeric = registry.sections.some(s => s.numeric && sections.includes(s.key));

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const invalidWindow = windowError(start, end);
  const disabled = busy || !!invalidWindow || !sections.length;
  const report = { patient_id: patient.id, start, end, sections, presentation };

  const downloadController = useRef(null);
  useEffect(() => () => downloadController.current?.abort(), []);

  async function download() {
    downloadController.current = new AbortController();
    setBusy(true);
    setError('');
    try {
      await downloadReport(report, downloadController.current.signal);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  function resetOvernight() {
    setStart(preset.start);
    setEnd(preset.end);
    setSections(overnightKeys);
  }

  function toggleSection(key) {
    setSections(keys => keys.includes(key) ? keys.filter(k => k !== key) : [...keys, key]);
  }

  return (
    <>
      <header className="rb-profile">
        <div>
          <h1>Report builder</h1>
          <strong>{name}</strong> · <span>{registry.timezone}</span>
        </div>
        <button type="button" className="rpt-btn" onClick={resetOvernight}>Overnight preset</button>
      </header>
      <div className="rb-compose">
        <div className="rb-stack">
          <section className="rpt-card">
            <div className="rpt-card-head">
              <h2 className="rpt-card-title">Report window</h2>
              <span className="rpt-card-note">Up to 7 days</span>
            </div>
            <div className="rb-body rb-columns">
              <EmField label="Start" htmlFor="rb-start">
                <input id="rb-start" type="datetime-local" className="em-input" value={start}
                  onChange={e => setStart(e.target.value)} />
              </EmField>
              <EmField label="End" htmlFor="rb-end">
                <input id="rb-end" type="datetime-local" className="em-input" value={end}
                  onChange={e => setEnd(e.target.value)} />
              </EmField>
            </div>
            {invalidWindow && <div className="rpt-error" role="alert">{invalidWindow}</div>}
          </section>
          <section className="rpt-card">
            <div className="rpt-card-head">
              <h2 className="rpt-card-title">Report sections</h2>
            </div>
            <div className="rb-body rb-columns rb-sections">
              {[true, false].map(overnight => (
                <fieldset key={String(overnight)}>
                  <legend className="rpt-field-label">{overnight ? 'Overnight' : 'Other data'}</legend>
                  {registry.sections.filter(s => s.overnight === overnight).map(section => (
                    <label key={section.key} className="em-check-row">
                      <input type="checkbox" className="em-check" checked={sections.includes(section.key)}
                        onChange={() => toggleSection(section.key)} />
                      <span className="em-check-label">{section.label}</span>
                    </label>
                  ))}
                </fieldset>
              ))}
            </div>
            {!sections.length && <div className="rpt-error" role="alert">Choose at least one section.</div>}
            {numeric && (
              <div className="rb-body rb-format">
                <SegmentedControl label="Numeric data" options={PRESENTATIONS}
                  value={presentation} onChange={setPresentation} />
              </div>
            )}
          </section>
          {error && <div className="rpt-error" role="alert">{error}</div>}
          <div className="rpt-actions">
            <button type="button" className="rpt-btn primary" disabled={disabled} onClick={download}>
              {busy ? 'Preparing PDF…' : 'Download PDF'}
            </button>
          </div>
        </div>
        <div className="rb-stack">
          <section className="rpt-card">
            <div className="rpt-card-head">
              <h2 className="rpt-card-title">Email delivery</h2>
            </div>
            <div className="rb-body">
              {!registry.smtp_ready ? (
                <p className="rb-hint">
                  To send reports, configure SMTP in <Link to="/care/configuration/email">email settings</Link>.
                </p>
              ) : !registry.recipients.length ? (
                <p className="rb-hint">Add an email address to an active user with access to this profile, a provider for this profile, or an account business.</p>
              ) : (
                <fieldset disabled={refreshing} aria-busy={refreshing} aria-label="Email delivery">
                  <Delivery name={name} registry={registry} report={report}
                    disabled={disabled} refresh={refresh} setEnd={setEnd} setNotice={setNotice} />
                </fieldset>
              )}
            </div>
          </section>
          {children}
        </div>
      </div>
    </>
  );
}

function ProfileReport({ patient }) {
  const [registry, setRegistry] = useState(null);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    getReportOptions(patient.id, signal)
      .then(data => { if (!signal.aborted) setRegistry(data); })
      .catch(err => { if (!signal.aborted) setError(err.message); })
      .finally(() => { if (!signal.aborted) setRefreshing(false); });
    return () => controller.abort();
  }, [patient.id, attempt]);
  function refresh() {
    setRefreshing(true);
    setError('');
    setAttempt(n => n + 1);
  }
  const failure = error && (
    <div className="rpt-error" role="alert">
      {registry && 'Could not refresh daily reports. '}{error}{' '}
      <button type="button" className="rpt-btn" onClick={refresh}>Retry</button>
    </div>
  );
  if (!registry) return failure || <div className="rpt-empty" role="status">Loading report options…</div>;
  function onRemoved(id) {
    setNotice('Daily report removed.');
    setRegistry(data => ({ ...data, schedules: data.schedules.filter(s => s.id !== id) }));
  }
  return (
    <ReportForm patient={patient} registry={registry} refresh={refresh} refreshing={refreshing} setNotice={setNotice}>
      {notice && <p className="rb-hint" role="status">{notice}</p>}
      {failure}
      <ScheduleList registry={registry} patientId={patient.id} onRemoved={onRemoved} refreshing={refreshing} />
    </ReportForm>
  );
}

export default function AdminV2ReportBuilder() {
  const { user, hasReadAccess } = useAuth();
  const { selectedPatient } = useAdminPatient();
  return (
    <AdminV2Layout>
      <div className="rpt rb">
        {!user?.is_system_admin || !hasReadAccess ? (
          <div className="rpt-empty">Report builder requires a system administrator with read access.</div>
        ) : !selectedPatient ? (
          <div className="rpt-empty">Select a care profile to build a report.</div>
        ) : (
          <ProfileReport key={selectedPatient.id} patient={selectedPatient} />
        )}
      </div>
    </AdminV2Layout>
  );
}
