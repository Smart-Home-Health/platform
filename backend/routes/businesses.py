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
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import Annotated, List, Optional

from db import get_db
from dependencies import get_current_account_id
from crud.directory_tools import lock_directory_account
from crud.businesses import (
    get_business, get_businesses, get_businesses_by_type, create_business, 
    update_business, delete_business, activate_business, search_businesses, 
    get_business_types, add_business_type, remove_business_type
)
from models.businesses import (
    BusinessCreate,
    BusinessUpdate,
    BusinessResponse,
)

router = APIRouter(prefix="/api/businesses", tags=["businesses"])


DirectoryAccount = Annotated[int, Depends(get_current_account_id)]


def directory_for_write(account_id: DirectoryAccount, db: Session = Depends(get_db)):
    return lock_directory_account(db, account_id, writing=True)


WritableDirectory = Annotated[int, Depends(directory_for_write)]


@router.get("", response_model=List[BusinessResponse])
def list_businesses(
    account_id: DirectoryAccount,
    active_only: bool = Query(True, description="Filter to active businesses only"),
    business_type: Optional[str] = Query(None, description="Filter by business type"),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    db: Session = Depends(get_db)
):
    """Get all businesses with optional filtering."""
    if business_type:
        businesses = get_businesses_by_type(db, business_type, active_only, account_id=account_id)
    else:
        businesses = get_businesses(db, skip=skip, limit=limit, active_only=active_only, account_id=account_id)
    return businesses


@router.get("/types", response_model=List[str])
def list_business_types(account_id: DirectoryAccount, db: Session = Depends(get_db)):
    """Get all unique business types."""
    return get_business_types(db, account_id=account_id)


@router.get("/search", response_model=List[BusinessResponse])
def search_businesses_endpoint(
    account_id: DirectoryAccount,
    q: str = Query(..., min_length=1, description="Search term"),
    active_only: bool = Query(True, description="Filter to active businesses only"),
    db: Session = Depends(get_db)
):
    """Search businesses by name, type, or city."""
    businesses = search_businesses(db, q, active_only, account_id=account_id)
    return businesses


@router.get("/{business_id}", response_model=BusinessResponse)
def get_business_by_id(business_id: int, account_id: DirectoryAccount, db: Session = Depends(get_db)):
    """Get a specific business by ID."""
    business = get_business(db, business_id, account_id=account_id)
    if not business:
        raise HTTPException(status_code=404, detail="Business not found")
    return business


@router.post("", response_model=BusinessResponse)
def create_business_endpoint(business: BusinessCreate, account_id: WritableDirectory, db: Session = Depends(get_db)):
    """Create a new business."""
    try:
        new_business = create_business(db, {**business.model_dump(), "account_id": account_id})
        return new_business
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error creating business: {str(e)}")


@router.put("/{business_id}", response_model=BusinessResponse)
def update_business_endpoint(
    business_id: int, 
    business: BusinessUpdate, 
    account_id: WritableDirectory, db: Session = Depends(get_db)
):
    """Update an existing business."""
    # Filter out None values
    update_data = {k: v for k, v in business.model_dump().items() if v is not None}
    
    if not update_data:
        raise HTTPException(status_code=400, detail="No update data provided")
    
    updated_business = update_business(db, business_id, update_data, account_id=account_id)
    if not updated_business:
        raise HTTPException(status_code=404, detail="Business not found")
    
    return updated_business


@router.delete("/{business_id}")
def delete_business_endpoint(business_id: int, account_id: WritableDirectory, db: Session = Depends(get_db)):
    """Soft delete a business (sets active to False)."""
    success = delete_business(db, business_id, account_id=account_id)
    if not success:
        raise HTTPException(status_code=404, detail="Business not found")
    return {"message": "Business deactivated successfully"}


@router.post("/{business_id}/activate")
def activate_business_endpoint(business_id: int, account_id: WritableDirectory, db: Session = Depends(get_db)):
    """Reactivate a business."""
    success = activate_business(db, business_id, account_id=account_id)
    if not success:
        raise HTTPException(status_code=404, detail="Business not found")
    return {"message": "Business activated successfully"}


@router.post("/{business_id}/types/{type_name}")
def add_type_to_business(business_id: int, type_name: str, account_id: WritableDirectory, db: Session = Depends(get_db)):
    """Add a type to a business."""
    success = add_business_type(db, business_id, type_name, account_id=account_id)
    if not success:
        raise HTTPException(status_code=404, detail="Business not found")
    return {"message": f"Type '{type_name}' added successfully"}


@router.delete("/{business_id}/types/{type_name}")
def remove_type_from_business(business_id: int, type_name: str, account_id: WritableDirectory, db: Session = Depends(get_db)):
    """Remove a type from a business."""
    success = remove_business_type(db, business_id, type_name, account_id=account_id)
    if not success:
        raise HTTPException(status_code=404, detail="Business not found or type not assigned")
    return {"message": f"Type '{type_name}' removed successfully"}
