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
"""User-management routes — admin password reset and the PUT update handler.

Covers POST /api/users/{id}/reset-password (new, system-admin only) and the
PUT /api/users/{id} fix that lets full_name/email/is_active/pin actually save.
"""
import bcrypt
import pytest


@pytest.fixture
def target_user(db_session, account):
    """A plain non-admin user to act upon (reset password / edit)."""
    from crud.users import create_user
    user = create_user(
        db_session, username="target_test", password="origpass123",
        full_name="Target Test", email="target@example.com",
        is_system_admin=False, role_ids=None, force_password_reset=False,
    )
    user.account_id = account.id
    db_session.commit()
    db_session.refresh(user)
    return user


def _reload(db_session, user_id):
    from crud.users import get_user_by_id
    db_session.expire_all()
    return get_user_by_id(db_session, user_id)


USER_APIS = ('/api/users', '/api/auth/users')


@pytest.fixture
def admin_role(db_session):
    from crud.users import create_role, get_role_by_name
    return get_role_by_name(db_session, 'system_admin') or create_role(
        db_session, 'system_admin', 'System administrator',
    )


@pytest.fixture
def other_account(db_session, account):
    from models.users import Account
    other = Account(name='Other', slug='other', password_hash=account.password_hash, is_active=True)
    db_session.add(other)
    db_session.commit()
    return other


@pytest.fixture
def editor(db_session, account):
    from crud.users import get_permission_by_name, create_permission
    from models.users import Role, User
    permissions = [
        get_permission_by_name(db_session, name) or create_permission(db_session, name, name, 'users')
        for name in ('users.create', 'users.update', 'users.delete')
    ]
    role = Role(name='user_editor', display_name='User editor', permissions=permissions)
    user = User(username='editor', full_name='User editor', account_id=account.id,
                password_hash=account.password_hash, roles=[role], is_active=True)
    db_session.add(user)
    db_session.commit()
    assert user.has_permission('users.update') and not user.is_superuser
    return user


@pytest.fixture
def editor_client(client, editor, account):
    from tests.conftest import _auth
    return _auth(client, editor, account)


def _add_role(client, prefix, user_id, role_id):
    path = f'{prefix}/{user_id}/roles'
    if prefix == '/api/auth/users':
        return client.post(path, json={'role_id': role_id})
    return client.post(f'{path}/{role_id}')


@pytest.mark.parametrize('prefix', USER_APIS)
def test_user_cannot_grant_self_admin(prefix, client, db_session, account, target_user, admin_role):
    from tests.conftest import _auth
    own_client = _auth(client, target_user, account)
    assert _add_role(own_client, prefix, target_user.id, admin_role.id).status_code == 403
    assert not _reload(db_session, target_user.id).is_superuser


@pytest.mark.parametrize('prefix', USER_APIS)
def test_editor_cannot_remove_admin_role(prefix, editor_client, db_session, target_user, admin_role):
    target_user.roles.append(admin_role)
    db_session.commit()
    response = editor_client.delete(f'{prefix}/{target_user.id}/roles/{admin_role.id}')
    assert response.status_code == 403
    assert _reload(db_session, target_user.id).is_superuser


@pytest.mark.parametrize('locked', ['account', 'user'])
def test_locked_admin_cannot_change_roles(locked, admin_client, admin_user, account, db_session, target_user, admin_role):
    from datetime import datetime, timedelta
    subject = account if locked == 'account' else admin_user
    subject.locked_until = datetime.utcnow() + timedelta(minutes=10)
    db_session.commit()
    assert _add_role(admin_client, '/api/users', target_user.id, admin_role.id).status_code == 403
    assert not _reload(db_session, target_user.id).is_superuser


@pytest.mark.parametrize('prefix', USER_APIS)
def test_role_changes_require_unlocked_matching_session(
    prefix, client, db_session, account, admin_user, other_account, target_user, admin_role,
):
    from routes.auth import create_access_token
    for session_account, restricted in [(account, True), (other_account, False)]:
        token = create_access_token(admin_user, session_account, read_restricted=restricted)
        client.cookies.set('session_token', token)
        assert _add_role(client, prefix, target_user.id, admin_role.id).status_code == 403
        assert not _reload(db_session, target_user.id).is_superuser


