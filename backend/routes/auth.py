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
"""
Authentication routes for login, session management, and first-run setup
"""
from fastapi import APIRouter, Body, Depends, HTTPException, status, Response, Request
from sqlalchemy.orm import Session
from datetime import datetime, timedelta
from typing import List
import jwt
import os
import json
import logging

import re

from db import get_db
from schemas.auth import (
    LoginRequest, PinVerifyRequest, TokenResponse, SessionInfo,
    FirstRunSetup, FirstRunStatus,
    AccountLoginRequest, AccountLoginResponse, AccountAccessRequest,
    AccountUnlockRequest, AccountUnlockResponse,
    UserSelectRequest, UserSelectResponse, AccountUserItem,
    UserResetPasswordRequest
)
from schemas.user import UserResponse, UserCreate, UserUpdate, UserListItem, UserPreferencesUpdate
from crud.users import (
    get_user_by_username, get_user_by_id, get_user_by_email, verify_password, verify_pin,
    update_login_timestamp, is_user_locked, increment_failed_login,
    get_active_users_for_selection, has_any_admin_user, create_user,
    update_activity_timestamp, create_audit_log, get_role_by_name,
    assign_role_to_user, get_all_users, update_user, delete_user,
    get_all_roles,
    remove_role_from_user, update_user_password, update_user_pin,
    set_force_password_reset,
    is_account_locked, increment_account_failed_login, reset_account_failed_login,
    account_lock_seconds_remaining
)
from schemas.patient import Patient
from dependencies import (
    account_user_or_404, authorized_role_changes, get_current_user, require_permission,
    get_current_account_id, get_current_account, require_full_auth, require_read_access,
    require_unlocked_admin, require_unlocked_user,
)
from models.users import User, Account
import bcrypt

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["Authentication"])

SECRET_KEY = os.getenv("JWT_SECRET_KEY", "change-this-secret-key-in-production")
ALGORITHM = "HS256"
SESSION_TIMEOUT_MINUTES = 30
ACCOUNT_SESSION_HOURS = 24  # Account-level cookie lasts 24h per browser


def skip_account_password_enabled() -> bool:
    """Deployment-wide opt-in (env) to skip the account-password login and drop
    straight into user selection in monitoring mode. Read at request time so the
    flag is togglable without re-importing the module (e.g. HA add-on option)."""
    return os.getenv("SHH_SKIP_ACCOUNT_PASSWORD", "").strip().lower() in ("1", "true", "yes", "on")


def create_access_token(
    user: User = None,
    account: Account = None,
    is_full_password: bool = False,
    auth_level: str = "full",
    read_restricted: bool = False
) -> str:
    """
    Create JWT access token.

    For account-level auth (auth_level="account"):
        - Only account_id is required
        - user_id will be None

    For full auth (auth_level="full"):
        - Both account_id and user_id are included

    read_restricted: when True, session can only add/chart; cannot read sensitive data.
    """
    expire = datetime.utcnow() + timedelta(minutes=SESSION_TIMEOUT_MINUTES)

    payload = {
        "account_id": account.id if account else (user.account_id if user else None),
        "user_id": user.id if user and auth_level == "full" else None,
        "username": user.username if user else None,
        "role": user.roles[0].name if user and user.roles else None,
        "auth_level": auth_level,
        "exp": expire,
        "is_full_password": is_full_password,
        "read_restricted": read_restricted,
    }

    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def _cookie_secure(request: Request) -> bool:
    """Mark auth cookies Secure when the request arrived over HTTPS — either
    directly via the TLS listener or via a reverse proxy whose
    X-Forwarded-Proto is trusted (SHH_BEHIND_PROXY enables uvicorn's
    proxy-header handling). Plain-HTTP LAN access keeps the flag off so
    login there still works. Note cookies are port-agnostic: a Secure
    session cookie set on the HTTPS port will not flow to the HTTP port."""
    return request.url.scheme == "https"


def _set_account_cookie(request: Request, response: Response, account: Account, read_restricted: bool = False):
    """Set a long-lived account_token cookie (24h) so the browser stays at account-level
    auth even after the shorter session_token expires."""
    expire = datetime.utcnow() + timedelta(hours=ACCOUNT_SESSION_HOURS)
    payload = {
        "account_id": account.id,
        "auth_level": "account",
        "read_restricted": read_restricted,
        "exp": expire,
    }
    token = jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)
    response.set_cookie(
        key="account_token",
        value=token,
        httponly=True,
        max_age=ACCOUNT_SESSION_HOURS * 3600,
        samesite="lax",
        secure=_cookie_secure(request),
    )


def _request_auth_payload(request: Request):
    """Read auth on public recovery routes using the middleware's validation."""
    from middleware import AuthenticationMiddleware

    token = request.cookies.get("session_token")
    if not token:
        header = request.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            token = header[7:]
    payload = AuthenticationMiddleware._decode_token(token) if token else None
    if payload is None:
        token = request.cookies.get("account_token")
        payload = AuthenticationMiddleware._decode_token(token) if token else None
    return payload


