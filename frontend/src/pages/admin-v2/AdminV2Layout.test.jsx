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
// Every /care page mounts this layout, so a crash here takes the whole admin
// down. These were the `vc-form-skin` body-class tests until that class (and
// vc-forms.css with it) was removed on 2026-08-31; kept as a render smoke test
// across the same route spread, which is the coverage that actually mattered —
// an un-imported component or a bad hook order shows up here first.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, cleanup, fireEvent, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

let mockUser;
let mockReadAccess;
let mockPatients;
vi.mock('../../contexts/AuthContext', () => ({ useAuth: () => ({ user: mockUser, hasReadAccess: mockReadAccess }) }));

vi.mock('../../contexts/AdminPatientContext', () => ({
  useAdminPatient: () => ({
    patients: mockPatients, selectedPatient: mockPatients[0] ?? null,
    selectPatient: vi.fn(), loadingPatients: false,
  }),
}));

const themeCtx = vi.hoisted(() => ({
  theme: 'dark', contrast: 'normal', setTheme: vi.fn(), setContrast: vi.fn(), savesToProfile: true,
}));
vi.mock('../../contexts/ThemeContext', () => ({ useTheme: () => themeCtx }));

vi.mock('../../hooks/useConnectionStatus', () => ({ default: () => ({ status: 'connected' }) }));
vi.mock('../../components/ConnectionChip', () => ({ default: () => null }));

// The sub-nav strip centres the active tab and watches its own width. jsdom
// implements neither API, and neither has anything to do with what's asserted
// here, so stub both rather than skip the layout.
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
Element.prototype.scrollBy ??= function scrollBy() {};

import AdminV2Layout from './AdminV2Layout';

const renderAt = (path) => render(
  <MemoryRouter initialEntries={[path]}>
    <AdminV2Layout><div>page body</div></AdminV2Layout>
  </MemoryRouter>,
);

describe('AdminV2Layout', () => {
  beforeEach(() => {
    document.body.className = '';
    mockUser = { is_system_admin: true, permissions: [] };
    mockReadAccess = true;
    mockPatients = [];
  });

  it.each([
    '/care',
    '/care/configuration/account',
    '/care/medications',
    '/care/nutrition',
    '/care/profile/implants',
    '/care/patients',
    '/care/monitoring/timeline',
    '/care/care-tasks/schedule',
    '/care/vitals/history',
  ])('renders the shell and its page body at %s', (path) => {
    const { getByText } = renderAt(path);
    expect(getByText('page body')).toBeInTheDocument();
  });

  it.each([
    ['/care/configuration', 'Email', '/care/configuration/email'],
    ['/care/reports', 'Report builder', '/care/reports/builder'],
  ])('limits delivery tabs on %s to unlocked administrators', (path, label, href) => {
    renderAt(path);
    expect(screen.getByRole('link', { name: label })).toHaveAttribute('href', href);
    cleanup();
    mockReadAccess = false;
    renderAt(path);
    expect(screen.queryByRole('link', { name: label })).toBeNull();
    cleanup();
    mockReadAccess = true;
    mockUser = { permissions: ['vitals.read'] };
    renderAt(path);
    expect(screen.queryByRole('link', { name: label })).toBeNull();
  });

  it('keeps Schedule in the main navigation and removes its tab row', () => {
    const { container } = renderAt('/care/schedule');
    expect(screen.getByRole('link', { name: 'Schedule' })).toHaveAttribute('href', '/care/schedule');
    expect(container.querySelector('.admin-v2-topnav')).not.toBeInTheDocument();
  });

  it('marks Undo as the active Vitals tab for a user with audit access', () => {
    mockUser = { permissions: ['vitals.read', 'audit.read'] };
    renderAt('/care/vitals/undo-log');
    const undo = screen.getByRole('link', { name: 'Undo' });
    expect(undo).toHaveAttribute('href', '/care/vitals/undo-log');
    expect(undo).toHaveClass('active');
  });

  it.each([
    [true, ['vitals.read']],
    [false, ['vitals.create', 'audit.read']],
  ])('hides the Vitals Undo tab when read access is %s and permissions are %j', (readAccess, permissions) => {
    mockReadAccess = readAccess;
    mockUser = { permissions };
    renderAt('/care/vitals');
    expect(screen.queryByRole('link', { name: 'Undo' })).not.toBeInTheDocument();
  });

  it('unmounts cleanly and leaves no classes on <body>', () => {
    // The layout used to own a body class; assert it leaves nothing behind now,
    // so /live is never handed a stale admin class.
    const { unmount } = renderAt('/care');
    unmount();
    expect(document.body.className).toBe('');
  });

  it('survives a route change within the admin', () => {
    renderAt('/care/patients');
    cleanup();
    const { getByText } = renderAt('/care/monitoring/ventilator');
    expect(getByText('page body')).toBeInTheDocument();
  });

  it('opens the Appearance sheet from the sidebar footer and routes a pick', () => {
    renderAt('/care');
    fireEvent.click(screen.getByRole('button', { name: /appearance/i }));
    const dialog = screen.getByRole('dialog', { name: 'Appearance' });
    expect(within(dialog).getAllByRole('radiogroup')).toHaveLength(2);
    fireEvent.click(within(dialog).getByRole('radio', { name: 'Light' }));
    expect(themeCtx.setTheme).toHaveBeenCalledWith('light');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
  });

  it('gives a nurse without directory permissions access to their own calendar subscription', async () => {
    mockUser = { id: 6, permissions: ['calendar.read'] };
    mockPatients = [{ id: 17, first_name: 'Demo', last_name: 'Patient', is_active: true }];
    const request = vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true,
      json: async () => ({ can_manage: false, users: [{ id: 6, name: 'Nurse', subscribed: false }] }),
    });
    try {
      renderAt('/care');
      fireEvent.click(screen.getByRole('button', { name: 'iCal subscriptions' }));
      const dialog = screen.getByRole('dialog', { name: 'iCal subscriptions' });
      expect(await within(dialog).findByRole('button', { name: 'Create calendar password' })).toBeVisible();
      expect(request).toHaveBeenCalledWith(expect.stringContaining('/patients/17/calendar/subscriptions'), expect.anything());
      expect(within(dialog).queryByLabelText('Subscriber')).toBeNull();
    } finally {
      request.mockRestore();
    }
  });

  it.each([[true, []], [false, ['calendar.read']]])(
    'hides subscription settings with read access %s and permissions %j', (access, permissions) => {
      mockUser = { id: 6, permissions };
      mockReadAccess = access;
      renderAt('/care');
      expect(screen.queryByRole('button', { name: 'iCal subscriptions' })).toBeNull();
    }
  );
});
