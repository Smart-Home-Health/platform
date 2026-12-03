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
"""Switch external calendars from bearer links to calendar-only passwords."""
import sqlalchemy as sa
from alembic import op

revision = '061_calendar_passwords'
down_revision = '060_calendar_subscriptions'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('care_calendar_subscriptions', sa.Column('calendar_username', sa.String(64)))
    op.create_index('ix_care_calendar_subscriptions_calendar_username', 'care_calendar_subscriptions',
                    ['calendar_username'], unique=True)
    # Retire every old URL, including for app processes still running the old
    # release. The marker is unique per existing row and cannot match a digest.
    op.execute("""
        UPDATE care_calendar_subscriptions
        SET token_hash = 'retired:' || patient_id::text || ':' || user_id::text
    """)


def downgrade():
    # Passwords use a separate digest format. Neither retired links nor app
    # passwords become bearer URLs after reverting to the original schema.
    op.drop_index('ix_care_calendar_subscriptions_calendar_username', table_name='care_calendar_subscriptions')
    op.drop_column('care_calendar_subscriptions', 'calendar_username')
