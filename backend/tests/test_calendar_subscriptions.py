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
from base64 import b64encode
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import gzip
import logging

from dateutil.rrule import rrulestr
from icalendar import Calendar

from crud.patients import create_patient
from crud.users import get_role_by_name
from models.care_calendar import CalendarSubscription
from models.users import Account, user_roles
from routes.auth import create_access_token
from schemas.patient import AccessLevel
from test_care_calendar import grant, save
from utils.calendar_feed_url import CalendarFeedLogFilter, FEED_PATH


def _headers(user, account, **options):
    token = create_access_token(user=user, account=account, **options)
    return {'Authorization': f'Bearer {token}'}


def _basic(credentials):
    pair = f"{credentials['username']}:{credentials['password']}".encode()
    return {'Authorization': 'Basic ' + b64encode(pair).decode('ascii')}


def _fetch(client, credentials, **kwargs):
    return client.get(credentials['path'], headers=_basic(credentials), **kwargs)


def _give_nurse_access(db, user, patient, level=AccessLevel.CAREGIVER):
    user.roles.append(get_role_by_name(db, 'nurse'))
    return grant(db, patient, user, level)


def test_personal_feed_scope_rotation_revocation_and_archives(admin_client, account, admin_user, patient,
                                                            limited_user, db_session):
    _give_nurse_access(db_session, limited_user, patient)
    root = f'/api/patients/{patient.id}/calendar'
    subscriptions = root + '/subscriptions'
    target = subscriptions + f'/{limited_user.id}'
    calendar_day = (datetime.now(timezone.utc) + timedelta(days=1)).date()
    times = dict(starts_at=f'{calendar_day}T10:00', ends_at=f'{calendar_day}T12:00')
    save(admin_client, root, title='Clinic visit', **times)
    shift = save(admin_client, root, kind='nursing', user_id=limited_user.id, title='My shift', **times)
    save(admin_client, root, kind='responsibility', user_id=limited_user.id, title='Morning care',
         categories=['care_tasks'], **times)
    save(admin_client, root, kind='nursing', user_id=admin_user.id, title='Other caregiver', **times)
    save(admin_client, root, kind='nursing', title='Unassigned shift', **times)
    other_patient = create_patient(db_session, {'first_name': 'Second', 'last_name': 'Patient', 'account_id': account.id})
    save(admin_client, f'/api/patients/{other_patient.id}/calendar', title='Other patient', **times)

    owner_headers = dict(admin_client.headers)
    listing = admin_client.get(subscriptions).json()
    assert listing['can_manage']
    assert {r['id'] for r in listing['users']} == {admin_user.id, limited_user.id}
    created = admin_client.post(target)
    assert created.status_code == 200, created.text
    assert 'no-store' in created.headers['Cache-Control']
    login = created.json()
    path, password = login['path'], login['password']
    assert path == FEED_PATH and password not in path and login['username'] not in path
    stored = db_session.query(CalendarSubscription).one().token_hash
    assert stored != password and len(password) >= 32
    listing = admin_client.get(subscriptions)
    assert password not in listing.text and login['username'] not in listing.text and stored not in listing.text
    assert next(row['subscribed'] for row in listing.json()['users'] if row['id'] == limited_user.id)
    archive = admin_client.get(f'/api/backup/export/{patient.id}')
    assert archive.status_code == 200, archive.text
    contents = gzip.decompress(archive.content)
    assert all(value.encode() not in contents for value in (password, stored, login['username']))

    other_login = admin_client.post(f'/api/patients/{other_patient.id}/calendar/subscriptions/{admin_user.id}').json()
    assert other_login['path'] == path and other_login['username'] != login['username']
    other_feed = _fetch(admin_client, other_login)
    assert other_feed.status_code == 200 and 'Other patient' in other_feed.text and 'Clinic visit' not in other_feed.text
    assert admin_client.get(path).status_code == 401  # A normal Health Hub admin session cannot stand in for a calendar login.
    admin_client.headers.pop('Authorization')
    bare = admin_client.get(path)
    assert bare.status_code == 401 and bare.headers['WWW-Authenticate'] == 'Basic realm="Health Hub calendar"'
    for headers in ({'Authorization': 'Bearer ' + password}, {'Authorization': 'Basic %not-base64'},
                    {'Authorization': 'Basic ' + b64encode(b'no password').decode()},
                    _basic({**login, 'username': other_login['username']}), _basic({**login, 'password': 'incorrect'})):
        response = admin_client.get(path, headers=headers)
        assert response.status_code == bare.status_code and response.json() == bare.json()
        assert response.headers['WWW-Authenticate'] == bare.headers['WWW-Authenticate']
        assert 'no-store' in response.headers['Cache-Control']
    assert admin_client.get(path, params={'username': login['username'], 'password': password}).status_code == 401
    assert admin_client.head(path).status_code == 401
    response = _fetch(admin_client, login)
    assert response.status_code == 200
    assert response.headers['Content-Type'].startswith('text/calendar')
    assert 'no-store' in response.headers['Cache-Control']
    assert all(title in response.text for title in ['Clinic visit', 'My shift', 'Morning care'])
    assert all(title not in response.text for title in ['Other caregiver', 'Unassigned shift', 'Other patient'])
    assert admin_client.head(path, headers=_basic(login)).status_code == 200
    assert admin_client.get(subscriptions, headers=_basic(login)).status_code == 401
    assert admin_client.post(path).status_code == 401

    shift_id = shift.pop('id')
    del shift['requires_assignee']
    shift['user_id'] = admin_user.id
    assert admin_client.put(root + f'/{shift_id}', json=shift, headers=owner_headers).status_code == 200
    assert 'My shift' not in _fetch(admin_client, login).text
    replacement = admin_client.post(target, headers=owner_headers).json()
    assert replacement['path'] == path and replacement['username'] == login['username']
    assert replacement['password'] != password
    assert _fetch(admin_client, login).status_code == 401
    assert _fetch(admin_client, replacement).status_code == 200
    assert admin_client.delete(target, headers=owner_headers).status_code == 204
    assert admin_client.head(path, headers=_basic(replacement)).status_code == 401


