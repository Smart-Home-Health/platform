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
"""Patient calendar, recurring assignments and point-in-time responsibility lookup."""
from datetime import date, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import AwareDatetime
from sqlalchemy.orm import Session

from crud.calendar_entries import (
    calendar_listing, create_calendar_entry, delete_calendar_entry, entry_record, update_calendar_entry,
)
from crud.care_calendar import allowed_calendar_access, calendar_windows, category_options, resolve_window
from db import get_db
from dependencies import get_current_account_id, get_current_user, require_full_auth, require_permission, require_read_access
from modules.calendar_coverage import publish_coverage_changes
from schemas.care_calendar import CalendarForm
from utils.datetime_utils import utc_now

router = APIRouter(prefix='/api/patients/{patient_id}/calendar', tags=['Care calendar'],
                   dependencies=[Depends(require_read_access), Depends(require_full_auth),
                                 Depends(require_permission('calendar.read'))])


def calendar_access(patient_id: int, db: Session = Depends(get_db), user=Depends(get_current_user),
                    account_id=Depends(get_current_account_id)):
    if user.account_id != account_id:
        raise HTTPException(404, 'Care profile not found')
    read, write = allowed_calendar_access(db, patient_id, user)
    if not read:
        raise HTTPException(404, 'Care profile not found')
    return write


def require_write(can_write=Depends(calendar_access)):
    if not can_write:
        raise HTTPException(403, 'Calendar management permission required')


@router.get('')
def list_calendar(patient_id: int, start: date | None = None, end: date | None = None,
                  db: Session = Depends(get_db), user=Depends(get_current_user),
                  can_write=Depends(calendar_access)):
    return {**calendar_listing(db, patient_id, user.account_id, start, end), 'can_write': can_write}


@router.get('/responsibility', dependencies=[Depends(calendar_access)])
def responsibility(patient_id: int, category: str, at: AwareDatetime | None = None,
                   db: Session = Depends(get_db), user=Depends(get_current_user)):
    if category not in category_options(db, user.account_id):
        raise HTTPException(422, 'Choose an available care category.')
    at = at or utc_now()
    if at.year in (1, 9999):
        raise HTTPException(422, 'Choose a calendar date between years 2 and 9998.')
    windows = calendar_windows(db, patient_id, at, at + timedelta(microseconds=1), eligible_only=True)
    window = resolve_window(windows, category, at)
    entry = window.entry if window else None
    assignee = entry.user if entry else None
    return dict(user_id=assignee.id if assignee else None,
                user_name=(assignee.full_name or assignee.username) if assignee else None,
                entry_id=entry.id if entry else None,
                auto_complete=bool(window and window.covers_automatically(category)))


def _commit_calendar_change(db, background, patient_id, changed):
    db.commit()
    if changed:
        background.add_task(publish_coverage_changes, patient_id, changed)


@router.post('', status_code=201, dependencies=[Depends(require_write)])
def create_entry(patient_id: int, form: CalendarForm, background: BackgroundTasks,
                 db: Session = Depends(get_db), user=Depends(get_current_user)):
    entry, changed = create_calendar_entry(db, patient_id, user.account_id, form)
    _commit_calendar_change(db, background, patient_id, changed)
    return entry_record(entry)


@router.put('/{entry_id}', dependencies=[Depends(require_write)])
def update_entry(patient_id: int, entry_id: int, form: CalendarForm, background: BackgroundTasks,
                 db: Session = Depends(get_db), user=Depends(get_current_user)):
    entry, changed = update_calendar_entry(db, patient_id, user.account_id, entry_id, form)
    _commit_calendar_change(db, background, patient_id, changed)
    return entry_record(entry)


@router.delete('/{entry_id}', status_code=204, dependencies=[Depends(require_write)])
def delete_entry(patient_id: int, entry_id: int, background: BackgroundTasks, db: Session = Depends(get_db)):
    _, changed = delete_calendar_entry(db, patient_id, entry_id)
    _commit_calendar_change(db, background, patient_id, changed)


@router.post('/coverage/{coverage_id}/reopen', status_code=204, dependencies=[Depends(require_write)])
def reopen_covered_occurrence(patient_id: int, coverage_id: int, background: BackgroundTasks,
                              db: Session = Depends(get_db), user=Depends(get_current_user)):
    from models.calendar_coverage import CalendarCoverage

    record = db.query(CalendarCoverage).filter_by(id=coverage_id, patient_id=patient_id).with_for_update().first()
    if record is None:
        raise HTTPException(404, 'Calendar coverage not found')
    if record.dismissed_at is None:
        category = 'nutrition' if record.nutrition_schedule_id is not None else 'care_tasks'
        record.dismissed_at = utc_now()
        record.dismissed_by = user.id
        _commit_calendar_change(db, background, patient_id, {category})
