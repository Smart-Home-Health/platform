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
"""Build and share one care profile's reports."""
from datetime import datetime, time, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from crud.users import create_audit_log
from db import get_db
from dependencies import require_report_admin
from models import ReportMailSettings, ReportSchedule, User
from report_builder import (NUMERIC, OVERNIGHT, SECTIONS, ReportSpec, address_digest,
                            build_pdf, local_time, profile, recipients, selected_recipient)
from report_mail import deliver, require_mail_settings
from utils.datetime_utils import get_account_tz, utc_now

router = APIRouter(prefix='/api/reports/builder', tags=['report builder'])


class Recipient(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['user', 'provider', 'business']
    id: int = Field(gt=0)
    email: str = Field(min_length=3, max_length=254)


class Delivery(ReportSpec):
    recipient: Recipient


class DailyDelivery(Delivery):
    send_time: str = Field(pattern=r'^([01][0-9]|2[0-3]):[0-5][0-9]$')


def _destination(db, patient, recipient):
    # The submitted address is a confirmation, NOT an SMTP destination.
    choice = selected_recipient(recipients(db, patient), recipient.kind, recipient.id,
                                address_digest(recipient.email))
    if not choice:
        raise HTTPException(409, 'Recipient unavailable or email changed. Reload and select again.')
    return choice['email']


def _schedule(row, choices):
    return dict(id=row.id, recipient=selected_recipient(choices, row.recipient_kind,
                row.recipient_id, row.address_digest), sections=row.sections, presentation=row.presentation,
                days_back=row.days_back, start_time=row.start_time.strftime('%H:%M'),
                end_time=row.end_time.strftime('%H:%M'), send_time=row.send_time.strftime('%H:%M'),
                last_date=row.last_date, last_status=row.last_status)


@router.get('')
def options(patient_id: int, user: User = Depends(require_report_admin), db: Session = Depends(get_db)):
    patient = profile(db, user.account_id, patient_id)
    zone = get_account_tz(db, user.account_id)
    today = utc_now().astimezone(zone).date()
    choices = recipients(db, patient)
    schedules = db.query(ReportSchedule).filter_by(account_id=user.account_id, patient_id=patient.id).order_by(
        ReportSchedule.send_time, ReportSchedule.id)
    return dict(
        timezone=zone.key,
        start=datetime.combine(today - timedelta(days=1), time(20)).isoformat(timespec='minutes'),
        end=datetime.combine(today, time(8)).isoformat(timespec='minutes'),
        smtp_ready=db.get(ReportMailSettings, user.account_id) is not None,
        sections=[dict(key=key, label=label, overnight=key in OVERNIGHT, numeric=key in NUMERIC)
                  for key, label in SECTIONS.items()],
        recipients=choices, schedules=[_schedule(row, choices) for row in schedules],
    )


@router.post('/pdf', response_class=Response)
def download(spec: ReportSpec, user: User = Depends(require_report_admin), db: Session = Depends(get_db)):
    patient = profile(db, user.account_id, spec.patient_id)
    return Response(build_pdf(db, patient, spec), media_type='application/pdf', headers={
        'Cache-Control': 'no-store', 'Content-Disposition': 'attachment; filename="report.pdf"',
    })


@router.post('/send')
def send(spec: Delivery, user: User = Depends(require_report_admin), db: Session = Depends(get_db)):
    patient = profile(db, user.account_id, spec.patient_id)
    settings = require_mail_settings(db, user.account_id)
    address = _destination(db, patient, spec.recipient)
    pdf = build_pdf(db, patient, spec)
    deliver(settings, address, pdf)
    create_audit_log(db, user.id, 'report.sent', spec.recipient.kind, spec.recipient.id)
    return {'sent': True}


@router.post('/schedules', status_code=201)
def add_schedule(spec: DailyDelivery, user: User = Depends(require_report_admin), db: Session = Depends(get_db)):
    patient = profile(db, user.account_id, spec.patient_id)
    require_mail_settings(db, user.account_id)
    address = _destination(db, patient, spec.recipient)
    zone = get_account_tz(db, user.account_id)
    start, end = local_time(spec.start, zone), local_time(spec.end, zone)
    send_time = time.fromisoformat(spec.send_time)
    if send_time < end.time():
        raise HTTPException(422, 'Send at or after the end time of the report.')
    now = utc_now().astimezone(zone)
    # Never send on creation if today's slot already passed.
    first_date = now.date() if now.time() < send_time else now.date() + timedelta(days=1)
    row = ReportSchedule(account_id=user.account_id, patient_id=patient.id, created_by=user.id,
                         recipient_kind=spec.recipient.kind, recipient_id=spec.recipient.id,
                         address_digest=address_digest(address), sections=spec.sections,
                         presentation=spec.presentation, days_back=(end.date() - start.date()).days,
                         start_time=start.time(), end_time=end.time(), send_time=send_time,
                         first_date=first_date)
    db.add(row)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        if exc.orig.diag.constraint_name == 'uq_report_delivery_time':
            raise HTTPException(409, 'A report is already scheduled for this recipient at this time.') from None
        raise
    schedule_id = row.id
    create_audit_log(db, user.id, 'report.scheduled', 'report_schedule', schedule_id)
    return {'id': schedule_id}


@router.delete('/schedules/{schedule_id}', status_code=204)
def remove_schedule(schedule_id: int, patient_id: int, user: User = Depends(require_report_admin),
                    db: Session = Depends(get_db)):
    profile(db, user.account_id, patient_id)
    row = db.query(ReportSchedule).filter_by(id=schedule_id, patient_id=patient_id, account_id=user.account_id).first()
    if not row:
        raise HTTPException(404, 'Schedule not found.')
    db.delete(row)
    create_audit_log(db, user.id, 'report.unscheduled', 'report_schedule', schedule_id)
