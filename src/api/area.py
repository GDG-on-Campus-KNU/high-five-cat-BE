from fastapi import APIRouter
from fastapi.responses import JSONResponse

from ..modules import area

router = APIRouter(prefix="/area")


class GeoJSONResponse(JSONResponse):
    media_type = "application/geo+json"


@router.get("/list", response_class=GeoJSONResponse)
def area_list():
    return area.area_list()
