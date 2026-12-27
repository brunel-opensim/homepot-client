"""API endpoint for managing site bootstrap keys.

Bootstrap keys are stored as a bcrypt hash (for enrolment verification) plus
an encrypted-at-rest plaintext copy (``Site.bootstrap_key_enc``) so operators
can re-display the key from the UI and reuse it to enrol more devices.
"""

import logging
import secrets
from typing import Any, Dict, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from homepot.app.auth_utils import (
    UserDict,
    require_user,
    verify_site_access_for_user,
)
from homepot.app.roles import VIEWER, normalize_role
from homepot.app.schemas.bootstrap import (
    BootstrapKeyEmailRequest,
    BootstrapKeyEmailResponse,
    BootstrapKeyResponse,
)
from homepot.app.services.bootstrap_email_service import (
    build_bootstrap_enrolment_email,
)
from homepot.app.services.bootstrap_key_service import (
    clear_bootstrap_key,
    reveal_bootstrap_key,
    store_bootstrap_key,
)
from homepot.app.services.email_service import (
    EmailDeliveryError,
    EmailNotConfiguredError,
    send_email,
)
from homepot.app.utils.limiter import limiter
from homepot.audit import AuditEventType
from homepot.config import get_settings
from homepot.database import get_db
from homepot.models import AuditLog, Site, User

logger = logging.getLogger(__name__)
router = APIRouter()


def _get_site_for_operator(site_id: str, db: Session, current_user: UserDict) -> Site:
    """Load the site after checking the caller has operator access."""
    db_user = cast(
        User, db.query(User).filter(User.email == current_user["email"]).first()
    )
    if not db_user:
        raise HTTPException(status_code=403, detail="User not found")
    if not db_user.is_admin and normalize_role(db_user.role) == VIEWER:
        raise HTTPException(
            status_code=403,
            detail="Viewer accounts cannot manage bootstrap keys",
        )
    verify_site_access_for_user(
        db_user, site_id, db, minimum_role="manager", unified_fleet_access=True
    )
    site = cast(Site, db.query(Site).filter(Site.site_id == site_id).first())
    if not site:
        raise HTTPException(status_code=404, detail="Site not found")
    return site


def _dashboard_base_url(request: Request) -> str:
    """Return the public dashboard origin used for links in emails."""
    configured = (get_settings().email.dashboard_base_url or "").strip().rstrip("/")
    if configured:
        return configured
    return str(request.base_url).rstrip("/")


