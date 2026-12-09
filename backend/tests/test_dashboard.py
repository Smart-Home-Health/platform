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
"""Wave 4 — dashboard summary + live readings, behind require_read_access."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest


def test_dashboard_summary(admin_client):
    resp = admin_client.get("/api/dashboard/summary")
    assert resp.status_code == 200
    assert isinstance(resp.json(), dict)


def test_patient_readings(admin_client):
    resp = admin_client.get("/api/dashboard/patient-readings")
    assert resp.status_code == 200
    assert isinstance(resp.json(), dict)


def test_read_restricted_blocked(client, admin_user, account):
    from routes.auth import create_access_token
    token = create_access_token(user=admin_user, account=account,
                                auth_level="full", read_restricted=True)
    resp = client.get("/api/dashboard/summary",
                      headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 403


def test_requires_auth(client):
    assert client.get("/api/dashboard/summary").status_code == 401


@pytest.mark.parametrize("admin", [False, True])
def test_cards_and_live_readings_use_the_same_visible_profiles(
    admin, db_session, client, account, admin_user, limited_user, monkeypatch,
):
    import main
    from crud.patients import create_patient
    from crud.settings import save_setting
    from models.users import Account
    from routes.auth import create_access_token
    from schemas.integration import Integration, PatientIntegration
    from schemas.monitoring_alert import MonitoringAlert
    from schemas.patient import PatientAccess

    other = Account(name="Second household", slug="second-household", password_hash="test")
    db_session.add(other)
    db_session.flush()

    profiles = {
        name: create_patient(db_session, dict(
            first_name=name, last_name="Example", account_id=household, is_active=name != "Inactive",
        ))
        for name, household in [
            ("Assigned", account.id), ("Unassigned", account.id), ("Expired", account.id),
            ("Revoked", account.id), ("Inactive", account.id), ("Elsewhere", other.id), ("Legacy", None),
        ]
    }
    now = datetime.now(timezone.utc)
    for name in ("Assigned", "Expired", "Revoked", "Inactive", "Elsewhere"):
        db_session.add(PatientAccess(
            patient_id=profiles[name].id, user_id=limited_user.id, granted_at=now.replace(tzinfo=None),
            is_active=name != "Revoked",
            expires_at=(now - timedelta(days=1)).replace(tzinfo=None) if name == "Expired" else None,
        ))
    for name, acknowledged in [("Assigned", False), ("Assigned", True), ("Elsewhere", False)]:
        db_session.add(MonitoringAlert(patient_id=profiles[name].id, start_time=now, created_at=now,
                                       acknowledged=acknowledged))
    frigate = Integration(name="Frigate", slug="frigate", auth_type="local", created_at=now, updated_at=now)
    db_session.add(frigate)
    db_session.flush()
    for name in ("Assigned", "Elsewhere"):
        profile = profiles[name]
        db_session.add(PatientIntegration(
            account_id=profile.account_id, patient_id=profile.id, integration_id=frigate.id,
            settings={"camera": "Room camera"}, created_at=now, updated_at=now,
        ))

    # The System Administrator role also grants full system access without the flag.
    admin_user.is_system_admin = False
    db_session.commit()
    save_setting(db_session, 'min_spo2', 94, data_type='int')
    readings = {p.id: {"spo2": 93 if name == "Assigned" else 97, "bpm": 84}
                for name, p in profiles.items()}
    monkeypatch.setattr(main, "get_modules", lambda: {"websocket": SimpleNamespace(patient_readings=readings)})

    token = create_access_token(user=admin_user if admin else limited_user, account=account, auth_level="full")
    client.headers.update({"Authorization": f"Bearer {token}"})
    summary = client.get("/api/dashboard/summary")
    snapshot = client.get("/api/dashboard/patient-readings")
    assert summary.status_code == snapshot.status_code == 200
    allowed = {p.id for name, p in profiles.items() if name != "Inactive"} if admin else {profiles["Assigned"].id}
    cards = {p["id"]: p for p in summary.json()["patients"]}
    assert set(cards) == allowed
    assert set(snapshot.json()) == {str(pid) for pid in allowed}
    for pid in allowed:
        assert cards[pid]["has_camera"] == (pid == profiles["Assigned"].id)
        assert cards[pid]["unreviewed_alerts"] == int(pid in {profiles["Assigned"].id, profiles["Elsewhere"].id})
        assert snapshot.json()[str(pid)]["alarm"] == (pid == profiles["Assigned"].id)


def test_readings_distinguish_unavailable_from_no_data(admin_client, monkeypatch):
    import main

    monkeypatch.setattr(main, "get_modules", lambda: {"websocket": None})
    response = admin_client.get("/api/dashboard/patient-readings")
    assert response.status_code == 200 and response.json() == {}

    def unavailable():
        raise RuntimeError("Internal service detail")

    monkeypatch.setattr(main, "get_modules", unavailable)
    response = admin_client.get("/api/dashboard/patient-readings")
    assert response.status_code == 503
    assert response.json() == {"detail": "Live readings are temporarily unavailable."}
