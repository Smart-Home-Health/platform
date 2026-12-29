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
"""Preserve schedule matching evidence through deletion and portable restore."""
from alembic import op
import sqlalchemy as sa

revision = '069_detached_schedules'
down_revision = '068_report_schedules'
branch_labels = depends_on = None

# Only medications use a cron fallback for legacy logs without a due time.
EXTRA_FIELDS = {
    'medication': (", 'cron_expression', OLD.cron_expression, "
                   "'updated_at', COALESCE(OLD.cron_updated_at, OLD.updated_at)"),
    'care_task': '',
}


def upgrade():
    # Only imported logs have a source clock independent of this DB. Never
    # replace a log's original timestamp with a recovered due time.
    op.add_column('medication_log', sa.Column('source_local_candidate', sa.TIMESTAMP(timezone=True)))
    # A toggle, dose edit or retirement advances updated_at, not the recurrence.
    # Before this upgrade only updated_at is known: retain that conservative
    # bound until an actual cron edit, including updates outside the ORM.
    op.add_column('medication_schedule', sa.Column('cron_updated_at', sa.TIMESTAMP(timezone=True)))
    op.execute("""
        CREATE FUNCTION track_medication_cron_edit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            NEW.cron_updated_at := CASE WHEN NEW.cron_expression IS DISTINCT FROM OLD.cron_expression
                THEN clock_timestamp() ELSE COALESCE(OLD.cron_updated_at, OLD.updated_at) END;
            RETURN NEW;
        END $$;
        CREATE TRIGGER track_cron_edit BEFORE UPDATE ON medication_schedule
            FOR EACH ROW EXECUTE FUNCTION track_medication_cron_edit();
    """)

    # NULL means no evidence: do not guess at relationships lost before upgrade.
    # Handle ORM, bulk and cascading deletes before ON DELETE SET NULL. One
    # opaque key per schedule keeps same-minute firings distinct after restore.
    for item, extra in EXTRA_FIELDS.items():
        op.add_column(f'{item}_log', sa.Column('detached_schedule', sa.JSON(none_as_null=True)))
        op.execute(f"""
            CREATE FUNCTION detach_{item}_schedule() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE
                occurrence_group uuid := gen_random_uuid();
            BEGIN
                UPDATE {item}_log AS l
                   SET schedule_id = NULL,
                       detached_schedule = CASE WHEN l.{item}_id = OLD.{item}_id
                           AND (OLD.patient_id IS NULL OR OLD.patient_id = l.patient_id)
                           AND EXISTS (
                               SELECT 1 FROM {item} i JOIN patients p ON p.id = l.patient_id
                                WHERE i.id = l.{item}_id
                                  AND (i.patient_id IS NULL OR i.patient_id = p.id)
                                  AND (i.account_id IS NULL OR i.account_id = p.account_id)
                           ) THEN json_build_object('matched', true, 'key', occurrence_group{extra})
                           ELSE json_build_object('matched', false) END
                 WHERE l.schedule_id = OLD.id;
                RETURN OLD;
            END $$;
            CREATE TRIGGER detach_history BEFORE DELETE ON {item}_schedule
                FOR EACH ROW EXECUTE FUNCTION detach_{item}_schedule();
        """)


def downgrade():
    for item in EXTRA_FIELDS:
        op.execute(f'DROP TRIGGER detach_history ON {item}_schedule')
        op.execute(f'DROP FUNCTION detach_{item}_schedule()')
        op.drop_column(f'{item}_log', 'detached_schedule')
    op.execute('DROP TRIGGER track_cron_edit ON medication_schedule')
    op.execute('DROP FUNCTION track_medication_cron_edit()')
    op.drop_column('medication_schedule', 'cron_updated_at')
    op.drop_column('medication_log', 'source_local_candidate')
