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
from datetime import datetime, timedelta, timezone

import pytest

from crud.patients import create_patient
from crud.users import get_permission_by_name, get_role_by_name
from models.users import Account, Role, User
from schemas.care_task_category import CareTaskCategory
from schemas.patient import AccessLevel, PatientAccess


FORM = dict(kind='appointment', title='Clinic visit', location='Clinic', starts_at='2026-03-06T10:00',
            ends_at='2026-03-06T11:30')


def save(client, path, **fields):
    response = client.post(path, json={**FORM, **fields})
    assert response.status_code == 201, response.text
    return response.json()


def lookup(client, path, category, utc):
    response = client.get(path + '/responsibility', params={'category': category, 'at': utc})
    assert response.status_code == 200, response.text
    return response.json()


def grant(db, patient, user, level=AccessLevel.CAREGIVER):
    row = PatientAccess(patient_id=patient.id, user_id=user.id, granted_at=datetime.utcnow(),
                        access_level=level)
    db.add(row)
    db.commit()
    return row


def test_calendar_unifies_visits_and_overnight_shifts_in_patient_timezone(admin_client, patient, admin_user):
    path = f'/api/patients/{patient.id}/calendar'
    visit = save(admin_client, path)
    shift = save(admin_client, path, title='Night nurse', kind='nursing', user_id=admin_user.id,
                 starts_at='2026-03-05T20:00', ends_at='2026-03-06T08:00',
                 repeat='daily', repeat_until='2026-03-08')
    week = admin_client.get(path, params={'start': '2026-03-06', 'end': '2026-03-10'}).json()
    assert week['timezone'] == 'America/New_York' and week['can_write']
    assert len(week['occurrences']) == 5
    assert week['occurrences'][0]['entry']['id'] == shift['id']  # Began the previous night.
    assert week['occurrences'][1]['entry']['id'] == visit['id']
    starts = [datetime.fromisoformat(w['starts_at']) for w in week['occurrences'] if w['entry']['id'] == shift['id']]
    assert [dt.hour for dt in starts] == [1, 1, 1, 0]  # 8pm local across the spring transition.
    assert admin_client.put(path + f'/{visit["id"]}', json={**FORM, 'title': 'New time'}).json()['title'] == 'New time'
    assert admin_client.delete(path + f'/{shift["id"]}').status_code == 204
    assert len(admin_client.get(path, params={'start': '2026-03-06', 'end': '2026-03-10'}).json()['occurrences']) == 1


def test_category_handoffs_specificity_and_one_off_override(admin_client, patient, db_session, account,
                                                            limited_user, admin_user):
    path = f'/api/patients/{patient.id}/calendar'
    grant(db_session, patient, limited_user)
    now = datetime.now(timezone.utc)
    cat = CareTaskCategory(account_id=account.id, name='Morning hygiene', active=True, created_at=now, updated_at=now)
    db_session.add(cat)
    db_session.commit()
    hygiene = f'care_task:{cat.id}'
    morning = dict(kind='responsibility', repeat='weekly', weekdays=[4],
                   starts_at='2026-03-06T06:00', ends_at='2026-03-06T12:00')
    save(admin_client, path, **morning, categories=['medications'], user_id=limited_user.id)
    save(admin_client, path, **morning, categories=['care_tasks'], user_id=admin_user.id)
    save(admin_client, path, **{**morning, 'starts_at':'2026-03-06T12:00','ends_at':'2026-03-06T20:00'},
         categories=['medications'], user_id=admin_user.id)
    visit = save(admin_client, path, categories=[hygiene], auto_complete=[hygiene])
    at = '2026-03-13T14:00:00Z'  # 10am on the next Friday.
    assert lookup(admin_client, path, 'medications', at)['user_id'] == limited_user.id
    assert lookup(admin_client, path, hygiene, at)['user_id'] == admin_user.id
    assert lookup(admin_client, path, 'medications', '2026-03-13T16:00Z')['user_id'] == admin_user.id
    assert lookup(admin_client, path, hygiene, '2026-03-06T15:00Z') == {
        'user_id': None, 'user_name': None, 'entry_id': visit['id'], 'auto_complete': True}
    assert lookup(admin_client, path, hygiene, '2026-03-06T16:30Z')['user_id'] == admin_user.id
    assert lookup(admin_client, path, 'medications', '2026-03-14T14:00Z')['entry_id'] is None


