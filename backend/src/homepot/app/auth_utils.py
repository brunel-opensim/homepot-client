"""Authentication and authorization utilities for the HomePot system."""

from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import secrets
from typing import Any, Dict, NoReturn, Optional, cast

from dotenv import load_dotenv
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
import jwt
from jwt.exceptions import PyJWTError
from passlib.context import CryptContext
from pydantic import BaseModel
import requests
from sqlalchemy import select
from sqlalchemy.orm import Session

from homepot.app.schemas.schemas import UserDict
from homepot.database import get_db
from homepot.models import (
    Device,
    LifecycleState,
    Site,
    SiteMembership,
    Tenant,
    TenantMembership,
    User,
)

# Ensure environment variables are loaded
# load_dotenv()

BASE_DIR = Path(__file__).resolve().parents[3]
env_path = BASE_DIR / ".env.example"

load_dotenv(dotenv_path=env_path)

logger = logging.getLogger(__name__)

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

_SECRET_KEY = os.getenv("SECRET_KEY")
if not _SECRET_KEY:
    raise RuntimeError("SECRET_KEY environment variable is not set!")
SECRET_KEY: str = _SECRET_KEY
ALGORITHM = "HS256"
# Session lifetimes. Defaults keep the current behaviour (10 years, i.e. the
# session lasts until explicit sign-out); override in backend/.env.


def _env_positive_int(name: str, default: int) -> int:
    """Read a positive int from env; empty or invalid values fall back to default."""
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s=%r is not a whole number; using %s", name, raw, default)
        return default
    if value <= 0:
        logger.warning("%s=%r must be positive; using %s", name, raw, default)
        return default
    return value


ACCESS_TOKEN_EXPIRE_HOURS = _env_positive_int("ACCESS_TOKEN_EXPIRE_HOURS", 87600)
REFRESH_TOKEN_EXPIRE_DAYS = _env_positive_int("REFRESH_TOKEN_EXPIRE_DAYS", 3650)

COOKIE_NAME = "access_token"
REFRESH_COOKIE_NAME = "refresh_token"
API_KEY_HEADER_NAME = "X-API-Key"
DEVICE_ID_HEADER_NAME = "X-Device-ID"
BOOTSTRAP_KEY_HEADER_NAME = "X-Bootstrap-Key"

# Google SSO Configuration
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET")
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI")
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"  # nosec # noqa: S105
GOOGLE_TOKEN_TIMEOUT_SECONDS = _env_positive_int("GOOGLE_TOKEN_TIMEOUT_SECONDS", 10)

# Cookie and Frontend Settings
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
COOKIE_SAMESITE = os.getenv("COOKIE_SAMESITE", "lax")  # "lax", "strict", or "none"
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173")


def validate_google_config() -> bool:
    """Validate that Google SSO configuration is present and log status."""
    missing = []
    if not GOOGLE_CLIENT_ID:
        missing.append("GOOGLE_CLIENT_ID")
    if not GOOGLE_CLIENT_SECRET:
        missing.append("GOOGLE_CLIENT_SECRET")
    if not GOOGLE_REDIRECT_URI:
        missing.append("GOOGLE_REDIRECT_URI")

    if missing:
        logger.warning(
            "CRITICAL: Google SSO functionality will be disabled. "
            f"Missing environment variables: {', '.join(missing)}"
        )
        return False

    logger.info("Google SSO configuration validated successfully.")
    return True


# Validate on module load
validate_google_config()

# Use HTTPBearer instead of OAuth2PasswordBearer
security = HTTPBearer(auto_error=False)
api_key_header = APIKeyHeader(name=API_KEY_HEADER_NAME, auto_error=False)
device_id_header = APIKeyHeader(name=DEVICE_ID_HEADER_NAME, auto_error=False)


