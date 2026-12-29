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
"""Opt-in daily reports; disconnecting SMTP revokes existing deliveries."""
from alembic import op
import sqlalchemy as sa

revision = '068_report_schedules'
down_revision = '067_report_email'
branch_labels = depends_on = None


def upgrade():
    op.create_table('report_schedules',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('account_id', sa.Integer(), sa.ForeignKey('report_mail_settings.account_id', ondelete='CASCADE'), nullable=False),
        sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('recipient_kind', sa.String(12), nullable=False),
        sa.Column('recipient_id', sa.Integer(), nullable=False),
        sa.Column('address_digest', sa.String(64), nullable=False),
        sa.Column('sections', sa.JSON(), nullable=False),
        sa.Column('presentation', sa.String(8), nullable=False),
        sa.Column('days_back', sa.Integer(), nullable=False),
        sa.Column('start_time', sa.Time(), nullable=False),
        sa.Column('end_time', sa.Time(), nullable=False),
        sa.Column('send_time', sa.Time(), nullable=False),
        sa.Column('first_date', sa.Date(), nullable=False),
        sa.Column('last_date', sa.Date()),
        sa.Column('last_status', sa.String(10)),
        sa.UniqueConstraint('patient_id', 'recipient_kind', 'recipient_id', 'send_time',
                            name='uq_report_delivery_time'),
    )


def downgrade():
    op.drop_table('report_schedules')
