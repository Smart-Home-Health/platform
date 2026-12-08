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
import { useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import AdminV2Layout from '../AdminV2Layout';
import PatientGate from '../components/PatientGate';
import { useAdminPatient } from '../../../contexts/AdminPatientContext';
import { useAuth } from '../../../contexts/AuthContext';
import { ChevronLeftIcon, ChevronRightIcon, EditIcon, PlusIcon } from '../../../components/Icons';
import { loadCalendar, removeCalendarEntry, saveCalendarEntry } from '../../../services/calendar';
import CalendarEntryForm from './CalendarEntryForm';
import { ENTRY_KINDS, WEEKDAYS, addDays, dateInZone, firstDate, formatDay, groupWeek, weekStart } from './calendarDates';
import './calendar.css';

const fullDay = { weekday: 'long', month: 'long', day: 'numeric' };
const monthYear = { month: 'long', year: 'numeric' };

function AgendaRow({ occurrence, date, data, onEdit }) {
  const { entry, starts_at, ends_at } = occurrence;
  const { timezone, users, categories } = data;
  const user = users.find(person => person.id === entry.user_id);
  const needsCaregiver = !user && (entry.requires_assignee || entry.user_id != null);
  const caregiver = needsCaregiver ? 'Caregiver unavailable'
    : user?.name || (entry.kind === 'nursing' ? 'Nurse unassigned' : '');
  function time(instant) {
    const isOtherDay = dateInZone(instant, timezone) !== date;
    return new Date(instant).toLocaleString(undefined, {
      timeZone: timezone, hour: 'numeric', minute: '2-digit',
      ...(isOtherDay && { month: 'short', day: 'numeric' }),
    });
  }
  const care = entry.categories.map(key => {
    const label = categories.find(category => category.key === key)?.label || key;
    return !needsCaregiver && entry.auto_complete.includes(key) ? `${label} (auto-cover)` : label;
  });
  const repeat = entry.repeat === 'weekly' ? entry.weekdays.map(day => WEEKDAYS[day]).join(', ')
    : entry.repeat === 'daily' ? 'Daily' : '';
  return <li className={`cal-entry cal-${entry.kind}`}>
    <div className="cal-entry-time">
      <time dateTime={starts_at}>{time(starts_at)}</time>
      <time dateTime={ends_at}>to {time(ends_at)}</time>
    </div>
    <div className="cal-entry-info">
      <div className="cal-entry-kind">{ENTRY_KINDS[entry.kind]}</div>
      <h3>{entry.title}</h3>
      <p>{[caregiver, entry.location, repeat].filter(Boolean).join(' · ')}</p>
      {care.length > 0 && <p><b>Care</b> {care.join(', ')}</p>}
    </div>
    {onEdit && <button className="cal-icon" aria-label={`Edit ${entry.title}`} onClick={event => onEdit(entry, event.currentTarget)}>
      <EditIcon size={17} />
    </button>}
  </li>;
}

function CalendarWeek({ patientId }) {
  // The server chooses the initial week using the account's timezone.
  const [start, setStart] = useState(null);
  const [selection, setSelection] = useState(null);
  const [reload, setReload] = useState(0);
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [editor, setEditor] = useState(null);
  const editorTrigger = useRef(null);
  const [notice, setNotice] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setError('');
    setData(null);
    loadCalendar(patientId, start, start && addDays(start, 7), controller.signal)
      .then(result => { if (!controller.signal.aborted) setData(result); })
      .catch(err => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, [patientId, start, reload]);

  const today = data && dateInZone(new Date(), data.timezone);
  const days = useMemo(() => data ? groupWeek(data.occurrences, data.start, data.timezone) : [], [data]);
  const selected = days.find(day => day.date === (selection || today)) || days[0];
  function goToDate(date) {
    if (!date) return;
    const first = weekStart(date);
    setSelection(date);
    if (first !== data?.start) setStart(first);
  }

  async function save(payload) {
    await saveCalendarEntry(patientId, editor.id, payload);
    const timingChanged = editor.starts_at !== payload.starts_at || editor.repeat !== payload.repeat
      || String(editor.weekdays) !== String(payload.weekdays) || editor.repeat_until !== payload.repeat_until;
    if (!editor.id || timingChanged) {
      goToDate(firstDate(payload));
    }
    setEditor(null);
    setNotice('Calendar entry saved.');
    setReload(n => n + 1);
  }

  async function remove() {
    await removeCalendarEntry(patientId, editor.id);
    setEditor(null);
    setNotice('Calendar entry deleted.');
    setReload(n => n + 1);
  }

  function openEditor(entry, trigger) {
    editorTrigger.current = trigger;
    setNotice('');
    setEditor(entry);
  }
  function closeEditor() {
    setEditor(null);
    requestAnimationFrame(() => editorTrigger.current?.focus({ preventScroll: true }));
  }
  return <section className="admin-v2-page cal-page care-add-area" aria-label="Care calendar">
    <header className="cal-heading">
      <h1>Care calendar</h1>
      {data && <p>Times in {data.timezone}</p>}
    </header>
    {notice && <p className="em-success" role="status">{notice}</p>}
    {error && <div className="em-error cal-error" role="alert">{error}
      {start && <button className="em-cancel" onClick={() => { setSelection(null); setStart(null); }}>Current week</button>}
      <button className="em-cancel" onClick={() => setReload(n => n + 1)}>Retry</button>
    </div>}
    {!data && !error && <p role="status">Loading calendar…</p>}
    {data && <>
      <div className="cal-week">
        <div className="cal-week-head">
          <div className="cal-paging">
            <button className="cal-icon" aria-label="Previous week" onClick={() => goToDate(addDays(selected.date, -7))}>
              <ChevronLeftIcon size={18} /></button>
            <h2>{formatDay(selected.date, monthYear)}</h2>
            <button className="cal-icon" aria-label="Next week" onClick={() => goToDate(addDays(selected.date, 7))}>
              <ChevronRightIcon size={18} /></button>
          </div>
          <div className="cal-jump">
            <button className="cal-today" onClick={() => goToDate(today)}>Today</button>
            <input className="em-input" type="date" aria-label="Go to date" value={selected.date}
              onChange={e => goToDate(e.target.value)} />
          </div>
        </div>
        <div className="cal-days" role="group" aria-label="Days of the week">
          {days.map(({ date, entries }, index) => <button type="button" key={date}
            className="cal-day" aria-pressed={date === selected.date} aria-current={date === today ? 'date' : undefined}
            aria-label={`${formatDay(date, fullDay)}, ${entries.length} ${entries.length === 1 ? 'entry' : 'entries'}`}
            onClick={() => setSelection(date)}>
            <span>{WEEKDAYS[index]}</span><strong>{Number(date.slice(-2))}</strong>
            <span className="cal-day-count">{entries.length > 0 ? entries.length : '–'}</span>
          </button>)}
        </div>
      </div>
      <div className="cal-agenda">
        <h2>{formatDay(selected.date, fullDay)}</h2>
        {selected.entries.length ? <ul>
          {selected.entries.map(occurrence => <AgendaRow key={occurrence.entry.id + '/' + occurrence.starts_at}
            occurrence={occurrence} date={selected.date} data={data} onEdit={data.can_write ? openEditor : null} />)}
        </ul> : <p className="cal-empty">No calendar entries for this day.</p>}
      </div>
    </>}
    {data?.can_write && <button type="button" className="care-add-button" aria-label="Add calendar entry"
      title="Add calendar entry" aria-haspopup="dialog" onClick={event => openEditor({}, event.currentTarget)}>
      <PlusIcon size={26} />
    </button>}
    {editor && data?.can_write && <CalendarEntryForm entry={editor.id ? editor : null} date={selected.date}
      timezone={data.timezone} users={data.users} categories={data.categories} onClose={closeEditor}
      onSave={save} onDelete={remove} />}
  </section>;
}

export default function PatientCalendar() {
  const [params] = useSearchParams();
  const { selectedPatient, patients, selectPatient, loadingPatients } = useAdminPatient();
  const { hasReadAccess, user } = useAuth();
  const requested = params.get('patient');
  const patient = requested ? patients.find(p => String(p.id) === requested) : selectedPatient;
  const canRead = hasReadAccess && (user?.is_system_admin || user?.permissions?.includes('calendar.read'));
  useEffect(() => {
    if (canRead && requested && patient && selectedPatient?.id !== patient.id) selectPatient(patient);
  }, [canRead, requested, patient, selectedPatient, selectPatient]);
  return <AdminV2Layout>
    {canRead ? patient ? <CalendarWeek key={user.id + '/' + patient.id} patientId={patient.id} />
      : requested ? <p>{loadingPatients ? 'Loading care profile…' : 'Care profile unavailable.'}</p>
        : <PatientGate message="Whose care calendar would you like to see?" />
      : hasReadAccess && <p>Calendar access is required.</p>}
  </AdminV2Layout>;
}
