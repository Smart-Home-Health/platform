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
import { expect, test } from '@playwright/test';

test.use({ hasTouch: true, locale: 'en-US', timezoneId: 'UTC' });

test('four care profiles stack on phones, then share rows on a tablet', async ({ page }) => {
  test.setTimeout(90_000);
  const people = ['Robin', 'Avery', 'Sam', 'Morgan'].map((first_name, index) => ({
    id: index + 1, first_name, last_name: 'Green', name: first_name + ' Green',
    date_of_birth: '1999-01-05', status: 'active', is_active: true,
    has_pulse_ox: index === 0, has_camera: index === 0,
    due_counts: { medications: index === 0 ? 4 : 0, nutrition: 1, tasks: 0, equipment: 0 },
  }));
  const timestamp = '2026-12-08T18:02:00Z';
  const equipmentQueries = [];
  const monitoringQueries = [];
  let cameraId;
  await page.clock.setFixedTime(new Date('2026-12-08T18:05:00Z'));
  await page.addInitScript(() => sessionStorage.setItem('adminSelectedPatientId', '4'));
  await page.routeWebSocket('**/ws/sensors', () => {});
  await page.route('**/api/**', route => {
    const { pathname: path, searchParams } = new URL(route.request().url());
    if (path === '/api/equipment') equipmentQueries.push(searchParams.get('patient_id'));
    if (path === '/api/monitoring/alerts') monitoringQueries.push(searchParams.get('patient_id'));
    const camera = path.match(/^\/api\/integrations\/frigate\/patient\/(\d+)\/live$/);
    if (camera) {
      cameraId = camera[1];
      return route.fulfill({ json: { camera: 'Bedroom' } });
    }
    const data = {
      '/api/auth/first-run': { is_first_run: false },
      '/api/auth/session': { user_id: 1, account_id: 1, is_system_admin: true },
      '/api/patients': people,
      '/api/dashboard/summary': { patients: people, summary: {
        total_patients: 4, active_patients: 4, medications_due: 4, nutrition_due: 4, tasks_due: 0, equipment_due: 0,
      } },
      '/api/dashboard/patient-readings': { 1: { spo2: 92, bpm: 103, ts: timestamp, spo2_alarm: true } },
    };
    return route.fulfill({ json: data[path] || [] });
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/care');
  const heading = page.getByRole('heading', { name: 'People (4)' });
  await expect(heading).toBeVisible();
  const header = page.locator('header').filter({ has: heading });
  await expect(header.getByText('Connected', { exact: true })).toBeVisible();
  await expect(header.getByText('Synced 6:05 PM', { exact: true })).toBeVisible();
  const totals = page.locator('dl[aria-label="Total due"]');
  await expect(totals.locator('dd')).toHaveText(['4', '4', '0', '0']);
  const cards = page.getByRole('article');
  await expect(cards).toHaveCount(4);
  const first = cards.first();
  await expect(first.getByRole('link', { name: /92%/ })).toHaveAttribute('href', '/live?patient=1');
  await expect(first.getByText(/6:02 PM/)).toBeVisible();
  const alert = first.getByRole('link', { name: /SpO₂ alert/i });
  await expect(alert).toBeVisible();
  await expect(alert).toHaveAttribute('href', '/care/monitoring?patient=1');
  const alertHref = await alert.getAttribute('href');
  await expect(cards.nth(1).getByText(/SpO₂ alert/i)).toHaveCount(0);
  for (const [label, route] of [
    ['Meds', '/care/medications/schedule'], ['Nutrition', '/care/nutrition'],
    ['Tasks', '/care/care-tasks/schedule'], ['Equipment', '/care/equipment'],
  ]) {
    await expect(first.getByRole('link', { name: new RegExp(label, 'i') }))
      .toHaveAttribute('href', route + '?patient=1');
  }
  expect((await cards.nth(1).boundingBox()).height).toBeLessThanOrEqual(150);

  for (const width of [320, 390, 820]) {
    await page.setViewportSize({ width, height: 844 });
    if (width === 820) {
      // Measure the tablet's initial layout with the sidebar fully open.
      await page.reload();
      await expect(cards).toHaveCount(4);
    }
    const [a, b, c, d] = await cards.evaluateAll(nodes => nodes.map(node => {
      const { x, y, right, bottom } = node.getBoundingClientRect();
      return { x, y, right, bottom };
    }));
    if (width === 820) {
      expect(b.y).toBe(a.y);
      expect(b.x).toBeGreaterThanOrEqual(a.right);
      expect(c.y).toBeGreaterThanOrEqual(a.bottom);
      expect(d.y).toBe(c.y);
    } else {
      expect([b.x, c.x, d.x]).toEqual([a.x, a.x, a.x]);
      expect(b.y).toBeGreaterThanOrEqual(a.bottom);
      expect(c.y).toBeGreaterThanOrEqual(b.bottom);
      expect(d.y).toBeGreaterThanOrEqual(c.bottom);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }

  await page.setViewportSize({ width: 320, height: 740 });
  await first.getByRole('button', { name: 'Open camera for Robin Green' }).tap();
  await expect(page.getByRole('dialog')).toContainText('Bedroom');
  expect(cameraId).toBe('1');
  await page.getByRole('dialog').getByRole('button', { name: 'Back' }).tap();
  const more = first.getByRole('button', { name: 'Open sections for Robin Green' });
  await more.tap();
  const sections = page.getByRole('dialog', { name: 'Robin Green' });
  await expect(sections.getByRole('link', { name: 'Calendar' })).toHaveAttribute('href', '/care/calendar?patient=1');
  await page.keyboard.press('Escape');
  await expect(sections).toHaveCount(0);
  await expect(more).toBeFocused();
  await first.getByRole('link', { name: /Equipment/i }).tap();
  await expect(page).toHaveURL(/\/care\/equipment\?patient=1$/);
  await expect.poll(() => equipmentQueries).toContain('1');
  expect(equipmentQueries).not.toContain('4');

  // Opening the alert link directly starts a new document with profile 4 restored.
  await page.goto(alertHref);
  await expect(page.getByText('Alerts and pulse oximetry for Robin Green')).toBeVisible();
  await expect.poll(() => monitoringQueries).toContain('1');
  expect(monitoringQueries.every(id => id === '1')).toBe(true);
});
