import logging
from typing import Annotated

from fastapi import APIRouter, Path, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from ..config import LARGE_IMAGE_DIR, StatusCode
from ..modules import db, image
from .auth import CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/encyclopedia")


@router.get("/list")
async def encyclopedia_list(request: Request, user: CurrentUser) -> JSONResponse:
    async with request.app.state.encyclopedia_list_slots:
        return await run_in_threadpool(_encyclopedia_list_response, user.id)


def _encyclopedia_list_response(user_id: int) -> JSONResponse:
    try:
        rows = db.db_list_encyclopedia(user_id)

    except SQLAlchemyError:
        logger.exception("Failed to read the encyclopedia")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": StatusCode.DATABASE_READ_FAILED.value},
        )

    entries: dict[int, dict] = {}
    for cat_id, name, species, image_id, uploaded_at, location_id in rows:
        if cat_id not in entries:
            entries[cat_id] = {
                "animalId": cat_id,
                "name": name,
                "species": species,
                "photos": [],
            }
        entries[cat_id]["photos"].append(
            {"imageId": image_id, "uploadedAt": uploaded_at, "locationId": location_id}
        )

    return JSONResponse(list(entries.values()))


@router.get("/{imageId}", response_class=Response)
async def encyclopedia_image(image_id: Annotated[str, Path(alias="imageId")], user: CurrentUser):
    try:
        parsed_id = int(image_id)

    except ValueError:
        parsed_id = None

    if parsed_id is None or parsed_id < 0:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"code": StatusCode.INVALID_IMAGE_ID.value},
        )

    return await run_in_threadpool(_encyclopedia_image_response, parsed_id, user.id)


def _encyclopedia_image_response(image_id: int, user_id: int) -> Response:
    try:
        row = db.db_get_encyclopedia_image(image_id, user_id)

    except OverflowError:
        row = None

    except SQLAlchemyError:
        logger.exception("Failed to read image metadata")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": StatusCode.DATABASE_READ_FAILED.value},
        )

    if row is None:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"code": StatusCode.IMAGE_NOT_FOUND.value},
        )

    result = image.image_read(LARGE_IMAGE_DIR, row.file_name)
    if isinstance(result, StatusCode):
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"code": result.value})

    return Response(result, media_type="image/jpeg")
