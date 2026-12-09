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
"""Care profile scope and optimistic revisions for directory MCP tools."""
import hashlib
import json

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from models.users import Account
from schemas.patient import Patient


class DirectoryWrite(BaseModel):
    model_config = ConfigDict(extra='forbid')
    patient_id: PositiveInt = Field(title='Care profile ID', description='Care profile ID returned by the directory read tool.')
    revision: str = Field(pattern=r'^[0-9a-f]{64}$', description='Revision returned by the matching directory read tool.')


def lock_directory_account(db, account_id, *, writing):
    # FOR NO KEY UPDATE serializes directory writes while allowing ordinary
    # foreign keys (e.g. a provider referencing its account) to be inserted.
    account = (db.query(Account.id).filter(Account.id == account_id, Account.is_active.is_(True))
               .with_for_update(read=not writing, key_share=writing).scalar())
    if account is None:
        raise HTTPException(404, 'Directory account is unavailable')
    return account


def directory_patient(db, patient_id, data, *, shared_catalog=False):
    writing = isinstance(data, DirectoryWrite)
    if writing and data.patient_id != patient_id:
        raise HTTPException(422, 'The selected care profile does not match the configured profile')
    account_id = db.query(Patient.account_id).filter_by(id=patient_id).scalar()
    if account_id is None:
        raise HTTPException(404, 'The configured care profile is unavailable')
    lock_directory_account(db, account_id, writing=writing and shared_catalog)
    # Recheck ownership after locking the account, in case the patient moved.
    patients = db.query(Patient).filter_by(id=patient_id, account_id=account_id, is_active=True)
    patient = patients.with_for_update(read=shared_catalog or not writing).one_or_none()
    if patient is None:
        raise HTTPException(404, 'The configured care profile is unavailable')
    return patient


def directory_revision(patient, kind, records):
    state = [patient.account_id, patient.id, kind, records]
    return hashlib.sha256(json.dumps(state, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
