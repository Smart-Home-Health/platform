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
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AdminV2ReportBuilder from './AdminV2ReportBuilder';

let auth, selectedPatient;
vi.mock('../../contexts/AuthContext', async (importOriginal) => ({
  ...await importOriginal(), useAuth: () => auth,
}));
vi.mock('../../contexts/AdminPatientContext', () => ({ useAdminPatient: () => ({ selectedPatient }) }));
vi.mock('./AdminV2Layout', () => ({ default: ({ children }) => <main>{children}</main> }));

const base = `${window.location.origin}/ingress/api/reports/builder`;
const url = `${base}?patient_id=42`;
const overnight = { start: '2026-08-16T20:00', end: '2026-08-17T08:00' };
const user = { kind: 'user', id: 2, name: 'Pat', email: 'pat@example.org' };
const provider = { kind: 'provider', id: 2, name: 'Dr Liu', email: 'clinic@example.org' };
const business = { kind: 'business', id: 3, name: 'Home care', email: 'team@example.org' };
const scheduled = {
  id: 73, recipient: business, sections: ['episodes', 'pulse'], presentation: 'charts',
  start_time: '17:45', end_time: '08:00', days_back: 2, send_time: '09:15',
  last_date: null, last_status: null,
};
const registry = {
  timezone: 'America/Los_Angeles', smtp_ready: true, ...overnight,
  sections: [
    { key: 'episodes', label: 'Alert episodes', overnight: true, numeric: false },
    { key: 'pulse', label: 'Pulse rate', overnight: true, numeric: true },
    { key: 'notes', label: 'Visit notes', overnight: false, numeric: false },
    { key: 'room', label: 'Room humidity', overnight: false, numeric: true },
  ],
  recipients: [user, provider, business], schedules: [],
};
const json = (data, status = 200) => ({ ok: status < 400, status, json: async () => data });
function expectPost(path, payload) {
  const [endpoint, options] = fetch.mock.calls.find(([u]) => u === `${base}/${path}`) || [];
  expect(endpoint).toBe(`${base}/${path}`);
  expect(options).toMatchObject({
    method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' },
  });
  expect(JSON.parse(options.body)).toEqual(payload);
}
const click = name => fireEvent.click(screen.getByRole('button', { name }));
const input = (label, value) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const toggle = label => fireEvent.click(screen.getByLabelText(label));
function selectRecipient(contact) {
  const option = screen.getByRole('option', { name: text => text.includes(contact.email) });
  expect(option).toHaveTextContent(contact.name);
  input('Recipient', option.value);
}
const page = (state) => (
  <MemoryRouter initialEntries={[{ pathname: '/care/reports/builder', state }]}>
    <AdminV2ReportBuilder />
  </MemoryRouter>
);

beforeEach(() => {
  selectedPatient = { id: 42, first_name: 'Sam', last_name: 'Lee' };
  auth = { user: { is_system_admin: true }, hasReadAccess: true };
  vi.stubGlobal('__BASE_PATH__', '/ingress/');
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json(registry)));
});
afterEach(() => vi.unstubAllGlobals());

