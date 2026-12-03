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
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import and_, or_
from typing import List, Optional
from datetime import datetime, timezone
from schemas.provider import Provider
from schemas.patient import Patient

def get_provider(db: Session, provider_id: int) -> Optional[Provider]:
    """Get a provider by ID with business information."""
    return db.query(Provider).options(joinedload(Provider.business)).filter(Provider.id == provider_id).first()

def get_providers_by_patient(db: Session, patient_id: int, active_only: bool = True) -> List[Provider]:
    """Get all providers for a specific patient."""
    query = db.query(Provider).options(joinedload(Provider.business)).filter(Provider.patient_id == patient_id)
    if active_only:
        query = query.filter(Provider.active == True)
    return query.order_by(Provider.provider_type, Provider.last_name, Provider.first_name).all()

def get_providers_by_type(db: Session, patient_id: int, provider_type: str, active_only: bool = True) -> List[Provider]:
    """Get providers by patient and type."""
    query = db.query(Provider).options(joinedload(Provider.business)).filter(
        and_(Provider.patient_id == patient_id, Provider.provider_type == provider_type)
    )
    if active_only:
        query = query.filter(Provider.active == True)
    return query.order_by(Provider.last_name, Provider.first_name).all()

def get_primary_provider(db: Session, patient_id: int, provider_type: str) -> Optional[Provider]:
    """Get the primary provider of a specific type for a patient."""
    return db.query(Provider).options(joinedload(Provider.business)).filter(
        and_(
            Provider.patient_id == patient_id,
            Provider.provider_type == provider_type,
            Provider.is_primary == True,
            Provider.active == True
        )
    ).first()

def scoped_providers(db: Session, patient: Patient):
    """Legacy providers without an account are owned through their patient."""
    return db.query(Provider).filter(
        Provider.patient_id == patient.id,
        or_(Provider.account_id == patient.account_id, Provider.account_id.is_(None)),
    )


def stage_provider(db: Session, patient: Patient, fields: dict, provider: Optional[Provider] = None) -> Provider:
    """Apply a provider change under the caller's patient lock; leave commit to the caller."""
    now = datetime.now(timezone.utc)
    if provider is None:
        provider = Provider(patient_id=patient.id, account_id=patient.account_id, created_at=now)
    for key, value in fields.items():
        setattr(provider, key, value)
    provider.updated_at = now

    # Changing a primary provider's type or reactivating it can displace the
    # current primary just as explicitly selecting it on the form can.
    if provider.is_primary and (provider.active or fields.get('is_primary')) and (
        fields.keys() & {'provider_type', 'is_primary', 'active'}
    ):
        peers = scoped_providers(db, patient).filter(
            Provider.provider_type == provider.provider_type, Provider.is_primary.is_(True)
        )
        if provider.id is not None:
            peers = peers.filter(Provider.id != provider.id)
        peers.update({'is_primary': False, 'updated_at': now}, synchronize_session='fetch')
    db.add(provider)
    db.flush()
    return provider


def create_provider(db: Session, provider_data: dict) -> Provider:
    """Create a new provider."""
    fields = provider_data.copy()
    patient = db.query(Patient).filter_by(id=fields.pop('patient_id')).with_for_update().one()
    provider = stage_provider(db, patient, fields)
    db.commit()
    db.refresh(provider)
    return provider


def update_provider(db: Session, provider_id: int, provider_data: dict) -> Optional[Provider]:
    """Serialize REST changes with other writers of this patient's provider list."""
    patient = (db.query(Patient).join(Provider, Provider.patient_id == Patient.id)
               .filter(Provider.id == provider_id).with_for_update(of=Patient).one_or_none())
    if patient is None:
        return None
    provider = get_provider(db, provider_id)
    if provider is None:
        return None
    stage_provider(db, patient, provider_data, provider)
    db.commit()
    db.refresh(provider)
    return provider


def delete_provider(db: Session, provider_id: int) -> bool:
    """Soft delete a provider by setting active to False."""
    return update_provider(db, provider_id, {'active': False}) is not None


def activate_provider(db: Session, provider_id: int) -> bool:
    return update_provider(db, provider_id, {'active': True}) is not None


def search_providers(db: Session, patient_id: int, search_term: str, active_only: bool = True) -> List[Provider]:
    """Search providers for a patient by name, specialty, or type."""
    query = db.query(Provider).options(joinedload(Provider.business)).filter(
        and_(
            Provider.patient_id == patient_id,
            (
                (Provider.first_name.ilike(f"%{search_term}%")) |
                (Provider.last_name.ilike(f"%{search_term}%")) |
                (Provider.specialty.ilike(f"%{search_term}%")) |
                (Provider.provider_type.ilike(f"%{search_term}%"))
            )
        )
    )
    if active_only:
        query = query.filter(Provider.active == True)
    return query.order_by(Provider.last_name, Provider.first_name).all()

def get_provider_types(db: Session, patient_id: int = None) -> List[str]:
    """Get all unique provider types, optionally filtered by patient."""
    query = db.query(Provider.provider_type).filter(Provider.active == True)
    if patient_id:
        query = query.filter(Provider.patient_id == patient_id)
    result = query.distinct().all()
    return [row[0] for row in result if row[0]]

def set_primary_provider(db: Session, provider_id: int) -> bool:
    """Set a provider as primary for their type and patient."""
    return update_provider(db, provider_id, {'is_primary': True}) is not None
