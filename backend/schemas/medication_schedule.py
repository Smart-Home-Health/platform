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
from sqlalchemy import Column, Integer, String, Float, Text, ForeignKey, Boolean, TIMESTAMP, FetchedValue
from sqlalchemy.orm import relationship
from schemas import Base


class MedicationSchedule(Base):
    __tablename__ = 'medication_schedule'
    reminder_window_minutes = Column(Integer, nullable=True)
    id = Column(Integer, primary_key=True, autoincrement=True)
    medication_id = Column(Integer, ForeignKey('medication.id'), nullable=False)
    patient_id = Column(Integer, ForeignKey('patients.id'), nullable=True)  # Can be NULL for global meds
    
    # Cron expression for scheduling (e.g., "30 8 * * 1,3,5" for Mon/Wed/Fri at 8:30 AM)
    cron_expression = Column(String, nullable=False)
    
    # Human-readable description of the schedule (optional, for display purposes)
    description = Column(String, nullable=True)
    
    # Dose information for this specific schedule
    dose_amount = Column(Float, nullable=True)  # Amount per dose (e.g., 1, 0.5, 2) - unit inherited from medication
    
    # Active indicator - allows users to temporarily disable schedules (DB column: is_active from 001)
    active = Column('is_active', Boolean, default=True, nullable=False)
    
    # Optional notes for this specific schedule
    notes = Column(Text, nullable=True)

    # How long a missed dose stays actionable on the schedule before it is
    # recorded as missed. NULL = 60% of the gap to this schedule's next firing
    # (see crud/dose_grace.py). Per schedule, not per medication: a weekly
    # maintenance dose and a daily titration of the same drug differ here.
    grace_period_hours = Column(Float, nullable=True)
    
    # Timestamps
    created_at = Column(TIMESTAMP(timezone=True), nullable=False)
    updated_at = Column(TIMESTAMP(timezone=True), nullable=False)
    cron_updated_at = Column(TIMESTAMP(timezone=True), server_onupdate=FetchedValue())

    @property
    def recurrence_since(self):
        # Inserts and older imports have only the original last-edit bound.
        return self.cron_updated_at or self.updated_at
    
    # Relationships
    medication = relationship('Medication', back_populates='schedules')
    patient = relationship('Patient', foreign_keys=[patient_id])
    # The delete trigger needs the original FK, even for already-loaded logs.
    administration_logs = relationship('MedicationLog', back_populates='schedule', passive_deletes='all')
