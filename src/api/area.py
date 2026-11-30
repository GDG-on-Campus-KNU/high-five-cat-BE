from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from ..modules import area

router = APIRouter(prefix="/area")


class GeoJSONResponse(JSONResponse):
    media_type = "application/geo+json"


@router.get("/list", response_class=GeoJSONResponse)
async def area_list():
    return await run_in_threadpool(GeoJSONResponse, area.area_list())
