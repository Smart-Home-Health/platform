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
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { api, auth } = vi.hoisted(() => ({ api: vi.fn(), auth: { user: { is_system_admin: true } } }));
vi.mock('../../../config', () => ({ default: { apiUrl: '' }, apiFetch: api }));
vi.mock('../../../contexts/AuthContext', () => ({ useAuth: () => auth }));
vi.mock('../AdminV2Layout', () => ({ default: ({ children }) => <div>{children}</div> }));

import AdminV2Email from './AdminV2Email';

const open = () => render(<MemoryRouter><AdminV2Email /></MemoryRouter>);
const reply = body => ({ ok: true, json: async () => body });
const saved = { configured: true, host: 'mail.example.com', port: 587, security: 'starttls',
  sender: 'hub@example.com', username: 'family', has_password: true };

describe('Email configuration', () => {
  beforeEach(() => {
    api.mockReset();
    auth.hasReadAccess = true;
  });

  it('saves a new server, clears the password and tests only saved settings', async () => {
    api.mockResolvedValueOnce(reply({ configured: false })).mockResolvedValueOnce(reply(saved))
      .mockResolvedValueOnce(reply({ sent: true }));
    open();
    await screen.findByLabelText('SMTP host');
    for (const [label, value] of [['SMTP host', saved.host], ['Sender email', saved.sender],
      ['Username', saved.username], ['Password', 'example-only']]) {
      fireEvent.change(screen.getByLabelText(label), { target: { value } });
    }
    const test = screen.getByRole('button', { name: 'Send test email' });
    expect(test).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Save settings' }));
    await waitFor(() => expect(test).toBeEnabled());
    expect(api.mock.calls[1][0]).toBe('/api/report-email');
    expect(api.mock.calls[1][1].method).toBe('PUT');
    expect(JSON.parse(api.mock.calls[1][1].body)).toEqual({ host: saved.host, port: 587,
      security: 'starttls', username: saved.username, password: 'example-only', sender: saved.sender });
    expect(screen.getByLabelText('Password')).toHaveValue('');
    fireEvent.click(test);
    expect(await screen.findByText(/test email accepted/i)).toBeInTheDocument();
    expect(api).toHaveBeenLastCalledWith('/api/report-email/test', { method: 'POST' });
    fireEvent.change(screen.getByLabelText('SMTP host'), { target: { value: 'new.example.com' } });
    expect(test).toBeDisabled();
    expect(screen.getByLabelText('Password')).toBeRequired();
  });

  it('shows a safe server error without touching the saved password', async () => {
    api.mockResolvedValueOnce(reply(saved)).mockResolvedValueOnce({ ok: false, json: async () => ({ detail: 'Check TLS.' }) });
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Send test email' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Check TLS.');
    expect(screen.getByLabelText('Password')).not.toBeRequired();
  });

  it('does not request settings when read-restricted', () => {
    auth.hasReadAccess = false;
    open();
    expect(api).not.toHaveBeenCalled();
    expect(screen.queryByLabelText('SMTP host')).toBeNull();
  });
});
