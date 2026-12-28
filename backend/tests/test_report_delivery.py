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
from unittest.mock import MagicMock

import pytest
from pypdf import PdfReader

from crud.users import get_role_by_name
from models import PatientAccess, ReportSchedule
from models.users import user_roles

URL = '/api/reports/builder'
EMAIL = '/api/report-email'
SMTP = dict(host='mail.example.com', port=465, security='tls', sender='hub@example.com')
NOW = datetime(2026, 3, 7, 14, 0, tzinfo=timezone.utc)  # 09:00 EST


@pytest.fixture
def delivery(admin_client, patient, db_session, admin_user, monkeypatch):
    admin_user.email = 'parent@example.com'
    db_session.commit()
    fixture = MagicMock()
    monkeypatch.setattr('smtplib.SMTP_SSL', fixture)
    monkeypatch.setattr('routes.report_builder.utc_now', lambda: NOW)
    assert admin_client.put(EMAIL, json=SMTP).status_code == 200
    payload = dict(patient_id=patient.id, start='2026-03-06T20:00', end='2026-03-07T08:00',
                   sections=['alerts', 'spo2'], presentation='charts',
                   recipient=dict(kind='user', id=admin_user.id, email=admin_user.email))
    return payload, fixture.return_value.__enter__.return_value


def test_report_is_one_server_built_pdf(admin_client, delivery, patient):
    payload, smtp = delivery
    response = admin_client.post(URL+'/send', json=payload)
    assert response.status_code == 200 and response.json()['sent']
    smtp.send_message.assert_called_once()
    message = smtp.send_message.call_args.args[0]
    assert message['To'] == payload['recipient']['email']
    assert patient.first_name not in message['Subject'] + message.get_body().get_content()
    attachment, = message.iter_attachments()
    assert attachment.get_content_type() == 'application/pdf'
    assert patient.first_name in PdfReader(BytesIO(attachment.get_payload(decode=True))).pages[0].extract_text()
    assert not smtp.login.called and not smtp.starttls.called


def test_no_arbitrary_address_or_stale_selection(admin_client, delivery, admin_user, db_session):
    payload, smtp = delivery
    for tamper in [{'email': 'other@example.com'}, {'kind': 'provider'}, {'id': 999999}]:
        request = {**payload, 'recipient': {**payload['recipient'], **tamper}}
        assert admin_client.post(URL+'/send', json=request).status_code == 409
    assert admin_client.post(URL+'/send', json={**payload, 'pdf': 'arbitrary'}).status_code == 422
    admin_user.email = 'changed@example.com'
    db_session.commit()
    assert admin_client.post(URL+'/send', json=payload).status_code == 409
    smtp.send_message.assert_not_called()


def schedules(client, payload):
    return client.get(URL, params={'patient_id': payload['patient_id']}).json()['schedules']


@pytest.fixture
def viewer_delivery(delivery, db_session, limited_user):
    payload, smtp = delivery
    limited_user.email = 'viewer@example.com'
    db_session.commit()
    payload['recipient'] = dict(kind='user', id=limited_user.id, email=limited_user.email)
    return payload, smtp


@pytest.mark.parametrize('endpoint', ['send', 'schedules'])
@pytest.mark.parametrize('access', ['missing', 'revoked', 'expired'])
def test_same_account_user_without_profile_access_is_rejected(
        admin_client, viewer_delivery, db_session, endpoint, access, monkeypatch):
    payload, smtp = viewer_delivery
    monkeypatch.setattr('report_builder.utc_now', lambda: NOW)
    if access != 'missing':
        now = NOW.replace(tzinfo=None)
        db_session.add(PatientAccess(patient_id=payload['patient_id'], user_id=payload['recipient']['id'],
                                     granted_at=now - timedelta(days=1), is_active=access != 'revoked',
                                     expires_at=now if access == 'expired' else None))
        db_session.commit()
    if endpoint == 'schedules':
        payload['send_time'] = '08:05'
    assert admin_client.post(f'{URL}/{endpoint}', json=payload).status_code == 409
    assert not schedules(admin_client, payload)
    smtp.send_message.assert_not_called()