def test_legacy_bearer_links_never_authenticate(admin_client, admin_user, patient, db_session):
    old_token = 'cd' * 32
    db_session.add(CalendarSubscription(patient_id=patient.id, user_id=admin_user.id,
                                        token_hash=sha256(old_token.encode()).hexdigest()))
    db_session.commit()
    management = f'/api/patients/{patient.id}/calendar/subscriptions'
    assert not admin_client.get(management).json()['users'][0]['subscribed']
    legacy_url = f'/api/calendar-feed/{old_token}.ics'
    assert admin_client.get(legacy_url).status_code == 404
    login = admin_client.post(management + f'/{admin_user.id}').json()
    assert _fetch(admin_client, {**login, 'password': old_token}).status_code == 401
    assert admin_client.get(legacy_url, headers=_basic(login)).status_code == 401
    assert _fetch(admin_client, login).status_code == 200


def test_feed_recalculates_next_fourteen_days_on_every_refresh(admin_client, patient, admin_user, monkeypatch):
    root = f'/api/patients/{patient.id}/calendar'
    now = datetime(2027, 1, 12, 15, tzinfo=timezone.utc)
    monkeypatch.setattr('routes.calendar_subscriptions.utc_now', lambda: now)
    for title, start, end in (
        ('Complete', '2027-01-12T14:00', '2027-01-12T15:00'),
        ('In progress', '2027-01-12T14:30', '2027-01-12T15:30'),
        ('In two weeks', '2027-01-26T15:00', '2027-01-26T16:00'),
        ('Six month visit', '2027-07-12T15:00', '2027-07-12T16:00'),
    ):
        save(admin_client, root, title=title, starts_at=start, ends_at=end, timezone='UTC')
    # Monday is the series anchor; the selected weekday is Tuesday. The first
    # actual visit is at the exclusive 14-day boundary until the next refresh.
    save(admin_client, root, title='Tuesday therapy', timezone='UTC', repeat='weekly', weekdays=[1],
         starts_at='2027-01-25T15:00', ends_at='2027-01-25T16:00', repeat_until='2027-02-23')
    save(admin_client, root, kind='nursing', user_id=admin_user.id, title='July shift',
         starts_at='2027-07-12T19:00', ends_at='2027-07-13T07:00', timezone='UTC',
         repeat='weekly', weekdays=[0])
    july = admin_client.get(root, params={'start': '2027-07-12', 'end': '2027-07-14'}).json()
    assert {item['entry']['title'] for item in july['occurrences']} == {'Six month visit', 'July shift'}
    login = admin_client.post(root + f'/subscriptions/{admin_user.id}').json()
    admin_client.headers.pop('Authorization')

    def visible_events(**params):
        response = _fetch(admin_client, login, params=params)
        assert response.status_code == 200
        return {str(event['summary']): event for event in Calendar.from_ical(response.content).walk('VEVENT')}

    assert set(visible_events()) == {'In progress'}
    assert set(visible_events(start='2027-01-01', end='2028-01-01', days='365')) == {'In progress'}
    now += timedelta(minutes=1)
    events = visible_events()
    assert set(events) == {'In progress', 'In two weeks', 'Tuesday therapy'}
    therapy = events['Tuesday therapy']
    recurrence = rrulestr(therapy['RRULE'].to_ical().decode(), dtstart=therapy.decoded('DTSTART'))
    final_session = datetime(2027, 2, 23, 15, tzinfo=timezone.utc)
    assert recurrence.after(final_session, inc=True) == final_session
    assert recurrence.after(final_session) is None
    now = datetime(2027, 6, 29, 15, tzinfo=timezone.utc)
    assert set(visible_events()) == {'Six month visit', 'July shift'}
    now = datetime(2027, 7, 12, 16, tzinfo=timezone.utc)
    assert set(visible_events()) == {'July shift'}


