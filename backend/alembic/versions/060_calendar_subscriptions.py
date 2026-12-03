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
"""Private calendar subscriptions and permanent offboarding of their bearer links."""
import sqlalchemy as sa
from alembic import op

revision = '060_calendar_subscriptions'
down_revision = '059_calendar_coverage'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'care_calendar_subscriptions',
        sa.Column('patient_id', sa.Integer(), sa.ForeignKey('patients.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('token_hash', sa.String(64), nullable=False, unique=True),
    )
    op.create_index('ix_care_calendar_subscriptions_user_id', 'care_calendar_subscriptions', ['user_id'])

    # Offboarding can happen while a calendar client is offline. Delete the link
    # in the same transaction as the access change, even when the account or
    # patient is later reactivated or the grant is re-created.
    op.execute("""
        CREATE FUNCTION revoke_care_calendar_links() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_TABLE_NAME = 'users' THEN
                DELETE FROM care_calendar_subscriptions WHERE user_id = OLD.id;
            ELSIF TG_TABLE_NAME = 'patients' THEN
                DELETE FROM care_calendar_subscriptions WHERE patient_id = OLD.id;
            ELSIF TG_TABLE_NAME = 'accounts' THEN
                DELETE FROM care_calendar_subscriptions WHERE patient_id IN
                    (SELECT id FROM patients WHERE account_id = OLD.id);
            ELSE
                DELETE FROM care_calendar_subscriptions
                WHERE patient_id = OLD.patient_id AND user_id = OLD.user_id;
            END IF;
            RETURN NULL;
        END;
        $$;
    """)
    for table in ('users', 'patients'):
        op.execute(f"""
            CREATE TRIGGER revoke_calendar_links AFTER UPDATE OF is_active, account_id ON {table}
            FOR EACH ROW WHEN (NOT NEW.is_active OR OLD.account_id IS DISTINCT FROM NEW.account_id)
            EXECUTE FUNCTION revoke_care_calendar_links()
        """)
    op.execute("""
        CREATE TRIGGER revoke_calendar_links AFTER UPDATE OF is_active ON accounts
        FOR EACH ROW WHEN (NOT NEW.is_active) EXECUTE FUNCTION revoke_care_calendar_links()
    """)
    op.execute("""
        CREATE TRIGGER revoke_calendar_links AFTER DELETE ON patient_access
        FOR EACH ROW EXECUTE FUNCTION revoke_care_calendar_links()
    """)
    op.execute("""
        CREATE TRIGGER revoke_updated_calendar_links
        AFTER UPDATE OF is_active, user_id, patient_id, expires_at ON patient_access
        FOR EACH ROW WHEN (
            NOT NEW.is_active OR OLD.user_id IS DISTINCT FROM NEW.user_id OR OLD.patient_id <> NEW.patient_id
            OR (OLD.expires_at IS DISTINCT FROM NEW.expires_at AND OLD.expires_at <= (now() AT TIME ZONE 'UTC'))
        ) EXECUTE FUNCTION revoke_care_calendar_links()
    """)


def downgrade():
    op.execute('DROP TRIGGER revoke_updated_calendar_links ON patient_access')
    for table in ('patient_access', 'users', 'patients', 'accounts'):
        op.execute(f'DROP TRIGGER revoke_calendar_links ON {table}')
    op.execute('DROP FUNCTION revoke_care_calendar_links()')
    op.drop_table('care_calendar_subscriptions')