@pytest.mark.parametrize('prefix', USER_APIS)
def test_admin_can_only_manage_roles_in_own_account(
    prefix, admin_client, db_session, other_account, target_user, admin_role,
):
    path = f'{prefix}/{target_user.id}/roles/{admin_role.id}'
    assert _add_role(admin_client, prefix, target_user.id, admin_role.id).status_code == 200
    assert _reload(db_session, target_user.id).is_superuser
    assert admin_client.delete(path).status_code == 200
    assert not _reload(db_session, target_user.id).is_superuser

    target_user.account_id = other_account.id
    db_session.commit()
    assert _add_role(admin_client, prefix, target_user.id, admin_role.id).status_code == 404
    assert admin_client.delete(path).status_code == 404
    assert admin_client.put(f'{prefix}/{target_user.id}', json={'role_ids': [admin_role.id]}).status_code == 404
    assert admin_client.delete(f'{prefix}/{target_user.id}').status_code == 404
    assert not _reload(db_session, target_user.id).is_superuser


def _new_user(role_ids):
    from secrets import token_urlsafe
    return {'username': 'new_editor_target', 'full_name': 'New user',
            'password': token_urlsafe(24), 'role_ids': role_ids}


@pytest.mark.parametrize('prefix', USER_APIS)
def test_restricted_admin_cannot_set_role_lists(prefix, client, db_session, account, admin_user, target_user, admin_role):
    from routes.auth import create_access_token
    client.cookies.set('session_token', create_access_token(admin_user, account, read_restricted=True))
    roles = [admin_role.id]
    assert client.put(f'{prefix}/{target_user.id}', json={'role_ids': roles}).status_code == 403
    response = client.post(prefix, json=_new_user(roles))
    assert response.status_code == 403
    assert not _reload(db_session, target_user.id).is_superuser


def test_admin_cannot_reset_another_accounts_user(admin_client, db_session, other_account, target_user):
    from secrets import token_urlsafe
    target_user.account_id = other_account.id
    db_session.commit()
    path = f'/api/users/{target_user.id}'
    assert admin_client.post(f'{path}/force-password-reset').status_code == 404
    response = admin_client.post(f'{path}/reset-password', json={'new_password': token_urlsafe(24)})
    assert response.status_code == 404
    assert not _reload(db_session, target_user.id).force_password_reset


@pytest.mark.parametrize('prefix', USER_APIS)
def test_editor_cannot_create_an_admin(prefix, editor_client, db_session, admin_role, editor):
    from crud.users import get_user_by_username
    payload = _new_user([editor.roles[0].id, admin_role.id])
    response = editor_client.post(prefix, json=payload)
    assert response.status_code == 403
    assert get_user_by_username(db_session, payload['username']) is None


@pytest.mark.parametrize('prefix', USER_APIS)
def test_editor_cannot_promote_self_by_replacing_roles(prefix, editor_client, db_session, admin_role, editor):
    response = editor_client.put(f'{prefix}/{editor.id}', json={
        'role_ids': [admin_role.id], 'full_name': 'Rejected',
    })
    assert response.status_code == 403
    user = _reload(db_session, editor.id)
    assert not user.is_superuser and user.full_name != 'Rejected'


@pytest.mark.parametrize('prefix', USER_APIS)
def test_editor_cannot_change_admin_accounts(
    prefix, editor_client, db_session, admin_user, target_user, admin_role,
):
    target_user.roles.append(admin_role)
    db_session.commit()
    for user in (admin_user, target_user):
        path = f'{prefix}/{user.id}'
        assert editor_client.put(path, json={'is_active': False}).status_code == 403
        assert editor_client.put(path, json={'role_ids': []}).status_code == 403
        assert editor_client.delete(path).status_code == 403
        persisted = _reload(db_session, user.id)
        assert persisted.is_active and persisted.is_superuser


@pytest.mark.parametrize('prefix', USER_APIS)
def test_editor_can_create_and_edit_ordinary_users(prefix, editor_client, db_session):
    response = editor_client.post(prefix, json=_new_user([]))
    assert response.status_code in (200, 201)
    user_id = response.json()['id']
    response = editor_client.put(f'{prefix}/{user_id}', json={'full_name': 'Edited', 'role_ids': []})
    assert response.status_code == 200
    user = _reload(db_session, user_id)
    assert user.full_name == 'Edited' and not user.is_superuser


