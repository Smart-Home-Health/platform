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
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import PersonCard from './PersonCard';

const { setPatientId } = vi.hoisted(() => ({ setPatientId: vi.fn() }));
vi.mock('../../../contexts/AdminPatientContext', () => ({
  useAdminPatient: () => ({ setPatientId, selectedPatient: { id: 1 } }),
}));

const patient = {
  id: 2, name: 'Alex Lee', is_active: true, date_of_birth: '2000-05-01',
  has_camera: true, has_pulse_ox: true, due_counts: { medications: 2, nutrition: 0, tasks: 1, equipment: 0 },
};
function mount(props = {}) {
  return render(<MemoryRouter>
    <PersonCard patient={patient} hasReadAccess user={{ is_system_admin: true }} onCamera={vi.fn()} {...props} />
  </MemoryRouter>);
}

describe('dashboard care profile card', () => {
  beforeEach(() => setPatientId.mockClear());

  it('offers profile-specific sections from either trigger and restores focus on dismissal', async () => {
    const user = userEvent.setup();
    mount();
    const name = screen.getByRole('button', { name: 'Alex Lee' });
    const more = screen.getByRole('button', { name: 'Open sections for Alex Lee' });
    for (const trigger of [name, more]) {
      await user.click(trigger);
      const menu = within(screen.getByRole('dialog', { name: 'Alex Lee' }));
      expect(menu.getByRole('link', { name: 'Diary' })).toHaveAttribute('href', '/care/diary?patient=2');
      expect(menu.getByRole('link', { name: 'Calendar' })).toHaveAttribute('href', '/care/calendar?patient=2');
      await user.keyboard('{Escape}');
      await waitFor(() => expect(trigger).toHaveFocus());
    }
  });

  it('keeps counts and camera directly accessible without switching profiles for other tabs', () => {
    const onCamera = vi.fn();
    mount({ onCamera });
    fireEvent.click(screen.getByRole('button', { name: 'Open camera for Alex Lee' }));
    expect(onCamera).toHaveBeenCalledWith(patient);
    const meds = screen.getByRole('link', { name: /2 Meds/ });
    expect(meds).toHaveAttribute('href', '/care/medications/schedule?patient=2');
    fireEvent.click(meds, { ctrlKey: true });
    expect(setPatientId).not.toHaveBeenCalled();
    fireEvent.click(meds);
    expect(setPatientId).toHaveBeenCalledWith(2);
  });

  it('uses the sample time and reports device alerts without presenting a disconnect as a reading', () => {
    mount({ patient: { ...patient, unreviewed_alerts: 2 }, reading: {
      spo2: 92, bpm: -1, spo2_alarm: true, ts: '2026-12-08T23:02:00Z',
    } });
    const monitor = screen.getByTitle('Open live view for Alex Lee');
    expect(monitor).toHaveAttribute('href', '/live?patient=2');
    expect(monitor).toHaveTextContent('92%');
    expect(monitor).toHaveTextContent('Sensor offline');
    expect(monitor).not.toHaveTextContent('-1');
    expect(screen.getByText(/^Last /)).toHaveAttribute('datetime', '2026-12-08T23:02:00.000Z');
    expect(screen.getByRole('link', { name: /SpO₂ alert.*2 alerts to review/ }))
      .toHaveAttribute('href', '/care/monitoring?patient=2');
  });

  it('omits protected readings and counts and only offers available sections in restricted mode', () => {
    mount({ hasReadAccess: false, reading: { spo2: 92, bpm: 100, alarm: true } });
    expect(screen.queryByText('92%')).toBeNull();
    expect(screen.queryByText('Monitor alert')).toBeNull();
    expect(screen.queryByRole('button', { name: /open camera/i })).toBeNull();
    expect(screen.getAllByText('—')).toHaveLength(4);
    fireEvent.click(screen.getByRole('button', { name: 'Alex Lee' }));
    const menu = within(screen.getByRole('dialog', { name: 'Alex Lee' }));
    expect(menu.getAllByRole('link').map(link => link.textContent)).toEqual(['Details', 'Schedule']);
  });
});
