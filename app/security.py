"""Authentication, session management, brute-force protection, RBAC authorization, and audit logging."""

from collections import defaultdict, deque
import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import AuditLog, SessionToken, User


PBKDF2_ITERATIONS = 120_000
SESSION_COOKIE_NAME = "promosync_session"

# In-memory sliding window tracker for per-IP failed login attempts
_IP_FAILURE_TIMESTAMPS: dict[str, deque[float]] = defaultdict(deque)


def clear_ip_rate_limits() -> None:
    """Clear in-memory IP brute-force counters (used in tests)."""
    _IP_FAILURE_TIMESTAMPS.clear()


def _client_ip(request: Request | None) -> str:
    if request and request.client and request.client.host:
        return str(request.client.host)
    return "unknown"


def check_ip_rate_limit(request: Request) -> None:
    """Reject login attempts from an IP exceeding failed attempts in the configured window."""
    ip = _client_ip(request)
    now = time.monotonic()
    cutoff = now - settings.ip_login_window_seconds
    q = _IP_FAILURE_TIMESTAMPS[ip]
    while q and q[0] < cutoff:
        q.popleft()
    if len(q) >= settings.ip_login_max_attempts:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts from this address. Please wait before trying again.",
        )


def record_ip_failure(request: Request) -> None:
    ip = _client_ip(request)
    _IP_FAILURE_TIMESTAMPS[ip].append(time.monotonic())


def clear_ip_failures(request: Request) -> None:
    ip = _client_ip(request)
    _IP_FAILURE_TIMESTAMPS.pop(ip, None)


def hash_password(password: str) -> str:
    """Hash a plaintext password using PBKDF2-HMAC-SHA256 with a random salt."""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time verification of a password against a stored PBKDF2 hash."""
    try:
        scheme, iter_str, salt_hex, hash_hex = stored_hash.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def hash_token(raw_token: str) -> str:
    """Hash a raw bearer/session token with SHA-256 before DB lookup."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def check_account_lockout(user: User, db: Session) -> None:
    """Check whether a user account is currently locked due to repeated failed attempts."""
    if user.locked_until is not None:
        locked_until = _ensure_aware(user.locked_until)
        if locked_until > datetime.now(timezone.utc):
            remaining_mins = max(1, int((locked_until - datetime.now(timezone.utc)).total_seconds() // 60) + 1)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Account temporarily locked after repeated failed login attempts. Try again in ~{remaining_mins} minute(s) or contact an admin.",
            )
        # Lock expired — reset counter
        user.locked_until = None
        user.failed_login_attempts = 0
        db.commit()


def record_failed_login(db: Session, user: User | None, identifier: str, request: Request) -> None:
    """Increment per-IP and per-account brute-force counters without logging passwords."""
    record_ip_failure(request)
    ip = _client_ip(request)
    if user is not None:
        user.failed_login_attempts = int(user.failed_login_attempts or 0) + 1
        if user.failed_login_attempts >= settings.max_failed_login_attempts:
            user.locked_until = datetime.now(timezone.utc) + timedelta(minutes=settings.login_lockout_minutes)
            db.commit()
            log_audit(
                db=db,
                actor_username=user.username,
                actor_role=user.role,
                action="LOGIN_ACCOUNT_LOCKED",
                entity_type="auth",
                entity_id=user.username,
                severity="SECURITY_BLOCK",
                details={"ip": ip, "failed_attempts": user.failed_login_attempts},
            )
            return
        db.commit()

    log_audit(
        db=db,
        actor_username=identifier,
        actor_role=user.role if user else "anonymous",
        action="LOGIN_FAILED",
        entity_type="auth",
        entity_id=identifier,
        severity="WARNING",
        details={"ip": ip},
    )


def reset_failed_logins(db: Session, user: User, request: Request) -> None:
    clear_ip_failures(request)
    if user.failed_login_attempts or user.locked_until is not None:
        user.failed_login_attempts = 0
        user.locked_until = None
        db.commit()


def create_user_session(db: Session, user: User, ip_address: str | None = None) -> tuple[str, datetime]:
    """Create a persistent session token for the authenticated user."""
    raw_token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=settings.session_ttl_hours)
    session_row = SessionToken(
        user_id=user.id,
        token_hash=hash_token(raw_token),
        expires_at=expires_at,
        revoked=False,
        ip_address=ip_address,
    )
    db.add(session_row)
    db.commit()
    return raw_token, expires_at


def _extract_raw_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token:
        return cookie_token.strip()
    return None


def get_authenticated_session_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Resolve and validate session user (allows users who still need to change initial password)."""
    raw_token = _extract_raw_token(request)
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in.",
        )

    token_digest = hash_token(raw_token)
    session_row = (
        db.query(SessionToken)
        .filter(SessionToken.token_hash == token_digest, SessionToken.revoked.is_(False))
        .first()
    )
    if not session_row:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked session token.",
        )

    if _ensure_aware(session_row.expires_at) <= datetime.now(timezone.utc):
        session_row.revoked = True
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired. Please sign in again.",
        )

    user = db.query(User).filter(User.id == session_row.user_id, User.is_active.is_(True)).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account inactive or missing.",
        )
    return user


def get_current_user(user: User = Depends(get_authenticated_session_user)) -> User:
    """Resolve verified user and block protected resources until initial/temporary password is changed."""
    if user.must_change_password:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password change required before accessing platform resources.",
        )
    return user


def require_roles(*allowed_roles: str) -> Callable:
    """Server-side RBAC dependency enforcing user role membership."""

    def _checker(request: Request, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
        if current_user.role not in allowed_roles:
            log_audit(
                db=db,
                actor_username=current_user.username,
                actor_role=current_user.role,
                action="RBAC_ACCESS_DENIED",
                entity_type="endpoint",
                entity_id=str(request.url.path),
                severity="SECURITY_BLOCK",
                details={"required_roles": list(allowed_roles), "method": request.method},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Forbidden: role '{current_user.role}' lacks permission. Required: {', '.join(allowed_roles)}.",
            )
        return current_user

    return _checker


def revoke_session(request: Request, db: Session) -> bool:
    """Revoke the current session token if present."""
    raw_token = _extract_raw_token(request)
    if not raw_token:
        return False
    token_digest = hash_token(raw_token)
    session_row = db.query(SessionToken).filter(SessionToken.token_hash == token_digest).first()
    if session_row and not session_row.revoked:
        session_row.revoked = True
        db.commit()
        return True
    return False


def log_audit(
    db: Session,
    actor_username: str,
    actor_role: str,
    action: str,
    entity_type: str,
    entity_id: str | int,
    severity: str = "INFO",
    details: dict | None = None,
    commit: bool = True,
) -> AuditLog:
    """Write a structured audit log entry using parameterized ORM persistence."""
    entry = AuditLog(
        actor_username=actor_username,
        actor_role=actor_role,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        severity=severity,
        details_json=json.dumps(details or {}, default=str),
    )
    db.add(entry)
    if commit:
        db.commit()
    return entry