@pytest.mark.parametrize('prefix', USER_APIS)
def test_editor_can_save_ordinary_details_without_regranting_roles(prefix, editor_client, editor, db_session):
    response = editor_client.put(f'{prefix}/{editor.id}', json={
        'full_name': 'Updated editor', 'role_ids': [editor.roles[0].id],
    })
    assert response.status_code == 200
    user = _reload(db_session, editor.id)
    assert user.full_name == 'Updated editor' and user.has_permission('users.update')


@pytest.mark.parametrize('prefix', USER_APIS)
def test_role_based_admin_can_set_and_clear_roles(prefix, client, db_session, account, target_user, admin_role):
    from tests.conftest import _auth
    target_user.roles.append(admin_role)
    db_session.commit()
    own_client = _auth(client, target_user, account)
    response = own_client.post(prefix, json=_new_user([admin_role.id]))
    assert response.status_code in (200, 201)
    user_id = response.json()['id']
    assert _reload(db_session, user_id).is_superuser
    assert own_client.put(f'{prefix}/{user_id}', json={'role_ids': []}).status_code == 200
    assert not _reload(db_session, user_id).is_superuser


@pytest.mark.parametrize('resource', ['roles', 'permissions'])
def test_editor_cannot_redefine_access(resource, editor_client, db_session, editor, admin_role):
    role = editor.roles[0]
    permission = role.permissions[0]
    path = f'/api/users/{resource}'
    item = role if resource == 'roles' else permission
    data = {'name': 'new_access', 'display_name': 'New access', 'category': 'users'}
    assert editor_client.post(path, json=data).status_code == 403
    assert editor_client.put(f'{path}/{item.id}', json={'permission_ids': [], **data}).status_code == 403
    assert editor_client.delete(f'{path}/{item.id}').status_code == 403
    if resource == 'roles':
        assert editor_client.put(f'{path}/{admin_role.id}', json={'permission_ids': []}).status_code == 403
    db_session.expire_all()
    assert editor.has_permission('users.update') and item.name != data['name']


def test_admin_can_manage_custom_roles(admin_client, editor):
    permission_id = editor.roles[0].permissions[0].id
    response = admin_client.post('/api/users/roles', json={
        'name': 'custom_role', 'display_name': 'Custom', 'permission_ids': [permission_id],
    })
    assert response.status_code == 200
    assert [p['id'] for p in response.json()['permissions']] == [permission_id]
    path = f"/api/users/roles/{response.json()['id']}"
    response = admin_client.put(path, json={'permission_ids': []})
    assert response.status_code == 200 and response.json()['permissions'] == []
    assert admin_client.delete(path).status_code == 200


@pytest.mark.parametrize('resource', ['roles', 'permissions'])
def test_admin_cannot_modify_grants_used_by_another_account(
    resource, admin_client, db_session, editor, other_account,
):
    editor.account_id = other_account.id
    db_session.commit()
    role = editor.roles[0]
    item = role if resource == 'roles' else role.permissions[0]
    path = f'/api/users/{resource}/{item.id}'
    assert admin_client.put(path, json={'is_active': False}).status_code == 403
    assert admin_client.delete(path).status_code == 403
    db_session.expire_all()
    assert item.is_active and editor.has_permission('users.update')


def test_editor_cannot_grant_self_profile_access(editor_client, editor, db_session, patient):
    from schemas.patient import PatientAccess
    response = editor_client.put(f'/api/users/{editor.id}/patients', json={'patient_ids': [patient.id]})
    assert response.status_code == 403
    assert not db_session.query(PatientAccess).filter_by(user_id=editor.id).count()


def test_profile_grants_require_same_account_user_and_profile(
    admin_client, db_session, account, target_user, patient, other_account,
):
    from schemas.patient import PatientAccess
    path = f'/api/users/{target_user.id}/patients'
    patient.account_id = other_account.id
    db_session.commit()
    assert admin_client.put(path, json={'patient_ids': [patient.id]}).status_code == 404
    patient.account_id = account.id
    target_user.account_id = other_account.id
    db_session.commit()
    assert admin_client.get(path).status_code == 404
    assert admin_client.put(path, json={'patient_ids': [patient.id]}).status_code == 404
    assert not db_session.query(PatientAccess).filter_by(user_id=target_user.id).count()


