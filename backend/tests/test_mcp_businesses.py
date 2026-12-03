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
"""Business directory integration across MCP, the application API and legacy ownership."""
import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from crud import business_tools
from crud.businesses import create_business, stage_business, stage_business_update
from crud.patients import create_patient
from crud.providers import create_provider
from db import SessionLocal
from models.users import Account, AuditLog
from routes.businesses import directory_for_write
from schemas.business import Business
from schemas.patient import Patient
from test_admin_mcp import BASE, call, service  # noqa: F401
from utils.datetime_utils import utc_now


def snapshot(client):
    return call(client, 'get_businesses', {})['structuredContent']


def scope(directory):
    return {key: directory[key] for key in ('patient_id', 'revision')}


def test_businesses_mcp_ui_lifecycle(service, admin_client, db_session, patient):
    app, headers = service
    api = '/api/businesses'
    ui_id = admin_client.post(api, json={'name': 'Referral lab', 'business_types': ['Lab']}).json()['id']
    with TestClient(app, base_url=BASE, headers=headers) as client:
        directory = snapshot(client)
        assert directory['patient_name'] == 'Pat Ient'
        assert directory['businesses'][0]['id'] == ui_id
        target = scope(directory)
        payload = {'name': ' Pharmacy ', 'business_types': ['Retail', 'PHARMACY'], 'phone': '555'}
        created = call(client, 'create_business', {**target, 'business': payload})['structuredContent']
        business_id = created['business_id']
        assert call(client, 'create_business', {**target, 'business': payload})['isError']
        business = admin_client.get(f'{api}/{business_id}').json()
        assert business['name'] == 'Pharmacy'
        assert set(business['business_types']) == {'retail', 'pharmacy'}
        assert business['business_type'] == 'retail'
        retail_tag_id = next(tag.id for tag in db_session.get(Business, business_id).type_assignments
                             if tag.type_name == 'retail')
        provider = create_provider(db_session, {'patient_id': patient.id, 'business_id': business_id,
                                                'first_name': 'A', 'last_name': 'Nurse', 'provider_type': 'medical'})
        target = scope(snapshot(client))
        assert admin_client.put(f'{api}/{business_id}', json={'city': 'Downtown'}).status_code == 200
        changes = {'business_id': business_id, 'changes': {'phone': None, 'business_types': ['Lab', 'Retail', 'retail']}}
        assert call(client, 'update_business', {**target, **changes})['isError']
        current = scope(snapshot(client))
        assert not call(client, 'update_business', {**current, **changes}).get('isError')
        db_session.expire_all()
        updated = admin_client.get(f'{api}/{business_id}').json()
        assert updated['city'] == 'Downtown' and updated['phone'] is None
        assert sorted(updated['business_types']) == ['lab', 'retail'] and updated['business_type'] == 'lab'
        assert next(tag.id for tag in db_session.get(Business, business_id).type_assignments
                    if tag.type_name == 'retail') == retail_tag_id
        deleted = call(client, 'delete_business', {**scope(snapshot(client)), 'business_id': business_id})
        assert deleted['structuredContent'] == {'deactivated_business_id': business_id}
        db_session.expire_all()
        assert provider.business_id == business_id and not provider.business.active
        assert business_id not in {b['id'] for b in admin_client.get(api).json()}
        assert any(b['id'] == business_id and not b['active'] for b in snapshot(client)['businesses'])
    audits = db_session.query(AuditLog.action).filter(AuditLog.action.in_(
        ['mcp.create_business', 'mcp.update_business', 'mcp.delete_business'])).order_by(AuditLog.id)
    assert [action for action, in audits] == ['mcp.create_business', 'mcp.update_business', 'mcp.delete_business']


