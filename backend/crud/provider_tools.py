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
"""Patient-scoped MCP tools for the care provider directory."""
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator
from sqlalchemy import and_
from typing_extensions import TypedDict

from crud.directory_tools import DirectoryWrite, directory_patient, directory_revision
from crud.providers import scoped_providers, stage_provider
from models.providers import ProviderFields
from schemas.business import Business
from schemas.provider import Provider


class ReadProviders(BaseModel):
    """Read the configured patient's active and inactive care providers, their IDs, and the current revision."""
    model_config = ConfigDict(extra="forbid")


class ProviderDetails(ProviderFields):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    business_id: PositiveInt | None = Field(None, description="Optional active business ID from get_businesses.")


class CreateProvider(DirectoryWrite):
    """Add a provider to the patient. Selecting a primary provider replaces the primary of the same type."""
    provider: ProviderDetails


ProviderChanges = TypedDict('ProviderChanges', {
    name: field.rebuild_annotation() for name, field in ProviderDetails.model_fields.items()
}, total=False)
ProviderChanges.__pydantic_config__ = ConfigDict(extra="forbid", str_strip_whitespace=True)


class UpdateProvider(DirectoryWrite):
    """Update a provider by ID. Supply only the fields to change. Null clears an optional contact field or business link."""
    provider_id: PositiveInt
    changes: ProviderChanges = Field(json_schema_extra={'minProperties': 1})

    @field_validator("changes")
    @classmethod
    def require_changes(cls, changes):
        if not changes:
            raise ValueError("Supply at least one provider field to change.")
        return changes


class DeleteProvider(DirectoryWrite):
    """Deactivate a provider by ID, preserving the patient record and its existing references."""
    provider_id: PositiveInt


TOOLS = {
    "get_providers": ReadProviders,
    "create_provider": CreateProvider,
    "update_provider": UpdateProvider,
    "delete_provider": DeleteProvider,
}


def execute(db, patient_id, data):
    patient = directory_patient(db, patient_id, data)
    rows = (scoped_providers(db, patient)
            .outerjoin(Business, and_(Business.id == Provider.business_id, Business.account_id == patient.account_id))
            .add_columns(Business.id).order_by(Provider.id).all())
    providers = {}
    records = []
    for provider, business_id in rows:
        providers[provider.id] = provider
        fields = {name: getattr(provider, name) for name in ProviderFields.model_fields}
        # A historical link may point outside this account. Never expose its ID or contact information.
        fields.update(id=provider.id, business_id=business_id, updated_at=provider.updated_at)
        records.append(jsonable_encoder(fields))
    revision = directory_revision(patient, "providers", records)
    if isinstance(data, ReadProviders):
        return {
            "patient_id": patient.id, "patient_name": f"{patient.first_name} {patient.last_name}".strip(),
            "revision": revision, "providers": records,
        }
    if data.revision != revision:
        raise HTTPException(409, "Provider directory changed. Read get_providers again before submitting edits.")
    if isinstance(data, CreateProvider):
        provider = None
        fields = data.provider.model_dump()
    else:
        provider = providers.get(data.provider_id)
        if provider is None:
            raise HTTPException(404, "Provider not found for this patient.")
        if isinstance(data, DeleteProvider):
            stage_provider(db, patient, {"active": False}, provider)
            return {"deactivated_provider_id": provider.id}
        fields = data.changes
    if fields.get("business_id") is not None:
        business = (db.query(Business.id).filter_by(
            id=fields["business_id"], account_id=patient.account_id, active=True
        ).with_for_update(read=True).one_or_none())
        if business is None:
            raise HTTPException(422, "Select an active business from get_businesses.")
    provider = stage_provider(db, patient, fields, provider)
    return {"provider_id": provider.id}
