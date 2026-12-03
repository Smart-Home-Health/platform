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
"""Patient appointments, nursing shifts and care responsibilities."""
import sqlalchemy as sa
from alembic import op

revision = '058_care_calendar'
down_revision = '057_care_task_occurrence_utc'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'care_calendar_entries',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('patient_id', sa.Integer, sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('title', sa.String(160), nullable=False),
        sa.Column('location', sa.String(240), nullable=False),
        sa.Column('starts_at', sa.DateTime, nullable=False),
        sa.Column('ends_at', sa.DateTime, nullable=False),
        sa.Column('timezone', sa.String(100), nullable=False),
        sa.Column('repeat', sa.String(10), nullable=False),
        sa.Column('weekdays', sa.JSON, nullable=False),
        sa.Column('repeat_until', sa.Date),
        sa.Column('user_id', sa.Integer, sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('requires_assignee', sa.Boolean, nullable=False),
        sa.Column('categories', sa.JSON, nullable=False),
        sa.Column('auto_complete', sa.JSON, nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_care_calendar_entries_patient_id', 'care_calendar_entries', ['patient_id'])


def downgrade():
    op.drop_table('care_calendar_entries')
