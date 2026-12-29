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
from io import BytesIO

import pytest
from pypdf import PdfReader

from crud.users import get_role_by_name
from models import AccessLevel, Business, PatientAccess, Provider
from models.users import user_roles
from routes.auth import create_access_token

URL = '/api/reports/builder'
WINDOW = dict(start='2026-06-01T20:00', end='2026-06-02T08:00',
              sections=['alerts', 'spo2', 'care_tasks'], presentation='both')


@pytest.fixture
def directory(db_session, patient, admin_user, limited_user, account):
    now = datetime.now(timezone.utc)
    admin_user.email = 'parent@example.com'
    limited_user.email = 'inactive@example.com'
    limited_user.is_active = False
    limited_user.is_system_admin = True  # Even an admin must be active.
    provider = dict(first_name='Casey', last_name='Contact', provider_type='medical',
                    created_at=now, updated_at=now, account_id=account.id, patient_id=patient.id)
    contact = Provider(**provider, email='contact@example.com')
    db_session.add_all([contact, Provider(**provider, email='not an email'),
        Provider(**provider, email='retired@example.com', active=False),
        Business(name='Practice', email='office@example.com', account_id=account.id,
                 created_at=now, updated_at=now)])
    db_session.commit()
    return {'kind': 'provider', 'id': contact.id, 'email': contact.email}


def test_available_sections_and_recipients(admin_client, patient, directory):
    response = admin_client.get(URL, params={'patient_id': patient.id})
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    options = response.json()
    assert options['timezone'] == 'America/New_York' and not options['smtp_ready']
    assert options['start'].endswith('T20:00') and options['end'].endswith('T08:00')
    assert {r['key'] for r in options['sections'] if r['overnight']} == {
        'alerts', 'spo2', 'heart_rate', 'oxygen', 'medications', 'care_tasks', 'symptoms'}
    assert {(r['kind'], r['email']) for r in options['recipients']} == {
        ('provider', 'contact@example.com'), ('user', 'parent@example.com'), ('business', 'office@example.com')}
    assert options['schedules'] == []


def test_user_recipients_only_include_viewers_of_this_profile_and_admins(
        admin_client, db_session, patient, admin_user, limited_user):
    from crud.patients import create_patient
    other = create_patient(db_session, dict(first_name='Another', last_name='Profile', account_id=patient.account_id))
    admin_user.email = 'admin@example.com'
    admin_user.is_system_admin = False  # Active system_admin role only.
    limited_user.email = 'viewer@example.com'
    db_session.add(PatientAccess(patient_id=patient.id, user_id=limited_user.id, access_level=AccessLevel.VIEWER,
                                 granted_at=datetime.now(timezone.utc).replace(tzinfo=None)))
    db_session.commit()

    def user_ids(profile):
        options = admin_client.get(URL, params={'patient_id': profile.id}).json()
        return {r['id'] for r in options['recipients'] if r['kind'] == 'user'}

    assert user_ids(patient) == {admin_user.id, limited_user.id}
    assert user_ids(other) == {admin_user.id}


def test_role_admin_keeps_builder_access_on_reload(admin_client, admin_user, db_session, patient):
    admin_user.is_system_admin = False
    db_session.commit()
    assert admin_client.get(URL, params={'patient_id': patient.id}).is_success
    assert admin_client.get('/api/auth/session').json()['is_system_admin']


