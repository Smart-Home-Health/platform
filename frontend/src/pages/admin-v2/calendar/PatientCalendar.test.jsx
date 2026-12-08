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
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import PatientCalendar from './PatientCalendar';
import { loadCalendar, removeCalendarEntry, saveCalendarEntry } from '../../../services/calendar';
import { groupWeek } from './calendarDates';

const context = vi.hoisted(() => ({
  patient: { id: 17 }, user: { id: 2, permissions: ['calendar.read'] }, read: true,
  selectPatient: vi.fn(),
}));
vi.mock('../../../contexts/AdminPatientContext', () => ({
  useAdminPatient: () => ({ selectedPatient: context.patient, selectPatient: context.selectPatient, patients: [context.patient] }),
}));
vi.mock('../../../contexts/AuthContext', () => ({ useAuth: () => ({ user: context.user, hasReadAccess: context.read }) }));
vi.mock('../AdminV2Layout', () => ({ default: ({ children }) => children }));
vi.mock('../../../services/calendar', () => ({
  loadCalendar: vi.fn(), saveCalendarEntry: vi.fn(), removeCalendarEntry: vi.fn(),
}));

const entry = {
  id: 3, kind: 'nursing', title: 'Home nursing', location: 'Home', starts_at: '2026-11-30T22:00:00',
  ends_at: '2026-12-01T06:00:00', timezone: 'America/New_York', repeat: 'weekly', weekdays: [0],
  repeat_until: null, user_id: 6, categories: ['nutrition'], auto_complete: ['nutrition'],
};
const sample = {
  start: '2026-11-30', end: '2026-12-07', timezone: entry.timezone, can_write: true,
  users: [{ id: 6, name: 'Natasha' }],
  categories: [{ key: 'nutrition', label: 'Nutrition' }, { key: 'medications', label: 'Medications' }, { key: 'care_task:9', label: 'Morning care' }],
  occurrences: [{ entry, starts_at: '2026-12-01T03:00:00Z', ends_at: '2026-12-01T11:00:00Z' }],
};
function mount(path = '/care/calendar') {
  return render(<MemoryRouter initialEntries={[path]}><PatientCalendar /></MemoryRouter>);
}

