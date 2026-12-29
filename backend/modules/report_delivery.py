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
"""Daily delivery in the account's local time, independent of browser sessions."""
import asyncio
import logging
from datetime import datetime, timedelta

from sqlalchemy import or_

from crud.users import create_audit_log
from db import SessionLocal
from models import Account, Patient, ReportSchedule, User
from report_builder import ReportSpec, admin_predicate, build_pdf, recipients, selected_recipient
from report_mail import deliver, require_mail_settings
from utils.datetime_utils import get_account_tz, utc_now

logger = logging.getLogger(__name__)


def _send(db, row, day):
    owner = db.query(User.id).filter_by(id=row.created_by, account_id=row.account_id, is_active=True).filter(
        admin_predicate())
    account = db.get(Account, row.account_id)
    patient = db.query(Patient).filter_by(id=row.patient_id, account_id=row.account_id, is_active=True).first()
    if not owner.first() or not account.is_active or not patient:
        return 'paused'
    spec = ReportSpec(patient_id=row.patient_id, sections=row.sections, presentation=row.presentation,
                      start=datetime.combine(day - timedelta(days=row.days_back), row.start_time),
                      end=datetime.combine(day, row.end_time))
    pdf = build_pdf(db, patient, spec)
    # Never redirect an approved report when someone edits a directory entry.
    target = selected_recipient(recipients(db, patient), row.recipient_kind, row.recipient_id, row.address_digest)
    if not target:
        return 'paused'
    settings = require_mail_settings(db, row.account_id)
    if not db.query(ReportSchedule.id).filter_by(id=row.id, last_date=day).first():
        return 'cancelled'
    # A temporary administrator's grant may have expired while rendering the PDF.
    if not owner.first():
        return 'paused'
    deliver(settings, target['email'], pdf)
    return 'sent'


def _attempt(db, schedule_id, day):
    # Claim before SMTP, not afterwards. A crash after acceptance must not
    # cause a second copy on restart, or when workers race or clocks go back.
    target = db.query(ReportSchedule).filter_by(id=schedule_id)
    claimed = target.filter(or_(ReportSchedule.last_date.is_(None), ReportSchedule.last_date < day),
                            ReportSchedule.last_status.is_distinct_from('paused')).update(
        {'last_date': day, 'last_status': 'unknown'}, synchronize_session=False)
    db.commit()
    if not claimed:
        return
    row = db.get(ReportSchedule, schedule_id)
    if not row:
        return
    creator_id = row.created_by
    try:
        status = _send(db, row, day)
    except Exception as exc:
        db.rollback()
        # SMTP responses, PDF contents and DB parameters are not safe to log.
        logger.warning('Daily report %s could not be confirmed (%s)', schedule_id, type(exc).__name__)
        status = 'failed'
    if target.filter_by(last_date=day).update({'last_status': status}, synchronize_session=False):
        create_audit_log(db, creator_id, 'report.daily.' + status, 'report_schedule', schedule_id)
    else:
        db.rollback()


def run_due(db, now):
    rows = db.query(ReportSchedule.id, ReportSchedule.account_id, ReportSchedule.first_date,
                    ReportSchedule.last_date, ReportSchedule.send_time).filter(
        ReportSchedule.last_status.is_distinct_from('paused')).all()
    local_times = {}
    for row in rows:
        try:
            if row.account_id not in local_times:
                local_times[row.account_id] = now.astimezone(get_account_tz(db, row.account_id))
            local = local_times[row.account_id]
            day = local.date()
            if day >= row.first_date and (not row.last_date or row.last_date < day) and local.time() >= row.send_time:
                _attempt(db, row.id, day)
        except Exception as exc:
            db.rollback()
            logger.warning('Unable to process daily report %s (%s)', row.id, type(exc).__name__)


def _sweep():
    with SessionLocal() as db:
        run_due(db, utc_now())


async def report_delivery_loop(stopping):
    while not stopping.is_set():
        try:
            await asyncio.to_thread(_sweep)
        except Exception as exc:
            logger.warning('Report delivery sweep failed (%s)', type(exc).__name__)
        try:
            await asyncio.wait_for(stopping.wait(), timeout=60)
        except asyncio.TimeoutError:
            continue
