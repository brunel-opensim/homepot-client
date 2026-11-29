"""API endpoints for managing user in the HomePot system."""

from datetime import datetime, timezone
import logging
from typing import Dict, Generator, Literal, Optional, cast
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
import jwt
from sqlalchemy.orm import Session

from homepot.app.auth_utils import (
    ACCESS_TOKEN_EXPIRE_HOURS,
    ALGORITHM,
    COOKIE_NAME,
    COOKIE_SAMESITE,
    COOKIE_SECURE,
    FRONTEND_URL,
    GOOGLE_AUTH_URL,
    GOOGLE_CLIENT_ID,
    GOOGLE_REDIRECT_URI,
    REFRESH_COOKIE_NAME,
    REFRESH_TOKEN_EXPIRE_DAYS,
    SECRET_KEY,
    TokenData,
    create_access_token,
    create_refresh_token,
    exchange_google_code,
    get_current_user,
    get_or_create_google_user,
    hash_password,
    require_role,
    verify_google_token,
    verify_password,
)
from homepot.app.models import UserRegisterModel as models
from homepot.app.roles import (
    LEGACY_ROLE_ALIASES,
    TECHNICIAN,
    VIEWER,
    is_privileged,
    normalize_role,
)
from homepot.app.schemas import schemas
from homepot.app.utils.limiter import limiter
from homepot.database import SessionLocal
from homepot.models import Tenant

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

router = APIRouter()