def hash_password(password: str) -> str:
    """Hash a plaintext password."""
    return cast(str, pwd_context.hash(password))


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a hashed password."""
    return cast(bool, pwd_context.verify(plain_password, hashed_password))


def create_access_token(
    data: dict[str, Any], expires_delta: Optional[timedelta] = None
) -> str:
    """Create a JWT access token with expiration."""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    to_encode.update({"exp": expire, "type": "access"})
    return cast(str, jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM))


def create_refresh_token(data: dict[str, Any]) -> str:
    """Create a JWT refresh token with long expiration."""
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    to_encode.update({"exp": expire, "type": "refresh"})
    return cast(str, jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM))


class TokenData(BaseModel):
    """Data contained in the JWT token."""

    email: Optional[str] = None
    role: Optional[str] = None


def verify_token(
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> TokenData:
    """Verify a JWT token and extract the token data."""
    token = credentials.credentials
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        email: Optional[str] = payload.get("sub")
        role: Optional[str] = payload.get("role")
        if email is None:
            raise HTTPException(status_code=401, detail="Invalid token: no email")
        return TokenData(email=email, role=role)
    except PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid token")


def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
) -> TokenData:
    """Get the current user from httpOnly cookie or Authorization header."""
    token: Optional[str] = None

    # First, try to get token from httpOnly cookie
    token = request.cookies.get(COOKIE_NAME)

    # Debug logging for cookie issues (debug level so it does not flood the
    # default INFO logs on every authenticated request).
    if not token:
        logger.debug(
            f"Auth Debug: No token in cookie '{COOKIE_NAME}'. "
            f"Cookies present: {list(request.cookies.keys())}"
        )
    else:
        logger.debug(f"Auth Debug: Token found in cookie '{COOKIE_NAME}'")

    # Fall back to Authorization header if no cookie
    if not token and credentials:
        token = credentials.credentials

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        email: str = payload.get("sub")  # type: ignore
        is_admin: bool = payload.get("is_admin", False)  # type: ignore
        return TokenData(email=email, role="Admin" if is_admin else "User")
    except PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token"
        )


def require_role(required_role: str) -> Any:
    """Dependency to require a specific user role.

    The role is read from the stored ``User`` row, NOT from the token claim.
    ``get_current_user`` projects the token's ``is_admin`` claim onto a binary
    Admin/User role, and that claim is inflated by design in development
    (``roles.py`` grants it to every role while ``HOMEPOT_DEV_UNIFIED_ACCESS``
    is on). Trusting it here would let any operator reach admin-only endpoints,
    including the one that assigns roles.

    The stored role is the authority: ``scripts/seed-users.sh`` and the
    role-assignment endpoint both keep ``User.role`` and ``User.is_admin`` in
    step deliberately. This mirrors ``require_user``, which already resolves the
    role from the database rather than the token.
    """

    def role_checker(
        user: TokenData = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> UserDict:
        db_user = cast(User, db.query(User).filter(User.email == user.email).first())
        if not db_user:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User not found",
            )

        stored_role = "Admin" if db_user.is_admin else cast(str, db_user.role)
        if stored_role != required_role:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires {required_role} role",
            )
        return {"email": cast(str, db_user.email), "role": stored_role}

    return role_checker


def _reject_unknown_device(device_id: str, api_key: Optional[str]) -> NoReturn:
    """Reject an unrecognised device ID, logging the context so auth failures are traceable."""
    logger.error(
        "Device auth rejected: device_id=%r not found in DB "
        "(key_provided=%s, key_length=%s)",
        device_id,
        "yes" if api_key else "no",
        len(api_key) if api_key else 0,
    )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid Device ID",
    )


def _reject_inactive_lifecycle(device: Device) -> NoReturn:
    """Reject a device whose lifecycle state forbids authentication.

    Suspended devices get **423 Locked**: suspension is reversible and the
    on-device agent must pause and retry, then resume reporting automatically
    once the device is resumed. Unpaired/retired devices get **403 Forbidden**:
    their credentials are revoked, which is terminal.
    """
    if device.lifecycle_state == LifecycleState.SUSPENDED.value:
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="Device is suspended; resume the device to restore access",
        )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=f"Device lifecycle state is '{device.lifecycle_state}'; "
        "only 'active' or 'pending' devices may authenticate",
    )


def authenticate_device_credentials(
    db: Session, device_id: str, api_key: str
) -> Device:
    """Authenticate a device using its device ID and plaintext API key.

    Accepts ``ACTIVE`` and ``PENDING`` lifecycle states.  Handler-level logic
    decides whether PENDING operations are allowed on a per-endpoint basis.
    """
    if not device_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Device-ID header",
        )

    result = db.execute(select(Device).where(Device.device_id == device_id))
    device = result.scalars().first()

    if not device:
        _reject_unknown_device(device_id, api_key)

    # Reject inactive lifecycle states (allow ACTIVE + PENDING). Suspended is
    # 423 (recoverable), unpaired/retired is 403 (terminal).
    allowed_states = {LifecycleState.ACTIVE.value, LifecycleState.PENDING.value}
    if device.lifecycle_state not in allowed_states:
        _reject_inactive_lifecycle(device)

    if not device.api_key_hash:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Device not configured for API Key authentication",
        )

    if not verify_password(api_key, device.api_key_hash):  # type: ignore[arg-type]
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API Key",
        )

    return device


async def authenticate_device_credentials_async(
    session: Any, device_id: str, api_key: str
) -> Device:
    """Async variant of :func:`authenticate_device_credentials`.

    Accepts an active async SQLAlchemy session so callers on the async request
    path (e.g. ``DevicePermissionsEndpoint``) can avoid the sync connection
    pool entirely.
    """
    if not device_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Device-ID header",
        )

    result = await session.execute(select(Device).where(Device.device_id == device_id))
    device = cast(Optional[Device], result.scalars().first())

    if not device:
        _reject_unknown_device(device_id, api_key)

    device = cast(Device, device)

    allowed_states = {LifecycleState.ACTIVE.value, LifecycleState.PENDING.value}
    if device.lifecycle_state not in allowed_states:
        _reject_inactive_lifecycle(device)

    if not device.api_key_hash:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Device has no API key configured",
        )

    if not verify_password(api_key, device.api_key_hash):  # type: ignore[arg-type]
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API Key",
        )

    return device


async def get_current_device(
    api_key: str = Depends(api_key_header),
    device_id: str = Depends(device_id_header),
    db: Session = Depends(get_db),
) -> Device:
    """Authenticate device using API Key and Device ID."""
    if not api_key or not device_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-API-Key or X-Device-ID header",
        )

    # Fetch device by ID
    result = db.execute(select(Device).where(Device.device_id == device_id))
    device = result.scalars().first()

    if not device:
        _reject_unknown_device(device_id, api_key)

    # Reject inactive lifecycle states (allow ACTIVE + PENDING). Suspended is
    # 423 (recoverable), unpaired/retired is 403 (terminal).
    allowed_states = {LifecycleState.ACTIVE.value, LifecycleState.PENDING.value}
    if device.lifecycle_state not in allowed_states:
        _reject_inactive_lifecycle(device)

    if not device.api_key_hash:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Device not configured for API Key authentication",
        )

    # Verify API Key
    if not verify_password(api_key, device.api_key_hash):  # type: ignore
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API Key",
        )

    return device


def is_dev_bootstrap_key(bootstrap_key: str) -> bool:
    """Return True if the key is the well-known dev key.

    The dev key is only honoured outside the production environment, so it
    can never be used to enrol a device against a real deployment.
    """
    from homepot.config import get_settings

    settings = get_settings()
    if settings.environment == "production" or not settings.dev_bootstrap_key:
        return False
    return secrets.compare_digest(bootstrap_key, settings.dev_bootstrap_key)


def verify_bootstrap_key(
    bootstrap_key: str,
    site: "Site",
    pwd_context: CryptContext = pwd_context,
    allow_dev_key: bool = False,
) -> bool:
    """Verify a plaintext bootstrap key against the site's stored hash.

    When ``allow_dev_key`` is set, the well-known dev key is also accepted
    (outside production) for simulated/emulator enrolment.
    """
    if site.bootstrap_key_hash and pwd_context.verify(
        bootstrap_key, site.bootstrap_key_hash  # type: ignore[arg-type]
    ):
        return True
    return bool(allow_dev_key and is_dev_bootstrap_key(bootstrap_key))


def exchange_google_code(code: str) -> dict:
    """Exchange authorization code for tokens."""
    if not validate_google_config():
        raise HTTPException(status_code=503, detail="Google SSO not configured")

    token_data = {
        "client_id": GOOGLE_CLIENT_ID,
        "client_secret": GOOGLE_CLIENT_SECRET,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": GOOGLE_REDIRECT_URI,
    }

    try:
        token_response = requests.post(
            GOOGLE_TOKEN_URL, data=token_data, timeout=GOOGLE_TOKEN_TIMEOUT_SECONDS
        )
        if token_response.status_code != 200:
            logger.error(f"Google Token Exchange Failed: {token_response.text}")
            raise HTTPException(status_code=400, detail="Token exchange failed")
        return cast(dict, token_response.json())
    except requests.RequestException as e:
        logger.error(f"Request to Google failed: {str(e)}")
        raise HTTPException(status_code=503, detail="Service unavailable (Google)")


def verify_google_token(id_token_str: str) -> dict:
    """Verify Google ID token and return user info."""
    if not GOOGLE_CLIENT_ID:
        raise HTTPException(status_code=503, detail="Google Client ID not configured")

    try:
        idinfo = id_token.verify_oauth2_token(
            id_token_str, google_requests.Request(), GOOGLE_CLIENT_ID
        )
        return cast(dict, idinfo)
    except Exception as e:
        logger.error(f"Google Verification Failed: {str(e)}")
        raise HTTPException(status_code=401, detail="Invalid Google token")


def get_or_create_google_user(db: Session, idinfo: dict) -> User:
    """Find or create a user based on Google idinfo."""
    user_email = idinfo["email"]
    user = db.query(User).filter(User.email == user_email).first()

    if not user:
        # Assign to default tenant
        default_tenant = db.query(Tenant).filter(Tenant.slug == "default").first()

        # Create new user
        user = User(
            email=user_email,
            username=idinfo.get("name", user_email.split("@")[0]),
            full_name=idinfo.get("name"),
            hashed_password=hash_password(os.urandom(24).hex()),
            is_admin=False,
            role="Client",
            tenant_id=default_tenant.id if default_tenant else None,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        logger.info(f"New user created via Google SSO: {user_email}")

    return cast(User, user)


# ---- Tenant & Site Authorization Guards ----


def require_tenant_role(required_role: str) -> Any:
    """Dependency to require a specific role within a user's primary tenant."""

    def role_checker(
        user_token: TokenData = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> Dict[str, Any]:
        db_user = cast(
            User, db.query(User).filter(User.email == user_token.email).first()
        )
        if not db_user:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User not found",
            )

        if db_user.is_admin:
            return {
                "email": cast(str, db_user.email),
                "role": "Admin",
                "user_id": cast(int, db_user.id),
            }

        if not db_user.tenant_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User is not associated with any tenant",
            )

        membership = cast(
            TenantMembership,
            db.query(TenantMembership)
            .filter(
                TenantMembership.user_id == db_user.id,
                TenantMembership.tenant_id == db_user.tenant_id,
                TenantMembership.role == required_role,
            )
            .first(),
        )
        if not membership:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires {required_role} role in tenant",
            )

        return {
            "email": cast(str, db_user.email),
            "role": cast(str, membership.role),
            "user_id": cast(int, db_user.id),
        }

    return role_checker