@router.post(
    "/sites/{site_id}/bootstrap-key",
    tags=["Sites"],
    response_model=Dict[str, Any],
)
def generate_bootstrap_key(
    site_id: str,
    db: Session = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Generate (or regenerate) a bootstrap key for a site.

    Requires operator-level access on the target site.
    The plaintext key is returned in this response and stored encrypted at
    rest so it can be re-displayed via ``GET /sites/{site_id}/bootstrap-key``.
    """
    try:
        site = _get_site_for_operator(site_id, db, current_user)

        bootstrap_key = secrets.token_urlsafe(32)
        store_bootstrap_key(site, bootstrap_key)
        db.commit()

        logger.info(
            "Bootstrap key generated for site_id=%s by user=%s",
            site_id,
            current_user["email"],
        )

        return {
            "status": "success",
            "message": "Bootstrap key generated",
            "data": BootstrapKeyResponse(
                bootstrap_key=bootstrap_key,
                message="Key stored securely and available for reuse",
            ).model_dump(),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to generate bootstrap key: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to generate bootstrap key")


@router.get(
    "/sites/{site_id}/bootstrap-key",
    tags=["Sites"],
    response_model=Dict[str, Any],
)
def get_bootstrap_key(
    site_id: str,
    db: Session = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Reveal the stored bootstrap key for reuse across devices.

    Requires operator-level access on the target site. Returns the original
    plaintext stored when the key was generated; 404 when the site has no
    key configured (or the stored value cannot be decrypted).
    """
    try:
        site = _get_site_for_operator(site_id, db, current_user)

        bootstrap_key = reveal_bootstrap_key(site)
        if not bootstrap_key:
            raise HTTPException(
                status_code=404,
                detail="No bootstrap key configured for this site",
            )

        logger.info(
            "Bootstrap key revealed for site_id=%s by user=%s",
            site_id,
            current_user["email"],
        )

        return {
            "status": "success",
            "message": "Bootstrap key retrieved",
            "data": BootstrapKeyResponse(
                bootstrap_key=bootstrap_key,
                message="Key stored securely and available for reuse",
            ).model_dump(),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to get bootstrap key: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to get bootstrap key")


@router.post(
    "/sites/{site_id}/bootstrap-key/email",
    tags=["Sites"],
    response_model=Dict[str, Any],
)
@limiter.limit("5/minute")
def email_bootstrap_key(
    site_id: str,
    payload: BootstrapKeyEmailRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Email the site's Site ID and current bootstrap key to a device owner.

    Requires operator-level access on the target site. The bootstrap key is
    read and decrypted server-side at send time, so the message always carries
    the currently stored key and never accepts a client-supplied key.
    """
    site = _get_site_for_operator(site_id, db, current_user)

    bootstrap_key = reveal_bootstrap_key(site)
    if not bootstrap_key:
        raise HTTPException(
            status_code=409,
            detail=(
                "No bootstrap key configured for this site. "
                "Generate one before sending enrolment details."
            ),
        )

    base_url = _dashboard_base_url(request)
    download_url = f"{base_url}{payload.download_path}"
    subject, body = build_bootstrap_enrolment_email(
        site_name=cast(str, site.name),
        site_id=cast(str, site.site_id),
        bootstrap_key=bootstrap_key,
        download_url=download_url,
        dashboard_url=base_url,
        device_label=payload.device_label,
        custom_message=payload.custom_message,
    )

    recipient = str(payload.recipient_email)
    try:
        send_email(recipient=recipient, subject=subject, body=body)
    except EmailNotConfiguredError:
        raise HTTPException(status_code=503, detail="Email delivery is not configured")
    except EmailDeliveryError:
        raise HTTPException(status_code=502, detail="Failed to send enrolment email")

    db.add(
        AuditLog(
            event_type=AuditEventType.BOOTSTRAP_KEY_EMAILED.value,
            description=f"Bootstrap key emailed for site '{site.site_id}'",
            user_id=current_user["user_id"],
            site_id=site.id,
            event_metadata={
                "site_id": site.site_id,
                "recipient_email": recipient,
                "download_path": payload.download_path,
                "device_label": payload.device_label,
                "has_custom_message": bool(payload.custom_message),
            },
            ip_address=request.client.host if request.client else None,
            user_agent=(request.headers.get("user-agent") or "")[:500] or None,
        )
    )
    try:
        db.commit()
    except Exception:
        db.rollback()
        logger.error(
            "Bootstrap key email sent for site_id=%s but audit log write failed",
            site_id,
            exc_info=True,
        )

    logger.info(
        "Bootstrap key emailed for site_id=%s by user=%s recipient=%s download=%s",
        site_id,
        current_user["email"],
        recipient,
        payload.download_path,
    )

    return {
        "status": "success",
        "message": "Enrolment email sent",
        "data": BootstrapKeyEmailResponse(
            recipient_email=payload.recipient_email,
            download_path=payload.download_path,
            device_label=payload.device_label,
        ).model_dump(),
    }


@router.delete(
    "/sites/{site_id}/bootstrap-key",
    tags=["Sites"],
    response_model=Dict[str, Any],
)
def revoke_bootstrap_key(
    site_id: str,
    db: Session = Depends(get_db),
    current_user: UserDict = Depends(require_user()),
) -> Dict[str, Any]:
    """Revoke a site's bootstrap key, disabling bootstrap provisioning.

    Requires operator-level access on the target site.
    """
    try:
        site = _get_site_for_operator(site_id, db, current_user)

        clear_bootstrap_key(site)
        db.commit()

        logger.info(
            "Bootstrap key revoked for site_id=%s by user=%s",
            site_id,
            current_user["email"],
        )

        return {
            "status": "success",
            "message": "Bootstrap key revoked",
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to revoke bootstrap key: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to revoke bootstrap key")
