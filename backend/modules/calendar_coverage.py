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
"""Minute tick for due care delegated by a patient's calendar."""
import asyncio
import logging

from crud.calendar_coverage import automatic_entries, reconcile_before_calendar_change
from db import SessionLocal
from event_publisher import publish_due_counts_changed
from models.care_calendar import CalendarEntry
from schemas.patient import Patient

logger = logging.getLogger(__name__)


async def publish_coverage_changes(patient_id, changed):
    """Notify schedule listeners on their event loop after a calendar write commits."""
    for category in changed:
        publish_due_counts_changed(category, patient_id)


def _sweep():
    with SessionLocal() as db:
        patients = automatic_entries(db).join(Patient, Patient.id == CalendarEntry.patient_id).filter(
            Patient.is_active.is_(True)
        ).with_entities(CalendarEntry.patient_id).distinct().all()
    changed = []
    for (patient_id,) in patients:
        try:
            with SessionLocal.begin() as db:
                updates = reconcile_before_calendar_change(db, patient_id)
        except Exception:
            logger.exception("Could not reconcile calendar coverage for patient %s", patient_id)
            continue
        changed.extend((category, patient_id) for category in updates)
    return changed


async def calendar_coverage_loop(stopping):
    while not stopping.is_set():
        try:
            for category, patient_id in await asyncio.to_thread(_sweep):
                publish_due_counts_changed(category, patient_id)
        except Exception:
            logger.exception("Calendar coverage sweep failed")
        try:
            await asyncio.wait_for(stopping.wait(), timeout=60)
        except asyncio.TimeoutError:
            continue