def require_site_access(site_id: int, minimum_role: str = "viewer") -> Any:
    """Dependency to verify a user has at least the minimum role on a site.

    Admins bypass this check. Role hierarchy: admin > manager > installer > viewer.
    """
    _ROLE_HIERARCHY: dict[str, int] = {
        "admin": 4,
        "manager": 3,
        "operator": 3,  # legacy alias for manager (site tier)
        "installer": 2,
        "viewer": 1,
    }

    def access_checker(
        user_token: TokenData = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> Dict[str, Any]:
        db_user = cast(
            User, db.query(User).filter(User.email == user_token.email).first()
        )
        if not db_user:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User not found",
            )

        if db_user.is_admin:
            return {
                "email": cast(str, db_user.email),
                "role": "Admin",
                "user_id": cast(int, db_user.id),
            }

        site = cast(Site, db.query(Site).filter(Site.id == site_id).first())
        if not site:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Site not found",
            )

        min_level = _ROLE_HIERARCHY.get(minimum_role, 1)

        if db_user.tenant_id and site.tenant_id == db_user.tenant_id:
            tenant_membership = cast(
                TenantMembership,
                db.query(TenantMembership)
                .filter(
                    TenantMembership.user_id == db_user.id,
                    TenantMembership.tenant_id == db_user.tenant_id,
                )
                .first(),
            )
            if tenant_membership:
                tenant_level = _ROLE_HIERARCHY.get(cast(str, tenant_membership.role), 0)
                if tenant_level >= min_level:
                    return {
                        "email": cast(str, db_user.email),
                        "role": cast(str, tenant_membership.role),
                        "user_id": cast(int, db_user.id),
                    }

        membership = cast(
            SiteMembership,
            db.query(SiteMembership)
            .filter(
                SiteMembership.user_id == db_user.id,
                SiteMembership.site_id == site_id,
            )
            .first(),
        )
        if not membership:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User does not have access to this site",
            )

        user_level = _ROLE_HIERARCHY.get(cast(str, membership.role), 0)
        if user_level < min_level:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires at least '{minimum_role}' role on this site",
            )

        return {
            "email": cast(str, db_user.email),
            "role": cast(str, membership.role),
            "user_id": cast(int, db_user.id),
        }

    return access_checker


