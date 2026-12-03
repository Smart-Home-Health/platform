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
"""Expand calendar series and resolve the responsible person for a scheduled instant."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import or_
from sqlalchemy.orm import Session

from models.care_calendar import CalendarEntry
from models.users import Role, User
from schemas.care_task_category import CareTaskCategory
from schemas.patient import AccessLevel, Patient, PatientAccess
from utils.datetime_utils import make_utc, utc_now

BASE_CATEGORIES = {'medications': 'Medications', 'nutrition': 'Nutrition', 'care_tasks': 'All care tasks'}
DAY = timedelta(days=1)


def _active_grants(db, patient_id):
    return db.query(PatientAccess).filter(
        PatientAccess.patient_id == patient_id, PatientAccess.is_active.is_(True),
        or_(PatientAccess.expires_at.is_(None), PatientAccess.expires_at > utc_now().replace(tzinfo=None)),
    )


def allowed_calendar_access(db, patient_id, user):
    """Role permissions and current patient grants for an unrestricted user session."""
    if not user or not user.is_active or not user.account_id:
        return False, False
    patient = db.get(Patient, patient_id)
    if not patient or patient.account_id != user.account_id:
        return False, False
    if user.is_superuser:
        return True, True
    if not user.has_permission('calendar.read'):
        return False, False
    grants = _active_grants(db, patient_id).filter(PatientAccess.user_id == user.id)
    levels = {grant.access_level for grant in grants}
    return bool(levels), bool(levels - {AccessLevel.VIEWER}) and user.has_permission('calendar.manage')


def eligible_users(db, patient_id, account_id):
    """An assignment may link an active account admin or a user with a care grant."""
    grants = _active_grants(db, patient_id).filter(
        PatientAccess.user_id == User.id, PatientAccess.access_level != AccessLevel.VIEWER,
    ).exists()
    return db.query(User).filter(
        User.account_id == account_id, User.is_active.is_(True),
        or_(User.is_system_admin.is_(True), grants,
            User.roles.any((Role.name == 'system_admin') & Role.is_active.is_(True))),
    ).order_by(User.full_name, User.id)


def category_options(db, account_id):
    categories = dict(BASE_CATEGORIES)
    rows = db.query(CareTaskCategory.id, CareTaskCategory.name).filter(
        CareTaskCategory.active.is_(True),
        or_(CareTaskCategory.account_id == account_id, CareTaskCategory.account_id.is_(None)),
    ).order_by(CareTaskCategory.name, CareTaskCategory.id)
    categories.update((f'care_task:{row.id}', row.name) for row in rows)
    return categories


def _category_matches(keys, category):
    return category in keys or (category.startswith('care_task:') and 'care_tasks' in keys)


@dataclass(frozen=True)
class CalendarWindow:
    entry: CalendarEntry
    starts_at: datetime
    ends_at: datetime

    def covers_automatically(self, category):
        return category != 'medications' and _category_matches(self.entry.auto_complete, category)


def _interval(entry, day, zone):
    # Build both ends from the original wall clocks, even across DST or midnight.
    # Use the first fold at a fall-back handoff. Nonexistent spring-forward
    # times advance by the gap. An interval entirely collapsed by the jump
    # produces no coverage.
    offset = day - entry.starts_at.date()
    starts_at = (entry.starts_at + offset).replace(tzinfo=zone).astimezone(timezone.utc)
    ends_at = (entry.ends_at + offset).replace(tzinfo=zone).astimezone(timezone.utc)
    return CalendarWindow(entry, starts_at, ends_at)


def recurring_windows_on_dates(entry, first, last, zone):
    """Project selected local start dates, including windows collapsed by a DST jump."""
    day = max(first, entry.starts_at.date())
    if entry.repeat_until:
        last = min(last, entry.repeat_until)
    while day <= last:
        if entry.repeat == 'daily' or day.weekday() in entry.weekdays:
            yield day, _interval(entry, day, zone)
        day += DAY


def expand_entry(entry, start, end):
    """Yield only occurrences intersecting [start, end), without walking from the series origin."""
    zone = ZoneInfo(entry.timezone)
    first = entry.starts_at.date()
    if entry.repeat == 'none':
        window = _interval(entry, first, zone)
        if window.starts_at < end and start < window.ends_at:
            yield window
        return

    # Recurring windows last at most one local day, so yesterday's overnight
    # shift is the earliest possible intersecting start.
    first = start.astimezone(zone).date() - DAY
    for _, window in recurring_windows_on_dates(entry, first, end.astimezone(zone).date(), zone):
        if window.starts_at < min(window.ends_at, end) and start < window.ends_at:
            yield window


def candidate_calendar_entries(db: Session, patient_id: int, start_utc, end_utc):
    """Series that may overlap a UTC interval, allowing for stored local wall times."""
    earliest = start_utc.replace(tzinfo=None) - DAY
    latest = end_utc.replace(tzinfo=None) + DAY
    return db.query(CalendarEntry).filter(
        CalendarEntry.patient_id == patient_id, CalendarEntry.starts_at < latest,
        or_(CalendarEntry.repeat != 'none', CalendarEntry.ends_at > earliest),
        or_(CalendarEntry.repeat_until.is_(None), CalendarEntry.repeat_until >= earliest.date() - DAY),
    )


def calendar_windows(db: Session, patient_id: int, start, end, *, eligible_only=False):
    """Return intersecting UTC windows. Eligibility checks are for assignment/automation consumers."""
    start, end = make_utc(start), make_utc(end)
    query = candidate_calendar_entries(db, patient_id, start, end)
    if eligible_only:
        account_id = db.query(Patient.account_id).filter(Patient.id == patient_id).scalar()
        users = eligible_users(db, patient_id, account_id).with_entities(User.id).order_by(None)
        query = query.filter(or_(
            CalendarEntry.user_id.in_(users),
            (CalendarEntry.user_id.is_(None)) & CalendarEntry.requires_assignee.is_(False),
        ))
    windows = [window for entry in query for window in expand_entry(entry, start, end)]
    return sorted(windows, key=lambda window: (window.starts_at, window.entry.id))


def resolve_window(windows, category, at):
    """Resolve a category at an instant using one stable precedence for all consumers.

    An exact task category overrides all tasks. One-time overrides repeat
    among equally specific entries. Then the latest start and entry ID win.
    """
    at = make_utc(at)
    matching = (window for window in windows if window.starts_at <= at < window.ends_at
                and _category_matches(window.entry.categories, category))
    return max(matching, default=None, key=lambda w: (
        category in w.entry.categories, w.entry.repeat == 'none', w.starts_at, w.entry.id,
    ))
