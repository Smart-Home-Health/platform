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
// Weekly summary. Canvas is mocked; what matters is that the week navigates,
// that each vital gets its own readable chart (with the day's range behind the
// average), and that the shared summary says what the week was.
import { Profiler } from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen, fireEvent, waitFor, within } from '@testing-library/react';

const { chartInstances } = vi.hoisted(() => ({ chartInstances: [] }));

vi.mock('chart.js/auto', () => {
  class MockChart {
    constructor(ctx, config) { this.config = config; chartInstances.push(this); }
    destroy() {}
  }
  MockChart.register = () => {};
  return { default: MockChart };
});
vi.mock('chartjs-plugin-annotation', () => ({ default: {} }));
vi.mock('../../config', () => ({ default: { apiUrl: '' }, apiFetch: (...a) => fetch(...a) }));
vi.mock('../../hooks/useChartColors', () => ({
  useChartColors: () => ({ grid: '#303030', axis: '#999999', cutout: '#161616', foreground: '#ffffff' }),
}));
vi.mock('./AdminV2Layout', () => ({ default: ({ children }) => <div>{children}</div> }));
let selectedPatient;
vi.mock('../../contexts/AdminPatientContext', () => ({ useAdminPatient: () => ({ selectedPatient }) }));
const { navigate } = vi.hoisted(() => ({ navigate: vi.fn() }));
vi.mock('react-router-dom', () => ({ useNavigate: () => navigate }));

import AdminV2ReportsWeekly from './AdminV2ReportsWeekly';

const SETTINGS = { min_spo2: 90, max_spo2: 100, min_bpm: 55, max_bpm: 155 };

const payload = (over = {}) => ({
  period: { start: '2026-05-20', end: '2026-05-26' },
  vitals: {
    spo2: {
      min: 55, avg: 96.6, max: 100,
      daily: [
        { date: '2026-05-20', avg: 96, low: 55, high: 100 },
        { date: '2026-05-21', avg: 97, low: 92, high: 100 },
      ],
    },
    heart_rate: { min: 43, avg: 80.5, max: 150, daily: [{ date: '2026-05-20', avg: 80, low: 43, high: 150 }] },
    respiratory_rate: { min: null, avg: null, max: null, daily: [] },
    temperature: { min: null, avg: null, max: null, daily: [] },
    weight: { min: null, avg: null, max: null, daily: [] },
  },
  compliance: {
    medications: { total_scheduled: 67, administered: 58, on_time: 25, late: 33, skipped: 0, missed: 9 },
    care_tasks: { total_scheduled: 35, completed: 30, skipped: 2, missed: 3 },
    overall_pct: 88,
  },
  nutrition: {
    daily: [{ date: '2026-05-20', calories: 1500 }],
    goals: { calories_target: 1575 }, avg_calories: 1575, avg_fluid_ml: 1200,
  },
  alerts: {
    total: 180, total_duration_minutes: 640, by_type: {},
    daily_counts: [{ date: '2026-05-20', count: 16 }, { date: '2026-05-21', count: 58 }],
  },
  equipment_due: [],
  symptoms: { new: [], unresolved_count: 0, resolved_count: 0 },
  ...over,
});

let body;
const calls = [];

beforeEach(() => {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({});
  chartInstances.length = 0;
  calls.length = 0;
  navigate.mockClear();
  selectedPatient = { id: 2, first_name: 'Profile', last_name: 'A' };
  body = payload();
  vi.setSystemTime(new Date('2026-05-26T10:00:00'));
  vi.stubGlobal('fetch', vi.fn(async (url) => {
    calls.push(String(url));
    if (String(url).includes('/api/settings')) return { ok: true, json: async () => SETTINGS };
    return { ok: true, json: async () => body };
  }));
});

afterEach(() => vi.unstubAllGlobals());

const setup = () => render(<AdminV2ReportsWeekly />);
const lastCall = () => calls.filter(u => u.includes('weekly-summary')).pop();

const watchWeek = () => {
  const commits = [];
  const record = () => commits.push(!!document.querySelector('.rpt-stats, canvas, .rpt-actions'));
  const page = () => <Profiler id="week" onRender={record}><AdminV2ReportsWeekly /></Profiler>;
  const { rerender } = render(page());
  return { commits, refresh: () => rerender(page()) };
};

