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
"""MCP operations on the selected care calendar."""
import hashlib
import json
from datetime import date
from typing import Annotated

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator
from sqlalchemy import func
from typing_extensions import TypedDict

from crud.calendar_entries import calendar_listing, create_calendar_entry, delete_calendar_entry, update_calendar_entry
from models.care_calendar import CalendarEntry
from models.users import Account, AuditLog
from schemas.care_calendar import CalendarForm
from schemas.patient import Patient
from utils.datetime_utils import make_utc


class ReadCalendar(BaseModel):
    """Read the calendar, eligible caregivers and care categories for this care profile. Dates use the household timezone."""
    model_config = ConfigDict(extra='forbid')
    start: date | None = Field(None, description="First date, inclusive. Defaults to Monday of the current week.")
    end: date | None = Field(None, description="End date, exclusive. Defaults to seven days after start. Maximum range is 93 days.")


class CalendarWrite(BaseModel):
    model_config = ConfigDict(extra='forbid')
    patient_id: PositiveInt = Field(title='Care profile ID', description='Care profile ID returned by get_calendar.')
    revision: str = Field(pattern=r'^[0-9a-f]{64}$', description='Calendar revision returned by get_calendar.')


class CreateCalendarEntry(CalendarWrite):
    """Create a one-time or repeating appointment, nursing shift, or care assignment for this care profile."""
    entry: CalendarForm


# A PATCH exposes the same fields and types as the full form. TypedDict keeps
# omitted keys absent, including fields whose full-form defaults would clear a series.
CalendarChanges = TypedDict('CalendarChanges', {
    name: Annotated[field.rebuild_annotation(), Field(description=field.description, examples=field.examples)]
    for name, field in CalendarForm.model_fields.items()
}, total=False)


class UpdateCalendarEntry(CalendarWrite):
    """Edit an entry by ID. For a recurring event, changes apply to the entire series."""
    entry_id: PositiveInt
    changes: CalendarChanges = Field(description='Supply only the fields to change. Use entry.starts_at as the series anchor.',
                                     json_schema_extra={'minProperties': 1})

    @field_validator('changes')
    @classmethod
    def require_changes(cls, changes):
        if not changes:
            raise ValueError('Supply at least one calendar field to change.')
        return changes


class DeleteCalendarEntry(CalendarWrite):
    """Delete an appointment, shift, or care assignment by ID. Deleting a recurring entry removes the whole series."""
    entry_id: PositiveInt


TOOLS = {
    'get_calendar': ReadCalendar,
    'create_calendar_entry': CreateCalendarEntry,
    'update_calendar_entry': UpdateCalendarEntry,
    'delete_calendar_entry': DeleteCalendarEntry,
}


def _revision(db, patient):
    # Entry timestamps track REST and MCP writes, including edits outside the
    # displayed date range. A deleted assignee can change via FK without an update timestamp.
    entries = db.query(CalendarEntry.id, CalendarEntry.updated_at, CalendarEntry.user_id).filter_by(
        patient_id=patient.id).order_by(CalendarEntry.id)
    # Keep old requests stale even if creating then deleting an entry restores
    # the exact previous calendar. The audit record commits with the mutation.
    audit_actions = [f'mcp.{name}' for name, model in TOOLS.items() if model is not ReadCalendar]
    last_write = db.query(func.max(AuditLog.id)).filter(
        AuditLog.resource_type == 'patient', AuditLog.resource_id == patient.id, AuditLog.action.in_(audit_actions)
    ).scalar()
    state = [patient.id, patient.account_id, last_write,
             [(entry_id, make_utc(updated_at).isoformat(), user_id) for entry_id, updated_at, user_id in entries]]
    return hashlib.sha256(json.dumps(state).encode()).hexdigest()


def execute(db, patient_id, data):
    writing = isinstance(data, CalendarWrite)
    if writing and data.patient_id != patient_id:
        raise HTTPException(422, 'The selected care profile does not match the configured profile')
    # Both transports lock this patient before changing the calendar. Readers
    # take a shared lock so their listed entries and revision describe the same state.
    patient = (db.query(Patient).join(Account, Account.id == Patient.account_id)
               .filter(Patient.id == patient_id, Patient.is_active.is_(True), Account.is_active.is_(True))
               .with_for_update(read=not writing, of=Patient).one_or_none())
    if patient is None:
        raise HTTPException(404, 'The calendar for this care profile is unavailable')
    revision = _revision(db, patient)
    if isinstance(data, ReadCalendar):
        listing = calendar_listing(db, patient_id, patient.account_id, data.start, data.end)
        return jsonable_encoder(dict(listing, patient_id=patient_id, revision=revision,
                                     patient_name=f'{patient.first_name} {patient.last_name}'.strip())), set()
    if data.revision != revision:
        raise HTTPException(409, 'Calendar changed. Read get_calendar again before submitting edits.')
    if isinstance(data, CreateCalendarEntry):
        entry, changed = create_calendar_entry(db, patient_id, patient.account_id, data.entry)
    elif isinstance(data, UpdateCalendarEntry):
        entry, changed = update_calendar_entry(db, patient_id, patient.account_id, data.entry_id, data.changes)
    elif isinstance(data, DeleteCalendarEntry):
        entry, changed = delete_calendar_entry(db, patient_id, data.entry_id)
        return {'deleted_entry_id': entry.id}, changed
    else:
        raise ValueError('Unknown calendar operation')
    return {'entry_id': entry.id}, changed
