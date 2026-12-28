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
"""Private account SMTP configuration."""
from alembic import op
import sqlalchemy as sa

revision = '067_report_email'
down_revision = '066_care_profile_wording'
branch_labels = depends_on = None


def upgrade():
    op.create_table('report_mail_settings',
        sa.Column('account_id', sa.Integer(), sa.ForeignKey('accounts.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('host', sa.String(253), nullable=False),
        sa.Column('port', sa.Integer(), nullable=False),
        sa.Column('security', sa.String(10), nullable=False),
        sa.Column('sender', sa.String(254), nullable=False),
        sa.Column('username', sa.String(254), nullable=False),
        sa.Column('password_ciphertext', sa.Text()),
    )


def downgrade():
    op.drop_table('report_mail_settings')
