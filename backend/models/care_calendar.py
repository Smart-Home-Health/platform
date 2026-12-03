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
"""Patient calendar series. Start and end are local wall times in the stored IANA zone."""
from sqlalchemy import JSON, Boolean, Column, Date, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import relationship

from schemas import Base
from utils.datetime_utils import utc_now


class CalendarEntry(Base):
    __tablename__ = 'care_calendar_entries'

    id = Column(Integer, primary_key=True)
    patient_id = Column(Integer, ForeignKey('patients.id', ondelete='CASCADE'), nullable=False, index=True)
    kind = Column(String(20), nullable=False)
    title = Column(String(160), nullable=False)
    location = Column(String(240), nullable=False, default='')
    starts_at = Column(DateTime, nullable=False)
    ends_at = Column(DateTime, nullable=False)
    timezone = Column(String(100), nullable=False)
    repeat = Column(String(10), nullable=False, default='none')
    weekdays = Column(JSON, nullable=False, default=list)
    repeat_until = Column(Date)
    user_id = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'))
    # Preserve the distinction between an intentionally unassigned window and a
    # deleted assignee (the latter must stop covering care until reassigned).
    requires_assignee = Column(Boolean, nullable=False, default=False)
    categories = Column(JSON, nullable=False, default=list)
    auto_complete = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    user = relationship('User')


class CalendarSubscription(Base):
    __tablename__ = 'care_calendar_subscriptions'

    patient_id = Column(Integer, ForeignKey('patients.id', ondelete='CASCADE'), primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True, index=True)
    calendar_username = Column(String(64), index=True, unique=True)  # NULL on retired bearer-only rows.
    token_hash = Column(String(64), nullable=False, unique=True)