def get_current_user_id(
    user_token: TokenData = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> int:
    """Get the database user ID from the current authenticated user."""
    db_user = cast(User, db.query(User).filter(User.email == user_token.email).first())
    if not db_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    return cast(int, db_user.id)


# ---- Async-compatible Authorization Helpers ----

_ROLE_HIERARCHY: dict[str, int] = {
    "admin": 4,
    "manager": 3,
    "operator": 3,  # legacy alias for manager (site tier)
    "installer": 2,
    "viewer": 1,
}


def require_user() -> Any:
    """Dependency that returns the authenticated user dict.

    Like get_current_user but returns a UserDict with email, role, and user_id.
    """

    def user_checker(
        user_token: TokenData = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> UserDict:
        db_user = cast(
            User, db.query(User).filter(User.email == user_token.email).first()
        )
        if not db_user:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User not found",
            )
        if getattr(db_user, "is_guest", False):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Guest reviewers cannot access this endpoint",
            )
        return {
            "email": cast(str, db_user.email),
            "role": "Admin" if db_user.is_admin else cast(str, db_user.role),
            "user_id": cast(int, db_user.id),
            "is_guest": False,
        }

    return user_checker


def require_guest_or_above() -> Any:
    """Dependency that allows regular users and guest reviewers.

    Guest reviewers have read-only access to data-sharing endpoints (KPI
    export). They are rejected by ``require_user`` so they cannot reach
    device-management endpoints.
    """

    def checker(
        request: Request,
        credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
        db: Session = Depends(get_db),
    ) -> Optional[UserDict]:
        token: Optional[str] = request.cookies.get(COOKIE_NAME)
        if not token and credentials:
            token = credentials.credentials

        if not token:
            # Anonymous access via share_token (validated by the endpoint).
            return None

        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        except PyJWTError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired token",
            )

        email: str = payload.get("sub")  # type: ignore
        db_user = cast(User, db.query(User).filter(User.email == email).first())
        if not db_user:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User not found",
            )
        return {
            "email": cast(str, db_user.email),
            "role": "Admin" if db_user.is_admin else cast(str, db_user.role),
            "user_id": cast(int, db_user.id),
            "is_guest": bool(db_user.is_guest),
        }

    return checker