describe('Care calendar', () => {
  beforeEach(() => {
    context.read = true;
    context.user.permissions = ['calendar.read'];
    loadCalendar.mockResolvedValue(sample);
    saveCalendarEntry.mockResolvedValue({});
    removeCalendarEntry.mockResolvedValue(null);
  });

  it('saves recurring responsibility in the calendar zone and only auto-covers eligible categories', async () => {
    mount();
    fireEvent.click(await screen.findByRole('button', { name: 'Add calendar entry' }));
    fireEvent.change(screen.getByLabelText('Entry type'), { target: { value: 'responsibility' } });
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'School care' } });
    fireEvent.change(screen.getByLabelText('Starts'), { target: { value: '2026-12-02T07:00' } });
    fireEvent.change(screen.getByLabelText('Ends'), { target: { value: '2026-12-02T13:00' } });
    fireEvent.change(screen.getByLabelText('Repeats'), { target: { value: 'weekly' } });
    fireEvent.click(screen.getByRole('button', { name: 'Fri' }));
    fireEvent.change(screen.getByLabelText('Responsible user'), { target: { value: '6' } });
    const categories = within(screen.getByRole('group', { name: 'Care categories' }));
    fireEvent.click(categories.getByLabelText('Nutrition'));
    fireEvent.click(categories.getByLabelText('Medications'));
    fireEvent.click(categories.getByLabelText('Morning care'));
    const coverage = within(screen.getByRole('group', { name: 'Automatic coverage' }));
    expect(coverage.queryByLabelText('Medications')).toBeNull();
    fireEvent.click(coverage.getByLabelText('Nutrition'));
    fireEvent.click(coverage.getByLabelText('Morning care'));
    fireEvent.click(categories.getByLabelText('Morning care'));
    fireEvent.click(screen.getByRole('button', { name: 'Save entry' }));
    expect(saveCalendarEntry).toHaveBeenCalledWith(17, undefined, expect.objectContaining({
      title: 'School care', kind: 'responsibility', repeat: 'weekly', weekdays: [2, 4],
      starts_at: '2026-12-02T07:00', ends_at: '2026-12-02T13:00', timezone: 'America/New_York',
      user_id: 6, categories: ['nutrition', 'medications'], auto_complete: ['nutrition'],
    }));
    expect(await screen.findByText('Calendar entry saved.')).toBeVisible();
  });

  it('edits the series from the second day of an overnight shift and confirms deletion', async () => {
    mount();
    fireEvent.click(await screen.findByRole('button', { name: 'Tuesday, December 1, 1 entry' }));
    expect(screen.getByText('Natasha · Home · Mon')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Edit Home nursing' }));
    expect(screen.getByLabelText('Starts').value).toMatch(/^2026-11-30T22:00/);
    expect(screen.getByLabelText('Nurse')).toHaveValue('6');
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(screen.getByText('Delete recurring entry?')).toBeVisible();
    expect(removeCalendarEntry).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Delete series' }));
    expect(await screen.findByText('Calendar entry deleted.')).toBeVisible();
    expect(removeCalendarEntry).toHaveBeenCalledWith(17, 3);
  });

  it.each([null, 6])('marks a missing or revoked caregiver unavailable and hides auto-cover (%s)', async userId => {
    const shift = { ...entry, user_id: userId, requires_assignee: true };
    loadCalendar.mockResolvedValue({ ...sample, users: [], occurrences: [{ ...sample.occurrences[0], entry: shift }] });
    mount();
    fireEvent.click(await screen.findByRole('button', { name: 'Tuesday, December 1, 1 entry' }));
    expect(screen.getByText(/Caregiver unavailable/)).toBeVisible();
    expect(screen.queryByText(/auto-cover/)).toBeNull();
  });

  it('displays entries to a viewer without offering changes', async () => {
    loadCalendar.mockResolvedValue({ ...sample, can_write: false });
    mount();
    fireEvent.click(await screen.findByRole('button', { name: 'Tuesday, December 1, 1 entry' }));
    expect(screen.getByText('Home nursing')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Add calendar entry' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Edit Home nursing' })).toBeNull();
    loadCalendar.mockResolvedValue({ ...sample, start: '2026-12-07', end: '2026-12-14', occurrences: [] });
    fireEvent.click(screen.getByRole('button', { name: 'Next week' }));
    expect(await screen.findByRole('button', { name: 'Tuesday, December 8, 0 entries' })).toBeVisible();
    expect(loadCalendar).toHaveBeenLastCalledWith(17, '2026-12-07', '2026-12-14', expect.anything());
  });

  it('opens the floating add button on the selected calendar day and returns focus when dismissed', async () => {
    mount();
    fireEvent.click(await screen.findByRole('button', { name: 'Tuesday, December 1, 1 entry' }));
    const add = screen.getByRole('button', { name: 'Add calendar entry' });
    expect(add).toHaveAttribute('aria-haspopup', 'dialog');
    expect(add.textContent).toBe('');
    expect(screen.queryByRole('button', { name: 'iCal subscriptions' })).toBeNull();
    fireEvent.click(add);
    const dialog = screen.getByRole('dialog', { name: 'New calendar entry' });
    expect(within(dialog).getByLabelText('Starts')).toHaveValue('2026-12-01T09:00');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(add).toHaveFocus());
  });

  it('does not read a calendar when the profile is restricted or a patient link is unavailable', () => {
    context.read = false;
    const first = mount();
    expect(loadCalendar).not.toHaveBeenCalled();
    first.unmount();
    context.read = true;
    mount('/care/calendar?patient=42');
    expect(screen.getByText('Care profile unavailable.')).toBeVisible();
    expect(loadCalendar).not.toHaveBeenCalled();
  });

  it('keeps fall-back shifts on local dates and excludes an exact midnight end', () => {
    const overnight = { starts_at: '2026-11-01T03:00:00Z', ends_at: '2026-11-02T05:00:00Z' };
    const days = groupWeek([overnight], '2026-10-26', 'America/New_York');
    expect(days.filter(day => day.entries.length).map(day => day.date)).toEqual(['2026-10-31', '2026-11-01']);
    expect(groupWeek([overnight], '2026-11-02', 'America/New_York')[0].entries).toEqual([]);
  });
});
