"""API endpoint serving the device taxonomy as a cached catalog.

This endpoint is intentionally pre-authentication: the User App claim screen
runs before any session exists and needs the role list filtered by the host's
detected OS family. The payload contains no secrets, so it is read-only and
revalidated by ETag, keyed on ``CATALOG_VERSION``.
"""

import logging

from fastapi import APIRouter, Request, Response

from homepot.app.schemas.device_taxonomy import CATALOG_VERSION, catalog_payload

logger = logging.getLogger(__name__)

router = APIRouter()

_CACHE_MAX_AGE = "max-age=86400, stale-while-revalidate=3600"


def _etag() -> str:
    """Return the ETag for the current catalog version."""
    return f'"{CATALOG_VERSION}"'


@router.get("/", tags=["Device Catalog"])
async def get_device_catalog(request: Request, response: Response) -> object:
    """Return the device taxonomy catalog.

    Sets an ``ETag`` (derived from the catalog version) and honours
    ``If-None-Match`` with a 304 so clients can revalidate cheaply.
    """
    etag = _etag()
    if request.headers.get("if-none-match") == etag:
        return Response(
            status_code=304, headers={"ETag": etag, "Cache-Control": _CACHE_MAX_AGE}
        )

    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = _CACHE_MAX_AGE
    return catalog_payload()