def test_guard_business_household_and_input(service, admin_client, patient, db_session):
    foreign = Account(name='Other', slug='other', password_hash='unused')
    db_session.add(foreign)
    db_session.flush()
    legacy = create_business(db_session, {'name': 'Unclaimed business'})
    hidden = create_business(db_session, {'name': 'Private business', 'account_id': foreign.id, 'business_types': ['private']})
    visible = create_business(db_session, {'name': 'Our lab', 'account_id': patient.account_id})
    with TestClient(service[0], base_url=BASE, headers=service[1]) as client:
        directory = snapshot(client)
        assert [b['id'] for b in directory['businesses']] == [visible.id]
        target = scope(directory)
        for row in (hidden, legacy):
            assert call(client, 'delete_business', {**target, 'business_id': row.id})['isError']
            assert call(client, 'update_business', {**target, 'business_id': row.id, 'changes': {'name': 'x'}})['isError']
        for changes in ({}, {'active': None}, {'name': ' '}, {'business_types': None},
                        {'business_types': ['  ']}, {'account_id': foreign.id}):
            assert call(client, 'update_business', {**target, 'business_id': visible.id, 'changes': changes})['isError']
        assert call(client, 'delete_business', {**target, 'business_id': visible.id, 'patient_id': patient.id + 1})['isError']
        assert scope(snapshot(client)) == target

    assert admin_client.get(f'/api/businesses/{hidden.id}').status_code == 404
    assert admin_client.get('/api/businesses/types').json() == []
    assert admin_client.get('/api/businesses/search?q=Private').json() == []
    assert admin_client.delete(f'/api/businesses/{hidden.id}').status_code == 404
    assert admin_client.get(f'/api/businesses/{legacy.id}').status_code == 200


def test_business_ownership_migration(db_session, patient):
    path = Path(__file__).resolve().parents[1] / 'alembic/versions/064_business_ownership.py'
    spec = importlib.util.spec_from_file_location('migrate_business_owners', path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    def migrate():
        with Operations.context(MigrationContext.configure(db_session.connection())):
            migration.upgrade()
        db_session.expire_all()

    solo = create_business(db_session, {'name': 'Unused on single household'})
    migrate()
    assert solo.account_id == patient.account_id

    foreign = Account(name='Second', slug='second', password_hash='unused')
    db_session.add(foreign)
    db_session.flush()
    other = create_patient(db_session, {'first_name': 'Other', 'last_name': 'Patient', 'account_id': foreign.id})
    known = create_business(db_session, {'name': 'Known'})
    ambiguous = create_business(db_session, {'name': 'Multiple households'})
    untouched = create_business(db_session, {'name': 'Unreferenced'})
    for contact, member in ((known, patient), (ambiguous, patient), (ambiguous, other)):
        create_provider(db_session, {'first_name': 'N', 'last_name': 'P', 'provider_type': 'medical',
                                     'business_id': contact.id, 'patient_id': member.id})
    migrate()
    assert known.account_id == patient.account_id
    assert ambiguous.account_id is None and untouched.account_id is None
    assert solo.account_id == patient.account_id
    with Operations.context(MigrationContext.configure(db_session.connection())):
        migration.downgrade()
    migrate()
    assert known.account_id == patient.account_id and solo.account_id == patient.account_id
    assert ambiguous.account_id is None and untouched.account_id is None


def test_business_rest_write_serializes_with_mcp():
    # Other transactions must see this fixture to contend for its real row lock.
    with SessionLocal.begin() as setup:
        account = Account(name='Lock test', slug='lock-' + uuid4().hex, password_hash='unused')
        setup.add(account)
        setup.flush()
        now = utc_now()
        patient = Patient(account_id=account.id, first_name='Lock', last_name='Test', is_active=True,
                          created_at=now, updated_at=now)
        setup.add(patient)
        setup.flush()
        account_id, patient_id = account.id, patient.id
        business_id = stage_business(setup, {'name': 'Clinic', 'account_id': account_id}).id
    try:
        with SessionLocal() as agent, SessionLocal() as app:
            original = business_tools.execute(agent, patient_id, business_tools.ReadBusinesses())
            agent.commit()
            args = business_tools.UpdateBusiness(**scope(original), business_id=business_id, changes={'city': 'Agent'})
            # Hold the REST write open, just before commit. The MCP must wait to
            # compare revisions even though PostgreSQL still shows the old data.
            directory_for_write(account_id, app)
            stage_business_update(app, app.get(Business, business_id), {'city': 'From UI'})
            agent.execute(text("SET LOCAL lock_timeout = '250ms'"))
            with pytest.raises(OperationalError) as blocked:
                business_tools.execute(agent, patient_id, args)
            assert blocked.value.orig.pgcode == '55P03'
            agent.rollback()
            app.commit()
            with pytest.raises(HTTPException) as stale:
                business_tools.execute(agent, patient_id, args)
            assert stale.value.status_code == 409
            agent.rollback()
            assert app.get(Business, business_id).city == 'From UI'
    finally:
        with SessionLocal.begin() as cleanup:
            cleanup.query(Patient).filter_by(id=patient_id).delete()
            cleanup.query(Account).filter_by(id=account_id).delete()
