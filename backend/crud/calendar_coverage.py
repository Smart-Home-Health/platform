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
"""Apply calendar responsibility to due occurrences without charting clinical events."""
from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import joinedload

from crud.care_calendar import allowed_calendar_access, calendar_windows, resolve_window
from crud.patients import patient_account_scope
from models.calendar_coverage import CalendarCoverage, CalendarCoverageCursor
from models.care_calendar import CalendarEntry
from schemas.care_task import CareTask
from schemas.care_task_schedule import CareTaskSchedule
from schemas.nutrition_schedule import NutritionSchedule
from schemas.patient import Patient
from utils.datetime_utils import make_utc, resolve_tz_for_patient, utc_now

EPSILON = timedelta(microseconds=1)


def automatic_entries(db):
    return db.query(CalendarEntry).filter(func.json_array_length(CalendarEntry.auto_complete) > 0)


def _scheduled_candidates(db, patient_id, kind):
    if kind == 'nutrition':
        for schedule in db.query(NutritionSchedule).filter_by(patient_id=patient_id, is_active=True):
            yield schedule, kind, make_utc(schedule.updated_at or schedule.created_at)
        return
    schedules = db.query(CareTaskSchedule).join(CareTask).options(
        joinedload(CareTaskSchedule.care_task)
    ).filter(
        CareTaskSchedule.active.is_(True), CareTask.active.is_(True),
        (CareTaskSchedule.patient_id == patient_id) | CareTaskSchedule.patient_id.is_(None),
        (CareTask.patient_id == patient_id) | CareTask.patient_id.is_(None),
        patient_account_scope(db, CareTask, patient_id),
    )
    for schedule in schedules:
        task = schedule.care_task
        effective = max(make_utc(schedule.updated_at or schedule.created_at), make_utc(task.updated_at or task.created_at))
        yield schedule, task_category(task.category_id), effective


def task_category(category_id):
    return f'care_task:{category_id}' if category_id is not None else 'care_tasks'


def _cover_range(db, patient_id, start, stop, now):
    # Import locally because the schedule loaders decorate their results with
    # existing calendar coverage before merging reminder and feed timing.
    from crud.reminder_timeline import timeline_rows

    windows = calendar_windows(db, patient_id, start, stop, eligible_only=True)
    keys = {key for window in windows for key in window.entry.auto_complete}
    changed = set()
    tz = resolve_tz_for_patient(db, patient_id)
    first_day = start.astimezone(tz).date()
    last_day = (stop - EPSILON).astimezone(tz).date()
    days = [first_day + timedelta(days=n) for n in range((last_day - first_day).days + 1)]
    for kind, relevant in (
        ('nutrition', 'nutrition' in keys),
        ('care_tasks', any(k == 'care_tasks' or k.startswith('care_task:') for k in keys)),
    ):
        if not relevant:
            continue
        schedules = {schedule.id: (category, saved) for schedule, category, saved in
                     _scheduled_candidates(db, patient_id, kind)}
        if not schedules:
            continue
        schedule_col = 'nutrition_schedule_id' if kind == 'nutrition' else 'care_task_schedule_id'
        # A feed's original care day can be yesterday when its start is moved
        # across midnight. The reminder timeline also loads distant snoozed slots.
        source_days = ([first_day - timedelta(days=1)] if kind == 'nutrition' else []) + days
        replan = True
        while replan:
            replan = False
            for row in timeline_rows(db, patient_id, kind, source_days, tz, now, strict=True):
                if (row.get('completed') or row.get('is_prn') or row.get('row_kind', 'schedule') != 'schedule'
                        or row.get('schedule_id') not in schedules):
                    continue
                slot = make_utc(row['scheduled_time'])
                due = make_utc(row.get('effective_time') or slot)
                category, saved = schedules[row['schedule_id']]
                if not (start <= due < stop) or slot < saved:
                    continue
                window = resolve_window(windows, category, due)
                if not window or not window.covers_automatically(category) or due < make_utc(window.entry.updated_at):
                    continue
                entry = window.entry
                write = insert(CalendarCoverage).values(
                    patient_id=patient_id, scheduled_time=slot, effective_time=due, recorded_at=now,
                    entry_id=entry.id, title=entry.title, user_id=entry.user_id,
                    **{schedule_col: row['schedule_id']},
                ).on_conflict_do_nothing()
                if db.execute(write).rowcount:
                    changed.add(kind)
                    # Closing an overdue feed can release the next managed feed
                    # during restart catch-up, before the cursor advances.
                    if row.get('managed_feed'):
                        replan = True
    return changed