def test_temporary_admin_loses_access_without_relogin(
        admin_client, admin_user, limited_user, db_session, patient, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr('utils.datetime_utils.utc_now', lambda: now)
    expiry = now + timedelta(hours=1)
    admin_user.is_system_admin = False
    db_session.execute(user_roles.update().where(user_roles.c.user_id == admin_user.id)
                       .values(expires_at=expiry.replace(tzinfo=None)))
    db_session.commit()
    role_id = get_role_by_name(db_session, 'nurse').id
    target = f'/api/users/{limited_user.id}/roles/{role_id}'
    alias = f'/api/auth/users/{limited_user.id}/roles'

    def access():
        return [
            admin_client.get('/api/report-email').status_code,
            admin_client.get(URL, params={'patient_id': patient.id}).status_code,
            admin_client.post(URL+'/pdf', json={**WINDOW, 'patient_id': patient.id}).status_code,
            admin_client.post(target).status_code,
            admin_client.delete(f'{alias}/{role_id}').status_code,
            admin_client.post(alias, json={'role_id': role_id}).status_code,
            admin_client.delete(target).status_code,
        ]

    assert access() == [200] * 7
    assert admin_user.has_role('system_admin') and admin_user.has_permission('users.update')
    now = expiry
    db_session.expire_all()  # New request, same authentication token.
    assert access() == [403] * 7
    assert not admin_user.has_role('system_admin') and not admin_user.has_permission('users.update')
    session = admin_client.get('/api/auth/session').json()
    assert not session['is_system_admin'] and not session['roles'] and not session['permissions']
    assert not admin_client.get('/api/auth/first-run').json()['is_first_run']


def test_editing_other_roles_does_not_make_an_admin_assignment_permanent(
        admin_client, limited_user, db_session, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr('utils.datetime_utils.utc_now', lambda: now)
    expiry = now + timedelta(hours=1)
    admin = get_role_by_name(db_session, 'system_admin').id
    nurse = get_role_by_name(db_session, 'nurse').id
    user_id = limited_user.id
    assert admin_client.post(f'/api/auth/users/{user_id}/roles', json={
        'role_id': admin, 'expires_at': expiry.isoformat(),
    }).status_code == 200
    assert admin_client.put(f'/api/users/{user_id}', json={'role_ids': [admin, nurse]}).status_code == 200
    assert limited_user.is_superuser and limited_user.has_role('nurse')

    now = expiry
    db_session.expire_all()
    assert not limited_user.is_superuser and limited_user.has_role('nurse')
    assert limited_user.has_permission('patients.read') and not limited_user.has_permission('users.update')
    # A stale form removing the nurse role must not renew the expired one either.
    assert admin_client.put(f'/api/auth/users/{user_id}', json={'role_ids': [admin]}).status_code == 200
    assert not limited_user.roles
    assert admin_client.post(f'/api/users/{user_id}/roles/{admin}').status_code == 200
    assert limited_user.is_superuser


def test_offset_role_expiry_is_compared_in_utc(admin_client, limited_user, db_session):
    expired = datetime.now(timezone.utc) - timedelta(hours=1)
    local = expired.astimezone(timezone(timedelta(hours=5)))
    admin = get_role_by_name(db_session, 'system_admin')
    assert admin_client.post(f'/api/auth/users/{limited_user.id}/roles', json={
        'role_id': admin.id, 'expires_at': local.isoformat(),
    }).status_code == 200
    assert not limited_user.is_superuser


def test_requires_unrestricted_admin(client, admin_user, account, patient):
    token = create_access_token(user=admin_user, account=account, auth_level='full', read_restricted=True)
    client.headers.update({'Authorization': f'Bearer {token}'})
    assert client.get(URL, params={'patient_id': patient.id}).status_code == 403
    assert client.get('/api/report-email').status_code == 403
    assert client.post(URL+'/pdf', json={**WINDOW, 'patient_id': patient.id}).status_code == 403


def test_no_other_account_profile(admin_client, db_session, patient):
    from models import Account
    other = Account(name='Another account', slug='another-account', password_hash='unused')
    db_session.add(other)
    db_session.flush()
    patient.account_id = other.id
    db_session.commit()
    assert admin_client.get(URL, params={'patient_id': patient.id}).status_code == 404
    assert admin_client.post(URL+'/pdf', json={**WINDOW, 'patient_id': patient.id}).status_code == 404


@pytest.mark.parametrize('change', [dict(sections=[]), dict(sections=['not_a_metric']),
    dict(presentation='raw'), dict(end=WINDOW['start']), dict(end='2026-06-09T12:00'),
    dict(start='2026-03-08T02:15', end='2026-03-08T06:00'), dict(start='2026-06-01T20:00Z')])
def test_invalid_range_or_field(admin_client, patient, change):
    response = admin_client.post(URL+'/pdf', json={**WINDOW, 'patient_id': patient.id, **change})
    assert response.status_code == 422


def test_custom_range_series_and_overnight_agree(db_session, admin_client, patient):
    from models import MonitoringAlert, PulseOxData, Vital
    start = datetime(2026, 6, 2, tzinfo=timezone.utc)  # 8 pm local
    for minute, value in [(-1, 79), (0, 98), (1, 88), (12, 92), (720, 76)]:
        stamp = start + timedelta(minutes=minute)
        db_session.add(PulseOxData(patient_id=patient.id, timestamp=stamp, spo2=value,
                                   bpm=73, created_at=stamp))
    for unit, value in [('kg', 40), ('lb', 88)]:
        db_session.add(Vital(patient_id=patient.id, timestamp=start, vital_type='weight',
                             value=value, unit=unit, created_at=start))
    db_session.add(MonitoringAlert(patient_id=patient.id, start_time=start, created_at=start,
                                   spo2_min=88, acknowledged=False))
    db_session.commit()
    night = admin_client.get('/api/reports/overnight', params={'patient_id': patient.id,
                             'report_date': '2026-06-01'}).json()
    import report_builder
    spec = report_builder.ReportSpec(**{**WINDOW, 'patient_id': patient.id, 'sections': ['spo2', 'alerts', 'weight']})
    start, end, data = report_builder.report_data(db_session, patient, spec)
    assert data['alerts'] == night['alerts'] and not data['alerts']['items'][0]['acknowledged']
    assert data['vitals_summary']['spo2'] == night['vitals_summary']['spo2']
    assert start.hour == 20 and end.hour == 8
    series = {s['unit']: s for s in data['series']}
    assert set(series) == {'%', 'kg', 'lb'}
    assert series['%']['points'][0]['min'] == 88 and series['%']['points'][0]['max'] == 98
    assert sum(p['count'] for p in series['%']['points']) == 3
    assert series['kg']['points'][0]['avg'] == 40


def test_multiday_keeps_distinct_tasks_and_ignores_undone_logs(db_session, patient):
    from models import CareTask, CareTaskSchedule, CareTaskLog
    from report_builder import ReportSpec, report_data
    start = datetime(2026, 6, 2, 4, tzinfo=timezone.utc)
    item = CareTask(patient_id=patient.id, account_id=patient.account_id, name='Night check',
                    created_at=start, updated_at=start)
    db_session.add(item)
    db_session.flush()
    schedule = CareTaskSchedule(patient_id=patient.id, care_task_id=item.id,
        cron_expression='0 4 * * *', created_at=start, updated_at=start)
    db_session.add(schedule)
    db_session.flush()
    for day in (0, 1):
        stamp = start + timedelta(days=day)
        db_session.add(CareTaskLog(patient_id=patient.id, care_task_id=item.id,
            schedule_id=schedule.id, completed_at=stamp, status='skipped', created_at=stamp,
            scheduled_time=stamp.replace(tzinfo=None), voided_at=stamp if day else None))
    db_session.commit()
    spec = ReportSpec(**{**WINDOW, 'patient_id': patient.id, 'end': '2026-06-03T08:00'})
    _, _, data = report_data(db_session, patient, spec)
    tasks = data['care_checklist']['care_tasks']
    assert [t['status'] for t in tasks if t['name'] == 'Night check'] == ['skipped', 'missed']


def test_foreign_records_and_recipients_never_leave_account(admin_client, patient, db_session, limited_user):
    from models import Account, MonitoringAlert, Symptom
    from report_builder import ReportSpec, report_data
    other = Account(name='Other family', slug='wrong-owner', password_hash='unused')
    db_session.add(other)
    db_session.flush()
    stamp = datetime(2026, 6, 2, tzinfo=timezone.utc)
    common = dict(account_id=other.id, patient_id=patient.id, created_at=stamp)
    limited_user.account_id = other.id
    limited_user.is_system_admin = True
    limited_user.email = 'foreign-admin@example.com'
    db_session.add_all([
        Symptom(**common, timestamp=stamp, symptom_type='Other observation'),
        MonitoringAlert(**common, start_time=stamp),
        Provider(**common, first_name='Wrong', last_name='Contact', email='other@example.com',
                 provider_type='medical', updated_at=stamp),
        Business(name='Wrong practice', email='business@example.com', account_id=other.id,
                 created_at=stamp, updated_at=stamp),
    ])
    db_session.commit()
    spec = ReportSpec(**{**WINDOW, 'patient_id': patient.id, 'sections': ['alerts', 'symptoms']})
    _, _, data = report_data(db_session, patient, spec)
    assert data['alerts']['items'] == [] and data['symptoms'] == []
    assert not admin_client.get(URL, params={'patient_id': patient.id}).json()['recipients']


def test_oxygen_includes_recorded_unit(admin_client, patient, db_session):
    from models import MonitoringAlert
    stamp = datetime(2026, 6, 2, tzinfo=timezone.utc)
    db_session.add(MonitoringAlert(patient_id=patient.id, start_time=stamp, created_at=stamp,
                                   oxygen_used=True, oxygen_highest=2.5, oxygen_unit='L/min'))
    db_session.commit()
    result = admin_client.post(URL+'/pdf', json={**WINDOW, 'patient_id': patient.id, 'sections': ['oxygen']})
    text = PdfReader(BytesIO(result.content)).pages[0].extract_text()
    assert '2.5 L/min' in text


def test_download_is_local_and_limited_to_selected_data(admin_client, patient, db_session):
    from models import Symptom
    start = datetime(2026, 6, 2, tzinfo=timezone.utc)
    for minutes, name in [(0, 'Included finding'), (720, 'Outside finding')]:
        db_session.add(Symptom(patient_id=patient.id, timestamp=start + timedelta(minutes=minutes),
                               symptom_type=name, created_at=start))
    db_session.commit()
    for sections in [['symptoms'], ['alerts']]:
        response = admin_client.post(URL+'/pdf', json={**WINDOW, 'patient_id': patient.id, 'sections': sections})
        assert response.status_code == 200
        assert response.headers['cache-control'] == 'no-store'
        assert response.headers['content-type'] == 'application/pdf'
        text = ' '.join(page.extract_text() for page in PdfReader(BytesIO(response.content)).pages)
        assert ('Included finding' in text) == ('symptoms' in sections)
        assert 'Outside finding' not in text
