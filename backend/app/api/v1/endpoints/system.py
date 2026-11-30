from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.dependencies import require_session_in_session_mode

from app.services.cleanup_scheduler import get_cleanup_metrics

router = APIRouter(prefix="/system", tags=["System"])


@router.get("/cleanup-metrics", dependencies=[Depends(require_session_in_session_mode)])
def read_cleanup_metrics() -> dict:
    """Return operational metrics for transient 24-hour media cleanup."""
    metrics = get_cleanup_metrics()
    return {
        "success": True,
        "data": metrics.to_dict(),
    }
