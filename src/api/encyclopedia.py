import logging
from typing import Annotated

from fastapi import APIRouter, Path, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from ..config import LARGE_IMAGE_DIR, StatusCode
from ..modules import db, image
from .auth import CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/encyclopedia")


@router.get("/list")
def encyclopedia_list(user: CurrentUser):
    try:
        rows = db.db_list_encyclopedia(user.id)

    except SQLAlchemyError:
        logger.exception("Failed to read the encyclopedia")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": StatusCode.DATABASE_READ_FAILED.value},
        )

    entries: dict[int, dict] = {}
    for cat, photo in rows:
        entry = entries.setdefault(
            cat.cat_id,
            {
                "animalId": cat.cat_id,
                "name": cat.cat_name,
                "species": cat.species,
                "photos": [],
            },
        )
        entry["photos"].append(
            {"imageId": photo.id, "uploadedAt": photo.uploaded_at, "locationId": photo.location_id}
        )

    return list(entries.values())


@router.get("/{imageId}", response_class=Response)
def encyclopedia_image(image_id: Annotated[str, Path(alias="imageId")], user: CurrentUser):
    try:
        parsed_id = int(image_id)

    except ValueError:
        parsed_id = None

    if parsed_id is None or parsed_id < 0:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"code": StatusCode.INVALID_IMAGE_ID.value},
        )

    try:
        row = db.db_get_encyclopedia_image(parsed_id, user.id)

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
