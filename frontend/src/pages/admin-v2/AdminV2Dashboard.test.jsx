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
import { render, screen, fireEvent } from '@testing-library/react';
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
