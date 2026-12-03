# Smart Home Health
# Copyright (C) 2026 John Carty
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""Calendar coverage closes only eligible occurrences and never writes a clinical log."""
import asyncio
from datetime import datetime, timedelta, timezone

from crud.calendar_coverage import reconcile_before_calendar_change
from crud.schedule_status import get_schedule_status
from models.calendar_coverage import CalendarCoverage, CalendarCoverageCursor
from models.care_calendar import CalendarEntry
from schemas.care_task import CareTask
from schemas.care_task_log import CareTaskLog
from schemas.care_task_schedule import CareTaskSchedule
from schemas.medication_log import MedicationLog
from schemas.nutrition_intake import NutritionIntake
from schemas.nutrition_schedule import NutritionSchedule


def _schedules(db, patient_id, saved):
    task = CareTask(name='Morning care', patient_id=patient_id, created_at=saved, updated_at=saved)
    db.add(task)
    db.flush()
    task_schedule = CareTaskSchedule(care_task_id=task.id, patient_id=patient_id,
                                     cron_expression='0 8-11 * * *', created_at=saved, updated_at=saved)
    feed = NutritionSchedule(name='Lunch feed', patient_id=patient_id, schedule_type='meal',
                             cron_expression='0 8-11 * * *', created_at=saved, updated_at=saved)
    db.add_all([task_schedule, feed])
    return task_schedule, feed


def _entry(db, patient_id, saved, assignee, starts, ends, categories, repeat='none'):
    entry = CalendarEntry(patient_id=patient_id, title='Day nursing', kind='nursing',
                          starts_at=starts.replace(tzinfo=None), ends_at=ends.replace(tzinfo=None),
                          timezone='UTC', repeat=repeat, user_id=assignee, requires_assignee=assignee is not None,
                          auto_complete=categories, categories=categories, created_at=saved, updated_at=saved)
    db.add(entry)
    db.flush()
    return entry


def test_due_boundaries_retry_manual_precedence_and_reopen(
    db_session, patient, admin_user, admin_client, account, client, monkeypatch,
):
    db = db_session
    start = datetime(2026, 3, 18, 8, tzinfo=timezone.utc)
    saved = start - timedelta(hours=1)
    task, feed = _schedules(db, patient.id, saved)
    entry = _entry(db, patient.id, saved, admin_user.id, start, start + timedelta(hours=3),
                   ['nutrition', 'care_tasks'])
    db.commit()
    # Manual charting precedes the worker on the 08:00 task.
    db.add(CareTaskLog(patient_id=patient.id, care_task_id=task.care_task_id, schedule_id=task.id,
                       scheduled_time=start.replace(tzinfo=None), status='skipped', is_scheduled=True,
                       completed_at=start, created_at=start, performed_by=admin_user.id))
    db.commit()
    assert reconcile_before_calendar_change(db, patient.id, start - timedelta(seconds=1)) == set()
    assert reconcile_before_calendar_change(db, patient.id, start) == {'nutrition'}
    as_of = start + timedelta(hours=1)
    assert reconcile_before_calendar_change(db, patient.id, as_of) == {'nutrition', 'care_tasks'}
    assert reconcile_before_calendar_change(db, patient.id, as_of) == set()
    db.commit()
    all_coverage = db.query(CalendarCoverage).filter_by(patient_id=patient.id)
    assert all_coverage.count() == 3
    assert db.query(NutritionIntake).filter_by(patient_id=patient.id).count() == 0
    assert db.query(CareTaskLog).filter_by(patient_id=patient.id).count() == 1
    assert db.query(MedicationLog).filter_by(patient_id=patient.id).count() == 0
    assert all_coverage.filter(CalendarCoverage.scheduled_time > as_of).count() == 0
    snap = get_schedule_status(db, patient.id, as_of)
    assert not snap['due_now']
    assert sorted(i['name'] for i in snap['upcoming']) == ['Lunch feed', 'Morning care']

    url = f'/api/schedule/daily?patient_id={patient.id}&target_date={start.date()}'
    day = admin_client.get(url).json()
    feed_row = next(row for row in day['nutrition'] if row['hour'] == 8)
    task_row = next(row for row in day['care_tasks'] if row['hour'] == 8)
    assert task_row['completed'] and task_row['status'] == 'skipped'
    assert not task_row.get('calendar_coverage')
    assert feed_row['completed'] and feed_row['status'] == 'covered'
    assert feed_row['log_id'] is None and feed_row['completed_by'] is None
    assert feed_row['responsible_user_id'] == admin_user.id
    assert feed_row['calendar_coverage']['can_reopen']

    # A later actual intake appears as clinical evidence in preference to the rule.
    manual = admin_client.post('/api/schedule/complete/nutrition', json=dict(
        patient_id=patient.id, schedule_id=feed.id, scheduled_time=as_of.isoformat(),
        completed_at=as_of.isoformat(), amount=50, amount_unit='ml', early_override=True,
    ))
    assert manual.json()['success']
    charted = next(row for row in admin_client.get(url).json()['nutrition'] if row['hour'] == 9)
    assert charted['log_id'] and not charted.get('calendar_coverage')
    assert db.query(NutritionIntake).filter_by(patient_id=patient.id).one().amount == 50

    # The source can be removed; already covered occurrences retain provenance.
    publications = []
    def record_publication(kind, pid):
        assert asyncio.get_running_loop().is_running()
        publications.append((kind, pid))
    monkeypatch.setattr('modules.calendar_coverage.publish_due_counts_changed', record_publication)
    monkeypatch.setattr('crud.calendar_coverage.utc_now', lambda: start + timedelta(hours=4))
    assert admin_client.delete(f'/api/patients/{patient.id}/calendar/{entry.id}').status_code == 204
    day = admin_client.get(url).json()
    assert set(publications) == {('nutrition', patient.id), ('care_tasks', patient.id)}
    publications.clear()
    saved_row = next(row for row in day['nutrition'] if row['hour'] == 8)
    assert saved_row['calendar_coverage']['title'] == 'Day nursing'
    assert saved_row['calendar_coverage']['entry_id'] is None
    assert all_coverage.filter(CalendarCoverage.scheduled_time >= start + timedelta(hours=3)).count() == 0
    coverage_id = saved_row['calendar_coverage']['id']
    reopen = f'/api/patients/{patient.id}/calendar/coverage/{coverage_id}/reopen'

    # The locked display can see the scheduling status, but not the calendar or the user.
    from routes.auth import create_access_token
    original_token = client.headers['Authorization']
    token = create_access_token(user=admin_user, account=account, auth_level='full', read_restricted=True)
    client.headers['Authorization'] = f'Bearer {token}'
    hidden = next(row for row in client.get(url).json()['nutrition'] if row['hour'] == 8)
    assert hidden['status'] == 'covered'
    assert not hidden.get('calendar_coverage') and not hidden.get('responsible_user_name')
    assert client.post(reopen).status_code == 403
    client.headers['Authorization'] = original_token

    for _ in range(2):
        assert admin_client.post(reopen).status_code == 204
    assert publications == [('nutrition', patient.id)]
    assert not next(row for row in admin_client.get(url).json()['nutrition'] if row['hour'] == 8)['completed']


def test_calendar_edit_reconciles_before_retarget_and_never_fills_prior_firings(
    db_session, admin_client, admin_user, patient, monkeypatch,
):
    db = db_session
    start = datetime(2026, 3, 18, 8, tzinfo=timezone.utc)
    # Enabled at 08:30. The next firings are 09:00 and 10:00.
    saved = start + timedelta(minutes=30)
    task, _ = _schedules(db, patient.id, start - timedelta(hours=1))
    entry = _entry(db, patient.id, saved, admin_user.id, start, start + timedelta(hours=3), ['care_tasks'])
    db.commit()
    edit_at = start + timedelta(hours=1, minutes=30)
    monkeypatch.setattr('crud.calendar_coverage.utc_now', lambda: edit_at)
    publications = []
    monkeypatch.setattr('modules.calendar_coverage.publish_due_counts_changed', lambda *args: publications.append(args))
    response = admin_client.put(f'/api/patients/{patient.id}/calendar/{entry.id}', json={
        'title': 'Home today', 'kind': 'appointment', 'starts_at': '2026-03-18T08:00',
        'ends_at': '2026-03-18T11:00', 'timezone': 'UTC',
    })
    assert response.status_code == 200, response.text
    assert publications == [('care_tasks', patient.id)]
    rows = db.query(CalendarCoverage).filter_by(patient_id=patient.id).all()
    assert [(r.care_task_schedule_id, r.scheduled_time, r.title) for r in rows] == [
        (task.id, start + timedelta(hours=1), 'Day nursing'),
    ]
    assert reconcile_before_calendar_change(db, patient.id, start + timedelta(hours=3)) == set()
    assert db.get(CalendarCoverageCursor, patient.id).checked_at > edit_at


def test_resume_reconciles_across_days_and_updates_all_due_views(db_session, patient, admin_client, monkeypatch):
    """Worker restarts at the committed cursor even when nobody visited the board."""
    from crud.scheduling import get_care_task_schedule_counts, get_nutrition_schedule_counts

    db = db_session
    start = datetime(2026, 3, 17, 8, tzinfo=timezone.utc)
    now = start + timedelta(days=1, minutes=5)
    saved = start - timedelta(hours=1)
    _schedules(db, patient.id, saved)
    _entry(db, patient.id, saved, None, start, start + timedelta(hours=3), ['care_tasks', 'nutrition'], repeat='daily')
    db.commit()
    monkeypatch.setattr('utils.datetime_utils.utc_now', lambda: now)
    monkeypatch.setattr('utils.datetime_utils.utc_today', lambda: now.date())
    monkeypatch.setattr('crud.medications.utc_now', lambda: now)
    monkeypatch.setattr('crud.care_tasks.utc_now', lambda: now)
    def counts():
        return [fn(db, patient_id=patient.id)['due'] for fn in (
            get_care_task_schedule_counts, get_nutrition_schedule_counts,
        )]

    before = counts()
    reconcile_before_calendar_change(db, patient.id, start + timedelta(minutes=1))
    db.commit()
    db.expire_all()
    # After a day offline: 3 occurrences yesterday plus the 08:00 today for each schedule.
    reconcile_before_calendar_change(db, patient.id, now)
    db.commit()
    assert counts() == [n - 4 for n in before]
    assert db.query(CalendarCoverage).filter_by(patient_id=patient.id).count() == 8
    day = admin_client.get(f'/api/care-tasks/day?patient_id={patient.id}').json()
    assert len([i for i in day['items'] if i['status'] == 'covered' and i['completed']]) == 4
    assert all(i.get('calendar_coverage') for i in day['items'] if i['status'] == 'covered')
    overdue = admin_client.get(f'/api/care-tasks/overdue?patient_id={patient.id}').json()['overdue_tasks']
    assert [i['scheduled_time'] for i in overdue] == [(start + timedelta(hours=3)).isoformat()]


def test_sweeper_publishes_changes_and_finishes_an_inflight_tick_on_shutdown(monkeypatch):
    from modules import calendar_coverage

    async def exercise():
        stopping = asyncio.Event()
        loop = asyncio.get_running_loop()
        published = []
        def sweep():
            loop.call_soon_threadsafe(stopping.set)
            return [('nutrition', 7)]
        monkeypatch.setattr(calendar_coverage, '_sweep', sweep)
        monkeypatch.setattr(calendar_coverage, 'publish_due_counts_changed', lambda *args: published.append(args))
        await asyncio.wait_for(calendar_coverage.calendar_coverage_loop(stopping), timeout=4)
        assert published == [('nutrition', 7)]

    asyncio.run(exercise())