def _ha_account_session(request: Request, response: Response, db: Session):
    """Clear the selected user while retaining account auth provided by HA.

    Return the replacement bearer token as well as setting cookies, since
    embedded browsers may block cookies. No direct LAN request can use this.
    """
    from utils.ha_ingress import ha_account_auth_enabled
    if not ha_account_auth_enabled(request):
        return None

    account = db.query(Account).filter(Account.is_default == True, Account.is_active == True).first()
    if not account:
        account = db.query(Account).filter(Account.is_active == True).first()
    if not account:
        return None

    token = create_access_token(account=account, auth_level="account", read_restricted=False)
    response.set_cookie(
        key="session_token", value=token, httponly=True,
        max_age=SESSION_TIMEOUT_MINUTES * 60, samesite="lax", secure=_cookie_secure(request),
    )
    _set_account_cookie(request, response, account, read_restricted=False)
    return {
        "message": "User cleared; account authenticated by Home Assistant",
        "access_token": token,
        "auth_level": "account",
        "account": {"id": account.id, "name": account.name, "slug": account.slug},
        "read_restricted": False,
    }


from utils.client_ip import get_client_ip  # shared with rate-limit middleware


@router.get("/first-run", response_model=FirstRunStatus)
def check_first_run(request: Request, db: Session = Depends(get_db)):
    """
    Check if this is the first run (no admin users exist).
    This endpoint is public and used to determine if setup is needed.
    """
    has_admin = has_any_admin_user(db)

    from utils.ha_ingress import ha_account_auth_enabled, ingress_identity
    identity = ingress_identity(request)
    ha_account_auth = ha_account_auth_enabled(request)

    return FirstRunStatus(
        is_first_run=not has_admin,
        has_admin=has_admin,
        message="Admin user exists" if has_admin else "First run - admin setup required",
        skip_account_password=skip_account_password_enabled(),
        ha_account_auth=ha_account_auth,
        account_password_required=not ha_account_auth,
        ha_identity=(
            {
                "ha_user_id": identity.ha_user_id,
                "username": identity.username,
                "display_name": identity.display_name,
            }
            if identity else None
        ),
    )


