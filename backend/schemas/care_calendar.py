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
"""Calendar entry fields shared by the care calendar and patient administration tools."""
from datetime import date, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, NaiveDatetime, StringConstraints, WithJsonSchema, model_validator

# The standard JSON Schema "date-time" format requires an offset. Calendar entries
# carry their IANA zone separately, so MCP clients must accept offset-free local times.
LocalDateTime = Annotated[NaiveDatetime, WithJsonSchema({'type': 'string'}, mode='validation')]


class CalendarForm(BaseModel):
    model_config = ConfigDict(extra='forbid')

    kind: Literal['appointment', 'nursing', 'responsibility']
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    location: Annotated[str, StringConstraints(strip_whitespace=True, max_length=240)] = ''
    starts_at: LocalDateTime = Field(
        description='Local start in the entry timezone, without an offset.', examples=['2026-12-02T20:00:00'],
    )
    ends_at: LocalDateTime = Field(
        description='Local end without an offset. Use the next date for an overnight shift.',
        examples=['2026-12-03T08:00:00'],
    )
    timezone: str | None = Field(
        None, min_length=1, max_length=100, description='IANA timezone. Defaults to the account timezone.',
    )
    repeat: Literal['none', 'daily', 'weekly'] = 'none'
    weekdays: list[Annotated[int, Field(strict=True, ge=0, le=6)]] = Field(
        default_factory=list, max_length=7, description='Weekly schedule days, Monday (0) through Sunday (6).',
    )
    repeat_until: date | None = Field(None, description='Inclusive last local date for a recurring series.')
    user_id: int | None = Field(None, gt=0, description='Assigned caregiver or nurse from the eligible user list.')
    categories: list[str] = Field(default_factory=list, description='Assigned care category keys from the calendar.')
    auto_complete: list[str] = Field(
        default_factory=list, description='Assigned nutrition or care-task categories to mark calendar covered when due.',
    )

    @model_validator(mode='after')
    def validate_window(self):
        if not (1 < self.starts_at.year <= self.ends_at.year < 9999):
            raise ValueError('Choose calendar dates between years 2 and 9998.')
        if self.ends_at <= self.starts_at:
            raise ValueError('The end must be after the start.')
        if self.repeat != 'none' and self.ends_at - self.starts_at > timedelta(days=1):
            raise ValueError('A repeating window can last up to 24 hours.')
        if self.repeat == 'weekly' and not self.weekdays:
            raise ValueError('Select at least one weekday.')
        if self.repeat != 'weekly' and self.weekdays:
            raise ValueError('Weekdays apply only to a weekly series.')
        if self.repeat_until:
            if self.repeat == 'none':
                raise ValueError('An end date applies only to a repeating series.')
            first = self.starts_at.date()
            if self.weekdays:
                first += timedelta(days=min((day - first.weekday()) % 7 for day in self.weekdays))
            if self.repeat_until < first:
                raise ValueError('The series must include at least one occurrence.')
        if self.kind == 'responsibility' and not self.categories:
            raise ValueError('Choose at least one category for this responsibility.')
        if 'medications' in self.auto_complete or not set(self.auto_complete) <= set(self.categories):
            raise ValueError('Only assigned nutrition and care task categories can be covered automatically.')
        return self
