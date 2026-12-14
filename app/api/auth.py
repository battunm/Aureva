"""Authentication, admin portal login, self-registration, password change, brute-force protection, and admin user management."""

from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import SessionToken, User
from app.schemas import (
    AdminCreateUserRequest,
    AdminResetAccessRequest,
    AdminUserUpdateRequest,
    ChangePasswordRequest,
    DemoLoginRequest,
    LoginRequest,
    LoginResponse,
    SignupRequest,
    UserResponse,
)
from app.security import (
    SESSION_COOKIE_NAME,
    check_account_lockout,
    check_ip_rate_limit,
    create_user_session,
    get_authenticated_session_user,
    hash_password,
    log_audit,
    record_failed_login,
    require_roles,
    reset_failed_logins,
    revoke_session,
    verify_password,
)


router = APIRouter(prefix="/api/auth", tags=["Authentication"])

DEMO_ACCOUNTS_METADATA = [
    {"username": "marketing", "role": "marketing_manager", "summary": "Propose Campaigns"},
    {"username": "inventory", "role": "inventory_manager", "summary": "Edit Stock & Demand"},
    {"username": "approver", "role": "campaign_approver", "summary": "Approve / Reject"},
    {"username": "analyst", "role": "business_analyst", "summary": "Read-Only Analytics"},
]
DEMO_USERNAMES = {item["username"] for item in DEMO_ACCOUNTS_METADATA}


def _is_locked(user: User) -> bool:
    if user.locked_until is None:
        return False
    lu = user.locked_until if user.locked_until.tzinfo else user.locked_until.replace(tzinfo=timezone.utc)
    return lu > datetime.now(timezone.utc)


def _to_user_response(user: User) -> UserResponse:
    return UserResponse(
        id=user.id,
        username=user.username,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        requested_role=user.requested_role,
        is_active=user.is_active,
        must_change_password=bool(user.must_change_password),
        failed_login_attempts=int(user.failed_login_attempts or 0),
        is_locked=_is_locked(user),
        created_at=user.created_at,
    )


def _issue_session_response(
    db: Session,
    user: User,
    request: Request,
    response: Response,
    audit_action: str,
) -> LoginResponse:
    ip = request.client.host if request.client else None
    raw_token, expires_at = create_user_session(db, user, ip_address=ip)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        samesite="lax",
        max_age=settings.session_ttl_hours * 3600,
    )
    log_audit(
        db=db,
        actor_username=user.username,
        actor_role=user.role,
        action=audit_action,
        entity_type="auth",
        entity_id=user.username,
        details={"ip": ip, "role": user.role, "must_change_password": bool(user.must_change_password)},
    )
    return LoginResponse(
        access_token=raw_token,
        expires_at=expires_at,
        user=_to_user_response(user),
    )


def _authenticate_credentials(
    db: Session,
    identifier_raw: str,
    password: str,
    request: Request,
    require_admin: bool = False,
) -> User:
    check_ip_rate_limit(request)
    identifier = identifier_raw.strip().lower()
    user = (
        db.query(User)
        .filter(or_(func.lower(User.username) == identifier, func.lower(User.email) == identifier))
        .first()
    )
    if user is not None:
        check_account_lockout(user, db)

    if not user or not verify_password(password, user.password_hash):
        record_failed_login(db, user, identifier, request)
        if user is not None and _is_locked(user):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Account locked due to repeated failed login attempts. Try again later or contact an admin.",
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username/email or password.",
        )

    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is inactive. Contact an administrator.")

    if require_admin and user.role != "admin":
        log_audit(
            db=db,
            actor_username=user.username,
            actor_role=user.role,
            action="ADMIN_LOGIN_DENIED_NON_ADMIN",
            entity_type="auth",
            entity_id=user.username,
            severity="SECURITY_BLOCK",
            details={"ip": request.client.host if request.client else "unknown"},
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin portal access denied: this account does not have administrator privileges.",
        )

    reset_failed_logins(db, user, request)
    return user


@router.post("/signup", response_model=LoginResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    """Self-register a persistent user account; role always defaults safely to 'business_analyst'."""
    dup_username = db.query(User).filter(func.lower(User.username) == payload.username).first()
    if dup_username:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username is already taken. Please choose a different username.",
        )

    dup_email = db.query(User).filter(func.lower(User.email) == payload.email).first()
    if dup_email:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        )

    # Public signup NEVER grants elevated roles directly; requested_role is stored for admin review.
    new_user = User(
        username=payload.username,
        email=payload.email,
        full_name=payload.full_name,
        role="business_analyst",
        requested_role=payload.requested_role,
        password_hash=hash_password(payload.password),
        is_active=True,
        must_change_password=False,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    return _issue_session_response(db, new_user, request, response, audit_action="USER_SIGNUP")


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    user = _authenticate_credentials(db, payload.username, payload.password, request, require_admin=False)
    return _issue_session_response(db, user, request, response, audit_action="LOGIN_SUCCESS")


@router.post("/admin/login", response_model=LoginResponse)
def admin_login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    """Dedicated Admin Portal login endpoint rejecting non-admin accounts."""
    user = _authenticate_credentials(db, payload.username, payload.password, request, require_admin=True)
    return _issue_session_response(db, user, request, response, audit_action="ADMIN_LOGIN_SUCCESS")


@router.post("/change-password", response_model=UserResponse)
def change_password(
    payload: ChangePasswordRequest,
    user: User = Depends(get_authenticated_session_user),
    db: Session = Depends(get_db),
):
    """Change current user's password (required on first sign-in when must_change_password=True)."""
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect.",
        )

    user.password_hash = hash_password(payload.new_password)
    user.must_change_password = False
    user.password_changed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(user)

    log_audit(
        db=db,
        actor_username=user.username,
        actor_role=user.role,
        action="PASSWORD_CHANGED",
        entity_type="user",
        entity_id=user.username,
        details={"cleared_must_change": True},
    )
    return _to_user_response(user)


