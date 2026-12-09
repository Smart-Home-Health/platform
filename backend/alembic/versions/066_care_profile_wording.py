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
"""Refresh bundled care profile labels on existing installations."""
from alembic import op
import sqlalchemy as sa


revision = "066_care_profile_wording"
down_revision = "065_coverage_effective_time"
branch_labels = None
depends_on = None


def upgrade():
    db = op.get_bind()
    # Each field is matched independently so any custom wording is preserved.
    for operation, label, description in [
        ("create", "Create", "Create new"),
        ("read", "View", "View"),
        ("update", "Edit", "Edit"),
        ("delete", "Delete", "Delete"),
    ]:
        db.execute(sa.text("""
            UPDATE permissions SET
                display_name = CASE WHEN display_name = :old_label
                    THEN :new_label ELSE display_name END,
                description = CASE WHEN description = :old_description
                    THEN :new_description ELSE description END
            WHERE name = :name AND (display_name = :old_label OR description = :old_description)
        """), dict(name=f"patients.{operation}", old_label=f"{label} Patients",
                   new_label=f"{label} Care Profiles", old_description=f"{description} patients",
                   new_description=f"{description} care profiles"))
    db.execute(sa.text("""
        UPDATE permissions SET description = 'View care schedules'
        WHERE name = 'calendar.read' AND description = 'View patient care schedules'
    """))
    for key, old, new in [
        ("current_patient_id", "ID of the currently selected patient for dashboard tracking",
         "Care profile selected on the dashboard"),
        ("default_background_patient_id", "Patient ID used by background/event-driven work that has no user context",
         "Care profile used for background tasks and device events"),
    ]:
        db.execute(sa.text("""
            UPDATE settings SET description = :new WHERE key = :key AND description = :old
        """), dict(key=key, old=old, new=new))
    db.execute(sa.text("""
        UPDATE patients SET notes = 'Care profile created during setup'
        WHERE medical_record_number = 'DEFAULT-' || account_id
          AND notes = 'Default patient created during first-run setup'
    """))
    db.execute(sa.text("""
        UPDATE patients SET notes = 'Demo care profile — synthetic data for screenshots and walkthroughs.'
        WHERE first_name = 'Jane' AND last_name = 'Doe'
          AND notes = 'Demo patient — synthetic data for screenshots and walkthroughs.'
    """))


def downgrade():
    # Wording is compatible with earlier builds. Leave edited notes and labels alone.
    pass