def verify_site_access_for_user(
    db_user: User,
    site_str_id: str,
    db: Session,
    minimum_role: str = "viewer",
    *,
    unified_fleet_access: bool = False,
) -> dict:
    """Verify a user has at least the minimum role on a site (string ID).

    Admins bypass this check.  Raises HTTPException on failure.
    Returns the resolved Site object on success.

    Callers that pass ``unified_fleet_access=True`` additionally allow an
    unconfigured operator (a non-admin with no membership anywhere) through, so
    technicians can inspect and test devices across the fleet. Callers leave it
    False to keep the strict per-site check -- the AI action approval and
    execution routes rely on that, since those endpoints record reviewed
    decisions and must not admit a technician from outside the site.
    """
    from homepot.models import Site, SiteMembership, TenantMembership

    if has_unified_fleet_access(db_user, db, unified_fleet_access=unified_fleet_access):
        return {
            "role": "Technician" if not db_user.is_admin else "Admin",
            "user_id": cast(int, db_user.id),
        }

    site = db.query(Site).filter(Site.site_id == site_str_id).first()
    if not site:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Site not found",
        )

    min_level = _ROLE_HIERARCHY.get(minimum_role, 1)

    if db_user.tenant_id and site.tenant_id == db_user.tenant_id:
        tm = cast(
            TenantMembership,
            db.query(TenantMembership)
            .filter(
                TenantMembership.user_id == db_user.id,
                TenantMembership.tenant_id == db_user.tenant_id,
            )
            .first(),
        )
        if tm:
            tm_level = _ROLE_HIERARCHY.get(cast(str, tm.role), 0)
            if tm_level >= min_level:
                return {
                    "role": cast(str, tm.role),
                    "user_id": cast(int, db_user.id),
                }

    sm = cast(
        SiteMembership,
        db.query(SiteMembership)
        .filter(
            SiteMembership.user_id == db_user.id,
            SiteMembership.site_id == site.id,
        )
        .first(),
    )
    if not sm:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User does not have access to this site",
        )

    user_level = _ROLE_HIERARCHY.get(cast(str, sm.role), 0)
    if user_level < min_level:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Requires at least '{minimum_role}' role on this site",
        )

    return {"role": cast(str, sm.role), "user_id": cast(int, db_user.id)}