def get_db() -> Generator[Session, None, None]:
    """Database Dependency."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def response(success: bool, message: str, data: Optional[dict] = None) -> dict:
    """Unified Response Formatter."""
    return {"success": success, "message": message, "data": data or {}}


@router.post("/signup", response_model=dict, status_code=status.HTTP_201_CREATED)
@limiter.limit("5/minute")
def signup(
    request: Request,
    user: schemas.UserCreate,
    db: Session = Depends(get_db),
    admin: Dict = Depends(require_role("Admin")),
) -> dict:
    """User Registration and Authentication Endpoints."""
    try:
        db_user = db.query(models.User).filter(models.User.email == user.email).first()
        if db_user:
            logger.warning(f"Signup failed: Email {user.email} already registered")
            raise HTTPException(status_code=400, detail="Email already registered")

        # Handle username (generate from email if missing)
        final_username = user.username
        if not final_username:
            final_username = user.email.split("@")[0]

        db_username = (
            db.query(models.User).filter(models.User.username == final_username).first()
        )
        if db_username:
            logger.warning(f"Signup failed: Username {final_username} already taken")
            raise HTTPException(status_code=400, detail="Username already taken")

        # Admin-only account creation. The caller-supplied role is honoured
        # (admins may create Technicians or Viewers) but it can never mint an
        # Admin: promotion to Admin goes through the dedicated assign_role
        # endpoint. This closes the open-signup gap flagged in
        # rbac-hardening-plan.md §5.3.
        user_role = normalize_role(user.role or "Technician")
        if user_role not in (TECHNICIAN, VIEWER):
            raise HTTPException(
                status_code=400,
                detail="Invalid role. Allowed roles: Technician, Viewer",
            )
        admin_flag = False  # signup never creates an admin

        # Assign to default tenant
        default_tenant = db.query(Tenant).filter(Tenant.slug == "default").first()

        new_user = models.User(
            email=user.email,
            username=final_username,
            full_name=user.full_name,
            hashed_password=hash_password(user.password),
            role=user_role,
            is_admin=admin_flag,
            tenant_id=default_tenant.id if default_tenant else None,
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )

        db.add(new_user)
        db.commit()
        db.refresh(new_user)

        logger.info(f"New user created: {new_user.email}")

        return response(
            success=True,
            message="User registered successfully",
            data={"access_token": create_access_token({"sub": new_user.email})},
        )
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Signup error for {user.email}: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.post("/login", response_model=dict, status_code=status.HTTP_200_OK)
@limiter.limit("5/minute")
def login(
    request: Request,
    user: schemas.UserLogin,
    api_response: Response,
    db: Session = Depends(get_db),
) -> dict:
    """User Login Endpoint."""
    try:
        db_user = db.query(models.User).filter(models.User.email == user.email).first()
        if not db_user:
            logger.warning(f"Login failed: User {user.email} not found")
            raise HTTPException(status_code=401, detail="Invalid email")

        hashed_pw: str = db_user.hashed_password  # type: ignore
        if not verify_password(user.password, hashed_pw):
            logger.warning(f"Login failed for {user.email}")
            raise HTTPException(status_code=401, detail="Invalid credentials")

        db_user.last_login = datetime.now(timezone.utc).replace(tzinfo=None)  # type: ignore
        db.commit()

        logger.info(f"User logged in: {db_user.email}")

        # Create JWT tokens
        # is_privileged() honours HOMEPOT_DEV_UNIFIED_ACCESS, so during
        # development every operator receives an admin-equivalent token
        # regardless of the stored flag. With unified access off this
        # falls back to the real role.
        token_data = {"sub": db_user.email, "is_admin": is_privileged(db_user.role)}
        access_token = create_access_token(token_data)
        refresh_token = create_refresh_token(token_data)

        # Set httpOnly cookies
        api_response.set_cookie(
            key=COOKIE_NAME,
            value=access_token,
            httponly=True,
            secure=COOKIE_SECURE,
            samesite=cast(Literal["lax", "strict", "none"], COOKIE_SAMESITE),
            max_age=ACCESS_TOKEN_EXPIRE_HOURS * 60 * 60,
            path="/",
        )
        api_response.set_cookie(
            key=REFRESH_COOKIE_NAME,
            value=refresh_token,
            httponly=True,
            secure=COOKIE_SECURE,
            samesite=cast(Literal["lax", "strict", "none"], COOKIE_SAMESITE),
            max_age=REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
            path="/",
        )

        return response(
            success=True,
            message="Login successful",
            data={
                "access_token": access_token,
                "refresh_token": refresh_token,
                "username": db_user.username,
                "is_admin": db_user.is_admin,
                "full_name": db_user.full_name,
                "role": db_user.role,
                "tenant_id": db_user.tenant_id,
            },
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Login error for {user.email}: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.put("/users/{email}/role", response_model=dict, status_code=status.HTTP_200_OK)
def assign_role(
    email: str,
    new_role: str,
    db: Session = Depends(get_db),
    admin: Dict = Depends(require_role("Admin")),
) -> dict:
    """Assign Role - Admin Only."""
    try:
        user = db.query(models.User).filter(models.User.email == email).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")

        if new_role.strip().lower() not in LEGACY_ROLE_ALIASES:
            raise HTTPException(
                status_code=400,
                detail="Invalid role. Allowed roles: Admin, Technician, Viewer",
            )
        canonical_role = normalize_role(new_role)
        # Write BOTH the role string and the derived admin flag. Previously only
        # is_admin was written, so user.role kept its stale value and any reader
        # of the role column disagreed with the privilege decision.
        user.role = canonical_role  # type: ignore
        user.is_admin = is_privileged(canonical_role)  # type: ignore

        user.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)  # type: ignore
        db.commit()

        logger.info(f"Role updated for user {email}: {new_role}")

        return response(
            success=True,
            message=f"User role updated to {new_role}",
            data={"email": email, "is_admin": user.is_admin},
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Role assignment error for {email}: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.delete("/users/{email}", response_model=dict)
def delete_user(
    email: str,
    db: Session = Depends(get_db),
    admin: Dict = Depends(require_role("Admin")),
) -> dict:
    """Delete a user by email."""
    try:
        user = db.query(models.User).filter(models.User.email == email).first()
        if not user:
            logger.warning(f"Delete failed - user not found: {email}")
            raise HTTPException(status_code=401, detail="Invalid email")

        db.delete(user)
        db.commit()

        logger.info(f"User deleted successfully: {email}")

        return response(
            success=True, message="User deleted successfully.", data={"email": email}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Internal server error while deleting user {email}: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.post("/logout", response_model=dict, status_code=status.HTTP_200_OK)
def logout(logout_response: Response) -> dict:
    """Logout user by clearing the httpOnly cookie."""
    logout_response.delete_cookie(
        key=COOKIE_NAME,
        path="/",
        secure=COOKIE_SECURE,
        samesite=cast(Literal["lax", "strict", "none"], COOKIE_SAMESITE),
    )
    logout_response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path="/",
        secure=COOKIE_SECURE,
        samesite=cast(Literal["lax", "strict", "none"], COOKIE_SAMESITE),
    )
    return response(
        success=True,
        message="Logged out successfully",
    )


@router.post("/refresh", response_model=dict)
def refresh_token(request: Request, api_response: Response) -> dict:
    """Refresh the access token using a refresh token from cookies."""
    token = request.cookies.get(REFRESH_COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Refresh token missing")

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("type") != "refresh":
            raise HTTPException(status_code=401, detail="Invalid token type")

        email = payload.get("sub")
        is_admin = payload.get("is_admin", False)

        if not email:
            raise HTTPException(status_code=401, detail="Invalid token payload")

        # Generate new access token
        new_access_token = create_access_token({"sub": email, "is_admin": is_admin})

        # Update the access token cookie
        api_response.set_cookie(
            key=COOKIE_NAME,
            value=new_access_token,
            httponly=True,
            secure=COOKIE_SECURE,
            samesite=cast(Literal["lax", "strict", "none"], COOKIE_SAMESITE),
            max_age=ACCESS_TOKEN_EXPIRE_HOURS * 60 * 60,
            path="/",
        )

        return response(
            success=True,
            message="Token refreshed successfully",
            data={"access_token": new_access_token},
        )
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")


@router.get("/me", response_model=dict, status_code=status.HTTP_200_OK)
def get_me(
    current_user: TokenData = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Get current user info from httpOnly cookie."""
    try:
        db_user = (
            db.query(models.User)
            .filter(models.User.email == current_user.email)
            .first()
        )
        if not db_user:
            raise HTTPException(status_code=404, detail="User not found")

        return response(
            success=True,
            message="User info retrieved",
            data={
                "username": db_user.username,
                "email": db_user.email,
                "is_admin": db_user.is_admin,
                "full_name": db_user.full_name,
                "role": db_user.role,
                "tenant_id": db_user.tenant_id,
            },
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get user error: {str(e)}")
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.get("/login")
@limiter.limit("10/minute")
def google_login(request: Request) -> dict:
    """Return the URL for Google sign-in."""
    from homepot.app.auth_utils import validate_google_config

    if not validate_google_config():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google SSO is not configured or unavailable",
        )

    params = {
        "client_id": GOOGLE_CLIENT_ID,
        "redirect_uri": GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": "openid email profile",
        "access_type": "offline",
        "prompt": "consent",
    }
    return {"auth_url": f"{GOOGLE_AUTH_URL}?{urlencode(params)}"}