@router.get("/demo-options")
def get_demo_options(db: Session = Depends(get_db)):
    """Optional development-only demo quick sign-in options (disabled by default)."""
    if not settings.is_demo_mode_active:
        return {"enabled": False, "accounts": []}
    available = []
    for item in DEMO_ACCOUNTS_METADATA:
        exists = db.query(User.id).filter(func.lower(User.username) == item["username"], User.is_active.is_(True)).first()
        if exists:
            available.append(item)
    return {"enabled": len(available) > 0, "accounts": available}


@router.post("/demo-login", response_model=LoginResponse)
def demo_login(payload: DemoLoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    """Optional development-only demo sign-in (never allowed for admin or outside development)."""
    if not settings.is_demo_mode_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo quick sign-in is disabled.",
        )

    uname = payload.username.strip().lower()
    if uname not in DEMO_USERNAMES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is not enabled for optional development demo sign-in.",
        )

    user = db.query(User).filter(func.lower(User.username) == uname, User.is_active.is_(True)).first()
    if not user or user.role == "admin" or user.must_change_password:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account unavailable for demo sign-in.")

    return _issue_session_response(db, user, request, response, audit_action="DEMO_LOGIN_SUCCESS")


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    revoke_session(request, db)
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"status": "logged_out"}


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_authenticated_session_user)):
    return _to_user_response(current_user)


@router.get("/users", response_model=list[UserResponse])
def list_users(
    _admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    users = db.query(User).order_by(User.id.asc()).all()
    return [_to_user_response(u) for u in users]


@router.post("/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def admin_create_user(
    payload: AdminCreateUserRequest,
    admin_user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    """Admin-only creation of user accounts with explicit role assignment."""
    if db.query(User).filter(func.lower(User.username) == payload.username).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username is already taken.")
    if db.query(User).filter(func.lower(User.email) == payload.email).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email address is already registered.")

    new_user = User(
        username=payload.username,
        email=payload.email,
        full_name=payload.full_name,
        role=payload.role,
        requested_role=None,
        password_hash=hash_password(payload.temporary_password),
        is_active=True,
        must_change_password=payload.must_change_password,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    log_audit(
        db=db,
        actor_username=admin_user.username,
        actor_role=admin_user.role,
        action="ADMIN_USER_CREATED",
        entity_type="user",
        entity_id=new_user.username,
        severity="WARNING" if new_user.role in ("admin", "campaign_approver") else "INFO",
        details={"role": new_user.role, "must_change_password": new_user.must_change_password},
    )
    return _to_user_response(new_user)


@router.patch("/users/{user_id}", response_model=UserResponse)
def update_user_role_or_status(
    user_id: int,
    payload: AdminUserUpdateRequest,
    admin_user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    """Admin-only role assignment/approval, account activation/deactivation, and lockout reset."""
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    if target.id == admin_user.id:
        if payload.role != "admin":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Administrators cannot remove their own admin role.")
        if payload.is_active is False:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Administrators cannot deactivate their own account.")

    old_role = target.role
    old_active = target.is_active
    target.role = payload.role
    if target.requested_role == payload.role:
        target.requested_role = None
    if payload.is_active is not None:
        target.is_active = payload.is_active
        if not payload.is_active:
            db.query(SessionToken).filter(SessionToken.user_id == target.id).update({SessionToken.revoked: True})
    if payload.unlock_account:
        target.failed_login_attempts = 0
        target.locked_until = None

    db.commit()
    db.refresh(target)

    log_audit(
        db=db,
        actor_username=admin_user.username,
        actor_role=admin_user.role,
        action="USER_ROLE_UPDATED",
        entity_type="user",
        entity_id=target.username,
        severity="WARNING" if old_role != target.role else "INFO",
        details={
            "old_role": old_role,
            "new_role": target.role,
            "old_active": old_active,
            "new_active": target.is_active,
            "unlocked": payload.unlock_account,
        },
    )
    return _to_user_response(target)


@router.post("/users/{user_id}/reset-access", response_model=UserResponse)
def admin_reset_user_access(
    user_id: int,
    payload: AdminResetAccessRequest,
    admin_user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    """Admin-only secure access reset: sets a new temporary password, revokes active sessions, and unlocks."""
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    target.password_hash = hash_password(payload.new_temporary_password)
    target.must_change_password = payload.must_change_password
    target.failed_login_attempts = 0
    target.locked_until = None
    db.query(SessionToken).filter(SessionToken.user_id == target.id).update({SessionToken.revoked: True})
    db.commit()
    db.refresh(target)

    log_audit(
        db=db,
        actor_username=admin_user.username,
        actor_role=admin_user.role,
        action="ADMIN_USER_ACCESS_RESET",
        entity_type="user",
        entity_id=target.username,
        severity="WARNING",
        details={"must_change_password": target.must_change_password, "sessions_revoked": True},
    )
    return _to_user_response(target)