@pytest.mark.parametrize('fields', [
    {'ends_at': FORM['starts_at']},
    {'repeat': 'weekly', 'weekdays': []}, {'repeat': 'daily', 'repeat_until': '2026-03-01'},
    {'starts_at': '2026-03-08T02:30', 'ends_at': '2026-03-08T07:00'},
    {'timezone': 'Unknown/Invalid'}, {'kind': 'responsibility'}, {'categories': ['not-a-category']},
    {'categories': ['medications'], 'auto_complete': ['medications']}, {'auto_complete': ['nutrition']},
])
def test_invalid_calendar_entry(admin_client, patient, fields):
    path = f'/api/patients/{patient.id}/calendar'
    assert admin_client.post(path, json={**FORM, **fields}).status_code == 422


def test_cross_patient_and_account_scope(admin_client, db_session, patient, account, limited_user):
    other_account = Account(name='Second family', slug='calendar-second', password_hash='unused')
    db_session.add(other_account)
    db_session.flush()
    other = create_patient(db_session, {'first_name': 'Other', 'last_name': 'Patient', 'account_id': other_account.id})
    same_account = create_patient(db_session, {'first_name': 'Same', 'last_name': 'Account', 'account_id': account.id})
    path = f'/api/patients/{patient.id}/calendar'
    foreign = f'/api/patients/{other.id}/calendar'
    assert admin_client.get(foreign).status_code == 404
    assert admin_client.post(foreign, json=FORM).status_code == 404
    record = save(admin_client, path)
    assert admin_client.delete(f'/api/patients/{same_account.id}/calendar/{record["id"]}').status_code == 404
    nurse = {**FORM, 'kind': 'nursing', 'user_id': limited_user.id}
    assert admin_client.post(path, json=nurse).status_code == 422
    grant(db_session, patient, limited_user)
    assert admin_client.post(path, json=nurse).status_code == 201
    limited_user.account_id = other_account.id
    db_session.commit()
    assert admin_client.post(path, json=nurse).status_code == 422
    assert limited_user.id not in {u['id'] for u in admin_client.get(path).json()['users']}


def test_view_only_and_expired_grant(limited_client, db_session, patient, limited_user):
    path = f'/api/patients/{patient.id}/calendar'
    assert limited_client.get(path).status_code == 403
    limited_user.roles.append(get_role_by_name(db_session, 'nurse'))
    access = grant(db_session, patient, limited_user, AccessLevel.VIEWER)
    assert limited_client.get(path).json()['can_write'] is False
    assert limited_client.post(path, json=FORM).status_code == 403
    access.access_level = AccessLevel.CAREGIVER
    db_session.commit()
    assert limited_client.post(path, json=FORM).status_code == 201
    access.expires_at = datetime.utcnow() - timedelta(minutes=1)
    db_session.commit()
    assert limited_client.get(path).status_code == 404


def test_restricted_or_mismatched_account_session_cannot_access_calendar(admin_client, admin_user, account,
                                                                         patient, db_session):
    from routes.auth import create_access_token

    path = f'/api/patients/{patient.id}/calendar'
    foreign = Account(name='Old account', slug='calendar-old-account', password_hash='unused')
    db_session.add(foreign)
    db_session.flush()
    for options, expected in [
        ({'account': account, 'user': admin_user, 'read_restricted': True}, 403),
        ({'account': account, 'auth_level': 'account'}, 403),
        ({'account': foreign, 'user': admin_user}, 404),
    ]:
        headers = {'Authorization': f'Bearer {create_access_token(**options)}'}
        assert admin_client.get(path, headers=headers).status_code == expected
        assert admin_client.post(path, headers=headers, json=FORM).status_code == expected


def test_range_boundaries_and_fall_back_handoff(admin_client, patient, admin_user, limited_user, db_session):
    path = f'/api/patients/{patient.id}/calendar'
    grant(db_session, patient, limited_user)
    form = dict(kind='responsibility', repeat='daily', categories=['care_tasks'])
    first = save(admin_client, path, **form, starts_at='2026-10-30T22:00', ends_at='2026-10-31T01:30',
                 user_id=admin_user.id)
    second = save(admin_client, path, **form, starts_at='2026-10-31T01:30', ends_at='2026-10-31T07:00',
                  user_id=limited_user.id)
    assert lookup(admin_client, path, 'care_tasks', '2026-11-01T05:29:59Z')['entry_id'] == first['id']
    # 01:30's first appearance hands off; the repeated hour belongs to the incoming shift.
    assert lookup(admin_client, path, 'care_tasks', '2026-11-01T05:30:00Z')['entry_id'] == second['id']
    assert lookup(admin_client, path, 'care_tasks', '2026-11-01T06:00:00Z')['entry_id'] == second['id']
    limited_user.is_active = False
    db_session.commit()
    assert lookup(admin_client, path, 'care_tasks', '2026-11-01T06:00:00Z')['entry_id'] is None
    for start, end in [('2026-03-01', '2026-03-01'), ('2026-03-01', '2026-06-03'),
                       ('2026-02-29', '2026-03-01'), ('9999-12-30', '9999-12-31')]:
        assert admin_client.get(path, params={'start': start, 'end': end}).status_code == 422
    assert admin_client.get(path + '/responsibility', params={'category': 'care_tasks', 'at': '2026-04-01T09:00'}).status_code == 422


