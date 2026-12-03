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
"""Identify household ownership for legacy directory businesses."""
from alembic import op

revision = '064_business_ownership'
down_revision = '063_merge_care_calendar'
branch_labels = None
depends_on = None


def upgrade():
    # A one-household installation can assign even unused directory entries.
    op.execute("""
        UPDATE businesses SET account_id = (SELECT min(id) FROM accounts)
        WHERE account_id IS NULL AND (SELECT count(*) FROM accounts) = 1
    """)
    # On other installations, consider all consumers, even historical records.
    # Conflicting direct/patient owners, or a reference with no owner at all,
    # keep a legacy business out of the account-specific MCP directory.
    op.execute("""
        WITH refs (business_id, owners) AS (
            SELECT v.business_id, ARRAY[v.account_id, p.account_id]
            FROM providers v JOIN patients p ON p.id = v.patient_id
            WHERE v.business_id IS NOT NULL
            UNION ALL
            SELECT m.pharmacy_id, ARRAY[m.account_id, p.account_id]
            FROM medication m LEFT JOIN patients p ON p.id = m.patient_id
            WHERE m.pharmacy_id IS NOT NULL
            UNION ALL
            SELECT s.supplier_id, ARRAY[s.account_id, p.account_id]
            FROM dme_shipments s JOIN patients p ON p.id = s.patient_id
            WHERE s.supplier_id IS NOT NULL
            UNION ALL
            SELECT a.supplier_id, ARRAY[a.account_id, e.account_id, p.account_id]
            FROM equipment_provider_aliases a
            JOIN equipment e ON e.id = a.equipment_id
            LEFT JOIN patients p ON p.id = e.patient_id
            WHERE a.supplier_id IS NOT NULL
        ), known AS (
            SELECT business_id, min(owner) AS account_id FROM refs
            CROSS JOIN LATERAL unnest(owners) AS u(owner)
            GROUP BY business_id
            HAVING count(DISTINCT owner) = 1 AND bool_and(cardinality(array_remove(owners, NULL)) > 0)
        )
        UPDATE businesses b SET account_id = known.account_id FROM known
        WHERE b.id = known.business_id AND b.account_id IS NULL
    """)


def downgrade():
    # Ownership uses the existing account_id column. Erasing it on downgrade
    # would discard provenance and could republish private household contacts.
    pass