@router.post("/first-run/setup", response_model=TokenResponse)
def first_run_setup(
    setup: FirstRunSetup,
    response: Response,
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Create the first account and admin user during first-run setup.
    This endpoint is only available when no admin users exist.
    
    Flow:
    1. Create account (with password for account-level login)
    2. Create admin user attached to account
    3. Create default patient using the username
    """
    # Check if admin already exists
    if has_any_admin_user(db):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Admin user already exists"
        )
    
    # Check if username already exists
    if get_user_by_username(db, setup.username):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username already taken"
        )

    # HA can authenticate the account independently of identity-to-user login.
    # Linked founders need no user password; trusted ingress needs no account
    # password unless the optional extra account auth is enabled. Random
    # fallbacks satisfy NOT NULL hashes and can be replaced later for LAN use.
    from utils.ha_ingress import ha_account_auth_enabled, ingress_identity
    ha_identity = ingress_identity(request)
    if not ha_identity and not setup.password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User password is required without Home Assistant identity login"
        )
    if not ha_account_auth_enabled(request) and not setup.account_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Account password is required when Home Assistant does not authenticate the account",
        )
    import secrets as _secrets
    user_password = setup.password or _secrets.token_urlsafe(24)
    account_password = setup.account_password or _secrets.token_urlsafe(24)
    
    # Get system_admin role
    admin_role = get_role_by_name(db, "system_admin")
    if not admin_role:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="System roles not initialized. Run database seed."
        )
    
    # Determine account name (use provided account_name or fall back to full_name)
    account_name = setup.account_name or setup.full_name
    
    # Generate slug from account name (lowercase, alphanumeric and hyphens only)
    account_slug = re.sub(r'[^a-z0-9]+', '-', account_name.lower()).strip('-')
    
    # Hash password for account (separate from user password)
    account_password_hash = bcrypt.hashpw(account_password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
    
    # Create account first. A generated (never-human-set) account password is
    # flagged so a system admin can later set a real one without knowing the
    # random value (routes/account.py change_account_password).
    account = Account(
        name=account_name,
        slug=account_slug,
        password_hash=account_password_hash,
        is_default=True,
        is_active=True,
        contact_email=setup.email,
        settings={"account_password_unset": True} if not setup.account_password else None
    )
    db.add(account)
    db.flush()  # Get account ID without committing
    
    # Hash user password and PIN
    user_password_hash = bcrypt.hashpw(user_password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
    pin_hash = bcrypt.hashpw(setup.pin.encode('utf-8'), bcrypt.gensalt()).decode('utf-8') if setup.pin else None
    
    # Create admin user directly (not via create_user to control transaction)
    user = User(
        username=setup.username,
        email=setup.email,
        full_name=setup.full_name,
        password_hash=user_password_hash,
        pin_hash=pin_hash,
        is_system_admin=True,
        is_active=True,
        account_id=account.id,
        force_password_reset=False  # Bootstrap admin sets their own password during setup
    )
    db.add(user)
    db.flush()  # Get user ID
    
    # Assign system_admin role
    from models.users import user_roles
    db.execute(
        user_roles.insert().values(user_id=user.id, role_id=admin_role.id)
    )

    # Founder arrived through HA ingress: link their HA identity now so every
    # later sidebar visit signs them straight in — no manual mapping step.
    if ha_identity:
        from models.ha_identity import HASeenIdentity
        user.ha_user_id = ha_identity.ha_user_id
        from datetime import datetime as _dt
        seen = db.query(HASeenIdentity).filter(
            HASeenIdentity.ha_user_id == ha_identity.ha_user_id
        ).first()
        if seen:
            seen.username = ha_identity.username
            seen.display_name = ha_identity.display_name
            seen.last_seen = _dt.utcnow()
        else:
            db.add(HASeenIdentity(
                ha_user_id=ha_identity.ha_user_id,
                username=ha_identity.username,
                display_name=ha_identity.display_name,
            ))
    
    # Create default patient using the username
    from datetime import datetime as dt
    patient = Patient(
        first_name=setup.username,
        last_name="",
        date_of_birth=dt(1900, 1, 1),
        medical_record_number=f"DEFAULT-{account.id}",
        is_active=True,
        notes="Care profile created during setup",
        account_id=account.id,
        owner_user_id=user.id,
        created_at=dt.utcnow(),
        updated_at=dt.utcnow()
    )
    db.add(patient)
    
    # Commit entire transaction at once
    db.commit()
    db.refresh(user)
    db.refresh(account)
    
    # Update login timestamp
    update_login_timestamp(db, user.id, is_full_password=True)
    
    # Create audit log
    create_audit_log(
        db,
        user_id=user.id,
        action="first_run.setup",
        details=json.dumps({
            "username": user.username,
            "full_name": user.full_name,
            "account_name": account.name,
            "account_id": account.id,
            "ha_linked": bool(ha_identity),
        }),
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent")
    )
    
    # Generate token with account
    token = create_access_token(user, account=account, is_full_password=True)
    
    # Set httpOnly cookie
    # samesite="lax" works for same-site cross-port requests over HTTP
    # For dev with different ports (5173->8000), we need none to allow cross-origin POST
    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        max_age=SESSION_TIMEOUT_MINUTES * 60,
        samesite="lax",
        secure=_cookie_secure(request),
    )
    
    logger.info(f"First-run setup completed: account '{account.name}' (slug='{account.slug}', id={account.id}), admin user '{user.username}'")
    
    return TokenResponse(
        access_token=token,
        user={
            "id": user.id,
            "username": user.username,
            "full_name": user.full_name,
            "account_id": account.id,
            "is_system_admin": user.is_superuser,
            "roles": [{"id": r.id, "name": r.name, "display_name": r.display_name} for r in user.roles]
        },
        requires_full_password=False,
        account_slug=account.slug  # Return slug so user knows their account login
    )


# ==================================
# ACCOUNT AUTHENTICATION (Layer 1)
# ==================================

@router.post("/account/login", response_model=AccountLoginResponse)
def account_login(
    credentials: AccountLoginRequest,
    response: Response,
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Account login (Layer 1 of two-layer auth).
    
    Authenticates the account and returns an account-level token.
    User must then select a user profile to get full access.
    """
    # Find account by slug
    account = db.query(Account).filter(Account.slug == credentials.slug).first()
    
    if not account:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid account credentials"
        )
    
    if not account.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is inactive"
        )

    # Brute-force lockout (mirrors per-user lockout)
    if is_account_locked(account):
        retry = account_lock_seconds_remaining(account)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account temporarily locked due to failed attempts. Try again later.",
            headers={"Retry-After": str(retry)},
        )

    # Verify password
    if not bcrypt.checkpw(credentials.password.encode('utf-8'), account.password_hash.encode('utf-8')):
        increment_account_failed_login(db, account.id)
        create_audit_log(
            db,
            user_id=None,
            action="account.login.failed",
            details=json.dumps({"account_slug": credentials.slug, "reason": "invalid_password"}),
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("User-Agent")
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid account credentials"
        )

    reset_account_failed_login(db, account.id)

    # Create account-level token (with password = full read access)
    token = create_access_token(account=account, auth_level="account", read_restricted=False)

    # Set httpOnly cookie (short-lived session)
    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        max_age=SESSION_TIMEOUT_MINUTES * 60,
        samesite="lax",
        secure=_cookie_secure(request),
    )
    # Set long-lived account cookie (24h) so password isn't re-prompted
    _set_account_cookie(request, response, account, read_restricted=False)

    # Create audit log
    create_audit_log(
        db,
        user_id=None,
        action="account.login.success",
        details=json.dumps({"account_id": account.id, "account_name": account.name}),
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent")
    )
    
    logger.info(f"Account logged in: {account.name} ({account.slug})")
    
    return AccountLoginResponse(
        access_token=token,
        account={
            "id": account.id,
            "name": account.name,
            "slug": account.slug
        },
        read_restricted=False
    )


