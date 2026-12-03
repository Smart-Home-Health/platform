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
"""Scheduling decisions for care handled outside the home."""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import relationship

from db import Base


class CalendarCoverage(Base):
    __tablename__ = 'care_calendar_coverage'
    __table_args__ = (
        CheckConstraint('(care_task_schedule_id IS NULL) <> (nutrition_schedule_id IS NULL)',
                        name='ck_calendar_coverage_one_schedule'),
        UniqueConstraint('patient_id', 'care_task_schedule_id', 'scheduled_time',
                         name='uq_calendar_covered_task'),
        UniqueConstraint('patient_id', 'nutrition_schedule_id', 'scheduled_time',
                         name='uq_calendar_covered_nutrition'),
        Index('ix_calendar_coverage_patient_time', 'patient_id', 'scheduled_time'),
    )

    id = Column(Integer, primary_key=True)
    patient_id = Column(Integer, ForeignKey('patients.id', ondelete='CASCADE'), nullable=False)
    care_task_schedule_id = Column(Integer, ForeignKey('care_task_schedule.id', ondelete='CASCADE'))
    nutrition_schedule_id = Column(Integer, ForeignKey('nutrition_schedules.id', ondelete='CASCADE'))
    scheduled_time = Column(DateTime(timezone=True), nullable=False)
    effective_time = Column(DateTime(timezone=True))
    recorded_at = Column(DateTime(timezone=True), nullable=False)
    entry_id = Column(Integer, ForeignKey('care_calendar_entries.id', ondelete='SET NULL'))
    title = Column(String, nullable=False)
    user_id = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'))
    user = relationship('User', foreign_keys=[user_id])
    dismissed_at = Column(DateTime(timezone=True))
    dismissed_by = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'))


class CalendarCoverageCursor(Base):
    __tablename__ = 'care_calendar_coverage_cursors'

    patient_id = Column(Integer, ForeignKey('patients.id', ondelete='CASCADE'), primary_key=True)
    checked_at = Column(DateTime(timezone=True), nullable=False)
