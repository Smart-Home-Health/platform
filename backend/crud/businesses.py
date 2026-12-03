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
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from schemas.business import Business, BusinessTypeAssignment


def _directory(db, account_id):
    query = db.query(Business)
    if account_id is not None:
        # The app historically shared unowned businesses. Existing ambiguous
        # records stay accessible in the UI. The MCP requires an exact owner.
        query = query.filter(or_(Business.account_id == account_id, Business.account_id.is_(None)))
    return query


def get_business(db: Session, business_id: int, *, account_id=None, for_update=False) -> Optional[Business]:
    query = _directory(db, account_id).filter(Business.id == business_id)
    return (query.with_for_update() if for_update else query).first()


def get_businesses(db: Session, skip: int = 0, limit: int = 100, active_only: bool = True, *, account_id=None) -> List[Business]:
    query = _directory(db, account_id)
    if active_only:
        query = query.filter(Business.active.is_(True))
    return query.order_by(Business.name).offset(skip).limit(limit).all()


def get_businesses_by_type(db: Session, business_type: str, active_only: bool = True, *, account_id=None) -> List[Business]:
    query = _directory(db, account_id).join(BusinessTypeAssignment).filter(
        BusinessTypeAssignment.type_name == business_type
    )
    if active_only:
        query = query.filter(Business.active.is_(True))
    return query.order_by(Business.name).all()


def _set_business_types(business, types):
    names = list(dict.fromkeys(name.strip().lower() for name in types if name.strip()))
    existing = {tag.type_name: tag for tag in business.type_assignments}
    business.type_assignments = [existing.get(name) or BusinessTypeAssignment(type_name=name) for name in names]
    business.business_type = names[0] if names else None


def stage_business(db: Session, values: dict) -> Business:
    """Create a directory entry in the caller's transaction."""
    fields = values.copy()
    types = fields.pop('business_types', [])
    now = datetime.now(timezone.utc)
    business = Business(**fields, created_at=now, updated_at=now)
    _set_business_types(business, types)
    db.add(business)
    db.flush()
    return business


def stage_business_update(db: Session, business: Business, values: dict):
    for key, value in values.items():
        if key == 'business_types':
            if value is not None:
                _set_business_types(business, value)
        else:
            setattr(business, key, value)
    business.updated_at = datetime.now(timezone.utc)
    db.flush()


def create_business(db: Session, business_data: dict) -> Business:
    business = stage_business(db, business_data)
    db.commit()
    db.refresh(business)
    return business


def update_business(db: Session, business_id: int, business_data: dict, *, account_id=None) -> Optional[Business]:
    business = get_business(db, business_id, account_id=account_id, for_update=True)
    if business is None:
        return None
    stage_business_update(db, business, business_data)
    db.commit()
    db.refresh(business)
    return business


def delete_business(db: Session, business_id: int, *, account_id=None) -> bool:
    return update_business(db, business_id, {'active': False}, account_id=account_id) is not None


def activate_business(db: Session, business_id: int, *, account_id=None) -> bool:
    return update_business(db, business_id, {'active': True}, account_id=account_id) is not None


def search_businesses(db: Session, search_term: str, active_only: bool = True, *, account_id=None) -> List[Business]:
    """Search businesses by name, type, or city."""
    # Search in main business fields
    query = _directory(db, account_id).outerjoin(BusinessTypeAssignment).filter(
        (Business.name.ilike(f"%{search_term}%")) |
        (BusinessTypeAssignment.type_name.ilike(f"%{search_term}%")) |
        (Business.city.ilike(f"%{search_term}%"))
    )
    if active_only:
        query = query.filter(Business.active == True)
    return query.distinct().order_by(Business.name).all()


def get_business_types(db: Session, *, account_id=None) -> List[str]:
    """Get all unique business types."""
    result = _directory(db, account_id).join(BusinessTypeAssignment).with_entities(BusinessTypeAssignment.type_name).filter(
        Business.active == True
    ).distinct().all()
    return sorted([row[0] for row in result if row[0]])


def add_business_type(db: Session, business_id: int, type_name: str, *, account_id=None) -> bool:
    """Add a type to a business."""
    business = get_business(db, business_id, account_id=account_id, for_update=True)
    if not business:
        return False
    
    # Check if type already exists
    existing = db.query(BusinessTypeAssignment).filter(
        BusinessTypeAssignment.business_id == business_id,
        BusinessTypeAssignment.type_name == type_name.lower().strip()
    ).first()
    
    if existing:
        return True  # Already has this type
    
    assignment = BusinessTypeAssignment(
        business_id=business_id,
        type_name=type_name.lower().strip()
    )
    db.add(assignment)
    business.updated_at = datetime.now(timezone.utc)
    db.commit()
    return True


def remove_business_type(db: Session, business_id: int, type_name: str, *, account_id=None) -> bool:
    """Remove a type from a business."""
    business = get_business(db, business_id, account_id=account_id, for_update=True)
    if not business:
        return False
    
    deleted = db.query(BusinessTypeAssignment).filter(
        BusinessTypeAssignment.business_id == business_id,
        BusinessTypeAssignment.type_name == type_name.lower().strip()
    ).delete()
    
    if deleted:
        business.updated_at = datetime.now(timezone.utc)
        db.commit()
    
    return deleted > 0