describe('AdminV2ReportsWeekly', () => {
  it('opens on the week ending today and can step back but not forward', async () => {
    setup();
    await waitFor(() => expect(lastCall()).toContain('end_date=2026-05-26'));
    expect(await screen.findByText('May 20–26, 2026')).toBeInTheDocument();
    expect(screen.getByLabelText('Next week')).toBeDisabled();
    fireEvent.click(screen.getByLabelText('Previous week'));
    await waitFor(() => expect(lastCall()).toContain('end_date=2026-05-19'));
    expect(screen.getByLabelText('Next week')).not.toBeDisabled();
  });

  it('reports the week in four figures', async () => {
    setup();
    await screen.findByText('Care completion');
    expect(document.querySelector('[data-stat="care"] .rpt-stat-value').textContent).toBe('88%');
    expect(document.querySelector('[data-stat="alerts"] .rpt-stat-value').textContent).toBe('180');
    expect(document.querySelector('[data-stat="calories"] .rpt-stat-value').textContent).toBe('1,575');
    expect(document.querySelector('[data-stat="equipment"] .rpt-stat-note').textContent).toBe('Nothing due');
  });

  it('gives every recorded vital its own chart and skips the empty ones', async () => {
    setup();
    await screen.findByText('Care completion');
    // Two vitals with readings + nutrition + alerts.
    expect(document.querySelectorAll('.wk-vital-plot canvas')).toHaveLength(2);
    expect(screen.getByText('SpO2')).toBeInTheDocument();
    expect(screen.queryByText('Temperature')).not.toBeInTheDocument();
  });

  it('draws the day range behind the average, not just a line of means', async () => {
    setup();
    await screen.findByText('Care completion');
    await waitFor(() => expect(chartInstances[0]).toBeDefined());
    const spo2Chart = chartInstances[0];
    const labels = spo2Chart.config.data.datasets.map(d => d.label);
    expect(labels).toEqual(['High', 'Low', 'SpO2 avg']);
    expect(spo2Chart.config.data.datasets[0].fill).toBe('+1');
    // Seven points whatever the API returned, so a missing day stays a gap.
    expect(spo2Chart.config.data.datasets[2].data).toHaveLength(7);
    expect(spo2Chart.config.data.datasets[2].data[2]).toBeNull();
  });

  it('can drop the range band when it swamps the line', async () => {
    setup();
    await screen.findByText('Care completion');
    const bands = () => chartInstances[chartInstances.length - 1]; // last built chart
    fireEvent.click(screen.getByLabelText('Daily range'));
    await waitFor(() => {
      const spo2 = chartInstances.slice().reverse().find(c => c.config.data.datasets.some(d => d.label === 'SpO2 avg'));
      expect(spo2.config.data.datasets.map(d => d.label)).toEqual(['SpO2 avg']);
    });
    expect(bands()).toBeTruthy();
  });

  it('marks the configured alarm and the day that went under it', async () => {
    setup();
    await screen.findByText('Care completion');
    // The alarm thresholds come from a second fetch (/api/settings) and the
    // charts rebuild when they land, so the first instance built may predate
    // them. Read the latest chart per vital and wait for the annotations.
    const latest = (label) => chartInstances.slice().reverse()
      .find(c => c.config.data.datasets.some(d => d.label === `${label} avg`));
    await waitFor(() => {
      const ann = latest('SpO2').config.options.plugins.annotation.annotations;
      expect(ann.alarm).toMatchObject({ yMin: 90 });
      expect(ann.worst).toMatchObject({ yValue: 55 });
    });
    // Heart rate has no configured alarm on this page, so no line.
    expect(latest('Heart rate').config.options.plugins.annotation.annotations.alarm).toBeUndefined();
  });

  it('splits care into medications and care tasks, and keeps adherence amber', async () => {
    setup();
    await screen.findByText('Care completion');
    expect(screen.getByText('Medications')).toBeInTheDocument();
    expect(screen.getByText('Care tasks')).toBeInTheDocument();
    expect(document.querySelectorAll('.wk-seg.warn').length).toBeGreaterThan(0);
    expect(document.querySelectorAll('.wk-seg.breach')).toHaveLength(0);
  });

  it('shows each review in the full bar but leaves it out of completed fractions', async () => {
    body = payload({ compliance: {
      medications: { total_scheduled: 4, on_time: 2, late: 1, needs_review: 1 },
      care_tasks: { total_scheduled: 4, completed: 1, skipped: 2, needs_review: 1 },
      overall_pct: 100,
    } });
    setup();
    await screen.findByText('Care completion');
    expect(document.querySelector('[data-stat="care"]')).toHaveTextContent('4 of 4 · 2 skipped · Needs review: 2');
    expect(screen.getByText('100% completed')).toHaveClass('rpt-warn');
    for (const [label, count, width] of [['Medications', '3 of 3', '25%'], ['Care tasks', '1 of 1', '25%']]) {
      const group = within(screen.getByText(label).closest('.wk-group'));
      expect(group.getByText(count)).toBeInTheDocument();
      expect(group.getByTitle('Needs review: 1')).toHaveStyle({ width });
      expect(group.getByText('Needs review')).toHaveTextContent('Needs review 1');
    }
  });

  it('keeps a review-only week ungraded on screen, in print and on the clipboard', async () => {
    body = payload({ compliance: {
      medications: { total_scheduled: 2, needs_review: 2 },
      care_tasks: { total_scheduled: 1, needs_review: 1 },
      overall_pct: null,
    } });
    const writeText = vi.fn(async () => {});
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    const print = vi.spyOn(window, 'print').mockImplementation(() => {});
    setup();
    const card = (await screen.findByText('Care completion')).closest('section');
    const tile = document.querySelector('[data-stat="care"]');
    expect(tile).toHaveTextContent('Needs review: 3');
    expect(tile).not.toHaveTextContent(/0%|0 of|Nothing scheduled/);
    fireEvent.click(screen.getByText('Print summary'));
    expect(print).toHaveBeenCalledOnce();
    expect(card).not.toHaveTextContent(/0%|0 of|missed|skipped|completed/i);
    expect(within(card).getByTitle('Needs review: 2')).toHaveStyle({ width: '100%' });
    expect(within(card).getByTitle('Needs review: 1')).toHaveStyle({ width: '100%' });
    expect(card).toHaveTextContent('Needs review 2');
    expect(card).toHaveTextContent('Needs review 1');
    fireEvent.click(screen.getByText('Share summary'));
    await screen.findByText('Copied to clipboard');
    expect(writeText.mock.calls[0][0].split('\n')).toContain('Care: Needs review: 2 medications, 1 care task');
  });

  it('names the busiest alert day', async () => {
    setup();
    await screen.findByText('Alert activity');
    expect(screen.getByText(/Busiest Thu May 21 · 58 triggers/)).toBeInTheDocument();
  });

  it('says a section is empty rather than drawing an empty chart', async () => {
    body = payload({ nutrition: { daily: [], goals: {}, avg_calories: null, avg_fluid_ml: null } });
    setup();
    expect(await screen.findByText('No meals logged this week')).toBeInTheDocument();
    expect(screen.getByText('Nothing logged')).toBeInTheDocument();
  });

  it('lists overdue equipment', async () => {
    body = payload({ equipment_due: [{ name: 'Trach Tube', due_date: '2026-07-10', days_overdue: 39 }] });
    setup();
    expect(await screen.findByText('Trach Tube')).toBeInTheDocument();
    expect(screen.getByText('39d overdue')).toBeInTheDocument();
  });

  it('sends a vital to day over day', async () => {
    setup();
    await screen.findByText('Care completion');
    fireEvent.click(screen.getAllByText('Compare days')[0]);
    expect(navigate).toHaveBeenCalledWith('/care/reports/day-over-day?vital=spo2');
  });

  it('copies the week when the device cannot share', async () => {
    const writeText = vi.fn(async () => {});
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    setup();
    await screen.findByText('Share summary');
    fireEvent.click(screen.getByText('Share summary'));
    await waitFor(() => expect(writeText).toHaveBeenCalled());
    const text = writeText.mock.calls[0][0];
    expect(text).toContain('Profile A · Week of May 20–26, 2026');
    expect(text).toContain('SpO2: avg 96.6% · range 55–100% (under the 90% alarm)');
    expect(await screen.findByText('Copied to clipboard')).toBeInTheDocument();
  });

  it('removes A’s data and print/share actions from the first B commit until B loads', async () => {
    const writeText = vi.fn();
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    const print = vi.spyOn(window, 'print').mockImplementation(() => {});
    const { commits, refresh } = watchWeek();
    await screen.findByText('180 triggers');
    const copyButton = screen.getByText('Share summary');
    const printButton = screen.getByText('Print summary');
    fireEvent.click(screen.getByLabelText('Daily range'));

    const pending = Promise.withResolvers();
    fetch.mockReturnValueOnce(pending.promise);
    selectedPatient = { id: 3, first_name: 'Profile', last_name: 'B' };
    commits.length = 0;
    refresh();
    expect(fetch.mock.lastCall[0]).toContain('patient_id=3');
    await act(async () => { fireEvent.click(copyButton); fireEvent.click(printButton); });
    expect.soft(writeText.mock.calls).toEqual([]);
    expect.soft(print).not.toHaveBeenCalled();
    expect(commits[0]).toBe(false);
    expect(screen.queryByText('180 triggers')).not.toBeInTheDocument();
    expect(screen.getByText('Loading…')).toBeInTheDocument();
    expect(screen.queryByText(/vitals recorded$/)).not.toBeInTheDocument();

    const next = payload({
      alerts: { total: 7, daily_counts: [] },
      compliance: { care_tasks: { total_scheduled: 2, completed: 2 }, overall_pct: 100 },
    });
    await act(async () => pending.resolve({ ok: true, json: async () => next }));
    expect(screen.getByText('7 triggers')).toBeInTheDocument();
    expect(screen.getByLabelText('Daily range')).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(screen.getByText('Print summary'));
    expect(print).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByText('Share summary'));
    await screen.findByText('Copied to clipboard');
    expect(writeText.mock.calls[0][0]).toContain('Profile B · Week of May 20–26, 2026');
    expect(writeText.mock.calls[0][0]).toContain('Care: 2 of 2 completed (100%)');
    expect(writeText.mock.calls[0][0]).toContain('Alert triggers: 7');
    expect(writeText.mock.calls[0][0]).not.toContain('Alert triggers: 180');

    selectedPatient = null;
    refresh();
    expect(screen.getByText(/Whose weekly summary/)).toBeInTheDocument();
    expect(screen.queryByText('May 20–26, 2026')).not.toBeInTheDocument();
    expect(document.querySelector('canvas, .rpt-actions, .wk-shared')).toBeNull();
  });

  it('hides the previous week and ignores a late clipboard confirmation after navigating', async () => {
    const copied = Promise.withResolvers();
    vi.stubGlobal('navigator', { clipboard: { writeText: vi.fn(() => copied.promise) } });
    const { commits } = watchWeek();
    fireEvent.click(await screen.findByText('Share summary'));
    const pending = Promise.withResolvers();
    fetch.mockReturnValueOnce(pending.promise);
    commits.length = 0;
    fireEvent.click(screen.getByLabelText('Previous week'));
    expect(commits[0]).toBe(false);
    expect(fetch.mock.lastCall[0]).toContain('end_date=2026-05-19');
    expect.soft(screen.queryByText('May 20–26, 2026')).not.toBeInTheDocument();
    expect.soft(document.querySelector('.rpt-stats, canvas, .rpt-actions')).toBeNull();
    const next = { period: { start: '2026-05-13', end: '2026-05-19' }, alerts: { total: 4 } };
    await act(async () => pending.resolve({ ok: true, json: async () => next }));
    expect(screen.getByText('May 13–19, 2026')).toBeInTheDocument();
    await act(async () => copied.resolve());
    expect(screen.queryByText('Copied to clipboard')).not.toBeInTheDocument();
    expect(screen.getByText('4 triggers')).toBeInTheDocument();
  });

  it('aborts obsolete requests and ignores late successes and errors on A → B → A and unmount', async () => {
    const requests = [];
    fetch.mockImplementation((url, options) => {
      if (url.includes('/api/settings')) return Promise.resolve({ ok: true, json: async () => SETTINGS });
      const pending = Promise.withResolvers();
      requests.push({ ...pending, signal: options?.signal });
      return pending.promise; // Deliberately resolves even when aborted.
    });
    const { rerender, unmount } = setup();
    const original = selectedPatient;
    selectedPatient = { id: 3 };
    rerender(<AdminV2ReportsWeekly />);
    selectedPatient = original;
    rerender(<AdminV2ReportsWeekly />);
    const [oldA, b, freshA] = requests;
    await act(async () => oldA.resolve({ ok: true, json: async () => body }));
    expect(screen.getByText('Loading…')).toBeInTheDocument();
    await act(async () => freshA.resolve({ ok: true, json: async () => payload({ alerts: { total: 9 } }) }));
    await act(async () => b.reject(new Error('Obsolete failure')));
    expect(screen.getByText('9 triggers')).toBeInTheDocument();
    expect(screen.queryByText('Obsolete failure')).not.toBeInTheDocument();
    expect.soft(oldA.signal?.aborted).toBe(true);
    expect.soft(b.signal?.aborted).toBe(true);
    fireEvent.click(screen.getByLabelText('Previous week'));
    unmount();
    expect(requests[3].signal?.aborted).toBe(true);
    await act(async () => requests[3].reject(new Error('Unmounted')));
  });

  it('surfaces a failed week', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url) => {
      if (String(url).includes('/api/settings')) return { ok: true, json: async () => SETTINGS };
      return { ok: false, status: 500, json: async () => ({ detail: 'Weekly failed' }) };
    }));
    setup();
    expect(await screen.findByText('Weekly failed')).toBeInTheDocument();
  });
});
