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
"""Persist automatic calendar coverage and its reconciliation progress."""
import sqlalchemy as sa
from alembic import op

revision = '059_calendar_coverage'
down_revision = '058_care_calendar'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'care_calendar_coverage',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False),
        sa.Column('care_task_schedule_id', sa.Integer(), sa.ForeignKey('care_task_schedule.id', ondelete='CASCADE')),
        sa.Column('nutrition_schedule_id', sa.Integer(), sa.ForeignKey('nutrition_schedules.id', ondelete='CASCADE')),
        sa.Column('scheduled_time', sa.DateTime(timezone=True), nullable=False),
        sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('entry_id', sa.Integer(), sa.ForeignKey('care_calendar_entries.id', ondelete='SET NULL')),
        sa.Column('title', sa.String(), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('dismissed_at', sa.DateTime(timezone=True)),
        sa.Column('dismissed_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.CheckConstraint('(care_task_schedule_id IS NULL) <> (nutrition_schedule_id IS NULL)',
                           name='ck_calendar_coverage_one_schedule'),
        sa.UniqueConstraint('patient_id', 'care_task_schedule_id', 'scheduled_time', name='uq_calendar_covered_task'),
        sa.UniqueConstraint('patient_id', 'nutrition_schedule_id', 'scheduled_time', name='uq_calendar_covered_nutrition'),
    )
    op.create_index('ix_calendar_coverage_patient_time', 'care_calendar_coverage', ['patient_id', 'scheduled_time'])
    op.create_table(
        'care_calendar_coverage_cursors',
        sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('checked_at', sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table('care_calendar_coverage_cursors')
    op.drop_table('care_calendar_coverage')