def test_grant_and_account_offboarding_is_permanent(admin_client, patient, account, limited_user, db_session):
    access = _give_nurse_access(db_session, limited_user, patient)
    target = f'/api/patients/{patient.id}/calendar/subscriptions/{limited_user.id}'
    login = admin_client.post(target).json()
    db_session.delete(access)
    db_session.commit()
    grant(db_session, patient, limited_user)
    assert _fetch(admin_client, login).status_code == 401

    for entity in (limited_user, patient, account):
        fresh = admin_client.post(target).json()
        entity.is_active = False
        db_session.commit()
        assert _fetch(admin_client, fresh).status_code == 401
        entity.is_active = True
        db_session.commit()
        assert _fetch(admin_client, fresh).status_code == 401


def test_calendar_readers_can_manage_only_their_own_subscription(admin_client, admin_user, patient, account,
                                                                limited_user, db_session):
    reader = _headers(limited_user, account)
    subscriptions = f'/api/patients/{patient.id}/calendar/subscriptions'
    target = subscriptions + f'/{limited_user.id}'
    assert admin_client.post(target).status_code == 404
    access = _give_nurse_access(db_session, limited_user, patient, AccessLevel.VIEWER)
    listing = admin_client.get(subscriptions, headers=reader).json()
    assert listing == {'can_manage': False, 'users': [
        {'id': limited_user.id, 'name': limited_user.full_name, 'subscribed': False}]}
    assert admin_client.post(subscriptions + f'/{admin_user.id}', headers=reader).status_code == 403
    assert admin_client.delete(subscriptions + f'/{admin_user.id}', headers=reader).status_code == 403
    login = admin_client.post(target, headers=reader).json()
    assert _fetch(admin_client, login).status_code == 200
    assert admin_client.post(target, headers=_headers(admin_user, account, read_restricted=True)).status_code == 403

    foreign = Account(name='Other', slug='ical-foreign', password_hash='unused')
    db_session.add(foreign)
    db_session.commit()
    assert admin_client.post(target, headers=_headers(admin_user, foreign)).status_code == 404
    access.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
    db_session.commit()
    assert _fetch(admin_client, login).status_code == 401
    assert admin_client.post(target).status_code == 404
    access.expires_at = None
    db_session.commit()
    assert _fetch(admin_client, login).status_code == 401
    login = admin_client.post(target, headers=reader).json()
    role = get_role_by_name(db_session, 'nurse')
    read_permission = next(permission for permission in role.permissions if permission.name == 'calendar.read')
    role.permissions.remove(read_permission)
    db_session.commit()
    assert _fetch(admin_client, login).status_code == 401
    role.permissions.append(read_permission)
    db_session.commit()
    db_session.execute(user_roles.update().where(user_roles.c.user_id == limited_user.id)
                       .values(expires_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)))
    db_session.commit()
    assert _fetch(admin_client, login).status_code == 401
    assert admin_client.post(target, headers=reader).status_code == 404


def test_feed_url_is_redacted_in_uvicorn_access_logs():
    args = ('client', 'GET', '/api/calendar-feed/private-token.ics?query', '1.1', 200)
    record = logging.LogRecord('uvicorn.access', logging.INFO, '', 0, '%s - "%s %s HTTP/%s" %d', args, None)
    assert CalendarFeedLogFilter().filter(record)
    assert 'private-token' not in record.getMessage()
    assert 'query' not in record.getMessage()
