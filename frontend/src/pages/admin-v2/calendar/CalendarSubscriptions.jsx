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
import EntityModal, { EmField, EmSelect } from '../../../components/vc/EntityModal';
import ConfirmSheet from '../../../components/vc/ConfirmSheet';
import { getApiBaseUrl } from '../../../config';
import { issueCalendarSubscription, loadCalendarSubscriptions, revokeCalendarSubscription } from '../../../services/calendar';
import './calendar.css';

function feedServer(address) {
  try {
    const url = new URL(address);
    // The phone needs an independently reachable address. HA ingress URLs contain a session token.
    if (url.protocol !== 'https:' || url.username || url.password || url.search || url.hash
      || /\/api\/hassio_ingress(?:\/|$)/i.test(decodeURIComponent(url.pathname))) return '';
    return url.origin + url.pathname.replace(/\/+$/, '');
  } catch {
    return '';
  }
}

function CopyField({ id, label, value, onNotice }) {
  const input = useRef(null);
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      onNotice(`${label} copied.`);
    } catch {
      input.current?.focus();
      input.current?.select();
      onNotice(`Use your device’s Copy command to copy the selected ${label.toLowerCase()}.`);
    }
  }
  return <EmField label={label} htmlFor={id}>
    <div className="cal-credential">
      <input id={id} className="em-input" type="text" readOnly ref={input} value={value}
        autoComplete="off" spellCheck={false} onFocus={e => e.target.select()} />
      <button type="button" className="em-cancel" aria-label={`Copy ${label.toLowerCase()}`} onClick={copy}>Copy</button>
    </div>
  </EmField>;
}

function PhoneSetup() {
  return <div className="cal-phone-setup">
    <details>
      <summary>iPhone setup · Apple Calendar</summary>
      <ol>
        <li>Open <strong>Settings → Apps → Calendar → Calendar Accounts</strong>.</li>
        <li>Choose <strong>Add Account → Other → Add Subscribed Calendar</strong>.</li>
        <li>Paste the HTTPS calendar URL into <strong>Server</strong> and tap <strong>Next</strong>. Enter the calendar username and password when prompted. Leave <strong>Use SSL</strong> on and tap <strong>Save</strong>.</li>
      </ol>
    </details>
    <details>
      <summary>Android setup · Google Calendar</summary>
      <ol>
        <li>Install ICSx⁵ on the phone. <a href="https://icsx5.bitfire.at/download/" target="_blank" rel="noreferrer">Get ICSx⁵</a></li>
        <li>In ICSx⁵, tap <strong>+</strong> and paste the calendar URL. Enable authentication, enter the calendar username and password, and save.</li>
        <li>In Google Calendar, open the menu and select the synced calendar. ICSx⁵ handles sign-in and refreshes on the phone.</li>
      </ol>
      <p className="em-hint">Google Calendar on the web uses “From URL” for public feeds. This subscription appears in the phone app.</p>
    </details>
  </div>;
}

export default function CalendarSubscriptions(props) {
  return <SubscriptionScope key={`${props.patientId}/${props.currentUserId}/${props.subscriberId}`} {...props} />;
}

function patientLabel(patient) {
  return [patient.first_name, patient.last_name].filter(Boolean).join(' ') || `Care profile ${patient.id}`;
}

function SubscriptionScope({ patients, patientId, loadingPatients, currentUserId, subscriberId, onClose }) {
  const [choice, setChoice] = useState(patientId);
  const available = patients?.filter(patient => patient.is_active) ?? (patientId ? [{ id: patientId }] : []);
  const patient = available.find(item => item.id === Number(choice)) ?? (available.length === 1 ? available[0] : null);

  return <SubscriptionDialog key={patient?.id ?? 'choose'} patient={patient} patients={available}
    onSelectPatient={setChoice} loadingPatients={loadingPatients}
    currentUserId={currentUserId} subscriberId={subscriberId} onClose={onClose} />;
}

