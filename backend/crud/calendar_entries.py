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
"""Read and stage writes to a patient’s care calendar in the caller's transaction."""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException

from crud.calendar_coverage import reconcile_before_calendar_change
from crud.care_calendar import calendar_windows, category_options, eligible_users
from models.care_calendar import CalendarEntry
from models.users import User
from schemas.care_calendar import CalendarForm
from utils.datetime_utils import get_account_tz, utc_now


def entry_record(entry):
    return {'id': entry.id, 'requires_assignee': entry.requires_assignee,
            **{key: getattr(entry, key) for key in CalendarForm.model_fields}}


def _requires_assignee(db, patient_id, account_id, user_id, existing):
    if existing and user_id == existing.user_id:
        # A deleted nurse's NULL link must stay blocked during unrelated edits.
        # A revoked user's original link can also be retained for display.
        return existing.requires_assignee or user_id is not None
    members = eligible_users(db, patient_id, account_id).with_entities(User.id)
    if user_id is not None:
        if not members.filter(User.id == user_id).first():
            raise HTTPException(422, 'Choose someone with an active account and access to this care profile.')
        return True
    if existing and existing.user_id is not None:
        # Clearing an available user intentionally unassigns an optional shift.
        # Clearing an unavailable user preserves the need to find a replacement.
        return members.filter(User.id == existing.user_id).first() is None
    return False


def _validated_fields(db, patient_id, account_id, form, existing=None):
    values = form.model_dump()
    requires_assignee = _requires_assignee(db, patient_id, account_id, form.user_id, existing)
    if form.kind == 'responsibility' and not requires_assignee:
        raise HTTPException(422, 'Choose a user for this responsibility.')
    if set(form.categories) - category_options(db, account_id).keys():
        raise HTTPException(422, 'Choose an available care category.')
    try:
        zone = ZoneInfo(form.timezone) if form.timezone else get_account_tz(db, account_id)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(422, 'Choose a valid IANA time zone.')
    # A local clock reading in the spring-forward gap has no instant. Ask for
    # a valid anchor. Subsequent recurring windows follow the DST gap policy.
    for value in (form.starts_at, form.ends_at):
        projected = value.replace(tzinfo=zone).astimezone(timezone.utc).astimezone(zone)
        if projected.replace(tzinfo=None) != value:
            raise HTTPException(422, 'Choose a time that exists in this time zone.')
    values.update(timezone=str(zone), requires_assignee=requires_assignee,
                  weekdays=sorted(set(form.weekdays)), categories=list(dict.fromkeys(form.categories)),
                  auto_complete=list(dict.fromkeys(form.auto_complete)))
    return values


def get_calendar_entry(db, patient_id, entry_id, *, lock=False):
    query = db.query(CalendarEntry).filter_by(patient_id=patient_id, id=entry_id)
    if lock:
        query = query.with_for_update().populate_existing()
    entry = query.first()
    if entry is None:
        raise HTTPException(404, 'Calendar entry not found')
    return entry


def calendar_listing(db, patient_id, account_id, start=None, end=None):
    zone = get_account_tz(db, account_id)
    if start is None:
        today = utc_now().astimezone(zone).date()
        start = today - timedelta(days=today.weekday())
    if start.year in (1, 9999) or (end and end.year in (1, 9999)):
        raise HTTPException(422, 'Choose calendar dates between years 2 and 9998.')
    end = end or start + timedelta(days=7)
    if not 0 < (end - start).days <= 93:
        raise HTTPException(422, 'Choose a range of 1 to 93 days.')
    windows = calendar_windows(db, patient_id, datetime.combine(start, time.min, zone),
                               datetime.combine(end, time.min, zone))
    categories = category_options(db, account_id)
    users = eligible_users(db, patient_id, account_id).with_entities(User.id, User.full_name, User.username)
    return dict(start=start, end=end, timezone=str(zone),
                users=[{'id': member.id, 'name': member.full_name or member.username} for member in users],
                categories=[{'key': key, 'label': label} for key, label in categories.items()],
                occurrences=[{'entry': entry_record(window.entry), 'starts_at': window.starts_at,
                              'ends_at': window.ends_at} for window in windows])


def create_calendar_entry(db, patient_id, account_id, form: CalendarForm):
    changed = reconcile_before_calendar_change(db, patient_id)
    entry = CalendarEntry(patient_id=patient_id, **_validated_fields(db, patient_id, account_id, form))
    db.add(entry)
    db.flush()
    return entry, changed


def update_calendar_entry(db, patient_id, account_id, entry_id, form_or_changes: CalendarForm | dict):
    changed = reconcile_before_calendar_change(db, patient_id)
    entry = get_calendar_entry(db, patient_id, entry_id, lock=True)
    if isinstance(form_or_changes, CalendarForm):
        form = form_or_changes
    else:
        # Keep all omitted fields, including the original recurrence anchor.
        # Always revalidate the complete entry after applying the patch.
        fields = {key: getattr(entry, key) for key in CalendarForm.model_fields}
        form = CalendarForm.model_validate({**fields, **form_or_changes})
    for key, value in _validated_fields(db, patient_id, account_id, form, existing=entry).items():
        setattr(entry, key, value)
    db.flush()
    return entry, changed


def delete_calendar_entry(db, patient_id, entry_id):
    changed = reconcile_before_calendar_change(db, patient_id)
    entry = get_calendar_entry(db, patient_id, entry_id, lock=True)
    db.delete(entry)
    db.flush()
    return entry, changed
