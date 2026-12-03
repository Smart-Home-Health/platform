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
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, act, fireEvent, within } from '@testing-library/react';

vi.mock('./AdminV2Layout', () => ({ default: ({ children }) => <div>{children}</div> }));
const { patientCtx } = vi.hoisted(() => ({
  patientCtx: {
    selectedPatient: { id: 5, first_name: 'Eli' },
    patients: [], selectPatient: () => {},
  },
}));
vi.mock('../../contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 1, permissions: ['nutrition.read', 'nutrition.create'] } }) }));
vi.mock('../../contexts/AdminPatientContext', () => ({ useAdminPatient: () => patientCtx }));
vi.mock('react-router-dom', () => ({ Link: ({ to, children }) => <a href={to}>{children}</a>, useSearchParams: () => [new URLSearchParams(), () => {}] }));
vi.mock('../../config', () => ({ default: { apiUrl: '' }, apiFetch: (...args) => fetch(...args) }));
vi.mock('../../services/scheduleManager', () => ({
  scheduleManagerService: { get: async () => ({ settings: {} }) },
}));

import AdminV2Schedule from './AdminV2Schedule';

const feed = (overrides = {}) => ({
  schedule_id: 3, name: 'Lunch', scheduled_time: '2026-11-23T15:30:00Z',
  default_item: 'Formula', default_amount: 525, default_amount_unit: 'ml',
  completed: false, completed_at: null, log_id: null, ...overrides,
});
const daily = (nutrition) => ({ medications: [], nutrition, care_tasks: [] });
const response = (body) => ({ ok: true, status: 200, json: async () => body });
const rowFor = (name) => screen.getByText(name, { selector: '.admin-v2-schedule-item-name' }).closest('.admin-v2-schedule-item');
const submitCompletion = async () => {
  fireEvent.change(screen.getByLabelText(/Completed At/), { target: { value: '2026-11-23T13:24' } });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /Mark Complete|Confirm .* Administration/ }));
  });
};

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal('alert', vi.fn());
  vi.spyOn(window, 'confirm').mockReturnValue(true);
});

