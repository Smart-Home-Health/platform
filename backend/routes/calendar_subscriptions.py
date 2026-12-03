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
"""Patient-specific, revocable read-only calendars for external calendar clients."""
from base64 import b64decode
from hashlib import sha256
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from crud.care_calendar import candidate_calendar_entries, category_options
from db import get_db
from dependencies import get_current_account_id, get_current_user, require_full_auth, require_read_access
from models.care_calendar import CalendarEntry, CalendarSubscription
from models.users import Account, Permission, Role, User, user_roles
from schemas.patient import AccessLevel, Patient, PatientAccess
from utils.calendar_feed_url import FEED_PATH
from utils.calendar_ical import LOOKAHEAD, render_calendar
from utils.datetime_utils import utc_now

management = APIRouter(prefix='/api/patients/{patient_id}/calendar/subscriptions', tags=['Care calendar'],
                       dependencies=[Depends(require_read_access), Depends(require_full_auth)])
feed = APIRouter()
PRIVATE_HEADERS = {'Cache-Control': 'private, no-store', 'Referrer-Policy': 'no-referrer'}
CHALLENGE_HEADERS = {**PRIVATE_HEADERS, 'WWW-Authenticate': 'Basic realm="Health Hub calendar"'}


def _readers(db, patient_id, *, at=None):
    """Current readers and managers, considering both role and patient-grant expiration."""
    now = (at or utc_now()).replace(tzinfo=None)
    roles = db.query(user_roles).join(Role, Role.id == user_roles.c.role_id).filter(
        user_roles.c.user_id == User.id, Role.is_active.is_(True),
        or_(user_roles.c.expires_at.is_(None), user_roles.c.expires_at > now),
    )
    admin = or_(User.is_system_admin.is_(True), roles.filter(Role.name == 'system_admin').exists())
    grants = db.query(PatientAccess).filter(
        PatientAccess.patient_id == patient_id, PatientAccess.user_id == User.id, PatientAccess.is_active.is_(True),
        or_(PatientAccess.expires_at.is_(None), PatientAccess.expires_at > now),
    )

    def has_permission(name):
        return roles.filter(Role.permissions.any((Permission.name == name) & Permission.is_active.is_(True))).exists()

    can_manage = admin | (has_permission('calendar.manage') &
                          grants.filter(PatientAccess.access_level != AccessLevel.VIEWER).exists())
    return (db.query(User.id, User.full_name, User.username, Patient.account_id, can_manage.label('can_manage'))
            .select_from(Patient).join(Account, Account.id == Patient.account_id)
            .join(User, User.account_id == Account.id)
            .filter(Patient.id == patient_id, Patient.is_active.is_(True), Account.is_active.is_(True),
                    User.is_active.is_(True), admin | grants.exists(),
                    User.is_system_admin.is_(True) | has_permission('calendar.read')))


def subscriber_access(patient_id: int, db: Session = Depends(get_db), current=Depends(get_current_user),
                      account_id=Depends(get_current_account_id)):
    reader = _readers(db, patient_id).filter(User.id == current.id, Patient.account_id == account_id).first()
    if reader is None:
        raise HTTPException(404, 'Patient calendar not found')
    return reader


@management.get('')
def list_subscriptions(patient_id: int, db: Session = Depends(get_db), caller=Depends(subscriber_access)):
    readers = _readers(db, patient_id)
    if not caller.can_manage:
        readers = readers.filter(User.id == caller.id)
    linked = db.query(CalendarSubscription).filter(
        CalendarSubscription.patient_id == patient_id, CalendarSubscription.user_id == User.id,
        CalendarSubscription.calendar_username.is_not(None)).exists()
    users = [{'id': row.id, 'name': row.full_name or row.username, 'subscribed': row.subscribed}
             for row in readers.add_columns(linked.label('subscribed')).order_by(User.full_name, User.id)]
    return JSONResponse({'can_manage': caller.can_manage, 'users': users}, headers=PRIVATE_HEADERS)


