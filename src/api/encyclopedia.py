import logging

from fastapi import APIRouter, Response, status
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
        # 고양이별 첫 행이 가장 최신 사진이므로 대표 사진이 된다.
        entry = entries.setdefault(
            cat.cat_id,
            {
                "animalId": cat.cat_id,
                "name": cat.cat_name,
                "species": cat.species,
                "thumbnailImageId": photo.id,
                "photos": [],
            },
        )
        entry["photos"].append(
            {"imageId": photo.id, "uploadedAt": photo.uploaded_at, "locationId": photo.location_id}
        )

    return list(entries.values())


@router.get("/{image_id}", response_class=Response)
def encyclopedia_image(image_id: str, user: CurrentUser):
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
        row = db.db_get_image(parsed_id)

    except OverflowError:
        row = None

    except SQLAlchemyError:
        logger.exception("Failed to read image metadata")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": StatusCode.DATABASE_READ_FAILED.value},
        )

    # 내 사진이면서 정식 등록 고양이와 연결된 사진만 내 도감에 보인다.
    if row is None or row.user_id != user.id or row.cat_id is None:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"code": StatusCode.IMAGE_NOT_FOUND.value},
        )

    result = image.image_read(LARGE_IMAGE_DIR, row.file_name)
    if isinstance(result, StatusCode):
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"code": result.value})

    return Response(result, media_type="image/jpeg")
