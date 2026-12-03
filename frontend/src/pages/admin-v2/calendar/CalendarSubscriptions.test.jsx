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
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import CalendarSubscriptions from './CalendarSubscriptions';

const self = { id: 2, name: 'John', subscribed: false };
const nurse = { id: 6, name: 'Natasha', subscribed: true };
const endpoint = '/api/patients/17/calendar/subscriptions';
const credentials = { path: '/api/calendar-feed/care.ics', username: 'calendar-example', password: 'generated-test-password' };
const json = value => ({ ok: true, json: async () => value });

function mount(manage = true) {
  fetch.mockResolvedValueOnce(json({ can_manage: manage, users: manage ? [self, nurse] : [self] }));
  return render(<CalendarSubscriptions patientId={17} currentUserId={self.id} onClose={vi.fn()} />);
}

describe('Calendar subscriptions', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn());
    vi.stubEnv('VITE_API_URL', '');
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it('issues one-time credentials and keeps both phone setup guides available after reopening', async () => {
    const host = 'https://care.example:8443/hub';
    vi.stubEnv('VITE_API_URL', host);
    const first = mount(false);
    expect(await screen.findByLabelText('Calendar server address')).toHaveValue(host);
    expect(screen.queryByRole('combobox')).toBeNull();
    fireEvent.click(screen.getByText('Android setup · Google Calendar'));
    expect(screen.getByRole('link', { name: 'Get ICSx⁵' })).toBeVisible();
    expect(screen.getByText(/From URL.*public feeds/)).toBeVisible();
    expect(screen.getByText('iPhone setup · Apple Calendar')).toBeVisible();

    fetch.mockResolvedValueOnce(json(credentials));
    fireEvent.click(screen.getByRole('button', { name: 'Create calendar password' }));
    expect(await screen.findByLabelText('Calendar URL')).toHaveValue(host + credentials.path);
    expect(screen.getByLabelText('Calendar username')).toHaveValue(credentials.username);
    expect(screen.getByLabelText('Calendar password')).toHaveValue(credentials.password);
    expect(fetch).toHaveBeenLastCalledWith(host + endpoint + '/2', expect.objectContaining({
      method: 'POST', cache: 'no-store', credentials: 'include',
    }));

    fireEvent.click(screen.getByRole('button', { name: 'Copy calendar password' }));
    expect(await screen.findByText(/Copy command/)).toBeVisible();
    const passwordField = screen.getByLabelText('Calendar password');
    expect(passwordField).toHaveFocus();
    expect(passwordField.selectionStart).toBe(0);
    expect(passwordField.selectionEnd).toBe(credentials.password.length);

    first.unmount();
    fetch.mockResolvedValueOnce(json({ can_manage: false, users: [{ ...self, subscribed: true }] }));
    render(<CalendarSubscriptions patientId={17} currentUserId={2} onClose={vi.fn()} />);
    expect(await screen.findByRole('button', { name: 'Replace password' })).toBeVisible();
    expect(screen.queryByLabelText('Calendar password')).toBeNull();
    fireEvent.click(screen.getByText('iPhone setup · Apple Calendar'));
    expect(screen.getByText(/Add Subscribed Calendar/)).toBeVisible();
    expect(screen.getByText('Use SSL')).toBeVisible();
    fireEvent.click(screen.getByText('Android setup · Google Calendar'));
    expect(screen.getByRole('link', { name: 'Get ICSx⁵' })).toBeVisible();
  });

  it('accepts HTTPS IP and port from a LAN or HA management session and discards credentials on subscriber change', async () => {
    vi.stubGlobal('__BASE_PATH__', '/api/hassio_ingress/example-session');
    mount();
    expect(await screen.findByLabelText('Calendar server address')).toHaveValue('');
    const server = screen.getByLabelText('Calendar server address');
    for (const invalid of ['http://192.168.1.7:8000', 'https://care.test' + window.__BASE_PATH__, 'https://user:pass@care.test']) {
      fireEvent.change(server, { target: { value: invalid } });
      fireEvent.click(screen.getByRole('button', { name: 'Create calendar password' }));
      expect(await screen.findByRole('alert')).toHaveTextContent('Enter an HTTPS address');
    }
    expect(fetch).toHaveBeenCalledTimes(1);
    fireEvent.change(server, { target: { value: 'https://192.168.1.7:8443/' } });
    fireEvent.change(screen.getByLabelText('Subscriber'), { target: { value: '6' } });
    fireEvent.click(screen.getByRole('button', { name: 'Replace password' }));
    expect(screen.getByRole('dialog', { name: 'Replace calendar password?' })).toHaveTextContent('Natasha');
    expect(fetch).toHaveBeenCalledTimes(1);
    fetch.mockResolvedValueOnce(json(credentials));
    fireEvent.click(screen.getByRole('button', { name: 'Replace password' }));
    expect(await screen.findByLabelText('Calendar URL')).toHaveValue('https://192.168.1.7:8443' + credentials.path);
    expect(fetch).toHaveBeenLastCalledWith(window.location.origin + window.__BASE_PATH__ + endpoint + '/6',
      expect.objectContaining({ method: 'POST' }));
    fireEvent.change(screen.getByLabelText('Subscriber'), { target: { value: '2' } });
    expect(screen.queryByLabelText('Calendar password')).toBeNull();
    expect(screen.queryByLabelText('Calendar username')).toBeNull();
  });

  it('discards issued credentials when the patient changes', async () => {
    vi.stubEnv('VITE_API_URL', 'https://care.example');
    const view = mount(false);
    fetch.mockResolvedValueOnce(json(credentials));
    fireEvent.click(await screen.findByRole('button', { name: 'Create calendar password' }));
    expect(await screen.findByLabelText('Calendar password')).toHaveValue(credentials.password);
    fetch.mockResolvedValueOnce(json({ can_manage: false, users: [self] }));
    view.rerender(<CalendarSubscriptions patientId={18} currentUserId={2} onClose={vi.fn()} />);
    expect(screen.queryByLabelText('Calendar password')).toBeNull();
    expect(await screen.findByRole('button', { name: 'Create calendar password' })).toBeVisible();
  });

  it('requires confirmation before a manager revokes a specific subscriber', async () => {
    mount();
    fireEvent.change(await screen.findByLabelText('Subscriber'), { target: { value: '6' } });
    fireEvent.click(screen.getByRole('button', { name: 'Revoke password' }));
    expect(screen.getByRole('dialog', { name: 'Revoke calendar password?' })).toHaveTextContent('Natasha');
    expect(fetch).toHaveBeenCalledTimes(1);
    fetch.mockResolvedValueOnce({ ok: true, status: 204 });
    fireEvent.click(screen.getByRole('button', { name: 'Revoke password' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Calendar password revoked for Natasha.');
    expect(fetch).toHaveBeenLastCalledWith(window.location.origin + endpoint + '/6', expect.objectContaining({ method: 'DELETE' }));
    expect(screen.getByRole('button', { name: 'Create calendar password' })).toBeVisible();
  });

  it('keeps the Directory subscriber fixed across care profiles and clears the previous credentials', async () => {
    vi.stubEnv('VITE_API_URL', 'https://care.example');
    const patients = [
      { id: 17, first_name: 'Alex', is_active: true },
      { id: 18, first_name: 'Chris', is_active: true },
      { id: 19, first_name: 'Inactive', is_active: false },
    ];
    render(<CalendarSubscriptions patients={patients} currentUserId={self.id} subscriberId={nurse.id} onClose={vi.fn()} />);
    expect(fetch).not.toHaveBeenCalled();
    expect(screen.queryByRole('option', { name: 'Inactive' })).toBeNull();
    fetch.mockResolvedValueOnce(json({ can_manage: true, users: [self, { ...nurse, subscribed: false }] }));
    fireEvent.change(screen.getByLabelText('Care profile'), { target: { value: '17' } });
    expect(await screen.findByText(nurse.name)).toBeVisible();
    expect(screen.queryByLabelText('Subscriber')).toBeNull();
    fetch.mockResolvedValueOnce(json(credentials));
    fireEvent.click(screen.getByRole('button', { name: 'Create calendar password' }));
    expect(await screen.findByLabelText('Calendar password')).toHaveValue(credentials.password);
    expect(fetch).toHaveBeenLastCalledWith('https://care.example' + endpoint + '/6', expect.objectContaining({ method: 'POST' }));

    fetch.mockResolvedValueOnce(json({ can_manage: true, users: [self] }));
    fireEvent.change(screen.getByLabelText('Care profile'), { target: { value: '18' } });
    expect(screen.queryByLabelText('Calendar password')).toBeNull();
    expect(await screen.findByText('This user’s subscription is unavailable for Chris.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Create calendar password' })).toBeNull();
  });
});
