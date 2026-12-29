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
import { errorMessage } from '../contexts/AuthContext';

async function request(path, options) {
  const response = await apiFetch(`${config.apiUrl}/api/reports/builder${path}`, options);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(errorMessage(body, `Report request failed (${response.status}).`));
  }
  return response;
}

export async function getReportOptions(patientId, signal) {
  const response = await request(`?patient_id=${patientId}`, { signal });
  return response.json();
}

function post(path, payload, signal) {
  return request(path, {
    signal,
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export async function downloadReport(report, signal) {
  const response = await post('/pdf', report, signal);
  const blob = await response.blob();
  if (signal.aborted) return;
  const link = document.createElement('a');
  const url = URL.createObjectURL(blob);
  try {
    link.href = url;
    link.download = 'care-report.pdf';
    document.body.appendChild(link);
    link.click();
  } finally {
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }
}

export async function sendReport(report, { kind, id, email }) {
  const response = await post('/send', { ...report, recipient: { kind, id, email } });
  return response.json();
}

export async function scheduleReport(report, { kind, id, email }, sendTime) {
  const response = await post('/schedules', { ...report, recipient: { kind, id, email }, send_time: sendTime });
  return response.json();
}

export async function removeSchedule(patientId, scheduleId) {
  await request(`/schedules/${scheduleId}?patient_id=${patientId}`, { method: 'DELETE' });
}
