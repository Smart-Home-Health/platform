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
"""MCP tools for the business directory shared by patients in one account."""
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StringConstraints, model_validator
from sqlalchemy.orm import selectinload

from crud.businesses import stage_business, stage_business_update
from crud.directory_tools import DirectoryWrite, directory_patient, directory_revision
from models.businesses import BusinessCreate, BusinessResponse, BusinessUpdate
from schemas.business import Business

INPUT = ConfigDict(extra='forbid', str_strip_whitespace=True)
TypeName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, to_lower=True)]


class BusinessDetails(BusinessCreate):
    model_config = INPUT
    business_types: list[TypeName] = Field(default_factory=list)


class BusinessChanges(BusinessUpdate):
    model_config = INPUT
    business_types: list[TypeName] | None = None

    @model_validator(mode='after')
    def check_changes(self):
        if not self.model_fields_set:
            raise ValueError('Supply at least one business field to change.')
        for key in self.model_fields_set & {'name', 'active', 'business_types'}:
            if getattr(self, key) is None:
                raise ValueError(f'{key} cannot be null')
        return self


class ReadBusinesses(BaseModel):
    """Read the household business directory including inactive records, business IDs and the current revision."""
    model_config = ConfigDict(extra='forbid')


class CreateBusiness(DirectoryWrite):
    """Create a business in the configured patient's household directory."""
    business: BusinessDetails


class UpdateBusiness(DirectoryWrite):
    """Edit a household business by ID. Omitted fields keep their values. The change applies to all household patients."""
    business_id: PositiveInt
    changes: BusinessChanges


class DeleteBusiness(DirectoryWrite):
    """Deactivate a household business by ID. Existing providers, prescriptions and shipments keep their links."""
    business_id: PositiveInt


TOOLS = {
    'get_businesses': ReadBusinesses,
    'create_business': CreateBusiness,
    'update_business': UpdateBusiness,
    'delete_business': DeleteBusiness,
}


def execute(db, patient_id, data):
    patient = directory_patient(db, patient_id, data, shared_catalog=True)
    businesses = (db.query(Business).options(selectinload(Business.type_assignments))
                  .filter_by(account_id=patient.account_id).order_by(Business.id).all())
    records = [BusinessResponse.model_validate(business).model_dump(mode='json') for business in businesses]
    for record in records:
        # Relationship loading does not guarantee an order for the type tags.
        record['business_types'].sort()
    revision = directory_revision(patient, 'businesses', records)
    if isinstance(data, ReadBusinesses):
        return {'patient_id': patient.id, 'patient_name': f'{patient.first_name} {patient.last_name}'.strip(),
                'businesses': records, 'revision': revision}
    if revision != data.revision:
        raise HTTPException(409, 'Business directory changed. Read get_businesses again before submitting edits.')
    if isinstance(data, CreateBusiness):
        business = stage_business(db, {**data.business.model_dump(), 'account_id': patient.account_id})
        return {'business_id': business.id}
    business = next((row for row in businesses if row.id == data.business_id), None)
    if business is None:
        raise HTTPException(404, 'Business not found in this household.')
    if isinstance(data, DeleteBusiness):
        stage_business_update(db, business, {'active': False})
        return {'deactivated_business_id': business.id}
    stage_business_update(db, business, data.changes.model_dump(exclude_unset=True))
    return {'business_id': business.id}