@router.get("/callback")
@limiter.limit("10/minute")
def google_callback(
    request: Request, code: str, db: Session = Depends(get_db)
) -> RedirectResponse:
    """Backend-only callback: exchanges code, sets cookie and redirects to frontend."""
    # 1. Exchange code for Google tokens
    tokens = exchange_google_code(code)
    id_token_str = tokens.get("id_token")
    if not isinstance(id_token_str, str):
        logger.error(f"Invalid or missing id_token in Google response: {tokens}")
        raise HTTPException(
            status_code=400, detail="Invalid token response from Google"
        )

    # 2. Verify Google User
    idinfo = verify_google_token(id_token_str)

    # 3. Find/Create User in DB
    db_user = get_or_create_google_user(db, idinfo)

    # 4. Generate App JWTs
    token_payload = {"sub": db_user.email, "is_admin": db_user.is_admin}
    access_token = create_access_token(token_payload)
    refresh_token = create_refresh_token(token_payload)

    # 5. Set Cookies and Redirect to Frontend
    response_redirect = RedirectResponse(url=f"{FRONTEND_URL}/dashboard")
    response_redirect.set_cookie(
        key=COOKIE_NAME,
        value=access_token,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite=cast(Literal["lax", "strict", "none"], COOKIE_SAMESITE),
        max_age=ACCESS_TOKEN_EXPIRE_HOURS * 60 * 60,
        path="/",
    )
    response_redirect.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite=cast(Literal["lax", "strict", "none"], COOKIE_SAMESITE),
        max_age=REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
        path="/",
    )

    logger.info(f"SSO Login successful for {db_user.email}, redirecting to dashboard.")
    return response_redirect
