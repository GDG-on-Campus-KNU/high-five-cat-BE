import logging
from typing import Annotated

from fastapi import APIRouter, File, Form, Response, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from ..config import GPS_ACCURACY_THRESHOLD, StatusCode
from ..modules import area, db, image, recognition
from .auth import CurrentUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/image")


class ImageUploadMetadata(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy: float = Field(ge=0)


def image_parse_metadata(metadata: str) -> ImageUploadMetadata | None:
    try:
        return ImageUploadMetadata.model_validate_json(metadata)

    except ValidationError:
        return None


@router.get("/list")
def image_list():
    try:
        rows = db.db_list_recent_images(0)

    except SQLAlchemyError:
        logger.exception("Failed to list images")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": StatusCode.DATABASE_READ_FAILED.value},
        )

    # db는 최신순으로 주므로, 스펙 예시처럼 오래된 사진부터 보내도록 뒤집는다.
    return [
        {"id": photo.id, "uploadedAt": photo.uploaded_at, "locationId": photo.location_id}
        for photo, _nickname in reversed(rows)
    ]


@router.post("/upload")
def image_upload(
    user: CurrentUser,
    metadata: Annotated[str, Form()] = "",
    upload: Annotated[UploadFile | None, File(alias="image")] = None,
):
    parsed = image_parse_metadata(metadata)
    if parsed is None or upload is None:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"code": StatusCode.INVALID_UPLOAD.value},
        )

    if parsed.accuracy > GPS_ACCURACY_THRESHOLD:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"code": StatusCode.GPS_INACCURATE.value},
        )

    normalized = image.image_normalize(upload.file, upload.filename)
    if normalized is None:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"code": StatusCode.INVALID_UPLOAD.value},
        )

    location_id = area.area_check_location(parsed.latitude, parsed.longitude)
    if location_id is None:
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"code": StatusCode.LOCATION_CHECK_FAILED.value},
        )

    if not recognition.recognition_identify():
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={"code": StatusCode.RECOGNITION_FAILED.value},
        )

    file_name = image.image_save(normalized)
    if file_name is None:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": StatusCode.IMAGE_SAVE_FAILED.value},
        )

    # TODO: AI 개체 인식을 연동하면 인식된 고양이 ID와 확률을 cat_id, ai_score에 넣는다.
    saved = db.db_save_image(
        user_id=user.id,
        location_id=location_id,
        file_name=file_name,
        cat_id=None,
        ai_score=None,
    )
    if saved is None:
        image.image_delete(file_name)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": StatusCode.DATABASE_SAVE_FAILED.value},
        )

    return {"code": StatusCode.SUCCESS.value}


@router.get("/content/{id}", response_class=Response)
def image_content(id: str):
    try:
        image_id = int(id)

    except ValueError:
        image_id = None

    if image_id is None or image_id < 0:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"code": StatusCode.INVALID_IMAGE_ID.value},
        )

    result = image.image_content(image_id)
    if isinstance(result, StatusCode):
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"code": result.value},
        )

    return Response(
        result,
        media_type="application/octet-stream",
        headers={"Content-Disposition": "attachment"},
    )