def user_has_any_site_grant(db_user: User, db: Session) -> bool:
    """Return True if the user holds any tenant- or site-level membership.

    Used to distinguish "this user has been granted access somewhere" from
    "this user has been granted nothing at all". A user with no grants would
    otherwise see an empty dashboard with no way to self-serve, which is not a
    meaningful access-control decision -- it is an unconfigured account.
    """
    if db_user.is_admin:
        return True

    from homepot.models import SiteMembership, TenantMembership

    tenant_grant = (
        db.query(TenantMembership.id)
        .filter(TenantMembership.user_id == db_user.id)
        .first()
    )
    if tenant_grant:
        return True

    site_grant = (
        db.query(SiteMembership.id).filter(SiteMembership.user_id == db_user.id).first()
    )
    return site_grant is not None


def is_unconfigured_operator(db_user: User, db: Session) -> bool:
    """Whether the user is a non-admin holding no membership whatsoever.

    These are the demo technicians: provisioned with ``role=Technician`` and no
    tenant or site membership, because creating a site does not grant the
    creator access to it. Strict scoping would hide every site and reject every
    device action, leaving them unable to see or test the fleet.
    """
    return not db_user.is_admin and not user_has_any_site_grant(db_user, db)


def has_unified_fleet_access(
    db_user: User,
    db: Session,
    *,
    unified_fleet_access: bool = False,
) -> bool:
    """Whether the user has unrestricted access to the whole fleet.

    True for admins always (as before). Additionally, when the caller opts in
    with ``unified_fleet_access=True``, true for an unconfigured operator (see
    :func:`is_unconfigured_operator`).

    The opt-in is deliberate: the relaxation is only wanted for the surface
    technicians use to inspect and test devices. Endpoints that append to an
    audit trail of reviewed decisions -- notably the AI action approval and
    execution routes -- must NOT opt in, so that a technician outside a site
    remains forbidden from approving or executing AI-proposed actions there.

    This is deliberately NOT achieved by making the operators admins: the stored
    ``is_admin`` flag stays False (see ``scripts/seed-users.sh``), and no
    admin-only endpoint becomes reachable through this path. Proper role-based
    access (guest/reviewer tiers included) supersedes this later; because the
    policy is centralised here, reverting a call site is a one-line change.
    """
    if db_user.is_admin:
        return True
    return unified_fleet_access and is_unconfigured_operator(db_user, db)


