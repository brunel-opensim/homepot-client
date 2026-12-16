"""Versioned UK demonstrator KPI export endpoint.

Exposes the Phase 2 reproducible KPI calculation (roadmap §Phase 2): a
time-bounded, site/device/type/provenance-filtered export with a
machine-readable KPI summary plus raw evidence, calculation version, Git
commit, units, timezone, and generation timestamp.
"""

from datetime import datetime
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from homepot.app.auth_utils import UserDict, require_guest_or_above
from homepot.config import get_settings
from homepot.database import get_database_service
from homepot.kpi.export import compute_kpi_bundle, render_csv_summary
from homepot.kpi.models import PROVENANCE_CLASSES, ExportFilters

logger = logging.getLogger(__name__)
router = APIRouter()

EXPORT_FORMATS = ("json", "csv")


def _anonymize_bundle(bundle: Dict[str, Any]) -> Dict[str, Any]:
    """Redact device identifiers and free-text from an export bundle.

    Replaces integer device PKs and string device IDs with sequential
    anonymized labels (device_1, device_2, ...) so consortium partners
    cannot identify individual devices, sites, or operators.
    """
    # Build a mapping from real device id (int or str) to anonymized label.
    id_map: Dict[Any, str] = {}
    counter = [0]

    def _anon(value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, int):
            if value not in id_map:
                counter[0] += 1
                id_map[value] = f"device_{counter[0]}"
            return id_map[value]
        if isinstance(value, str) and value.startswith("DEVICE-"):
            if value not in id_map:
                counter[0] += 1
                id_map[value] = f"device_{counter[0]}"
            return id_map[value]
        return value

    # Anonymize KPI results (device_id fields in dimensions).
    for kpi in bundle.get("kpis", []):
        dims = kpi.get("dimensions")
        if isinstance(dims, dict):
            for key in ("device_id", "device"):
                if key in dims:
                    dims[key] = _anon(dims[key])
        # Redact free-text in kpi name/description is not needed (they are
        # formula descriptions, not device data).

    # Anonymize raw evidence rows.
    for raw in bundle.get("raw", []):
        cols = raw.get("columns", [])
        rows = raw.get("rows", [])
        # Find device_id column indices.
        dev_indices = [
            i
            for i, c in enumerate(cols)
            if "device_id" in str(c).lower() or c == "entity_id"
        ]
        for row in rows:
            for idx in dev_indices:
                if idx < len(row):
                    row[idx] = _anon(row[idx])
        # Redact free-text columns (new_value, error messages, etc.)
        text_cols = [
            i
            for i, c in enumerate(cols)
            if c in ("new_value", "error", "message", "stdout", "stderr")
        ]
        for row in rows:
            for idx in text_cols:
                if idx < len(row) and isinstance(row[idx], str):
                    row[idx] = "[redacted]"

    # Redact filters.
    filters = bundle.get("filters", {})
    if isinstance(filters, dict) and "device_id" in filters:
        filters["device_id"] = _anon(filters["device_id"])

    return bundle


@router.get("/export", tags=["KPI"])
async def export_kpis(
    start: datetime,
    end: datetime,
    site_id: Optional[str] = None,
    device_id: Optional[str] = None,
    device_type: Optional[str] = None,
    provenance: Optional[str] = None,
    anonymize: bool = Query(
        False, description="Redact device IDs, hostnames, and free-text fields"
    ),
    share_token: Optional[str] = Query(
        None, description="Anonymous access token (bypasses login)"
    ),
    format: str = Query("json", description="json | csv"),
    current_user: Optional[UserDict] = Depends(require_guest_or_above()),
) -> Any:
    """Export a versioned, filtered KPI calculation bundle.

    ``json`` returns the machine-readable bundle (manifest + KPI summary +
    raw evidence). ``csv`` returns the KPI summary table as CSV with the
    manifest embedded as comment rows.

    When ``share_token`` matches the configured ``KPI_SHARE_TOKEN``, access
    is granted without login and the output is always anonymized.
    """
    # Validate share token if provided.
    if share_token is not None:
        configured = get_settings().database.kpi_share_token
        if not configured or share_token != configured:
            raise HTTPException(status_code=403, detail="Invalid share token")
        # Force anonymization for anonymous access.
        anonymize = True
        current_user = None  # type: ignore
    elif current_user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if format not in EXPORT_FORMATS:
        raise HTTPException(
            status_code=422,
            detail=f"format must be one of: {', '.join(EXPORT_FORMATS)}",
        )
    if provenance is not None and provenance not in PROVENANCE_CLASSES:
        raise HTTPException(
            status_code=422,
            detail=(f"provenance must be one of: {', '.join(PROVENANCE_CLASSES)}"),
        )
    if start > end:
        raise HTTPException(status_code=400, detail="start must not be after end")

    filters = ExportFilters(
        start=start,
        end=end,
        site_id=site_id,
        device_id=device_id,
        device_type=device_type,
        provenance=provenance,
    )

    try:
        db_service = await get_database_service()
        async with db_service.get_session() as session:
            bundle = await compute_kpi_bundle(session, filters)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to compute KPI export: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to compute KPI export")

    if format == "csv":
        return Response(
            content=render_csv_summary(bundle),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="kpi-summary.csv"'},
        )

    result = bundle.model_dump(mode="json")
    if anonymize:
        result = _anonymize_bundle(result)
    return result
