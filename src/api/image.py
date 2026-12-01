from typing import Annotated

from fastapi import APIRouter, File, Form, Path, Request, Response, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.exceptions import HTTPException

from ..config import AI_MIN_PROBABILITY, GPS_ACCURACY_THRESHOLD, RECENT_IMAGE_WINDOW_SECONDS, StatusCode
from ..modules import area, db, image, recognition
from .auth import OptionalCurrentUser

router = APIRouter(prefix="/image")


def image_invalid_upload_response() -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"code": StatusCode.INVALID_UPLOAD.value},
    )


async def image_request_validation_handler(request: Request, exc: RequestValidationError) -> Response:
    if request.scope.get("endpoint") is image_upload:
        return image_invalid_upload_response()
    return await request_validation_exception_handler(request, exc)


async def image_upload_http_exception_handler(request: Request, exc: HTTPException) -> Response:
    if request.scope.get("endpoint") is image_upload and exc.status_code == status.HTTP_400_BAD_REQUEST:
        return image_invalid_upload_response()
    return await http_exception_handler(request, exc)


class ImageUploadMetadata(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy: float = Field(ge=0)


def image_parse_metadata(metadata: str) -> ImageUploadMetadata | None:
    try:
        return ImageUploadMetadata.model_validate_json(metadata)

    except ValidationError:
        return None


@router.get("/list")
async def image_list(request: Request) -> JSONResponse:
    async with request.app.state.image_list_slots:
        return await run_in_threadpool(_image_list_response)


def _image_list_response() -> JSONResponse:
    rows = db.db_list_images(since=db.now() - RECENT_IMAGE_WINDOW_SECONDS)
    if rows is None:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": StatusCode.DATABASE_READ_FAILED.value},
        )

    return JSONResponse(
        [
            {
                "imageId": image_id,
                "uploadedAt": uploaded_at,
                "locationId": location_id,
                "animalId": cat_id,
                "name": cat_name,
            }
            for image_id, uploaded_at, location_id, cat_id, cat_name in rows
        ]
    )


@router.post("/upload")
async def image_upload(
    request: Request,
    user: OptionalCurrentUser,
    metadata: Annotated[str, Form()] = "",
    upload: Annotated[UploadFile | None, File(alias="image")] = None,
):
    uploaded_at = db.now()
    parsed = image_parse_metadata(metadata)
    if parsed is None or upload is None:
        return image_invalid_upload_response()

    if parsed.accuracy > GPS_ACCURACY_THRESHOLD:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"code": StatusCode.GPS_INACCURATE.value},
        )

    async with request.app.state.image_normalization_slots:
        normalized = await run_in_threadpool(image.image_normalize, upload.file, upload.filename)
    await upload.close()
    if normalized is None:
        return image_invalid_upload_response()

    location_id = area.area_check_location(parsed.latitude, parsed.longitude)
    if location_id is None:
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"code": StatusCode.LOCATION_CHECK_FAILED.value},
        )

    result = await recognition.recognition_identify(request.app.state.ai_client, normalized.thumbnail)
    if result is not None and result.animal_id is not None:
        registered = await run_in_threadpool(db.db_cat_exists, result.animal_id)
        if registered is None:
            return JSONResponse(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                content={"code": StatusCode.DATABASE_READ_FAILED.value},
            )
        if not registered:
            result = None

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

    async with request.app.state.image_save_slots:
        saved = await run_in_threadpool(
            _image_save_upload,
            normalized,
            user_id=user.id if user is not None else None,
            location_id=location_id,
            cat_id=result.animal_id,
            ai_score=result.probability,
            uploaded_at=uploaded_at,
        )
    if isinstance(saved, StatusCode):
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": saved.value},
        )
    return {"code": StatusCode.SUCCESS.value, "imageId": saved.id, "animalId": saved.cat_id}


def _image_save_upload(
    normalized: image.NormalizedImage,
    *,
    user_id: int | None,
    location_id: int,
    cat_id: int,
    ai_score: float,
    uploaded_at: int,
) -> db.Image | StatusCode:
    image_path = image.image_save(normalized)
    if image_path is None:
        return StatusCode.IMAGE_SAVE_FAILED

    saved = db.db_save_image(
        user_id=user_id,
        location_id=location_id,
        file_name=image_path,
        cat_id=cat_id,
        ai_score=ai_score,
        uploaded_at=uploaded_at,
    )
    if saved is None:
        image.image_delete(image_path)
        return StatusCode.DATABASE_SAVE_FAILED

    return saved


@router.get("/content/{imageId}", response_class=Response)
async def image_content(image_id: Annotated[str, Path(alias="imageId")]):
    try:
        parsed_id = int(image_id)

    except ValueError:
        parsed_id = None

    if parsed_id is None or parsed_id < 0:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"code": StatusCode.INVALID_IMAGE_ID.value},
        )

    result = await run_in_threadpool(
        image.image_content, parsed_id, since=db.now() - RECENT_IMAGE_WINDOW_SECONDS
    )
    if isinstance(result, StatusCode):
        http_status = (
            status.HTTP_500_INTERNAL_SERVER_ERROR
            if result == StatusCode.DATABASE_READ_FAILED
            else status.HTTP_404_NOT_FOUND
        )
        return JSONResponse(
            status_code=http_status,
            content={"code": result.value},
        )

    return Response(
        result,
        media_type="application/octet-stream",
        headers={"Content-Disposition": "attachment"},
    )