def test_editor_reads_only_current_profile_assignments(editor_client, db_session, patient, target_user):
    from datetime import timedelta
    from schemas.patient import PatientAccess
    from utils.datetime_utils import utc_now

    now = utc_now().replace(tzinfo=None)
    first, second = [PatientAccess(patient_id=patient.id, user_id=target_user.id,
                                   granted_at=now - timedelta(days=1)) for _ in range(2)]
    db_session.add_all([first, second])
    db_session.commit()
    path = f'/api/users/{target_user.id}/patients'
    assert editor_client.get(path).json() == {'patient_ids': [patient.id]}

    patient.is_active = False
    db_session.commit()
    assert editor_client.get(path).json() == {'patient_ids': []}

    patient.is_active = True
    first.is_active = False
    second.expires_at = now
    db_session.commit()
    assert editor_client.get(path).json() == {'patient_ids': []}


@pytest.mark.parametrize('active_at_expiry', [True, False])
def test_adding_profile_does_not_upgrade_retained_viewer(
    admin_client, db_session, patient, target_user, other_account, active_at_expiry,
):
    from datetime import timedelta
    from crud.patients import create_patient
    from schemas.patient import AccessLevel, PatientAccess
    from utils.datetime_utils import utc_now

    added = create_patient(db_session, dict(first_name='New', last_name='Profile', account_id=patient.account_id))
    foreign = create_patient(db_session, dict(first_name='Other', last_name='Profile', account_id=other_account.id))
    now = utc_now().replace(tzinfo=None)
    expiry = now + timedelta(days=1)
    db_session.add_all([
        PatientAccess(user_id=target_user.id, patient_id=patient.id, granted_at=now,
                      access_level=AccessLevel.VIEWER, expires_at=expiry),
        PatientAccess(user_id=target_user.id, patient_id=patient.id, granted_at=now,
                      access_level=AccessLevel.OWNER, is_active=False),
        PatientAccess(user_id=target_user.id, patient_id=foreign.id, granted_at=now),
    ])
    db_session.commit()

    path = f'/api/users/{target_user.id}/patients'
    assert admin_client.get(path).json() == {'patient_ids': [patient.id]}
    assert admin_client.put(path, json={'patient_ids': [patient.id, added.id, added.id]}).status_code == 200
    grants = db_session.query(PatientAccess).filter_by(user_id=target_user.id, is_active=True)
    viewer = grants.filter_by(patient_id=patient.id).one()
    assert viewer.access_level == AccessLevel.VIEWER and viewer.expires_at == expiry
    assert grants.filter_by(patient_id=added.id).one().access_level == AccessLevel.CAREGIVER
    assert grants.filter_by(patient_id=foreign.id).count() == 1

    # A form opened before expiry can still echo the old selection.
    form = admin_client.get(path).json()
    viewer.expires_at = now
    viewer.is_active = active_at_expiry
    db_session.commit()
    saved = admin_client.put(path, json=form)
    assert saved.json()['patient_ids'] == [added.id]
    assert admin_client.get(path).json() == {'patient_ids': [added.id]}


def test_revoking_duplicate_profile_grants_stops_report_delivery(
    admin_client, db_session, patient, target_user, limited_user, monkeypatch,
):
    from datetime import datetime, timedelta, timezone
    from unittest.mock import Mock
    from models import ReportMailSettings
    from modules.report_delivery import run_due
    from schemas.patient import PatientAccess

    now = datetime(2026, 6, 2, 16, tzinfo=timezone.utc)
    monkeypatch.setattr('routes.report_builder.utc_now', lambda: now)
    monkeypatch.setattr('report_builder.utc_now', lambda: now)
    deliver = Mock()
    monkeypatch.setattr('modules.report_delivery.deliver', deliver)
    db_session.add(ReportMailSettings(account_id=patient.account_id, host='mail.invalid', port=465,
                                      security='tls', sender='reports@example.com', username=''))
    limited_user.email = 'other@example.com'
    for user in (target_user, target_user, limited_user):
        db_session.add(PatientAccess(patient_id=patient.id, user_id=user.id,
                                     granted_at=now.replace(tzinfo=None)))
    db_session.commit()

    builder = '/api/reports/builder'
    params = {'patient_id': patient.id}
    options = admin_client.get(builder, params=params).json()
    recipient = {'kind': 'user', 'id': target_user.id, 'email': target_user.email}
    assert admin_client.post(f'{builder}/schedules', json={
        **params, 'recipient': recipient, 'start': options['start'], 'end': options['end'],
        'sections': ['spo2'], 'presentation': 'tables', 'send_time': '08:05',
    }).status_code == 201

    path = f'/api/users/{target_user.id}/patients'
    assert admin_client.put(path, json={'patient_ids': []}).status_code == 200
    now += timedelta(days=1)
    run_due(db_session, now)
    options = admin_client.get(builder, params=params).json()
    assert not deliver.called
    users = {r['id'] for r in options['recipients'] if r['kind'] == 'user'}
    assert target_user.id not in users and limited_user.id in users
    assert not db_session.query(PatientAccess).filter_by(user_id=target_user.id, patient_id=patient.id).count()
    schedule, = options['schedules']
    assert schedule['recipient'] is None and schedule['last_status'] == 'paused'


