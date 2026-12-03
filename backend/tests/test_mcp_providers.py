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
"""Provider directory behavior through the configured MCP transport and the app API."""
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import event

from crud.patients import create_patient
from models.users import Account, AuditLog
from schemas.business import Business
from schemas.provider import Provider
from test_admin_mcp import BASE, call, service  # noqa: F401 - pytest fixture


CONTACT = {"first_name": "Ash", "last_name": "Lee", "provider_type": "medical"}


def snapshot(client):
    result = call(client, "get_providers", {})
    assert not result.get("isError"), result
    return result["structuredContent"]


def target(client):
    state = snapshot(client)
    return {"patient_id": state["patient_id"], "revision": state["revision"]}


def test_provider_tools_follow_rest_changes_and_soft_delete(service, admin_client, patient, db_session):
    app, headers = service
    with TestClient(app, base_url=BASE, headers=headers) as client:
        before = target(client)
        rest = admin_client.post("/api/providers", json={
            **CONTACT, "patient_id": patient.id, "is_primary": True,
        })
        assert rest.status_code == 200
        existing = rest.json()["id"]
        assert call(client, "create_provider", {**before, "provider": CONTACT})["isError"]

        create = {**target(client), "provider": {
            **CONTACT, "provider_type": "therapy", "is_primary": True, "phone": "555-0101",
        }}
        created = call(client, "create_provider", create)["structuredContent"]["provider_id"]
        assert call(client, "create_provider", create)["isError"]
        assert admin_client.get(f"/api/providers/{created}").json()["phone"] == "555-0101"
        edit = {**target(client), "provider_id": created}
        for changes in ({}, {"first_name": None}, {"first_name": "   "}, {"patient_id": 77},
                        {"business_id": -1}, {"active": None}):
            assert call(client, "update_provider", {**edit, "changes": changes})["isError"]
        assert call(client, "update_provider", {
            **edit, "changes": {"provider_type": "medical", "phone": None},
        })["structuredContent"] == {"provider_id": created}
        by_id = {row["id"]: row for row in snapshot(client)["providers"]}
        assert by_id[created]["phone"] is None and by_id[created]["is_primary"] and not by_id[existing]["is_primary"]
        assert by_id[created]["first_name"] == "Ash"
        args = {**target(client), "provider_id": created}
        assert admin_client.put(f"/api/providers/{created}", json={"specialty": "Pediatrics"}).status_code == 200
        assert call(client, "delete_provider", args)["isError"]
        assert call(client, "delete_provider", {**target(client), "provider_id": created})["structuredContent"] == {
            "deactivated_provider_id": created,
        }
        assert not {row["id"]: row for row in snapshot(client)["providers"]}[created]["active"]
        assert admin_client.get(f"/api/providers/{created}").json()["active"] is False
        audit = db_session.query(AuditLog).filter_by(action="mcp.delete_provider", resource_id=patient.id).one()
        assert "deactivated_provider_id" in audit.details and "Ash" not in audit.details


def test_scope_for_provider_primary_and_business_links(service, account, patient, db_session, admin_client):
    app, headers = service
    now = datetime.now(timezone.utc)
    other_patient = create_patient(db_session, {
        "first_name": "Other", "last_name": "Patient", "account_id": account.id,
    })
    other_account = Account(name="Other", slug="other-provider-test", password_hash="unused")
    db_session.add(other_account)
    db_session.flush()

    def clinic(owner, active=True):
        business = Business(name="Clinic", account_id=owner, active=active, created_at=now, updated_at=now)
        db_session.add(business)
        db_session.flush()
        return business

    local = clinic(account.id)
    foreign = clinic(other_account.id)
    retired = clinic(account.id, active=False)
    unowned = clinic(None)

    def person(patient_id, account_id, business_id=None):
        provider = Provider(**CONTACT, patient_id=patient_id, account_id=account_id, business_id=business_id,
                            is_primary=True, created_at=now, updated_at=now)
        db_session.add(provider)
        db_session.flush()
        return provider.id

    legacy = person(patient.id, None, foreign.id)
    other = person(other_patient.id, account.id)
    mismatched = person(patient.id, other_account.id)
    db_session.commit()

    with TestClient(app, base_url=BASE, headers=headers) as client:
        provider, = snapshot(client)["providers"]
        assert provider["id"] == legacy and provider["business_id"] is None
        args = target(client)
        assert call(client, "create_provider", {**args, "patient_id": other_patient.id, "provider": CONTACT})["isError"]
        for provider_id in (other, mismatched):
            assert call(client, "update_provider", {**args, "provider_id": provider_id, "changes": {"active": False}})["isError"]
            assert call(client, "delete_provider", {**args, "provider_id": provider_id})["isError"]
        for business in (foreign, retired, unowned):
            assert call(client, "create_provider", {**args, "provider": {**CONTACT, "business_id": business.id}})["isError"]
            assert call(client, "update_provider", {
                **args, "provider_id": legacy, "changes": {"business_id": business.id},
            })["isError"]
        created = call(client, "create_provider", {**args, "provider": {
            **CONTACT, "business_id": local.id, "is_primary": True,
        }})["structuredContent"]["provider_id"]
        current = {row["id"]: row for row in snapshot(client)["providers"]}
        assert current[created]["business_id"] == local.id and not current[legacy]["is_primary"]
        response = admin_client.get(f"/api/providers/{created}")
        assert response.status_code == 200 and response.json()["business"]["business_type"] is None
        assert db_session.get(Provider, mismatched).is_primary and db_session.get(Provider, other).is_primary
        assert call(client, "update_provider", {
            **target(client), "provider_id": created, "changes": {"business_id": None},
        })["structuredContent"]["provider_id"] == created
        assert snapshot(client)["providers"][-1]["business_id"] is None
        account.is_active = False
        db_session.commit()
        assert call(client, "get_providers", {})["isError"]


def test_provider_audit_failure_rolls_back_primary_change(service, patient, admin_client):
    app, headers = service
    admin_client.post("/api/providers", json={**CONTACT, "patient_id": patient.id, "is_primary": True})

    def fail_audit(*_):
        raise RuntimeError("Synthetic audit failure")

    with TestClient(app, base_url=BASE, headers=headers) as client:
        before = snapshot(client)
        event.listen(AuditLog, "before_insert", fail_audit)
        try:
            result = call(client, "create_provider", {
                **target(client), "provider": {**CONTACT, "is_primary": True},
            })
            assert result["isError"]
        finally:
            event.remove(AuditLog, "before_insert", fail_audit)
        assert snapshot(client) == before