@router.post("/account/access", response_model=AccountLoginResponse)
def account_access(
    body: AccountAccessRequest,
    response: Response,
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Account access with optional password (single-account flow).
    - No password or empty: issue account token with read_restricted=True (add/chart only).
    - Valid password: issue account token with read_restricted=False (full read access).
    Uses the default (or only) account; no slug required.
    """
    account = db.query(Account).filter(Account.is_default == True, Account.is_active == True).first()
    if not account:
        account = db.query(Account).filter(Account.is_active == True).first()
    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No account available"
        )

    password_provided = body.password and body.password.strip()
    read_restricted = True

    if password_provided:
        if is_account_locked(account):
            retry = account_lock_seconds_remaining(account)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account temporarily locked due to failed attempts. Try again later.",
                headers={"Retry-After": str(retry)},
            )
        if not bcrypt.checkpw(body.password.encode("utf-8"), account.password_hash.encode("utf-8")):
            increment_account_failed_login(db, account.id)
            create_audit_log(
                db,
                user_id=None,
                action="account.access.failed",
                details=json.dumps({"account_id": account.id, "reason": "invalid_password"}),
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("User-Agent"),
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid account credentials"
            )
        reset_account_failed_login(db, account.id)
        read_restricted = False

    token = create_access_token(account=account, auth_level="account", read_restricted=read_restricted)
    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        max_age=SESSION_TIMEOUT_MINUTES * 60,
        samesite="lax",
        secure=_cookie_secure(request),
    )
    _set_account_cookie(request, response, account, read_restricted=read_restricted)
    create_audit_log(
        db,
        user_id=None,
        action="account.access.success",
        details=json.dumps({
            "account_id": account.id,
            "read_restricted": read_restricted,
        }),
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent"),
    )
    return AccountLoginResponse(
        access_token=token,
        account={"id": account.id, "name": account.name, "slug": account.slug},
        read_restricted=read_restricted,
        message="Account authenticated. Please select a user profile." if not read_restricted else "Restricted mode. Select a user to log or record only.",
    )


@router.get("/account/users", response_model=List[AccountUserItem])
def get_account_users(
    request: Request,
    db: Session = Depends(get_db),
    account_id: int = Depends(get_current_account_id)
):
    """
    Get list of users belonging to the current account.
    
    Requires account-level authentication (available after account login).
    Used to display user profiles for selection.
    """
    users = db.query(User).filter(
        User.account_id == account_id,
        User.is_active == True
    ).all()
    
    return [
        AccountUserItem(
            id=user.id,
            username=user.username,
            full_name=user.full_name,
            has_pin=bool(user.pin_hash),
            requires_full_password=user.needs_full_password(),
            ha_linked=bool(user.ha_user_id),
            roles=[{"id": r.id, "name": r.name, "display_name": r.display_name} for r in user.roles],
            avatar_seed=user.avatar_seed,
            avatar_photo=user.avatar_photo,
        )
        for user in users
    ]


@router.post("/account/unlock", response_model=AccountUnlockResponse)
def account_unlock(
    body: AccountUnlockRequest,
    response: Response,
    request: Request,
    db: Session = Depends(get_db),
    account_id: int = Depends(get_current_account_id),
):
    """
    Unlock read access by verifying account password.
    Re-issues the current token with read_restricted=False.
    Requires an existing session (account-level or full).
    """
    account = db.query(Account).filter(Account.id == account_id, Account.is_active == True).first()
    if not account:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account not found")

    if is_account_locked(account):
        retry = account_lock_seconds_remaining(account)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account temporarily locked due to failed attempts. Try again later.",
            headers={"Retry-After": str(retry)},
        )

    if not bcrypt.checkpw(body.password.encode("utf-8"), account.password_hash.encode("utf-8")):
        increment_account_failed_login(db, account.id)
        create_audit_log(
            db,
            user_id=getattr(request.state, "user_id", None),
            action="account.unlock.failed",
            details=json.dumps({"account_id": account_id, "reason": "invalid_password"}),
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("User-Agent"),
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid account password")

    reset_account_failed_login(db, account.id)

    user_id = getattr(request.state, "user_id", None)
    auth_level = getattr(request.state, "auth_level", "account")
    user = get_user_by_id(db, user_id) if user_id else None
    is_full_password = getattr(request.state, "is_full_password", False) if user else False

    token = create_access_token(
        user=user,
        account=account,
        is_full_password=is_full_password,
        auth_level=auth_level,
        read_restricted=False,
    )
    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        max_age=SESSION_TIMEOUT_MINUTES * 60,
        samesite="lax",
        secure=_cookie_secure(request),
    )
    # Refresh account cookie with unrestricted access
    _set_account_cookie(request, response, account, read_restricted=False)
    create_audit_log(
        db,
        user_id=user_id,
        action="account.unlock.success",
        details=json.dumps({"account_id": account_id}),
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent"),
    )
    return AccountUnlockResponse(success=True, read_restricted=False, message="Read access unlocked")


@router.post("/user/select", response_model=UserSelectResponse)
def select_user(
    selection: UserSelectRequest,
    response: Response,
    request: Request,
    db: Session = Depends(get_db),
    account_id: int = Depends(get_current_account_id)
):
    """
    Select a user profile (Layer 2 of two-layer auth).
    
    After account login, user selects their profile and authenticates with PIN or password.
    Returns full auth token with both account and user context.
    """
    # Get user
    user = get_user_by_id(db, selection.user_id)
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    # Verify user belongs to the authenticated account
    if user.account_id != account_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User does not belong to this account"
        )
    
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive"
        )
    
    # Check if account is locked
    if is_user_locked(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account temporarily locked. Try again later."
        )

    # Forced first-login reset: PIN is not accepted; the user must provide their
    # current/temporary password and will be routed to the reset screen. We verify
    # the password (so only the rightful user proceeds) but do NOT issue a full
    # session token until the password has actually been changed.
    if user.force_password_reset:
        if selection.password and not verify_password(user, selection.password):
            increment_failed_login(db, user.id)
            create_audit_log(
                db,
                user_id=user.id,
                action="user.select.failed",
                details=json.dumps({"reason": "invalid_password"}),
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("User-Agent")
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid credentials"
            )
        return UserSelectResponse(
            access_token="",
            auth_level="account",  # Stay at account level until reset completes
            account={"id": account_id, "name": "", "slug": ""},
            user={
                "id": user.id,
                "username": user.username,
                "full_name": user.full_name
            },
            requires_password_reset=True
        )

    is_full_password = False
    
    # Determine auth method
    if selection.password:
        # Full password authentication
        if not verify_password(user, selection.password):
            increment_failed_login(db, user.id)
            create_audit_log(
                db,
                user_id=user.id,
                action="user.select.failed",
                details=json.dumps({"reason": "invalid_password"}),
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("User-Agent")
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid credentials"
            )
        is_full_password = True
        update_login_timestamp(db, user.id, is_full_password=True)
        
    elif selection.pin:
        # PIN authentication - only if password was entered in last 24h
        if user.needs_full_password():
            return UserSelectResponse(
                access_token="",
                auth_level="account",  # Stay at account level
                account={"id": account_id, "name": "", "slug": ""},
                user={
                    "id": user.id,
                    "username": user.username,
                    "full_name": user.full_name
                },
                requires_full_password=True
            )
        
        if not verify_pin(user, selection.pin):
            increment_failed_login(db, user.id)
            create_audit_log(
                db,
                user_id=user.id,
                action="user.select.failed",
                details=json.dumps({"reason": "invalid_pin"}),
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("User-Agent")
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid PIN"
            )
        update_login_timestamp(db, user.id, is_full_password=False)
        
    else:
        # No credentials provided
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="PIN or password required"
        )
    
    # Get account for response
    account = db.query(Account).filter(Account.id == account_id).first()

    # Inherit read_restricted from current account token (set by middleware)
    read_restricted = getattr(request.state, "read_restricted", False)

    # Create full auth token
    token = create_access_token(
        user=user, account=account, is_full_password=is_full_password,
        auth_level="full", read_restricted=read_restricted
    )
    
    # Set httpOnly cookie
    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        max_age=SESSION_TIMEOUT_MINUTES * 60,
        samesite="lax",
        secure=_cookie_secure(request),
    )
    
    # Create audit log
    create_audit_log(
        db,
        user_id=user.id,
        action="user.select.success",
        details=json.dumps({"method": "password" if is_full_password else "pin"}),
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent")
    )
    
    logger.info(f"User selected: {user.username} in account {account.name}")
    
    return UserSelectResponse(
        access_token=token,
        account={
            "id": account.id,
            "name": account.name,
            "slug": account.slug
        },
        user={
            "id": user.id,
            "username": user.username,
            "full_name": user.full_name,
            "is_system_admin": user.is_superuser,
            "has_pin": bool(user.pin_hash),
            "roles": [{"id": r.id, "name": r.name, "display_name": r.display_name} for r in user.roles],
            "permissions": [p.name for r in user.roles for p in r.permissions],
            "preferences": user.preferences,
        },
        requires_full_password=False,
        read_restricted=read_restricted
    )


@router.post("/user/reset-password", response_model=UserSelectResponse)
def reset_user_password(
    payload: UserResetPasswordRequest,
    response: Response,
    request: Request,
    db: Session = Depends(get_db),
    account_id: int = Depends(get_current_account_id)
):
    """
    Complete a forced first-login password reset (account-auth level).

    The user verifies their current/temporary password, sets a new password and an
    optional PIN, the force_password_reset flag is cleared, and a full session token
    is issued — same as a successful /user/select.
    """
    user = get_user_by_id(db, payload.user_id)

    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if user.account_id != account_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User does not belong to this account"
        )

    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is inactive")

    if is_user_locked(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account temporarily locked. Try again later."
        )

    # Verify the current/temporary password
    if not verify_password(user, payload.current_password):
        increment_failed_login(db, user.id)
        create_audit_log(
            db,
            user_id=user.id,
            action="user.password_reset.failed",
            details=json.dumps({"reason": "invalid_current_password"}),
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("User-Agent")
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    # New password must actually differ from the current one
    if verify_password(user, payload.new_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from the current password"
        )

    # Optional PIN must be digits-only (length already bounded by the schema)
    if payload.pin is not None and not payload.pin.isdigit():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="PIN must contain only digits"
        )

    # Apply the new password, optional PIN, and clear the flag
    update_user_password(db, user.id, payload.new_password)
    if payload.pin:
        update_user_pin(db, user.id, payload.pin)
    set_force_password_reset(db, user.id, False)
    db.refresh(user)

    update_login_timestamp(db, user.id, is_full_password=True)

    account = db.query(Account).filter(Account.id == account_id).first()
    read_restricted = getattr(request.state, "read_restricted", False)

    token = create_access_token(
        user=user, account=account, is_full_password=True,
        auth_level="full", read_restricted=read_restricted
    )

    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        max_age=SESSION_TIMEOUT_MINUTES * 60,
        samesite="lax",
        secure=_cookie_secure(request),
    )

    create_audit_log(
        db,
        user_id=user.id,
        action="user.password_reset.completed",
        details=json.dumps({"pin_set": bool(payload.pin)}),
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent")
    )

    logger.info(f"First-login password reset completed for user: {user.username}")

    return UserSelectResponse(
        access_token=token,
        account={
            "id": account.id,
            "name": account.name,
            "slug": account.slug
        },
        user={
            "id": user.id,
            "username": user.username,
            "full_name": user.full_name,
            "is_system_admin": user.is_superuser,
            "has_pin": bool(user.pin_hash),
            "roles": [{"id": r.id, "name": r.name, "display_name": r.display_name} for r in user.roles],
            "permissions": [p.name for r in user.roles for p in r.permissions],
            "preferences": user.preferences,
        },
        requires_full_password=False,
        read_restricted=read_restricted
    )


# ==================================
# LEGACY USER AUTHENTICATION
# ==================================

@router.get("/users/available", response_model=List[dict])
def get_available_users(db: Session = Depends(get_db)):
    """
    Get list of active users for login selection screen.
    Public endpoint to allow user selection before authentication.
    """
    return get_active_users_for_selection(db)


@router.post("/login", response_model=TokenResponse)
def login(
    credentials: LoginRequest,
    response: Response,
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Full password login.
    Required once per day per user, or when PIN is not set.
    """
    user = get_user_by_username(db, credentials.username)
    
    if not user or not user.is_active:
        # Generic error to prevent username enumeration
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials"
        )
    
    # Check if account is locked
    if is_user_locked(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Account temporarily locked. Try again later."
        )
    
    # Verify password
    if not verify_password(user, credentials.password):
        increment_failed_login(db, user.id)
        
        create_audit_log(
            db,
            user_id=user.id,
            action="login.failed",
            details=json.dumps({"reason": "invalid_password"}),
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("User-Agent")
        )
        
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials"
        )
    
    # Update login timestamp (full password login)
    update_login_timestamp(db, user.id, is_full_password=True)
    
    # Create audit log
    create_audit_log(
        db,
        user_id=user.id,
        action="login.success",
        details=json.dumps({"method": "password"}),
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent")
    )
    
    # Get user's account for token
    account = db.query(Account).filter(Account.id == user.account_id).first() if user.account_id else None
    
    # Generate token (with account context for new two-layer system)
    token = create_access_token(user=user, account=account, is_full_password=True, auth_level="full")
    
    # Set httpOnly cookie
    # samesite="lax" works for same-site cross-port requests over HTTP
    # For dev with different ports (5173->8000), we need none to allow cross-origin POST
    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        max_age=SESSION_TIMEOUT_MINUTES * 60,
        samesite="lax",
        secure=_cookie_secure(request),
    )
    
    logger.info(f"User logged in with password: {user.username}")
    
    return TokenResponse(
        access_token=token,
        user={
            "id": user.id,
            "username": user.username,
            "full_name": user.full_name,
            "is_system_admin": user.is_superuser,
            "has_pin": bool(user.pin_hash),
            "account_id": user.account_id,
            "roles": [{"id": r.id, "name": r.name, "display_name": r.display_name} for r in user.roles],
            "permissions": [p.name for r in user.roles for p in r.permissions],
            "preferences": user.preferences,
        },
        requires_full_password=False
    )


