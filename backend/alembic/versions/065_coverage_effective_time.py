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
"""Preserve the due time used by calendar coverage after a schedule moves."""
from alembic import op
import sqlalchemy as sa

revision = '065_coverage_effective_time'
down_revision = '064_business_ownership'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('care_calendar_coverage', sa.Column('effective_time', sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column('care_calendar_coverage', 'effective_time')
