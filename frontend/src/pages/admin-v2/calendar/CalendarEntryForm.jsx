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
import { useRef, useState } from 'react';
import EntityModal, { EmField, EmSelect, EmRow } from '../../../components/vc/EntityModal';
import ConfirmSheet from '../../../components/vc/ConfirmSheet';
import { ENTRY_KINDS, WEEKDAYS, firstDate, weekday } from './calendarDates';

function initialForm(entry, date, timezone) {
  if (entry) {
    return {
      ...entry, location: entry.location || '', user_id: entry.user_id ?? '',
      starts_at: entry.starts_at, ends_at: entry.ends_at,
      repeat_until: entry.repeat_until || '',
    };
  }
  return {
    kind: 'appointment', title: '', location: '', starts_at: date + 'T09:00', ends_at: date + 'T10:00',
    timezone, repeat: 'none', weekdays: [], repeat_until: '', user_id: '', categories: [], auto_complete: [],
  };
}

function toggle(list, item) {
  return list.includes(item) ? list.filter(value => value !== item) : [...list, item];
}

function validationMessage(form) {
  if (!form.title.trim()) return 'Enter a title.';
  const duration = Date.parse(form.ends_at + 'Z') - Date.parse(form.starts_at + 'Z');
  if (duration <= 0) return 'Choose an end after the start.';
  if (form.repeat !== 'none' && duration > 86400000) return 'A recurring entry can last up to 24 hours.';
  if (form.kind === 'responsibility' && !form.categories.length) return 'Choose a care category for this assignment.';
  if (form.repeat === 'weekly' && !form.weekdays.length) return 'Choose at least one weekday.';
  if (form.repeat !== 'none' && form.repeat_until && form.repeat_until < firstDate(form)) {
    return 'Choose a repeat end date on or after the first occurrence.';
  }
  return '';
}