def get_readable_site_ids(
    db_user: User,
    db: Session,
    minimum_role: str = "viewer",
) -> Optional[set[int]]:
    """Site IDs the user may READ, for list/detail views.

    Returns ``None`` to mean "unrestricted -- no WHERE clause".

    Read listing opts into the relaxed fleet visibility so unconfigured
    operators can see the fleet to test it (see
    :func:`has_unified_fleet_access`).
    """
    if has_unified_fleet_access(db_user, db, unified_fleet_access=True):
        return None
    return get_accessible_site_ids(db_user, db, minimum_role=minimum_role)


def get_accessible_site_ids(
    db_user: User,
    db: Session,
    minimum_role: str = "viewer",
) -> Optional[set[int]]:
    """Get the set of site database IDs (integer IDs) that the user has access to.

    If the user is an admin, returns None (all sites accessible).

    This is the authoritative check for *acting* on a site; read-only views may
    be intentionally looser -- see :func:`get_readable_site_ids`.
    """
    if db_user.is_admin:
        return None

    from homepot.models import Site, SiteMembership, TenantMembership

    min_level = _ROLE_HIERARCHY.get(minimum_role, 1)
    allowed_roles = [role for role, val in _ROLE_HIERARCHY.items() if val >= min_level]

    accessible_site_ids: set[int] = set()

    # 1. Check tenant-level access
    if db_user.tenant_id:
        tm_role = (
            db.query(TenantMembership.role)
            .filter(
                TenantMembership.user_id == db_user.id,
                TenantMembership.tenant_id == db_user.tenant_id,
                TenantMembership.role.in_(allowed_roles),
            )
            .scalar()
        )
        if tm_role:
            tenant_site_ids = (
                db.query(Site.id).filter(Site.tenant_id == db_user.tenant_id).all()
            )
            accessible_site_ids.update(row[0] for row in tenant_site_ids)

    # 2. Check site-level access
    site_memberships = (
        db.query(SiteMembership.site_id)
        .filter(
            SiteMembership.user_id == db_user.id,
            SiteMembership.role.in_(allowed_roles),
        )
        .all()
    )
    accessible_site_ids.update(row[0] for row in site_memberships)

    return accessible_site_ids


def verify_device_belongs_to_user(
    db_user: User,
    device: Device,
    db: Session,
    minimum_role: str = "viewer",
    *,
    unified_fleet_access: bool = False,
) -> None:
    """Verify that a device's site is accessible by the user."""
    site = cast("Site", db.query(Site).filter(Site.id == device.site_id).first())
    if not site:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device site not found",
        )
    verify_site_access_for_user(
        db_user,
        cast(str, site.site_id),
        db,
        minimum_role,
        unified_fleet_access=unified_fleet_access,
    )
