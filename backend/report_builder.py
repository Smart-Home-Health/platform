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
"""Shared selection and delivery policy for interactive and recurring reports."""
from datetime import timedelta
from hashlib import sha256
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, NaiveDatetime, model_validator
from sqlalchemy import func, or_

from models import Business, Patient, PatientAccess, Provider, PulseOxData, User, VentSample, Vital
from report_mail import mailbox
from routes.reports import window_summary
from utils.datetime_utils import get_account_tz, make_utc, utc_now

# The client builds the preset and the individual switches from this catalog.
OVERNIGHT = {
    'alerts': 'Monitoring alerts', 'spo2': 'SpO₂', 'heart_rate': 'Heart rate',
    'oxygen': 'Oxygen use', 'medications': 'Medications', 'care_tasks': 'Care tasks',
    'symptoms': 'Symptoms',
}
SECTIONS = {**OVERNIGHT, 'respiratory_rate': 'Respiratory rate', 'blood_pressure': 'Blood pressure',
            'temperature': 'Temperature', 'weight': 'Weight'}
NUMERIC = {'spo2', 'heart_rate', 'respiratory_rate', 'blood_pressure', 'temperature', 'weight'}


class ReportSpec(BaseModel):
    model_config = ConfigDict(extra='forbid')
    patient_id: int = Field(gt=0)
    start: NaiveDatetime
    end: NaiveDatetime
    sections: list[str] = Field(min_length=1, max_length=len(SECTIONS))
    presentation: Literal['charts', 'tables', 'both']

    @model_validator(mode='after')
    def valid_selection(self):
        if len(set(self.sections)) != len(self.sections) or set(self.sections) - SECTIONS.keys():
            raise ValueError('Choose valid, distinct report sections.')
        if not timedelta(0) < self.end - self.start <= timedelta(days=7):
            raise ValueError('Select a positive time range of at most seven days.')
        if any(t.second or t.microsecond or not 1900 <= t.year <= 9998 for t in (self.start, self.end)):
            raise ValueError('Use local dates and times to the minute.')
        return self


def profile(db, account_id, patient_id):
    patient = db.query(Patient).filter_by(account_id=account_id, id=patient_id, is_active=True).first()
    if not patient:
        raise HTTPException(404, 'Care profile not found.')
    return patient


def address_digest(address):
    return sha256(address.encode()).hexdigest()


def selected_recipient(choices, kind, record_id, digest):
    return next((r for r in choices if r['kind'] == kind and r['id'] == record_id
                 and address_digest(r['email']) == digest), None)


def admin_predicate():
    """SQL counterpart of User.is_superuser. User.roles excludes expired grants."""
    return or_(User.is_system_admin.is_(True), User.roles.any(name='system_admin', is_active=True))


def recipients(db, patient):
    account_id = patient.account_id
    # Match schedule_profile_level and User.is_superuser in one query. A
    # current direct grant at any level (including viewer) is sufficient.
    grant = db.query(PatientAccess).filter(
        PatientAccess.patient_id == patient.id, PatientAccess.user_id == User.id,
        PatientAccess.is_active.is_(True),
        or_(PatientAccess.expires_at.is_(None), PatientAccess.expires_at > utc_now().replace(tzinfo=None)),
    ).exists()
    users = db.query(User.id, User.full_name, User.email).filter(
        User.account_id == account_id, User.is_active.is_(True),
        or_(admin_predicate(), grant),
    )
    # Pre-ownership providers are scoped by their profile; an unowned business
    # has no such link and must not become a possible email destination.
    providers = db.query(Provider.id, Provider.first_name + ' ' + Provider.last_name, Provider.email).filter(
        Provider.patient_id == patient.id, Provider.active.is_(True),
        or_(Provider.account_id == account_id, Provider.account_id.is_(None)))
    businesses = db.query(Business.id, Business.name, Business.email).filter_by(account_id=account_id, active=True)
    result = []
    for kind, rows in [('user', users), ('provider', providers), ('business', businesses)]:
        for record_id, name, email in rows:
            if not email:
                continue
            try:
                address = mailbox(email)
            except ValueError:
                continue
            result.append(dict(kind=kind, id=record_id, name=name, email=address))
    return sorted(result, key=lambda row: row['name'].casefold())