export default function CalendarEntryForm({ entry, date, timezone, users, categories, onSave, onDelete, onClose }) {
  const [form, setForm] = useState(() => initialForm(entry, date, timezone));
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const isSeries = entry && entry.repeat !== 'none';
  const set = (key, value) => setForm(previous => ({ ...previous, [key]: value }));

  function changeStart(value) {
    const duration = Date.parse(form.ends_at + 'Z') - Date.parse(form.starts_at + 'Z');
    const nextEnd = Date.parse(value + 'Z') + duration;
    setForm(previous => ({
      ...previous, starts_at: value,
      ends_at: Number.isFinite(nextEnd) && duration > 0
        ? new Date(nextEnd).toISOString().slice(0, 16) : previous.ends_at,
    }));
  }

  function changeRepeat(value) {
    setForm(previous => ({
      ...previous, repeat: value,
      weekdays: value === 'weekly' && !previous.weekdays.length && previous.starts_at
        ? [weekday(previous.starts_at.slice(0, 10))] : previous.weekdays,
    }));
  }

  function toggleCategory(key) {
    setForm(previous => ({
      ...previous,
      categories: toggle(previous.categories, key),
      auto_complete: previous.auto_complete.filter(item => item !== key),
    }));
  }

  async function mutate(action) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError('');
    try {
      await action();
    } catch (err) {
      setError(err.message);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  function submit(event) {
    event.preventDefault();
    const message = validationMessage(form);
    if (message) { setError(message); return; }
    const { kind, starts_at, ends_at, timezone: zone, repeat, categories: assigned, auto_complete } = form;
    const payload = {
      kind, starts_at, ends_at, timezone: zone, repeat, categories: assigned, auto_complete,
      title: form.title.trim(), location: form.location.trim(), user_id: form.user_id ? Number(form.user_id) : null,
      weekdays: repeat === 'weekly' ? [...form.weekdays].sort() : [],
      repeat_until: repeat === 'none' ? null : form.repeat_until || null,
    };
    mutate(() => onSave(payload));
  }

  if (confirmDelete) return <ConfirmSheet open title={isSeries ? 'Delete recurring entry?' : 'Delete calendar entry?'}
    confirmLabel={isSeries ? 'Delete series' : 'Delete entry'} tone="destructive" error={error} busy={busy}
    onOpenChange={open => { if (!open && !busy) { setConfirmDelete(false); setError(''); } }}
    onConfirm={() => mutate(onDelete)}>
    {isSeries ? <>Remove every occurrence of <strong>{entry.title}</strong> from the calendar?</>
      : <>Remove <strong>{entry.title}</strong> from the calendar?</>}
  </ConfirmSheet>;

  const assignedUserMissing = form.user_id && !users.some(user => String(user.id) === String(form.user_id));
  const missingCategories = form.categories.filter(key => !categories.some(item => item.key === key));
  const options = [...categories, ...missingCategories.map(key => ({ key, label: `Unavailable category (${key})` }))];
  return <EntityModal open wide title={entry ? (isSeries ? 'Edit recurring entry' : 'Edit calendar entry') : 'New calendar entry'}
    hideClose={busy} onOpenChange={open => { if (!open && !busy) onClose(); }}>
    <form className="em-form cal-form" onSubmit={submit}>
      {isSeries && <p className="em-hint">Changes apply to the whole series.</p>}
      <EmField label="Entry type" htmlFor="cal-kind">
        <EmSelect id="cal-kind" value={form.kind} onChange={e => set('kind', e.target.value)}>
          {Object.entries(ENTRY_KINDS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </EmSelect>
      </EmField>
      <EmField label="Title" htmlFor="cal-title">
        <input id="cal-title" className="em-input" required maxLength={160} value={form.title}
          placeholder={{ appointment: 'e.g. Pulmonology visit', nursing: 'e.g. Overnight nursing', responsibility: 'e.g. Morning medications' }[form.kind]}
          onChange={e => set('title', e.target.value)} />
      </EmField>
      <EmRow>
        <EmField label="Starts" htmlFor="cal-start">
          <input id="cal-start" className="em-input" type="datetime-local" step="any" required value={form.starts_at}
            onChange={e => changeStart(e.target.value)} />
        </EmField>
        <EmField label="Ends" htmlFor="cal-end">
          <input id="cal-end" className="em-input" type="datetime-local" step="any" required value={form.ends_at}
            onChange={e => set('ends_at', e.target.value)} />
        </EmField>
      </EmRow>
      <p className="em-hint">Times in {form.timezone}.</p>
      <EmRow>
        <EmField label="Repeats" htmlFor="cal-repeat">
          <EmSelect id="cal-repeat" value={form.repeat} onChange={e => changeRepeat(e.target.value)}>
            <option value="none">Does not repeat</option>
            <option value="daily">Daily</option>
            <option value="weekly">Weekly</option>
          </EmSelect>
        </EmField>
        {form.repeat !== 'none' && <EmField label="Repeat through" optional htmlFor="cal-until">
          <input id="cal-until" type="date" className="em-input" min={form.starts_at.slice(0, 10)}
            value={form.repeat_until} onChange={e => set('repeat_until', e.target.value)} />
        </EmField>}
      </EmRow>
      {form.repeat === 'weekly' && <fieldset className="cal-fieldset">
        <legend className="em-label">Repeat on</legend>
        <div className="cal-weekdays">{WEEKDAYS.map((label, i) => <button type="button" key={i}
          aria-pressed={form.weekdays.includes(i)} onClick={() => set('weekdays', toggle(form.weekdays, i))}>{label}</button>)}</div>
      </fieldset>}
      <EmRow>
        <EmField label={form.kind === 'nursing' ? 'Nurse' : 'Responsible user'} htmlFor="cal-user">
          <EmSelect id="cal-user" required={form.kind === 'responsibility'} value={form.user_id}
            onChange={e => set('user_id', e.target.value)}>
            <option value="">{form.kind === 'responsibility' ? 'Choose a user' : 'Unassigned'}</option>
            {assignedUserMissing && <option value={form.user_id}>Previous user (#{form.user_id})</option>}
            {users.map(user => <option key={user.id} value={user.id}>{user.name}</option>)}
          </EmSelect>
        </EmField>
        <EmField label="Location" optional htmlFor="cal-location">
          <input id="cal-location" className="em-input" maxLength={240} value={form.location}
            placeholder="Home, clinic, school…" onChange={e => set('location', e.target.value)} />
        </EmField>
      </EmRow>
      <fieldset className="cal-fieldset">
        <legend className="em-label">Care categories</legend>
        <div className="em-check-grid">{options.map(({ key, label }) => <label key={key} className="em-check-row">
          <input className="em-check" type="checkbox" checked={form.categories.includes(key)} onChange={() => toggleCategory(key)} />
          <span className="em-check-label">{label}</span>
        </label>)}</div>
      </fieldset>
      {form.categories.some(key => key !== 'medications') && <fieldset className="cal-fieldset">
        <legend className="em-label">Automatic coverage</legend>
        <p className="em-hint">Mark scheduled items as covered when they come due during this entry.
          {" "}Actual intake and care can still be logged separately.</p>
        <div className="em-check-grid">{categories.filter(({ key }) => key !== 'medications' && form.categories.includes(key))
          .map(({ key, label }) => <label key={key} className="em-check-row">
            <input className="em-check" type="checkbox" checked={form.auto_complete.includes(key)}
              onChange={() => set('auto_complete', toggle(form.auto_complete, key))} />
            <span className="em-check-label">{label}</span>
          </label>)}</div>
      </fieldset>}
      {error && <p className="em-error" role="alert">{error}</p>}
      <div className="em-footer">
        {entry && <button type="button" className="em-cancel start" disabled={busy}
          onClick={() => { setError(''); setConfirmDelete(true); }}>Delete</button>}
        <button type="button" className="em-cancel" disabled={busy} onClick={onClose}>Cancel</button>
        <button type="submit" className="em-submit" disabled={busy}>{busy ? 'Saving…' : isSeries ? 'Save series' : 'Save entry'}</button>
      </div>
    </form>
  </EntityModal>;
}
