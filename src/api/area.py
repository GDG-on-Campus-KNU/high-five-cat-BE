from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/area")


class GeoJSONResponse(JSONResponse):
    media_type = "application/geo+json"


@router.get("/list", response_class=GeoJSONResponse)
async def area_list(request: Request) -> Response:
    return Response(request.app.state.area_geojson, media_type=GeoJSONResponse.media_type)