def test_daily_is_opt_in_and_removable(admin_client, delivery):
    payload, smtp = delivery
    assert admin_client.post(URL+'/schedules', json={**payload, 'send_time': '07:59'}).status_code == 422
    body = {**payload, 'send_time': '08:05'}
    assert admin_client.post(URL+'/schedules', json=body).status_code == 201
    assert admin_client.post(URL+'/schedules', json=body).status_code == 409
    schedule, = schedules(admin_client, payload)
    assert schedule['days_back'] == 1 and schedule['start_time'] == '20:00'
    assert schedule['end_time'] == '08:00' and schedule['send_time'] == '08:05'
    assert schedule['last_date'] is None
    path = f"{URL}/schedules/{schedule['id']}"
    assert admin_client.delete(path, params={'patient_id': 999999}).status_code == 404
    assert admin_client.delete(path, params={'patient_id': payload['patient_id']}).status_code == 204
    assert not schedules(admin_client, payload)
    assert admin_client.post(URL+'/schedules', json=body).status_code == 201
    assert admin_client.delete(EMAIL).is_success
    assert not schedules(admin_client, payload)
    assert admin_client.post(URL+'/send', json=payload).status_code == 409
    smtp.send_message.assert_not_called()


@pytest.fixture
def daily(admin_client, delivery):
    payload, smtp = delivery
    result = admin_client.post(URL+'/schedules', json={**payload, 'send_time': '08:05'})
    assert result.status_code == 201
    return result.json()['id'], smtp


def test_daily_follows_local_clock_across_dst_and_restart(db_session, daily, monkeypatch):
    from modules.report_delivery import run_due
    import report_builder
    row_id, smtp = daily
    due = datetime(2026, 3, 8, 12, 5, tzinfo=timezone.utc)  # 08:05 EDT
    data = MagicMock(wraps=report_builder.report_data)
    monkeypatch.setattr(report_builder, 'report_data', data)
    for instant in [NOW, due - timedelta(seconds=1)]:
        run_due(db_session, instant)
    smtp.send_message.assert_not_called()
    run_due(db_session, due)
    run_due(db_session, due + timedelta(minutes=15))
    smtp.send_message.assert_called_once()
    spec = data.call_args.args[-1]
    assert spec.start == datetime(2026, 3, 7, 20) and spec.end == datetime(2026, 3, 8, 8)
    assert db_session.get(ReportSchedule, row_id).last_status == 'sent'
    run_due(db_session, due + timedelta(days=1))
    assert smtp.send_message.call_count == 2


@pytest.mark.parametrize('change', ['address', 'inactive', 'demoted', 'inactive_profile', 'inactive_account'])
def test_recurring_delivery_rechecks_approval(daily, db_session, admin_user, account, patient, change):
    from modules.report_delivery import run_due
    row_id, smtp = daily
    if change == 'address':
        admin_user.email = 'different@example.com'
    if change == 'inactive':
        admin_user.is_active = False
    if change == 'demoted':
        admin_user.is_system_admin = False
        admin_user.roles = []
    if change == 'inactive_profile':
        patient.is_active = False
    if change == 'inactive_account':
        account.is_active = False
    db_session.commit()
    run_due(db_session, NOW + timedelta(days=1))
    assert db_session.get(ReportSchedule, row_id).last_status == 'paused'
    admin_user.email = 'parent@example.com'
    db_session.commit()
    run_due(db_session, NOW + timedelta(days=2))
    smtp.send_message.assert_not_called()


@pytest.mark.parametrize('change', ['revoked', 'expired'])
def test_daily_rechecks_recipient_grant_at_delivery(
        admin_client, viewer_delivery, db_session, monkeypatch, change):
    from modules.report_delivery import run_due
    payload, smtp = viewer_delivery
    now = NOW
    monkeypatch.setattr('report_builder.utc_now', lambda: now)
    grant = PatientAccess(patient_id=payload['patient_id'], user_id=payload['recipient']['id'],
                          granted_at=now.replace(tzinfo=None))
    if change == 'expired':
        grant.expires_at = (now + timedelta(days=2)).replace(tzinfo=None)
    db_session.add(grant)
    db_session.commit()
    assert admin_client.post(URL+'/schedules', json={**payload, 'send_time': '08:05'}).status_code == 201

    now += timedelta(days=1)
    run_due(db_session, now)
    smtp.send_message.assert_called_once()
    assert smtp.send_message.call_args.args[0]['To'] == payload['recipient']['email']

    if change == 'revoked':
        grant.is_active = False
        db_session.commit()
    now += timedelta(days=1)
    run_due(db_session, now)
    schedule, = schedules(admin_client, payload)
    assert schedule['last_status'] == 'paused'
    assert schedule['recipient'] is None
    smtp.send_message.assert_called_once()