describe('Report builder', () => {
  it.each([[false, true], [true, false]])('blocks access before fetching (admin %s, read %s)', (admin, read) => {
    auth = { user: { is_system_admin: admin }, hasReadAccess: read };
    render(page());
    expect(screen.getByText(/system admin.*read access/i)).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it('requires a selected care profile before requesting any data', () => {
    selectedPatient = null;
    render(page());
    expect(screen.getByText(/select a care profile/i)).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it('loads an authenticated, profile-local overnight preset from the server registry', async () => {
    render(page());
    expect(fetch).toHaveBeenCalledWith(url, expect.objectContaining({ credentials: 'include' }));
    expect(await screen.findByText(registry.timezone)).toBeVisible();
    expect(screen.getByRole('heading', { level: 1, name: 'Report builder' })).toBeVisible();
    expect(screen.getByText('Sam Lee')).toBeVisible();
    expect(screen.getByLabelText('Start')).toHaveValue(overnight.start);
    expect(screen.getByLabelText('End')).toHaveValue(overnight.end);
    const presets = within(screen.getByRole('group', { name: 'Overnight' }));
    expect(presets.getByLabelText('Alert episodes')).toBeChecked();
    expect(presets.getByLabelText('Pulse rate')).toBeChecked();
    const others = within(screen.getByRole('group', { name: 'Other data' }));
    expect(others.getByLabelText('Visit notes')).not.toBeChecked();
    expect(others.getByLabelText('Room humidity')).not.toBeChecked();
  });

  it('shows a failed registry request without creating a form, then retries', async () => {
    fetch.mockReset().mockResolvedValueOnce(json({ detail: 'Could not load contacts' }, 503))
      .mockResolvedValueOnce(json(registry));
    render(page());
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load contacts');
    expect(screen.queryByLabelText('Start')).not.toBeInTheDocument();
    click('Retry');
    expect(await screen.findByLabelText('Start')).toHaveValue(overnight.start);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('restores the overnight window and section selection after custom edits', async () => {
    render(page());
    await screen.findByLabelText('Start');
    input('Start', '2026-08-15T18:20');
    input('End', '2026-08-16T19:40');
    toggle('Alert episodes');
    toggle('Visit notes');
    click('Overnight preset');
    expect(screen.getByLabelText('Start')).toHaveValue(overnight.start);
    expect(screen.getByLabelText('End')).toHaveValue(overnight.end);
    expect(screen.getByLabelText('Alert episodes')).toBeChecked();
    expect(screen.getByLabelText('Visit notes')).not.toBeChecked();
  });

  it('offers chart, table or combined presentation only for selected numeric data', async () => {
    render(page());
    await screen.findByLabelText('Pulse rate');
    expect(screen.getByRole('radio', { name: 'Both' })).toBeChecked();
    toggle('Pulse rate');
    expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument();
    toggle('Room humidity');
    for (const name of ['Charts', 'Tables', 'Both']) {
      const option = screen.getByRole('radio', { name });
      fireEvent.click(option);
      expect(option).toBeChecked();
    }
  });

  it('downloads a custom PDF without SMTP or recipient and releases its object URL', async () => {
    const bytes = new Blob(['%PDF-1.4'], { type: 'application/pdf' });
    const create = vi.fn(() => 'blob:test');
    const revoke = vi.fn();
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL = create;
      static revokeObjectURL = revoke;
    });
    const save = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    fetch.mockReset().mockResolvedValueOnce(json({ ...registry, smtp_ready: false, recipients: [] }))
      .mockResolvedValueOnce({ ok: true, blob: async () => bytes });
    render(page());
    await screen.findByLabelText('Start');
    const start = '2026-08-15T23:45';
    const end = '2026-08-17T06:30';
    input('Start', start);
    input('End', end);
    toggle('Pulse rate');
    toggle('Room humidity');
    fireEvent.click(screen.getByRole('radio', { name: 'Tables' }));
    click('Download PDF');
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expectPost('pdf', { patient_id: 42, start, end, sections: ['episodes', 'room'], presentation: 'tables' });
    expect(create).toHaveBeenCalledWith(bytes);
    expect(save.mock.contexts[0].download).toMatch(/\.pdf$/);
    expect(save.mock.contexts[0].href).toBe('blob:test');
    expect(document.querySelector('a[download]')).toBeNull();
    await waitFor(() => expect(revoke).toHaveBeenCalledWith('blob:test'));
  });

  it('prevents duplicate downloads and reports 422 validation messages without echoing inputs', async () => {
    fetch.mockResolvedValueOnce(json({
      detail: [{ loc: ['body', 'end'], msg: 'Invalid hour', input: 'sensitive value' }],
    }, 422));
    render(page());
    const download = await screen.findByRole('button', { name: 'Download PDF' });
    fireEvent.click(download);
    expect(download).toBeDisabled();
    fireEvent.click(download);
    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid hour');
    expect(screen.getByRole('alert')).not.toHaveTextContent('sensitive value');
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(download).toBeEnabled();
  });

  it('accepts up to seven local days, not empty, backwards or longer windows', async () => {
    render(page());
    const download = await screen.findByRole('button', { name: 'Download PDF' });
    // The browser zone goes back an hour here. Local wall times still span exactly seven days.
    input('Start', '2026-10-29T01:00');
    input('End', '2026-11-05T01:01');
    expect(download).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent(/7 days/);
    input('End', '2026-11-05T01:00');
    expect(download).toBeEnabled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    for (const end of ['2026-10-29T01:00', '2026-10-29T00:59', '']) {
      input('End', end);
      expect(download).toBeDisabled();
      expect(screen.getByRole('alert')).toHaveTextContent(/end/i);
    }
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it('requires at least one section, which can be non-numeric and outside the preset', async () => {
    render(page());
    const download = await screen.findByRole('button', { name: 'Download PDF' });
    toggle('Pulse rate');
    toggle('Alert episodes');
    expect(download).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent(/at least one section/i);
    toggle('Visit notes');
    expect(download).toBeEnabled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('explains how to enable email without offering a send when SMTP is unavailable', async () => {
    fetch.mockReset().mockResolvedValueOnce(json({ ...registry, smtp_ready: false }));
    render(page());
    await screen.findByLabelText('Start');
    expect(screen.getByRole('link', { name: /email settings/i })).toHaveAttribute('href', '/care/configuration/email');
    expect(screen.queryByRole('button', { name: /send|schedule/i })).not.toBeInTheDocument();
  });

  it('requires a saved email address instead of accepting free text when no recipients exist', async () => {
    fetch.mockReset().mockResolvedValueOnce(json({ ...registry, recipients: [] }));
    render(page());
    await screen.findByLabelText('Start');
    expect(screen.getByText(/add an email address/i)).toBeVisible();
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /send|schedule/i })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download PDF' })).toBeEnabled();
  });

  it('confirms one-time sharing with the selected contact, never just a colliding user ID', async () => {
    fetch.mockResolvedValueOnce(json({ sent: true }));
    render(page());
    await screen.findByLabelText('Start');
    expect(screen.getByRole('combobox', { name: 'Recipient' })).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Send now' })).toBeDisabled();
    selectRecipient(user);
    click('Send now');
    expect(screen.getByRole('dialog')).toHaveTextContent(user.email);
    click('Cancel');
    selectRecipient(provider);
    // On small screens the native select can truncate the right end of a long address.
    expect(screen.getByText(provider.email)).toBeVisible();
    expect(screen.getByLabelText('Recipient')).toHaveAccessibleDescription(provider.email);
    click('Send now');
    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent('Sam Lee');
    expect(dialog).toHaveTextContent(provider.email);
    expect(dialog).toHaveTextContent(/health information/i);
    expect(dialog).toHaveTextContent('Alert episodes');
    expect(dialog).toHaveTextContent('2026-08-17 08:00');
    expect(fetch).toHaveBeenCalledTimes(1);
    click('Confirm send');
    expect(await screen.findByRole('status')).toHaveTextContent(/sent/i);
    expectPost('send', {
      patient_id: 42, ...overnight, sections: ['episodes', 'pulse'], presentation: 'both',
      recipient: { kind: 'provider', id: 2, email: provider.email },
    });
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it.each([
    [json({ detail: 'Recipient changed. Reload contacts.' }, 409), 'Recipient changed. Reload contacts.'],
    [json({ sent: false }), 'Delivery was not confirmed'],
  ])('does not claim success on a failed send (%#)', async (response, message) => {
    fetch.mockResolvedValueOnce(response);
    render(page());
    await screen.findByLabelText('Recipient');
    selectRecipient(user);
    click('Send now');
    click('Confirm send');
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    click('Cancel');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Send now' })).toBeEnabled();
  });

  it('requires opt-in and explicit confirmation for the rolling daily window, then refreshes the list', async () => {
    fetch.mockResolvedValueOnce(json({ id: 73 }))
      .mockResolvedValueOnce(json({ ...registry, schedules: [scheduled] }));
    render(page());
    await screen.findByLabelText('Recipient');
    selectRecipient(business);
    expect(screen.getByLabelText('Send daily')).not.toBeChecked();
    expect(screen.queryByLabelText('Delivery time')).not.toBeInTheDocument();
    input('Start', '2026-08-15T17:45');
    fireEvent.click(screen.getByRole('radio', { name: 'Charts' }));
    toggle('Send daily');
    expect(screen.queryByRole('button', { name: 'Send now' })).not.toBeInTheDocument();
    input('Delivery time', '09:15');
    click('Schedule daily');
    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent(/health information/i);
    expect(dialog).toHaveTextContent(business.email);
    expect(dialog).toHaveTextContent(/daily at 09:15/i);
    expect(dialog).toHaveTextContent('America/Los_Angeles');
    expect(dialog).toHaveTextContent(/17:45.*2 days before.*08:00.*delivery date/i);
    expect(fetch).toHaveBeenCalledTimes(1);
    click('Confirm schedule');
    expect(await screen.findByRole('status')).toHaveTextContent(/scheduled/i);
    expectPost('schedules', {
      patient_id: 42, start: '2026-08-15T17:45', end: overnight.end, sections: ['episodes', 'pulse'],
      presentation: 'charts', recipient: { kind: 'business', id: 3, email: business.email }, send_time: '09:15',
    });
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(fetch).toHaveBeenLastCalledWith(url, expect.objectContaining({ credentials: 'include' }));
    expect(screen.getByLabelText('Recipient')).toHaveValue('');
    expect(screen.getByLabelText('Send daily')).not.toBeChecked();
    expect(screen.getByLabelText('Start')).toHaveValue('2026-08-15T17:45');
    const list = await screen.findByRole('list', { name: 'Daily reports' });
    expect(list).toHaveTextContent(business.email);
    expect(list).toHaveTextContent(/09:15/);
    expect(list).toHaveTextContent(/17:45.*2 days before.*08:00.*delivery date/i);
    expect(list).toHaveTextContent(/alert episodes, pulse rate/i);
    expect(list).toHaveTextContent(/charts/i);
    expect(list).toHaveTextContent(/not sent yet/i);
    fetch.mockResolvedValueOnce({ ok: true, status: 204 });
    click(/remove schedule/i);
    click('Confirm removal');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.getByRole('status')).toHaveTextContent(/removed/i);
    expect(screen.queryByText(/daily report scheduled/i)).not.toBeInTheDocument();
  });

  it('blocks early or missing delivery times and offers to move the report end to that clock', async () => {
    render(page());
    await screen.findByLabelText('Recipient');
    selectRecipient(user);
    toggle('Send daily');
    const schedule = screen.getByRole('button', { name: 'Schedule daily' });
    expect(screen.getByLabelText('Delivery time')).toHaveValue('08:00');
    expect(schedule).toBeEnabled();
    input('Delivery time', '');
    expect(schedule).toBeDisabled();
    input('Delivery time', '07:05');
    expect(schedule).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent(/08:00 or later/);
    click('Set end to 07:05');
    expect(screen.getByLabelText('End')).toHaveValue('2026-08-17T07:05');
    expect(schedule).toBeEnabled();
    expect(screen.getByText(/each report covers/i)).toHaveTextContent(/20:00 the day before to 07:05/i);
    input('Start', '2026-08-17T05:10');
    expect(screen.getByText(/each report covers/i)).toHaveTextContent(/05:10 to 07:05 on the delivery date/i);
    input('End', '2026-08-17T07:06');
    expect(schedule).toBeDisabled();
    toggle('Send daily');
    expect(screen.getByRole('button', { name: 'Send now' })).toBeEnabled();
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it('shows last delivery results and unavailable recipients even if email is disabled', async () => {
    const schedules = ['sent', 'failed', 'sending'].map((status, i) => ({
      ...scheduled, id: i + 1, last_date: '2026-08-17', last_status: status,
      recipient: status === 'failed' ? null : user,
    }));
    fetch.mockReset().mockResolvedValueOnce(json({ ...registry, smtp_ready: false, schedules }));
    render(page());
    const list = await screen.findByRole('list', { name: 'Daily reports' });
    const rows = within(list).getAllByRole('listitem');
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent(/sent.*2026-08-17/i);
    expect(rows[1]).toHaveTextContent(/recipient unavailable/i);
    expect(rows[1]).toHaveTextContent(/failed.*2026-08-17/i);
    expect(rows[2]).toHaveTextContent(/sending.*2026-08-17/i);
  });

  it('confirms removal of just the selected profile schedule, including an unavailable contact', async () => {
    fetch.mockReset().mockResolvedValueOnce(json({
      ...registry, smtp_ready: false, schedules: [scheduled, { ...scheduled, id: 88, recipient: null }],
    })).mockResolvedValueOnce({ ok: true, status: 204 });
    render(page());
    const list = await screen.findByRole('list', { name: 'Daily reports' });
    const rows = within(list).getAllByRole('listitem');
    fireEvent.click(within(rows[0]).getByRole('button', { name: /remove/i }));
    expect(screen.getByRole('dialog')).toHaveTextContent(business.email);
    click('Cancel');
    fireEvent.click(within(rows[1]).getByRole('button', { name: /remove/i }));
    expect(screen.getByRole('dialog')).toHaveTextContent(/recipient unavailable/i);
    expect(fetch).toHaveBeenCalledTimes(1);
    click('Confirm removal');
    await waitFor(() => expect(within(list).getAllByRole('listitem')).toHaveLength(1));
    expect(fetch).toHaveBeenLastCalledWith(`${base}/schedules/88?patient_id=42`,
      expect.objectContaining({ credentials: 'include', method: 'DELETE' }));
    expect(list).toHaveTextContent(business.email);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('keeps the schedule if removal fails and allows retry', async () => {
    fetch.mockReset().mockResolvedValueOnce(json({ ...registry, schedules: [scheduled] }))
      .mockResolvedValueOnce(json({ detail: 'Could not remove this schedule' }, 409))
      .mockResolvedValueOnce({ ok: true, status: 204 });
    render(page());
    await screen.findByRole('list');
    click(/remove schedule/i);
    click('Confirm removal');
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not remove this schedule');
    expect(screen.getByRole('list', { hidden: true })).toHaveTextContent(business.email);
    click('Confirm removal');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.queryByRole('list')).not.toBeInTheDocument();
  });

  it('uses the Overnight handoff only for its profile and clears the whole draft on profile change', async () => {
    const state = { patientId: 42, start: '2026-08-14T22:00', end: '2026-08-15T05:00' };
    const { rerender } = render(page(state));
    expect(await screen.findByLabelText('Start')).toHaveValue(state.start);
    expect(screen.getByLabelText('End')).toHaveValue(state.end);
    input('Start', '2026-08-14T21:30');
    toggle('Visit notes');
    fireEvent.click(screen.getByRole('radio', { name: 'Tables' }));
    selectRecipient(provider);
    toggle('Send daily');
    click('Schedule daily');
    expect(screen.getByRole('dialog')).toHaveTextContent(provider.email);
    selectedPatient = { id: 9, first_name: 'Ana', last_name: 'Reyes' };
    fetch.mockResolvedValueOnce(json({ ...registry, recipients: [user] }));
    rerender(page(state));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByText('Sam Lee')).not.toBeInTheDocument();
    expect(screen.queryByText(/clinic@example.org/)).not.toBeInTheDocument();
    expect(await screen.findByText('Ana Reyes')).toBeVisible();
    expect(screen.getByLabelText('Start')).toHaveValue(overnight.start);
    expect(screen.getByLabelText('End')).toHaveValue(overnight.end);
    expect(screen.getByLabelText('Visit notes')).not.toBeChecked();
    expect(screen.getByRole('radio', { name: 'Both' })).toBeChecked();
    expect(screen.getByLabelText('Recipient')).toHaveValue('');
    expect(screen.getByLabelText('Send daily')).not.toBeChecked();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(fetch).toHaveBeenLastCalledWith(`${base}?patient_id=9`, expect.anything());
  });

  it('does not save PDF bytes that arrive after changing profiles', async () => {
    const create = vi.fn(() => 'blob:previous');
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL = create;
      static revokeObjectURL = vi.fn();
    });
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    let release;
    const blob = vi.fn(() => new Promise(resolve => { release = resolve; }));
    fetch.mockResolvedValueOnce({ ok: true, blob }).mockResolvedValueOnce(json(registry));
    const { rerender } = render(page());
    await screen.findByLabelText('Start');
    click('Download PDF');
    await waitFor(() => expect(blob).toHaveBeenCalled());
    selectedPatient = { id: 9, first_name: 'Ana', last_name: 'Reyes' };
    rerender(page());
    await screen.findByText('Ana Reyes');
    await act(async () => release(new Blob(['%PDF-1.4'], { type: 'application/pdf' })));
    expect(create).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Download PDF' })).toBeEnabled();
  });

  it('distinguishes a successful schedule from a failed list refresh, retrying only the read', async () => {
    fetch.mockResolvedValueOnce(json({ id: 73 }))
      .mockRejectedValueOnce(new TypeError('Network unavailable'))
      .mockResolvedValueOnce(json({ ...registry, schedules: [scheduled] }));
    render(page());
    await screen.findByLabelText('Recipient');
    selectRecipient(business);
    toggle('Send daily');
    click('Schedule daily');
    click('Confirm schedule');
    expect(await screen.findByRole('alert')).toHaveTextContent(/refresh/i);
    expect(screen.getByRole('status')).toHaveTextContent(/scheduled/i);
    click('Retry');
    expect(await screen.findByRole('list')).toHaveTextContent(business.email);
    expect(fetch.mock.calls.filter(([, opts]) => opts.method === 'POST')).toHaveLength(1);
  });

  it('returns focus to the triggering control after cancelling either confirmation', async () => {
    fetch.mockReset().mockResolvedValueOnce(json({ ...registry, schedules: [scheduled] }));
    render(page());
    await screen.findByLabelText('Recipient');
    selectRecipient(user);
    for (const name of ['Send now', /remove schedule/i]) {
      const button = screen.getByRole('button', { name });
      button.focus();
      fireEvent.click(button);
      expect(screen.getByRole('dialog')).toContainElement(document.activeElement);
      click('Cancel');
      await waitFor(() => expect(button).toHaveFocus());
    }
  });

  it('locks the previous recipient list and removals until the new schedules load', async () => {
    let resolveRefresh;
    fetch.mockReset().mockResolvedValueOnce(json({ ...registry, schedules: [scheduled] }))
      .mockResolvedValueOnce(json({ id: 74 }))
      .mockImplementationOnce(() => new Promise(resolve => { resolveRefresh = resolve; }));
    render(page());
    await screen.findByLabelText('Recipient');
    selectRecipient(user);
    toggle('Send daily');
    click('Schedule daily');
    click('Confirm schedule');
    await screen.findByText(/daily report scheduled/i);
    expect(screen.getByLabelText('Recipient')).toBeDisabled();
    expect(screen.getByRole('button', { name: /remove schedule/i })).toBeDisabled();
    await act(async () => resolveRefresh(json({ ...registry, recipients: [provider] })));
    expect(screen.getByLabelText('Recipient')).toBeEnabled();
    expect(screen.queryByRole('option', { name: /pat@example.org/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('list')).not.toBeInTheDocument();
  });

  it('allows only whole-minute local times in report and daily requests', async () => {
    render(page());
    await screen.findByLabelText('Recipient');
    selectRecipient(provider);
    toggle('Send daily');
    const schedule = screen.getByRole('button', { name: 'Schedule daily' });
    input('Delivery time', '09:05:30');
    expect(schedule).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent(/minute/i);
    input('Delivery time', '09:05');
    expect(schedule).toBeEnabled();
    input('Start', '2026-08-16T20:05:30');
    expect(schedule).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent(/minute/i);
    expect(screen.getByRole('button', { name: 'Download PDF' })).toBeDisabled();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});
