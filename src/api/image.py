from typing import Annotated

from fastapi import APIRouter, File, Form, Response, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from ..config import AI_MIN_PROBABILITY, GPS_ACCURACY_THRESHOLD, StatusCode
from ..modules import area, db, image, recognition
from .auth import CurrentUser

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
    rows = db.db_list_images()
    if rows is None:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": StatusCode.DATABASE_READ_FAILED.value},
        )

    return [
        {"id": image_id, "uploadedAt": uploaded_at, "locationId": location_id}
        for image_id, uploaded_at, location_id in rows
    ]


@router.post("/upload")
def image_upload(
    user: CurrentUser,
    metadata: Annotated[str, Form()] = "",
    upload: Annotated[UploadFile | None, File(alias="image")] = None,
):
    uploaded_at = db.now()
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

    result = recognition.recognition_identify(normalized)
    if result is None:
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={"code": StatusCode.RECOGNITION_FAILED.value},
        )

    if (
        result.animal_id is None
        or result.probability is None
        or result.probability < AI_MIN_PROBABILITY
    ):
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"code": StatusCode.RECOGNITION_FAILED.value},
        )

    image_path = image.image_save(normalized)
    if image_path is None:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": StatusCode.IMAGE_SAVE_FAILED.value},
        )

    if db.db_save_image(
        user_id=user.id,
        location_id=location_id,
        file_name=image_path,
        cat_id=result.animal_id,
        ai_score=result.probability,
        uploaded_at=uploaded_at,
    ) is None:
        image.image_delete(image_path)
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
