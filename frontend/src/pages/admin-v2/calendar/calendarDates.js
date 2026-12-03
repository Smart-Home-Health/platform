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
export const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
export const ENTRY_KINDS = {
  appointment: 'Appointment',
  nursing: 'Nursing shift',
  responsibility: 'Care assignment',
};

// Calendar navigation uses civil dates. UTC arithmetic prevents a browser in a
// different zone, or a daylight-saving transition, from changing the day.
export function addDays(day, count) {
  const date = new Date(day + 'T00:00:00Z');
  date.setUTCDate(date.getUTCDate() + count);
  return date.toISOString().slice(0, 10);
}

export function weekday(day) {
  return (new Date(day + 'T00:00:00Z').getUTCDay() + 6) % 7;
}

export function weekStart(day) {
  return addDays(day, -weekday(day));
}

export function formatDay(day, options) {
  return new Date(day + 'T00:00:00Z').toLocaleDateString(undefined, { ...options, timeZone: 'UTC' });
}

export function dateInZone(instant, timeZone) {
  const parts = new Intl.DateTimeFormat('en', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit' })
    .formatToParts(new Date(instant));
  const { year, month, day } = Object.fromEntries(parts.map(part => [part.type, part.value]));
  return [year.padStart(4, '0'), month, day].join('-');
}

export function groupWeek(occurrences, first, timeZone) {
  const days = Array.from({ length: 7 }, (_, index) => ({ date: addDays(first, index), entries: [] }));
  for (const occurrence of occurrences) {
    const from = dateInZone(occurrence.starts_at, timeZone);
    // End is exclusive. A shift ending at midnight belongs to the prior day.
    const through = dateInZone(Date.parse(occurrence.ends_at) - 1, timeZone);
    for (const day of days) {
      if (day.date >= from && day.date <= through) day.entries.push(occurrence);
    }
  }
  return days;
}

export function firstDate(entry) {
  const start = entry.starts_at.slice(0, 10);
  if (entry.repeat !== 'weekly') return start;
  const offset = Math.min(...entry.weekdays.map(day => (day - weekday(start) + 7) % 7));
  return addDays(start, offset);
}