# --- POST /api/users/{id}/reset-password ------------------------------------
def test_admin_reset_password_changes_password(admin_client, db_session, target_user):
    resp = admin_client.post(
        f"/api/users/{target_user.id}/reset-password",
        json={"new_password": "brandnewpass1"},
    )
    assert resp.status_code == 200, resp.text

    user = _reload(db_session, target_user.id)
    assert bcrypt.checkpw(b"brandnewpass1", user.password_hash.encode())
    assert not bcrypt.checkpw(b"origpass123", user.password_hash.encode())
    # Default require_change=False must NOT flag a forced reset.
    assert user.force_password_reset is False


def test_admin_reset_password_with_require_change(admin_client, db_session, target_user):
    resp = admin_client.post(
        f"/api/users/{target_user.id}/reset-password",
        json={"new_password": "brandnewpass1", "require_change": True},
    )
    assert resp.status_code == 200, resp.text
    assert _reload(db_session, target_user.id).force_password_reset is True


def test_reset_password_rejects_short_password(admin_client, target_user):
    resp = admin_client.post(
        f"/api/users/{target_user.id}/reset-password",
        json={"new_password": "short"},
    )
    assert resp.status_code == 422


def test_reset_password_unknown_user_404(admin_client):
    resp = admin_client.post(
        "/api/users/999999/reset-password",
        json={"new_password": "brandnewpass1"},
    )
    assert resp.status_code == 404


def test_reset_password_requires_system_admin(limited_client, target_user):
    resp = limited_client.post(
        f"/api/users/{target_user.id}/reset-password",
        json={"new_password": "brandnewpass1"},
    )
    assert resp.status_code == 403


def test_reset_password_requires_auth(client, target_user):
    resp = client.post(
        f"/api/users/{target_user.id}/reset-password",
        json={"new_password": "brandnewpass1"},
    )
    assert resp.status_code == 401


@pytest.mark.parametrize('path', ['/api/users', '/api/auth/users'])
def test_create_report_recipient_without_optional_pin(admin_client, patient, path):
    result = admin_client.post(path, json={
        'username': 'recipient', 'full_name': 'Report Recipient', 'password': 'test-fixture-only',
        'pin': '', 'email': 'recipient@example.com',
    })
    assert result.is_success
    assert result.json()['email'] == 'recipient@example.com'
    grant = admin_client.put(f"/api/users/{result.json()['id']}/patients", json={'patient_ids': [patient.id]})
    assert grant.status_code == 200
    options = admin_client.get('/api/reports/builder', params={'patient_id': patient.id}).json()
    assert any(item['kind'] == 'user' and item['id'] == result.json()['id']
               for item in options['recipients'])


# --- PUT /api/users/{id} (regression for the broken update handler) ---------
def test_update_user_saves_details(admin_client, db_session, target_user):
    resp = admin_client.put(
        f"/api/users/{target_user.id}",
        json={"full_name": "Renamed Person", "email": "renamed@example.com", "is_active": False},
    )
    assert resp.status_code == 200, resp.text

    user = _reload(db_session, target_user.id)
    assert user.full_name == "Renamed Person"  # was clobbered with the schema object before the fix
    assert user.email == "renamed@example.com"
    assert user.is_active is False


