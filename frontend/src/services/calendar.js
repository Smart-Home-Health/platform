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
import config, { apiFetch } from '../config';

const base = patientId => `${config.apiUrl}/api/patients/${patientId}/calendar`;

async function request(url, options) {
  const response = await apiFetch(url, options);
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    const message = Array.isArray(detail) ? detail.map(item => item.msg).join('. ') : detail;
    throw new Error(message || `Calendar request failed (${response.status}).`);
  }
  return response.status === 204 ? null : response.json();
}

export function loadCalendar(patientId, start, end, signal) {
  const query = start ? '?' + new URLSearchParams({ start, end }) : '';
  return request(base(patientId) + query, { signal });
}

export function saveCalendarEntry(patientId, entryId, payload) {
  const url = base(patientId) + (entryId ? '/' + entryId : '');
  return request(url, {
    method: entryId ? 'PUT' : 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export function removeCalendarEntry(patientId, entryId) {
  return request(base(patientId) + '/' + entryId, { method: 'DELETE' });
}

const subscriptions = patientId => base(patientId) + '/subscriptions';

export function loadCalendarSubscriptions(patientId, signal) {
  return request(subscriptions(patientId), { signal, cache: 'no-store' });
}

export function issueCalendarSubscription(patientId, userId) {
  return request(subscriptions(patientId) + '/' + userId, { method: 'POST', cache: 'no-store' });
}

export function revokeCalendarSubscription(patientId, userId) {
  return request(subscriptions(patientId) + '/' + userId, { method: 'DELETE' });
}