def _check_target(caller, user_id):
    if caller.id != user_id and not caller.can_manage:
        raise HTTPException(403, 'Calendar management permission required')


def _password_hash(password):
    # Calendar passwords are generated from 256 random bits. A distinct prefix
    # keeps them separate from legacy bearer-token digests in the same column.
    return sha256(b'calendar-password\0' + password.encode('ascii')).hexdigest()


@management.post('/{user_id}')
def issue_subscription(patient_id: int, user_id: int, db: Session = Depends(get_db), caller=Depends(subscriber_access)):
    _check_target(caller, user_id)
    # Serialize issuance with removal of an existing grant. User, account and
    # patient locks also order it with their deactivation/transfer triggers.
    db.query(PatientAccess.id).filter_by(patient_id=patient_id, user_id=user_id).with_for_update(read=True).all()
    target = (_readers(db, patient_id).filter(User.id == user_id, Patient.account_id == caller.account_id)
              .with_for_update(read=True, of=[Patient, Account, User]).first())
    if target is None:
        raise HTTPException(404, 'Subscriber not found')
    password = secrets.token_urlsafe(32)
    statement = insert(CalendarSubscription).values(patient_id=patient_id, user_id=user_id,
                                                     calendar_username='calendar-' + secrets.token_hex(16),
                                                     token_hash=_password_hash(password))
    # Keep the device's username when rotating an active password. When
    # upgrading a legacy link, fill in its calendar login for the first time.
    issued = statement.on_conflict_do_update(index_elements=['patient_id', 'user_id'], set_={
        'calendar_username': func.coalesce(CalendarSubscription.calendar_username, statement.excluded.calendar_username),
        'token_hash': statement.excluded.token_hash,
    }).returning(CalendarSubscription.calendar_username)
    username = db.execute(issued).scalar_one()
    db.commit()
    return JSONResponse({'path': FEED_PATH, 'username': username, 'password': password}, headers=PRIVATE_HEADERS)


@management.delete('/{user_id}', status_code=204)
def revoke_subscription(patient_id: int, user_id: int, db: Session = Depends(get_db), caller=Depends(subscriber_access)):
    _check_target(caller, user_id)
    db.query(CalendarSubscription).filter_by(patient_id=patient_id, user_id=user_id).delete()
    db.commit()


@feed.api_route(FEED_PATH, methods=['GET', 'HEAD'], include_in_schema=False)
def read_calendar_feed(request: Request, db: Session = Depends(get_db)):
    unavailable = HTTPException(401, 'Calendar credentials required', headers=CHALLENGE_HEADERS)
    scheme, _, encoded = request.headers.get('Authorization', '').partition(' ')
    if scheme.lower() != 'basic':
        raise unavailable
    try:
        username, password = b64decode(encoded, validate=True).decode('ascii').split(':', 1)
    except ValueError:
        raise unavailable from None
    subscription = db.query(CalendarSubscription).filter_by(token_hash=_password_hash(password)).first()
    if not subscription or not subscription.calendar_username:
        raise unavailable
    if not secrets.compare_digest(subscription.calendar_username, username):
        raise unavailable
    now = utc_now()
    reader = _readers(db, subscription.patient_id, at=now).filter(User.id == subscription.user_id).first()
    if reader is None:
        raise unavailable
    content = b''
    if request.method == 'GET':
        candidates = candidate_calendar_entries(db, subscription.patient_id, now, now + LOOKAHEAD)
        entries = candidates.filter(or_(CalendarEntry.kind == 'appointment', CalendarEntry.user_id == reader.id))
        content = render_calendar(entries.order_by(CalendarEntry.id), patient_id=subscription.patient_id,
                                  subscriber_id=reader.id, now=now,
                                  category_labels=category_options(db, reader.account_id))
    # HEAD checks the credential too. Omit length rather than advertise an empty calendar.
    result = Response(content, media_type='text/calendar; charset=utf-8', headers=PRIVATE_HEADERS)
    if request.method == 'HEAD':
        del result.headers['content-length']
    return result