def reconcile_before_calendar_change(db, patient_id, now=None):
    """Serialize writers and advance the durable cursor in the caller's transaction.

    Used by the periodic worker and before mutations of a rule. Restarting the
    service catches up from the last committed cursor. On first use only rules
    that have actually been saved can become effective.
    """
    db.query(Patient.id).filter_by(id=patient_id).with_for_update().one()
    now = make_utc(now) if now is not None else utc_now()
    earliest = automatic_entries(db).filter_by(patient_id=patient_id).with_entities(
        func.min(CalendarEntry.updated_at)
    ).scalar()
    if earliest is None:
        return set()
    cursor = db.get(CalendarCoverageCursor, patient_id, populate_existing=True)
    start = make_utc(earliest)
    if cursor:
        start = max(start, make_utc(cursor.checked_at))
    # The next interval starts exactly where this half-open interval ends.
    stop = now + EPSILON
    changed = set()
    while start < stop:
        chunk_end = min(start + timedelta(days=7), stop)
        changed.update(_cover_range(db, patient_id, start, chunk_end, now))
        start = chunk_end
    if cursor is None:
        db.add(CalendarCoverageCursor(patient_id=patient_id, checked_at=stop))
    elif make_utc(cursor.checked_at) < stop:
        cursor.checked_at = stop
    db.flush()
    return changed


def coverage_lookup(db, patient_id, kind, start, end, *, load_user=False):
    schedule_col = 'nutrition_schedule_id' if kind == 'nutrition' else 'care_task_schedule_id'
    query = db.query(CalendarCoverage).filter(
        CalendarCoverage.patient_id == patient_id, getattr(CalendarCoverage, schedule_col).isnot(None),
        CalendarCoverage.scheduled_time >= start, CalendarCoverage.scheduled_time < end,
        CalendarCoverage.dismissed_at.is_(None),
    )
    if load_user:
        query = query.options(joinedload(CalendarCoverage.user))
    return {(getattr(row, schedule_col), make_utc(row.scheduled_time)): row for row in query}


def mark_calendar_covered(db, patient_id, kind, rows, start, end):
    """Overlay a scheduling decision only on an otherwise open cron firing."""
    if not rows or patient_id is None or patient_id == -1:
        return
    lookup = coverage_lookup(db, patient_id, kind, start, end)
    for row in rows:
        if (row.get('completed') or row.get('is_completed') or row.get('is_prn')
                or row.get('row_kind', 'schedule') != 'schedule'):
            continue
        covered = lookup.get((row['schedule_id'], make_utc(row['scheduled_time'])))
        if covered is not None:
            row['completed'] = True
            row['status'] = 'covered'
            row['effective_time'] = make_utc(covered.effective_time or covered.scheduled_time)
            # A scheduling decision supplies no fluid measurement. Preserve the
            # existing water plan until actual intake is recorded.


def add_calendar_details(db, patient_id, items, user, *, item_type=None):
    """Decorate authorized schedule responses only. Covered rows retain their original source."""
    if not items or user is None or patient_id is None:
        return
    can_read, can_write = allowed_calendar_access(db, patient_id, user)
    if not can_read:
        return
    timed = []
    for row in items:
        at = row.get('scheduled_time')
        if at and row.get('schedule_id') and not row.get('is_prn'):
            due = row.get('effective_time') or at
            slot = make_utc(datetime.fromisoformat(at) if isinstance(at, str) else at)
            due = make_utc(datetime.fromisoformat(due) if isinstance(due, str) else due)
            timed.append((row, slot, due))
    if not timed:
        return
    start = min(slot for _, slot, _ in timed)
    end = max(slot for _, slot, _ in timed) + EPSILON
    windows = calendar_windows(db, patient_id, min(due for _, _, due in timed),
                               max(due for _, _, due in timed) + EPSILON, eligible_only=True)
    coverage = {}
    for row, slot, due in timed:
        kind = item_type or row['type']
        category = {'medication': 'medications', 'care_task': task_category(row.get('category_id')),
                    'nutrition': 'nutrition'}[kind]
        if row.get('status') == 'covered':
            if kind not in coverage:
                coverage[kind] = coverage_lookup(db, patient_id, kind, start, end, load_user=True)
            record = coverage[kind].get((row['schedule_id'], slot))
            if record is None:
                continue
            row['calendar_coverage'] = dict(id=record.id, entry_id=record.entry_id, title=record.title,
                                            user_id=record.user_id, can_reopen=can_write)
            person = record.user
        else:
            window = resolve_window(windows, category, due)
            person = window.entry.user if window else None
        if person is not None:
            row['responsible_user_id'] = person.id
            row['responsible_user_name'] = person.full_name or person.username