describe('AdminV2Schedule completion refresh', () => {
  it('shows a covered occurrence on the nutrition timeline and reopens its coverage without deleting a log', async () => {
    const pending = feed();
    const covered = { ...pending, completed: true, status: 'covered', responsible_user_name: 'Natasha',
      calendar_coverage: { id: 11, title: 'School hours', can_reopen: true } };
    let item = covered;
    vi.stubGlobal('fetch', vi.fn(async (url, options) => {
      if (url.includes('/api/schedule/daily')) {
        expect(new URL(url, 'https://local.test').searchParams.get('category')).toBe('nutrition');
        return response(daily([item]));
      }
      if (url === '/api/patients/5/calendar/coverage/11/reopen' && options.method === 'POST') {
        item = pending;
        return response({});
      }
      throw new Error('Unexpected request');
    }));
    await act(async () => { render(<AdminV2Schedule category="nutrition" />); });
    const row = within(rowFor('Lunch'));
    expect(row.getByText('Calendar covered · Assigned to Natasha · School hours')).toBeVisible();
    expect(row.queryByRole('button', { name: 'Undo' })).toBeNull();
    expect(screen.queryByTitle('Complete all nutrition this hour')).toBeNull();
    expect(row.getByRole('button', { name: 'Record actual care' })).toBeEnabled();
    await act(async () => { fireEvent.click(row.getByRole('button', { name: 'Reopen' })); });
    expect(within(rowFor('Lunch')).queryByRole('button', { name: 'Reopen' })).toBeNull();
    expect(screen.getByTitle('Complete all nutrition this hour')).toBeEnabled();
  });

  it('refreshes covered rows in place while a caregiver is entering notes', async () => {
    vi.useFakeTimers();
    try {
      const pendingFeed = feed();
      const covered = { ...pendingFeed, completed: true, status: 'covered',
        calendar_coverage: { id: 6, can_reopen: true } };
      let finishPoll;
      vi.stubGlobal('fetch', vi.fn()
        .mockResolvedValueOnce(response(daily([pendingFeed])))
        .mockImplementationOnce(() => new Promise(resolve => { finishPoll = resolve; })));
      await act(async () => { render(<AdminV2Schedule />); });
      const initialScrolls = Element.prototype.scrollIntoView.mock.calls.length;
      const row = rowFor('Lunch');
      fireEvent.click(row);
      const notes = screen.getByLabelText(/Notes/);
      fireEvent.change(notes, { target: { value: 'Nurse called at noon' } });
      await act(async () => { vi.advanceTimersByTime(60000); });
      expect(fetch).toHaveBeenCalledTimes(2);
      expect(screen.queryByText('Loading schedule...')).toBeNull();
      expect(row).toBeInTheDocument();
      await act(async () => { finishPoll(response(daily([covered]))); });
      expect(screen.getByText('Calendar covered')).toBeInTheDocument();
      expect(screen.getByLabelText(/Notes/)).toBe(notes);
      expect(notes).toHaveValue('Nurse called at noon');
      expect(Element.prototype.scrollIntoView).toHaveBeenCalledTimes(initialScrolls);
    } finally { vi.useRealTimers(); }
  });

  it('discards delayed responses when switching patient or day and polls only today', async () => {
    vi.useFakeTimers();
    const original = patientCtx.selectedPatient;
    try {
      const requests = [];
      vi.stubGlobal('fetch', vi.fn((url, { signal }) => new Promise(resolve => {
        requests.push({ url, signal, finish: name => resolve(response(daily([feed({ name })]))) });
      })));
      let view;
      await act(async () => { view = render(<AdminV2Schedule />); });
      await act(async () => { requests[0].finish('First patient'); });
      await act(async () => { vi.advanceTimersByTime(60000); });
      patientCtx.selectedPatient = { id: 6, first_name: 'Robin' };
      await act(async () => { view.rerender(<AdminV2Schedule />); });
      expect(requests[1].signal.aborted).toBe(true);
      expect(requests[2].url).toContain('patient_id=6');
      await act(async () => { fireEvent.click(screen.getByTitle('Previous Day')); });
      expect(requests[2].signal.aborted).toBe(true);
      await act(async () => {
        requests[3].finish('Yesterday');
        requests[2].finish('Late today result');
        requests[1].finish('Late previous patient result');
      });
      expect(rowFor('Yesterday')).toBeInTheDocument();
      expect(screen.queryByText('Late today result')).toBeNull();
      expect(screen.queryByText('Late previous patient result')).toBeNull();
      await act(async () => { vi.advanceTimersByTime(60000); });
      expect(requests).toHaveLength(4);
    } finally {
      patientCtx.selectedPatient = original;
      vi.useRealTimers();
    }
  });

  it.each([
    ['UTC', '2026-11-23T15:30:00Z', '2026-11-23T18:24:00Z'],
    ['negative offset', '2026-11-23T10:30:00-05:00', '2026-11-23T13:24:00-05:00'],
    ['positive offset', '2026-11-23T18:30:00+03:00', '2026-11-23T21:24:00+03:00'],
    ['legacy naive UTC', '2026-11-23T15:30:00', '2026-11-23T18:24:00'],
  ])('shows the saved actual time and enables Undo immediately with %s timestamps', async (_label, scheduledTime, completedAt) => {
    const pending = feed({ scheduled_time: scheduledTime });
    const completed = { ...pending, completed: true, completed_at: completedAt, log_id: 'intake-91' };
    let current = daily([pending]);
    vi.stubGlobal('fetch', vi.fn(async (url, options) => {
      if (url.includes('/api/schedule/daily')) return response(current);
      if (url.endsWith('/api/schedule/complete/nutrition')) {
        expect(JSON.parse(options.body)).toMatchObject({
          schedule_id: 3, scheduled_time: scheduledTime, completed_at: '2026-11-23T18:24:00.000Z',
        });
        current = daily([completed]);
        return response({ success: true });
      }
      if (options?.method === 'DELETE') {
        current = daily([pending]);
        return response({ success: true });
      }
      return response([]);
    }));
    await act(async () => { render(<AdminV2Schedule />); });
    expect(within(rowFor('Lunch')).getByText('10:30')).toBeInTheDocument();
    expect(document.querySelector('[data-hour="10"]')).toContainElement(rowFor('Lunch'));

    fireEvent.click(rowFor('Lunch'));
    await submitCompletion();

    const completedRow = rowFor('Lunch');
    expect(completedRow).toHaveClass('completed');
    expect(document.querySelector('[data-hour="13"]')).toContainElement(completedRow);
    expect(within(completedRow).getByText('13:24')).toHaveAttribute('title', 'Given at 13:24 (scheduled 10:30)');
    expect(screen.getByText('1/1')).toBeInTheDocument();
    await act(async () => { fireEvent.click(within(completedRow).getByRole('button', { name: 'Undo' })); });
    expect(fetch).toHaveBeenCalledWith('/api/schedule/log/nutrition_intake/intake-91', {
      method: 'DELETE', credentials: 'include',
    });
    expect(rowFor('Lunch')).not.toHaveClass('completed');
    expect(document.querySelector('[data-hour="10"]')).toContainElement(rowFor('Lunch'));
    expect(within(rowFor('Lunch')).getByText('10:30')).toBeInTheDocument();
    expect(screen.getByText('0/1')).toBeInTheDocument();
  });

  it('places completed items in their actual hour and sorts them by the recorded minute', async () => {
    const done = (name, id, due, actual) => feed({
      name, schedule_id: id, scheduled_time: `2026-11-24T${due}:00-05:00`,
      completed: true, completed_at: actual, log_id: id,
    });
    const breakfast = done('Breakfast', 1, '05:00', '2026-11-24T07:23:00-05:00');
    const prn = { ...done('Mixed diaper', 2, '07:04', '2026-11-24T07:04:00-05:00'), is_prn: true, intake_type: 'output' };
    const med = done('Morning dose', 3, '08:30', '2026-11-24T07:40:00-05:00');
    const task = done('Reposition', 4, '06:00', '2026-11-24T07:15:00-05:00');
    const fallback = done('Water', 5, '09:30', 'invalid');
    const pending = feed({ name: 'Pending feed', scheduled_time: '2026-11-24T07:45:00-05:00' });
    const result = { medications: [med], nutrition: [breakfast, prn, pending, fallback], care_tasks: [task] };
    vi.stubGlobal('fetch', vi.fn(async () => response(result)));
    await act(async () => { render(<AdminV2Schedule />); });
    const hour = document.querySelector('[data-hour="7"]');
    expect(Array.from(hour.querySelectorAll('.nutrition .admin-v2-schedule-item-name'), el => el.textContent))
      .toEqual(['Pending feed', 'Mixed diaper', 'Breakfast']);
    expect(hour).toContainElement(rowFor('Morning dose'));
    expect(hour).toContainElement(rowFor('Reposition'));
    expect(document.querySelector('[data-hour="9"]')).toContainElement(rowFor('Water'));
    expect(within(rowFor('Water')).getByText('09:30')).toBeInTheDocument();
  });

  it('shows the completion date when an item on the selected schedule was completed after midnight', async () => {
    const late = feed({ scheduled_time: '2026-11-23T23:00:00-05:00', completed: true,
      completed_at: '2026-11-24T00:12:00-05:00' });
    vi.stubGlobal('fetch', vi.fn(async () => response(daily([late]))));
    await act(async () => { render(<AdminV2Schedule />); });
    expect(document.querySelector('[data-hour="0"]')).toContainElement(rowFor('Lunch'));
    expect(within(rowFor('Lunch')).getByText('Nov 24 00:12')).toBeInTheDocument();
  });

  it.each([false, true])('refreshes bulk results and preserves incomplete rows when partial failure is %s', async (partialFailure) => {
    const lunch = feed();
    const water = feed({ schedule_id: 4, name: 'Water', default_item: 'Water', default_amount: 100 });
    const completed = (item, logId) => ({ ...item, completed: true, completed_at: '2026-11-23T18:24:00Z', log_id: logId });
    let current = daily([lunch, water]);
    vi.stubGlobal('fetch', vi.fn(async (url) => {
      if (url.includes('/api/schedule/daily')) return response(current);
      if (url.endsWith('/api/schedule/complete/bulk')) {
        current = daily([completed(lunch, 91), partialFailure ? water : completed(water, 92)]);
        return response({ success: true, nutrition: [
          { schedule_id: 3, success: true },
          { schedule_id: 4, success: !partialFailure, ...(partialFailure && { error: 'Could not record water' }) },
        ] });
      }
      return response([]);
    }));
    await act(async () => { render(<AdminV2Schedule />); });
    fireEvent.click(screen.getByTitle('Complete all nutrition this hour'));
    await submitCompletion();

    expect(within(rowFor('Lunch')).getByText('13:24')).toBeInTheDocument();
    expect(within(rowFor('Lunch')).getByRole('button', { name: 'Undo' })).toBeInTheDocument();
    if (partialFailure) {
      expect(rowFor('Water')).not.toHaveClass('completed');
      expect(within(rowFor('Water')).queryByRole('button', { name: 'Undo' })).toBeNull();
      expect(screen.getByText('1/2')).toBeInTheDocument();
      expect(alert).toHaveBeenCalledWith(expect.stringMatching(/Some items could not be recorded/));
    } else {
      expect(within(rowFor('Water')).getByRole('button', { name: 'Undo' })).toBeInTheDocument();
      expect(screen.getByText('2/2')).toBeInTheDocument();
      expect(alert).not.toHaveBeenCalled();
    }
  });
});