def test_medication_board_shows_assignee_for_each_scheduled_dose(admin_client, db_session, account, patient,
                                                                  admin_user, limited_user):
    from routes.auth import create_access_token
    from test_medications import _make_med

    path = f'/api/patients/{patient.id}/calendar'
    grant(db_session, patient, limited_user)
    med = _make_med(admin_client, patient).json()['id']
    schedule = admin_client.post(f'/api/add/schedule/{med}', json={
        'patient_id': patient.id, 'cron_expression': '0 9,21 * * *', 'description': 'Twice daily', 'dose_amount': 1,
    })
    assert schedule.status_code == 200
    first = (datetime.now(timezone.utc).date() - timedelta(days=3)).isoformat()
    form = dict(kind='responsibility', timezone='UTC', repeat='daily', categories=['medications'])
    save(admin_client, path, **form, starts_at=f'{first}T06:00', ends_at=f'{first}T12:00', user_id=limited_user.id)
    save(admin_client, path, **form, starts_at=f'{first}T18:00', ends_at=f'{first}T23:00', user_id=admin_user.id)
    board = f'/api/schedules/daily?patient_id={patient.id}'
    response = admin_client.get(board)
    assert response.status_code == 200
    rows = response.json()['scheduled_medications']
    assert {datetime.fromisoformat(row['scheduled_time']).hour for row in rows} == {9, 21}
    for row in rows:
        person = limited_user if datetime.fromisoformat(row['scheduled_time']).hour == 9 else admin_user
        assert row['responsible_user_id'] == person.id and row['responsible_user_name'] == person.full_name
        assert not row['is_completed']
        assert 'type' not in row and 'calendar_coverage' not in row
    token = create_access_token(user=limited_user, account=account)
    headers = {'Authorization': f'Bearer {token}'}
    assert admin_client.get(board, headers=headers).status_code == 403
    limited_user.roles.append(Role(name='medication_reader', display_name='Medication reader',
                                   permissions=[get_permission_by_name(db_session, 'medications.read')]))
    db_session.commit()
    medication_board = admin_client.get(board, headers=headers)
    assert medication_board.status_code == 200
    medication_rows = medication_board.json()['scheduled_medications']
    assert len(medication_rows) == len(rows)
    assert all('responsible_user_name' not in row and 'responsible_user_id' not in row for row in medication_rows)


def test_deleted_assignee_stays_blocked_through_edits_until_reassigned(admin_client, patient, admin_user,
                                                                        limited_user, db_session):
    path = f'/api/patients/{patient.id}/calendar'
    grant(db_session, patient, limited_user)
    form = {**FORM, 'kind': 'nursing', 'user_id': limited_user.id, 'categories': ['nutrition'],
            'auto_complete': ['nutrition']}
    saved = save(admin_client, path, **form)
    url = f'{path}/{saved["id"]}'
    instant = '2026-03-06T15:30:00Z'
    assert lookup(admin_client, path, 'nutrition', instant)['auto_complete']
    # Delete the login at the database boundary, exercising the FK's SET NULL.
    db_session.query(User).filter_by(id=limited_user.id).delete(synchronize_session=False)
    db_session.commit()
    [window] = admin_client.get(path, params={'start': '2026-03-06', 'end': '2026-03-07'}).json()['occurrences']
    assert window['entry']['user_id'] is None and window['entry']['requires_assignee']
    assert lookup(admin_client, path, 'nutrition', instant)['entry_id'] is None
    renamed = admin_client.put(url, json={**form, 'user_id': None, 'title': 'Friday nurse'})
    assert renamed.status_code == 200 and renamed.json()['requires_assignee']
    assert lookup(admin_client, path, 'nutrition', instant)['auto_complete'] is False
    repaired = admin_client.put(url, json={**form, 'user_id': admin_user.id})
    assert repaired.status_code == 200
    assert lookup(admin_client, path, 'nutrition', instant) == {
        'entry_id': saved['id'], 'user_id': admin_user.id, 'user_name': admin_user.full_name, 'auto_complete': True,
    }
