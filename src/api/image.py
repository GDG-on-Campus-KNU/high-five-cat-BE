from typing import Annotated

from fastapi import APIRouter, File, Form, Response, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from ..config import GPS_ACCURACY_THRESHOLD, StatusCode
from ..modules import area, db, image, recognition

router = APIRouter(prefix="/image")
UINT32_MAX = 2 ** 32 - 1


class ImageUploadMetadata(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy: float = Field(ge=0)
    captured_at: int = Field(alias="capturedAt", ge=0, le=UINT32_MAX)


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
        {"id": image_id, "capturedAt": captured_at, "locationId": location_id}
        for image_id, captured_at, location_id in rows
    ]


@router.post("/upload")
def image_upload(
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

    # TODO: use the cat name returned by the external AI recognition API once it is connected.
    cat_name = "unknown"
    image_path = image.image_save(normalized, cat_name)
    if image_path is None:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": StatusCode.IMAGE_SAVE_FAILED.value},
        )

    if not db.db_save_image(location_id, image_path, parsed.captured_at):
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