def local_time(value, zone):
    local = value.replace(tzinfo=zone)
    if make_utc(local).astimezone(zone).replace(tzinfo=None) != value:
        raise HTTPException(422, 'This clock time does not exist because of a daylight saving change.')
    return local


def _series(db, patient, sections, start, end, minutes):
    """Aggregate before fetching. Never combine different units or BP components."""
    result = []
    interval = timedelta(minutes=minutes)

    def buckets(value, timestamp, *groups):
        bucket = func.date_bin(interval, timestamp, start)
        return db.query(bucket, func.min(value), func.avg(value), func.max(value),
                        func.count(value), *groups).filter(
            timestamp >= start, timestamp < end, value.isnot(None),
        ).group_by(bucket, *groups).order_by(bucket, *groups)

    def point(row):
        stamp, low, mean, high, count = row[:5]
        return dict(ts=int(stamp.timestamp()), min=float(low), avg=round(float(mean), 2),
                    max=float(high), count=count)

    for key in sections:
        if key not in NUMERIC:
            continue
        label = SECTIONS[key]
        if key in ('spo2', 'heart_rate'):
            value = PulseOxData.spo2 if key == 'spo2' else PulseOxData.bpm
            rows = buckets(value, PulseOxData.timestamp).filter(
                PulseOxData.patient_id == patient.id, PulseOxData.spo2 > 0, PulseOxData.bpm > 0)
            unit = '%' if key == 'spo2' else 'bpm'
        elif key == 'respiratory_rate':
            rows = buckets(VentSample.value_numeric, VentSample.recorded_at).filter(
                VentSample.patient_id == patient.id, VentSample.parameter_key == '9408',
                VentSample.parameter_suffix == '50', VentSample.value_numeric > 0, VentSample.value_numeric <= 100)
            unit = '/min'
        else:
            rows = []
        points = [point(row) for row in rows]
        if points:
            result.append(dict(key=key, label=label, unit=unit, points=points))
            continue

        recorded = buckets(Vital.value, Vital.timestamp, Vital.vital_group, Vital.unit).filter(
            Vital.patient_id == patient.id, Vital.vital_type == key,
            or_(Vital.account_id == patient.account_id, Vital.account_id.is_(None)))
        groups = {}
        for row in recorded:
            groups.setdefault((row.vital_group, row.unit), []).append(point(row))
        for (group, unit), values in groups.items():
            title = f'{label} · {group}' if group else label
            if key in ('spo2', 'heart_rate', 'respiratory_rate'):
                title += ' (recorded vitals)'
            result.append(dict(key=key, label=title, unit=unit or '', points=values))
        if not groups:
            result.append(dict(key=key, label=label, unit='', points=[]))
    return result


def report_data(db, patient, spec):
    zone = get_account_tz(db, patient.account_id)
    start, end = local_time(spec.start, zone), local_time(spec.end, zone)
    # A parent opening Overnight before the end of the night must not see
    # upcoming tasks as missed. Show the actual cutoff in the PDF itself.
    now = utc_now()
    if make_utc(start) >= now:
        raise HTTPException(422, 'The selected window has not started yet.')
    if make_utc(end) > now:
        end = now.astimezone(zone)
    data = window_summary(db, patient.id, start, end, set(spec.sections))
    span = make_utc(end) - make_utc(start)
    minutes = 5 if span <= timedelta(hours=16) else 15 if span <= timedelta(days=2) else 60
    data['bucket_minutes'] = minutes
    data['series'] = _series(db, patient, spec.sections, make_utc(start), make_utc(end), minutes)
    return start, end, data


def build_pdf(db, patient, spec):
    start, end, data = report_data(db, patient, spec)
    from report_pdf import render_report

    return render_report(name=f'{patient.first_name} {patient.last_name}', start=start, end=end,
                         sections=spec.sections, presentation=spec.presentation, data=data)