@router.post("/verify-pin", response_model=TokenResponse)
def verify_user_pin(
    pin_request: PinVerifyRequest,
    response: Response,
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Quick re-authentication with PIN.
    Only works if user has entered full password within the last 24 hours.
    """
    user = get_user_by_id(db, pin_request.user_id)
    
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials"
        )
    
    # Check if user needs full password (daily requirement)
    if user.needs_full_password():
        create_audit_log(
            db,
            user_id=user.id,
            action="pin_auth.rejected",
            details=json.dumps({"reason": "requires_full_password"}),
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("User-Agent")
        )
        
        return TokenResponse(
            access_token="",
            user={},
            requires_full_password=True
        )
    
    # Check if account is locked
    if is_user_locked(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account temporarily locked. Try again later."
        )
    
    # Verify PIN
    if not verify_pin(user, pin_request.pin):
        increment_failed_login(db, user.id)
        
        create_audit_log(
            db,
            user_id=user.id,
            action="pin_auth.failed",
            details=json.dumps({"reason": "invalid_pin"}),
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("User-Agent")
        )
        
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid PIN"
        )
    
    # Update login timestamp (PIN login - don't update full password time)
    update_login_timestamp(db, user.id, is_full_password=False)
    
    # Create audit log
    create_audit_log(
        db,
        user_id=user.id,
        action="pin_auth.success",
        details=json.dumps({"method": "pin"}),
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent")
    )
    
    # Get user's account for token
    account = db.query(Account).filter(Account.id == user.account_id).first() if user.account_id else None
    
    # Generate token (with account context)
    token = create_access_token(user=user, account=account, is_full_password=False, auth_level="full")
    
    # Set httpOnly cookie
    # samesite="lax" works for same-site cross-port requests over HTTP
    # For dev with different ports (5173->8000), we need none to allow cross-origin POST
    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        max_age=SESSION_TIMEOUT_MINUTES * 60,
        samesite="lax",
        secure=_cookie_secure(request),
    )
    
    logger.info(f"User authenticated with PIN: {user.username}")
    
    return TokenResponse(
        access_token=token,
        user={
            "id": user.id,
            "username": user.username,
            "full_name": user.full_name,
            "is_system_admin": user.is_superuser,
            "has_pin": bool(user.pin_hash),
            "account_id": user.account_id,
            "roles": [{"id": r.id, "name": r.name, "display_name": r.display_name} for r in user.roles],
            "permissions": [p.name for r in user.roles for p in r.permissions],
            "preferences": user.preferences,
        },
        requires_full_password=False
    )


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    """Clear the user; HA retains account auth unless extra auth is enabled.

    Public so expired sessions can also log out. A valid user is still audited.
    """
    payload = _request_auth_payload(request)
    current_user = get_user_by_id(db, payload["user_id"]) if payload and payload.get("user_id") else None
    if current_user:
        create_audit_log(
            db, user_id=current_user.id, action="logout",
            details=json.dumps({"username": current_user.username}),
        )

    ha_session = _ha_account_session(request, response, db)
    if ha_session:
        return ha_session
    
    # Clear both session and account cookies (attributes mirror set_cookie)
    response.delete_cookie(key="session_token", httponly=True, samesite="lax", secure=_cookie_secure(request))
    response.delete_cookie(key="account_token", httponly=True, samesite="lax", secure=_cookie_secure(request))
    
    if current_user:
        logger.info(f"User logged out: {current_user.username}")
    
    return {"message": "Logged out successfully"}


@router.post("/lock")
def lock(request: Request, response: Response, db: Session = Depends(get_db)):
    """
    Drop the selected user. Trusted ingress renews the HA account session;
    other deployments clear only session_token and preserve account_token.
    Has no auth dependency so expired sessions can also lock.
    """
    ha_session = _ha_account_session(request, response, db)
    if ha_session:
        return ha_session
    response.delete_cookie(key="session_token", httponly=True, samesite="lax", secure=_cookie_secure(request))
    return {"message": "Locked to account level"}


@router.get("/session", response_model=SessionInfo)
def get_session(
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Get current session information.
    Used by frontend to check authentication status and permissions.
    
    Returns info based on auth level:
    - No auth: is_authenticated=False
    - Account-only: account_id, auth_level="account"
    - Full: account_id, user info, auth_level="full"
    """
    # Since /session is a public route, middleware doesn't run.
    # Check session_token first, fall back to long-lived account_token.
    payload = _request_auth_payload(request)

    if payload is None:
        return SessionInfo(is_authenticated=False)

    account_id = payload.get("account_id")
    user_id = payload.get("user_id")
    auth_level = payload.get("auth_level")
    read_restricted = payload.get("read_restricted", False)
    
    # No account - not authenticated
    if not account_id:
        return SessionInfo(is_authenticated=False)
    
    # Account-only auth (no user selected yet)
    if auth_level == "account" or not user_id:
        return SessionInfo(
            account_id=account_id,
            auth_level="account",
            is_authenticated=False,  # Not fully authenticated until user is selected
            read_restricted=read_restricted
        )
    
    # Full auth - get user details
    current_user = get_user_by_id(db, user_id)
    if not current_user:
        return SessionInfo(
            account_id=account_id,
            auth_level="account",
            is_authenticated=False
        )
    
    # Update activity timestamp
    update_activity_timestamp(db, current_user.id)
    
    # Get user permissions
    permissions = []
    if current_user.is_superuser:
        permissions = ["*"]  # Indicate all permissions
    else:
        permissions = list(set([
            perm.name
            for role in current_user.roles if role.is_active
            for perm in role.permissions if perm.is_active
        ]))
    
    return SessionInfo(
        user_id=current_user.id,
        username=current_user.username,
        full_name=current_user.full_name,
        account_id=account_id,
        auth_level="full",
        is_authenticated=True,
        is_system_admin=current_user.is_superuser,
        requires_full_password=current_user.needs_full_password(),
        read_restricted=read_restricted,
        last_activity=current_user.last_activity,
        last_full_password_login=current_user.last_full_password_login,
        roles=[role.name for role in current_user.roles if role.is_active],
        permissions=permissions,
        preferences=current_user.preferences
    )


@router.patch("/preferences", response_model=SessionInfo)
def update_my_preferences(
    payload: UserPreferencesUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Shallow-merge the current user's UI preferences (e.g. theme).

    Any authenticated user may update their own preferences; no management
    permission is required. Returns the refreshed session so the client can
    reconcile state.
    """
    merged = dict(current_user.preferences or {})
    merged.update(payload.preferences)
    current_user.preferences = merged  # reassign so SQLAlchemy detects the JSON change
    current_user.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(current_user)

    return SessionInfo(
        user_id=current_user.id,
        username=current_user.username,
        full_name=current_user.full_name,
        account_id=current_user.account_id,
        auth_level="full",
        is_authenticated=True,
        is_system_admin=current_user.is_superuser,
        requires_full_password=current_user.needs_full_password(),
        last_activity=current_user.last_activity,
        last_full_password_login=current_user.last_full_password_login,
        roles=[role.name for role in current_user.roles if role.is_active],
        permissions=(["*"] if current_user.is_superuser else list(set(
            perm.name
            for role in current_user.roles if role.is_active
            for perm in role.permissions if perm.is_active
        ))),
        preferences=current_user.preferences,
    )


@router.get("/check-permission/{permission}")
def check_permission(
    permission: str,
    current_user: User = Depends(get_current_user)
):
    """Check if current user has a specific permission"""
    has_perm = current_user.has_permission(permission)
    
    return {
        "permission": permission,
        "has_permission": has_perm
    }


# ==================== User Management Endpoints ====================

@router.get("/users", response_model=List[UserListItem])
def list_users(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    _: bool = Depends(require_read_access)
):
    """Get list of all users (requires authentication)"""
    users = get_all_users(db)
    
    return [
        UserListItem(
            id=user.id,
            username=user.username,
            full_name=user.full_name,
            email=user.email,
            is_active=user.is_active,
            is_system_admin=user.is_system_admin,
            has_pin=bool(user.pin_hash),
            force_password_reset=user.force_password_reset,
            roles=[{"id": r.id, "name": r.name, "display_name": r.display_name} for r in user.roles],
            created_at=user.created_at,
            last_login=user.last_login,
            avatar_seed=user.avatar_seed,
            avatar_photo=user.avatar_photo,
        )
        for user in users
    ]


@router.get("/users/{user_id}", response_model=UserResponse)
def get_user(
    user_id: int,
    current_user: User = Depends(require_permission("users.read")),
    db: Session = Depends(get_db),
    _: bool = Depends(require_read_access)
):
    """Get user by ID (requires users.read permission)"""
    user = get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    return UserResponse(
        id=user.id,
        username=user.username,
        full_name=user.full_name,
        email=user.email,
        is_active=user.is_active,
        is_system_admin=user.is_system_admin,
        has_pin=bool(user.pin_hash),
        force_password_reset=user.force_password_reset,
        roles=[{"id": r.id, "name": r.name, "display_name": r.display_name} for r in user.roles],
        created_at=user.created_at,
        updated_at=user.updated_at,
        last_login=user.last_login
    )


@router.post("/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def create_new_user(
    user_data: UserCreate,
    current_user: User = Depends(require_permission("users.create")),
    _: User = Depends(require_unlocked_user),
    db: Session = Depends(get_db)
):
    """Create new user (requires users.create permission)"""
    role_ids = authorized_role_changes(current_user, user_data.role_ids)
    # Check if username exists
    if get_user_by_username(db, user_data.username):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username already exists"
        )
    
    # Check if email exists
    if user_data.email and get_user_by_email(db, user_data.email):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already exists"
        )
    
    # Create user
    user = create_user(
        db,
        account_id=current_user.account_id,
        username=user_data.username,
        password=user_data.password,
        full_name=user_data.full_name,
        email=user_data.email,
        pin=user_data.pin,
        is_active=user_data.is_active,
        role_ids=role_ids,
    )
    
    # Create audit log
    create_audit_log(
        db,
        user_id=current_user.id,
        action="user.created",
        details=json.dumps({"new_user_id": user.id, "username": user.username})
    )
    
    return UserResponse(
        id=user.id,
        username=user.username,
        full_name=user.full_name,
        email=user.email,
        is_active=user.is_active,
        is_system_admin=user.is_system_admin,
        has_pin=bool(user.pin_hash),
        force_password_reset=user.force_password_reset,
        roles=user.roles,
        created_at=user.created_at,
        updated_at=user.updated_at,
        last_login=user.last_login
    )


@router.put("/users/{user_id}", response_model=UserResponse)
def update_existing_user(
    user_id: int,
    user_data: UserUpdate,
    current_user: User = Depends(require_permission("users.update")),
    _: User = Depends(require_unlocked_user),
    db: Session = Depends(get_db)
):
    """Update user (requires users.update permission)"""
    target = account_user_or_404(db, current_user, user_id)
    role_ids = authorized_role_changes(current_user, user_data.role_ids, target)
    user = update_user(
        db,
        user_id=user_id,
        full_name=user_data.full_name,
        email=user_data.email,
        clear_email='email' in user_data.model_fields_set and user_data.email is None,
        is_active=user_data.is_active,
        role_ids=role_ids,
    )
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    # Update PIN if provided
    if user_data.pin and user_data.pin != '****':
        from crud.users import update_user_pin
        update_user_pin(db, user_id, user_data.pin)
    
    # Create audit log
    create_audit_log(
        db,
        user_id=current_user.id,
        action="user.updated",
        details=json.dumps({"updated_user_id": user_id, "username": user.username})
    )
    
    return UserResponse(
        id=user.id,
        username=user.username,
        full_name=user.full_name,
        email=user.email,
        is_active=user.is_active,
        is_system_admin=user.is_system_admin,
        has_pin=bool(user.pin_hash),
        force_password_reset=user.force_password_reset,
        roles=user.roles,
        created_at=user.created_at,
        updated_at=user.updated_at,
        last_login=user.last_login
    )


@router.delete("/users/{user_id}")
def delete_existing_user(
    user_id: int,
    current_user: User = Depends(require_permission("users.delete")),
    _: User = Depends(require_unlocked_user),
    db: Session = Depends(get_db)
):
    """Delete user (requires users.delete permission)"""
    user = account_user_or_404(db, current_user, user_id)
    
    # Prevent deleting admin users
    if user.is_system_admin or any(r.name == 'system_admin' for r in user.roles):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot delete admin user"
        )
    
    # Prevent self-deletion
    if user.id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot delete your own account"
        )
    
    # Create audit log before deletion
    create_audit_log(
        db,
        user_id=current_user.id,
        action="user.deleted",
        details=json.dumps({"deleted_user_id": user_id, "username": user.username})
    )
    
    delete_user(db, user_id)
    
    return {"message": "User deleted successfully"}


@router.post("/users/{user_id}/roles")
def add_role(
    user_id: int,
    role_id: int = Body(...),
    expires_at: datetime | None = Body(None),
    current_user: User = Depends(require_unlocked_admin),
    db: Session = Depends(get_db)
):
    """Assign a role within the administrator's account."""
    account_user_or_404(db, current_user, user_id)

    success = assign_role_to_user(db, user_id, role_id, expires_at)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to assign role"
        )
    
    # Create audit log
    create_audit_log(
        db,
        user_id=current_user.id,
        action="role.assigned",
        details=json.dumps({"user_id": user_id, "role_id": role_id})
    )
    
    return {"message": "Role assigned successfully"}


@router.delete("/users/{user_id}/roles/{role_id}")
def remove_role(
    user_id: int,
    role_id: int,
    current_user: User = Depends(require_unlocked_admin),
    db: Session = Depends(get_db)
):
    """Remove a role within the administrator's account."""
    account_user_or_404(db, current_user, user_id)
    success = remove_role_from_user(db, user_id, role_id)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to remove role"
        )
    
    # Create audit log
    create_audit_log(
        db,
        user_id=current_user.id,
        action="role.removed",
        details=json.dumps({"user_id": user_id, "role_id": role_id})
    )
    
    return {"message": "Role removed successfully"}


# ==================== Roles Endpoints ====================

@router.get("/roles")
def list_roles(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Get list of all roles (requires authentication)"""
    roles = get_all_roles(db)
    
    return [
        {
            "id": role.id,
            "name": role.name,
            "display_name": role.display_name,
            "description": role.description,
            "is_active": role.is_active,
            "permissions": [
                {"id": p.id, "name": p.name, "display_name": p.display_name}
                for p in role.permissions if p.is_active
            ]
        }
        for role in roles
    ]
