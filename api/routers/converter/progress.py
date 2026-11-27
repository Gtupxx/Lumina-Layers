"""Progress snapshot endpoint for long converter requests."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response

from api.progress_tracking import progress_snapshot

router = APIRouter()


@router.get("/progress/{progress_id}")
async def get_conversion_progress(progress_id: str, response: Response) -> dict:
    """Return the latest progress snapshot for one converter request.

    返回单个转换请求的最新进度快照，供前端在请求进行中轮询。
    """

    snapshot = progress_snapshot(progress_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="progress_not_found")
    response.headers["Cache-Control"] = "no-store"
    return snapshot