@pytest.mark.parametrize('role_only', ['creator', 'creator_during_render', 'recipient'])
def test_daily_rechecks_temporary_admin_at_delivery(
        admin_client, viewer_delivery, db_session, admin_user, monkeypatch, role_only):
    from modules.report_delivery import run_due
    payload, smtp = viewer_delivery
    now = NOW
    monkeypatch.setattr('utils.datetime_utils.utc_now', lambda: now)
    monkeypatch.setattr('report_builder.utc_now', lambda: now)
    expiry = now + timedelta(days=2)
    recipient_id = payload['recipient']['id']
    grant = PatientAccess(patient_id=payload['patient_id'], user_id=recipient_id,
                          granted_at=now.replace(tzinfo=None))
    if role_only != 'recipient':
        admin_user.is_system_admin = False
        db_session.add(grant)  # Recipient independently eligible even after expiry.
    else:
        role = get_role_by_name(db_session, 'system_admin')
        assert admin_client.post(f'/api/auth/users/{recipient_id}/roles', json={
            'role_id': role.id, 'expires_at': expiry.isoformat(),
        }).status_code == 200
    db_session.execute(user_roles.update().where(user_roles.c.user_id == admin_user.id)
                       .values(expires_at=expiry.replace(tzinfo=None)))
    db_session.commit()
    response = admin_client.post(URL+'/schedules', json={**payload, 'send_time': '08:05'})
    assert response.status_code == 201
    row_id = response.json()['id']

    now += timedelta(days=1)
    run_due(db_session, now)
    smtp.send_message.assert_called_once()
    assert db_session.get(ReportSchedule, row_id).last_status == 'sent'
    now = expiry
    if role_only == 'creator_during_render':
        from report_builder import build_pdf

        def finish_at_expiry(*args):
            nonlocal now
            pdf = build_pdf(*args)
            now = expiry
            return pdf

        now -= timedelta(seconds=1)
        monkeypatch.setattr('modules.report_delivery.build_pdf', finish_at_expiry)
    run_due(db_session, now)
    assert db_session.get(ReportSchedule, row_id).last_status == 'paused'
    smtp.send_message.assert_called_once()

    if role_only == 'recipient':
        # The creator's explicit flag still authorizes them, but not the recipient.
        assert schedules(admin_client, payload)[0]['recipient'] is None
        assert admin_client.post(URL+'/send', json=payload).status_code == 409
        smtp.send_message.assert_called_once()
        db_session.add(grant)
        db_session.commit()
        assert admin_client.post(URL+'/send', json=payload).status_code == 200
        assert smtp.send_message.call_count == 2


def test_uncertain_delivery_not_repeated_that_day(daily, db_session):
    from modules.report_delivery import run_due
    row_id, smtp = daily
    smtp.send_message.side_effect = OSError('connection lost')
    run_due(db_session, NOW + timedelta(days=1))
    run_due(db_session, NOW + timedelta(days=1, hours=1))
    assert db_session.get(ReportSchedule, row_id).last_status == 'failed'
    smtp.send_message.assert_called_once()
    smtp.send_message.side_effect = None
    run_due(db_session, NOW + timedelta(days=2))
    assert db_session.get(ReportSchedule, row_id).last_status == 'sent'
    assert smtp.send_message.call_count == 2


def test_care_export_excludes_mail_and_delivery(db_session, daily, patient, account):
    from crud.backup import export_patient_to_targz
    import tarfile
    data, _ = export_patient_to_targz(db_session, patient.id, account.id)
    with tarfile.open(fileobj=BytesIO(data), mode='r:gz') as archive:
        for item in archive:
            if item.isfile():
                assert 'report_schedules.json' not in item.name
                assert 'report_mail_settings.json' not in item.name
                assert b'mail.example.com' not in archive.extractfile(item).read()