@pytest.mark.parametrize('prefix', ['/api/users', '/api/auth/users'])
def test_explicit_null_removes_report_address_but_omission_preserves_it(prefix, admin_client, db_session, target_user):
    url = f'{prefix}/{target_user.id}'
    assert admin_client.put(url, json={'full_name': 'Changed'}).is_success
    assert _reload(db_session, target_user.id).email == 'target@example.com'
    assert admin_client.put(url, json={'email': None}).is_success
    assert _reload(db_session, target_user.id).email is None


def test_limited_user_cannot_redirect_another_users_reports(limited_client, target_user):
    response = limited_client.put(f'/api/users/{target_user.id}', json={'email': 'other@example.com'})
    assert response.status_code == 403


def test_update_user_sets_pin(admin_client, db_session, target_user):
    assert target_user.pin_hash is None
    resp = admin_client.put(
        f"/api/users/{target_user.id}",
        json={"full_name": "Target Test", "pin": "4321"},
    )
    assert resp.status_code == 200, resp.text

    user = _reload(db_session, target_user.id)
    assert user.pin_hash is not None
    assert bcrypt.checkpw(b"4321", user.pin_hash.encode())


def test_update_user_rejects_non_digit_pin(admin_client, target_user):
    resp = admin_client.put(
        f"/api/users/{target_user.id}",
        json={"full_name": "Target Test", "pin": "abcd"},
    )
    assert resp.status_code == 422


# --- GET /api/users/{id}/activity -------------------------------------------
def _audit(db_session, user_id, action, details=None, minutes_ago=0):
    import json as _json
    from datetime import datetime, timedelta
    from models.users import AuditLog
    entry = AuditLog(
        user_id=user_id,
        action=action,
        details=_json.dumps(details) if details is not None else None,
        timestamp=datetime.utcnow() - timedelta(minutes=minutes_ago),
    )
    db_session.add(entry)
    db_session.commit()
    return entry


def test_activity_returns_the_users_own_events(admin_client, db_session, target_user):
    _audit(db_session, target_user.id, "login.success", {"method": "password"}, minutes_ago=5)
    _audit(db_session, target_user.id, "pin_auth.success", {"method": "pin"}, minutes_ago=1)

    resp = admin_client.get(f"/api/users/{target_user.id}/activity")
    assert resp.status_code == 200, resp.text
    actions = [e["action"] for e in resp.json()]
    # Newest first.
    assert actions == ["pin_auth.success", "login.success"]
    assert all(e["actor_name"] is None for e in resp.json())


def test_activity_includes_admin_actions_naming_this_user(
    admin_client, admin_user, db_session, target_user
):
    _audit(
        db_session, admin_user.id, "user.password_reset.admin_set",
        {"target_user_id": target_user.id, "username": target_user.username},
    )

    entries = admin_client.get(f"/api/users/{target_user.id}/activity").json()
    assert [e["action"] for e in entries] == ["user.password_reset.admin_set"]
    assert entries[0]["actor_name"] == "Admin Test"


def test_activity_excludes_admin_actions_aimed_at_someone_else(
    admin_client, admin_user, db_session, target_user
):
    # The admin resetting a third party's password is logged against the admin;
    # it must not surface on the admin's own page as something done to them.
    _audit(
        db_session, admin_user.id, "user.password_reset.admin_set",
        {"target_user_id": target_user.id},
    )
    _audit(db_session, admin_user.id, "login.success", {"method": "password"})

    entries = admin_client.get(f"/api/users/{admin_user.id}/activity").json()
    assert [e["action"] for e in entries] == ["login.success"]


def test_activity_honours_limit(admin_client, db_session, target_user):
    for i in range(6):
        _audit(db_session, target_user.id, "login.success", minutes_ago=i)

    assert len(admin_client.get(f"/api/users/{target_user.id}/activity?limit=3").json()) == 3


def test_activity_readable_by_the_user_themselves(client, db_session, account, target_user):
    from tests.conftest import _auth
    _audit(db_session, target_user.id, "login.success")

    own_client = _auth(client, target_user, account)
    resp = own_client.get(f"/api/users/{target_user.id}/activity")
    assert resp.status_code == 200
    assert len(resp.json()) == 1


def test_activity_denied_without_users_read(limited_client, target_user):
    assert limited_client.get(f"/api/users/{target_user.id}/activity").status_code == 403


def test_activity_unknown_user_404(admin_client):
    assert admin_client.get("/api/users/999999/activity").status_code == 404