function SubscriptionDialog({ patient, patients, onSelectPatient, loadingPatients, currentUserId, subscriberId, onClose }) {
  const patientId = patient?.id;
  const [data, setData] = useState(null);
  const [reload, setReload] = useState(0);
  const [userId, setUserId] = useState(subscriberId ?? currentUserId);
  const [address, setAddress] = useState(() => feedServer(getApiBaseUrl()));
  const [issued, setIssued] = useState(null);
  const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const pending = useRef(false);

  useEffect(() => {
    if (!patientId) return;
    const controller = new AbortController();
    setError('');
    loadCalendarSubscriptions(patientId, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setData(result);
      if (subscriberId == null) {
        setUserId(result.users.find(user => user.id === currentUserId)?.id ?? result.users[0]?.id);
      }
    }).catch(err => {
      if (!controller.signal.aborted) setError(err.message);
    });
    return () => controller.abort();
  }, [patientId, currentUserId, subscriberId, reload]);

  const person = data?.users.find(user => user.id === userId);
  function selectPerson(value) {
    setIssued(null);
    setNotice('');
    setError('');
    setUserId(Number(value));
  }

  async function changePassword(action) {
    if (pending.current) return;
    const revoke = action === 'revoke';
    const server = feedServer(address);
    if (!revoke && !server) {
      setConfirm('');
      setError('Enter an HTTPS address for Health Hub or its reverse proxy that the phone can reach.');
      return;
    }
    pending.current = true;
    setBusy(true);
    setNotice('');
    setError('');
    try {
      if (revoke) {
        await revokeCalendarSubscription(patientId, person.id);
        setIssued(null);
        setNotice(`Calendar password revoked for ${person.name}.`);
      } else {
        const { path, username, password } = await issueCalendarSubscription(patientId, person.id);
        setIssued({ url: server + path, username, password });
      }
      setData(previous => ({ ...previous, users: previous.users.map(user =>
        user.id === person.id ? { ...user, subscribed: !revoke } : user) }));
      setConfirm('');
    } catch (err) {
      setError(err.message);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  if (confirm) {
    const revoke = confirm === 'revoke';
    return <ConfirmSheet open title={revoke ? 'Revoke calendar password?' : 'Replace calendar password?'}
      confirmLabel={revoke ? 'Revoke password' : 'Replace password'} busy={busy} error={error}
      onOpenChange={open => { if (!open && !busy) { setConfirm(''); setError(''); } }}
      onConfirm={() => changePassword(confirm)}>
      Calendars using the current password for <strong>{person.name}</strong> will stop receiving updates.
      {!revoke && ' Enter the new password on each subscribed phone to resume updates.'}
    </ConfirmSheet>;
  }

  return <EntityModal open title="iCal subscriptions" hideClose={busy} onOpenChange={open => { if (!open && !busy) onClose(); }}>
    <div className="em-form cal-subscriptions">
      {patients.length > 1 && <EmField label="Care profile" htmlFor="cal-patient">
        <EmSelect id="cal-patient" value={patientId ?? ''} disabled={busy} onChange={e => onSelectPatient(e.target.value)}>
          <option value="" disabled>Select a care profile</option>
          {patients.map(item => <option key={item.id} value={item.id}>{patientLabel(item)}</option>)}
        </EmSelect>
      </EmField>}
      {!patients.length && <p role="status">{loadingPatients ? 'Loading care profiles…' : 'No active care profiles are available.'}</p>}
      {error && <div className="em-error" role="alert">{error}
        {!data && <button type="button" className="em-cancel" onClick={() => setReload(n => n + 1)}>Retry</button>}
      </div>}
      {patientId && !data && !error && <p role="status">Loading subscriptions…</p>}
      {data && !person && <p>{subscriberId != null
        ? `This user’s subscription is unavailable for ${patientLabel(patient)}.`
        : 'No one with access to this care profile can subscribe yet.'}</p>}
      {person && <>
        {subscriberId == null && data.can_manage && <EmField label="Subscriber" htmlFor="cal-subscriber">
          <EmSelect id="cal-subscriber" value={userId} disabled={busy} onChange={e => selectPerson(e.target.value)}>
            {data.users.map(user => <option key={user.id} value={user.id}>{user.name}</option>)}
          </EmSelect>
        </EmField>}
        <p>This calendar shows appointments for <strong>{patientLabel(patient)}</strong> and the shifts and care assigned to <strong>{person.name}</strong>.
          {' '}One-time events appear in the 14 days before they start. A recurring series includes later repeats.</p>
        {issued ? <>
          <CopyField id="cal-feed-url" label="Calendar URL" value={issued.url} onNotice={setNotice} />
          <CopyField id="cal-feed-username" label="Calendar username" value={issued.username} onNotice={setNotice} />
          <CopyField id="cal-feed-password" label="Calendar password" value={issued.password} onNotice={setNotice} />
          <p className="em-hint">Save this calendar-only password before closing. It is shown once.</p>
        </> : <>
          <EmField label="Calendar server address" htmlFor="cal-feed-server"
            hint="Use the HTTPS address of Health Hub or its reverse proxy that the subscriber’s phone can reach.">
            <input id="cal-feed-server" className="em-input" type="url" placeholder="https://care.example.org"
              autoComplete="off" autoCapitalize="none" spellCheck={false} value={address}
              disabled={busy} onChange={e => { setAddress(e.target.value); setError(''); }} />
          </EmField>
          {person.subscribed && <p><strong>Calendar password active.</strong> Replace it if you need a new password.</p>}
        </>}
        <PhoneSetup />
        <p className="em-hint">Calendar updates stop if the caregiver loses access to this care profile. Downloaded events may remain on the phone.</p>
        {notice && <p className="em-success" role="status">{notice}</p>}
        <div className="em-footer">
          {issued ? <button type="button" className="em-submit" onClick={onClose}>Done</button>
            : person.subscribed ? <>
              <button type="button" className="em-cancel" onClick={() => { setError(''); setConfirm('revoke'); }}>Revoke password</button>
              <button type="button" className="em-submit" onClick={() => { setError(''); setConfirm('replace'); }}>Replace password</button>
            </> : <button type="button" className="em-submit" disabled={busy} onClick={() => changePassword('create')}>
              {busy ? 'Creating…' : 'Create calendar password'}
            </button>}
        </div>
      </>}
    </div>
  </EntityModal>;
}
