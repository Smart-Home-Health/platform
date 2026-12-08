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
import { render, screen, fireEvent, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AdminV2Dashboard from './AdminV2Dashboard';

vi.mock('./AdminV2Layout', () => ({ default: ({ children }) => <main>{children}</main> }));
const { auth, refreshPatients } = vi.hoisted(() => ({
  auth: { hasReadAccess: true, user: { permissions: [] } },
  refreshPatients: vi.fn(),
}));
vi.mock('../../contexts/AuthContext', () => ({ useAuth: () => auth }));
vi.mock('../../contexts/AdminPatientContext', () => ({ useAdminPatient: () => ({ refreshPatients }) }));

beforeEach(() => {
  auth.hasReadAccess = true;
  auth.user.permissions = [];
  refreshPatients.mockClear();
  vi.stubGlobal('WebSocket', class { close() {} });
  const profiles = [];
  vi.stubGlobal('fetch', vi.fn(async (url, options) => {
    const pathname = new URL(url, 'http://localhost').pathname;
    let result = [];
    if (pathname === '/api/dashboard/summary') result = { patients: profiles.slice() };
    if (pathname === '/api/patients' && options?.method === 'POST') {
      const { first_name, last_name } = JSON.parse(options.body);
      result = { id: 1, name: `${first_name} ${last_name}`, status: 'active' };
      profiles.push(result);
    }
    return { ok: true, json: async () => result };
  }));
});

describe('empty care dashboard', () => {
  it('creates the first care profile from the empty state and shows it on the dashboard', async () => {
    auth.user.permissions = ['patients.create'];
    render(<MemoryRouter><AdminV2Dashboard /></MemoryRouter>);
    fireEvent.click(await screen.findByRole('button', { name: 'Add care profile' }));
    fireEvent.change(screen.getByLabelText(/First Name/), { target: { value: 'Alex' } });
    fireEvent.change(screen.getByLabelText(/Last Name/), { target: { value: 'Lee' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create profile' }));

    expect(await screen.findByRole('heading', { name: 'Alex Lee' })).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(refreshPatients).toHaveBeenCalledOnce();
  });

  it('only offers creation to people with permission', async () => {
    render(<MemoryRouter><AdminV2Dashboard /></MemoryRouter>);
    expect(await screen.findByRole('heading', { name: 'No care profiles available' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add care profile' })).not.toBeInTheDocument();
  });
});

it('shows profile shortcuts in quick entry without requesting protected health data', async () => {
  auth.hasReadAccess = false;
  const socket = vi.fn();
  vi.stubGlobal('WebSocket', socket);
  const fetch = vi.fn().mockResolvedValue({
    ok: true,
    json: async () => [{ id: 9, first_name: 'Robin', last_name: 'Gray', is_active: true }],
  });
  vi.stubGlobal('fetch', fetch);
  render(<MemoryRouter><AdminV2Dashboard /></MemoryRouter>);

  const card = within(await screen.findByRole('article', { name: 'Robin Gray' }));
  expect(card.getByRole('link', { name: /Meds/ })).toHaveTextContent('—');
  expect(card.queryByRole('link', { name: /SpO₂/ })).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Total due')).not.toBeInTheDocument();
  expect(fetch.mock.calls.map(([url]) => new URL(url, 'http://localhost').pathname)).toEqual(['/api/patients']);
  expect(socket).not.toHaveBeenCalled();
});

it('offers a retry when the summary reports an error instead of displaying an empty household', async () => {
  auth.user.permissions = ['patients.create'];
  const summary = vi.fn()
    .mockResolvedValueOnce({ patients: [], error: 'Unavailable' })
    .mockResolvedValueOnce({ patients: [{ id: 2, name: 'Robin Gray', status: 'active' }] });
  vi.stubGlobal('fetch', vi.fn(async url => ({
    ok: true,
    json: () => url.endsWith('/summary') ? summary() : Promise.resolve({}),
  })));
  render(<MemoryRouter><AdminV2Dashboard /></MemoryRouter>);

  const alert = await screen.findByRole('alert');
  expect(screen.queryByRole('heading', { name: 'No care profiles yet' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Add care profile' })).not.toBeInTheDocument();
  fireEvent.click(within(alert).getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('article', { name: 'Robin Gray' })).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it('gets readings for a caregiver from the profile-scoped endpoint', async () => {
  auth.user.permissions = ['vitals.read'];
  const socket = vi.fn();
  vi.stubGlobal('WebSocket', socket);
  const fetch = vi.fn(async url => ({
    ok: true,
    json: async () => url.endsWith('/summary')
      ? { patients: [{ id: 2, name: 'Robin Gray', status: 'active' }] }
      : { 2: { spo2: 96 } },
  }));
  vi.stubGlobal('fetch', fetch);
  render(<MemoryRouter><AdminV2Dashboard /></MemoryRouter>);

  const card = within(await screen.findByRole('article', { name: 'Robin Gray' }));
  expect(await card.findByRole('link', { name: /SpO₂ 96%/ })).toHaveAttribute('href', '/live?patient=2');
  expect(fetch.mock.calls.map(([url]) => new URL(url, 'http://localhost').pathname))
    .toContain('/api/dashboard/patient-readings');
  expect(socket).not.toHaveBeenCalled();
});
