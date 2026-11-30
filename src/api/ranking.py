from fastapi import APIRouter, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from ..config import StatusCode
from ..modules import db

router = APIRouter(prefix="/ranking")


@router.get("/list")
async def ranking_list(request: Request) -> JSONResponse:
    async with request.app.state.ranking_list_slots:
        return await run_in_threadpool(_ranking_list_response)


def _format_ranking(rows: list[tuple[int, str, int, int]], score_index: int) -> list[dict]:
    items: list[dict] = []
    prev_score: int | None = None
    rank = 0
    for idx, row in enumerate(rows, start=1):
        user_id, nickname, discovered_cat_count, upload_count = row
        score = row[score_index]
        if score != prev_score:
            rank = idx
            prev_score = score
        items.append(
            {
                "rank": rank,
                "userId": user_id,
                "nickname": nickname,
                "discoveredCatCount": discovered_cat_count,
                "uploadCount": upload_count,
            }
        )
    return items


def _ranking_list_response() -> JSONResponse:
    rankings = db.db_list_rankings()
    if rankings is None:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": StatusCode.DATABASE_READ_FAILED.value},
        )

    by_discovered, by_uploads = rankings
    return JSONResponse(
        {
            "byDiscoveredCats": _format_ranking(by_discovered, score_index=2),
            "byUploadCount": _format_ranking(by_uploads, score_index=3),
        }
    )
