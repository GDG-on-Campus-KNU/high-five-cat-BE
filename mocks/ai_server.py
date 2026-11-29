from hmac import compare_digest
from io import BytesIO
from random import choice, uniform

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from PIL import Image

from src.config import AI_ANIMAL_IDS, AI_IDENTIFY_PATH, AI_MIN_PROBABILITY, AI_SERVICE_TOKEN, IMAGE_SIZE

app = FastAPI()


@app.post(AI_IDENTIFY_PATH)
async def identify(request: Request):
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if (
        scheme.lower() != "bearer"
        or not AI_SERVICE_TOKEN
        or not compare_digest(token.encode(), AI_SERVICE_TOKEN.encode())
    ):
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"code": 1},
            headers={"WWW-Authenticate": "Bearer"},
        )

    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if content_type != "image/jpeg":
        return JSONResponse(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, content={"code": 2})

    body = await request.body()
    try:
        with Image.open(BytesIO(body), formats=["JPEG"]) as photo:
            width, height = photo.size
            if width != height or width > IMAGE_SIZE:
                return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, content={"code": 3})
            photo.load()
    except (OSError, ValueError, Image.DecompressionBombError):
        return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, content={"code": 3})

    if not AI_ANIMAL_IDS:
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content={"code": 5})

    return {
        "code": 0,
        "animalId": choice(sorted(AI_ANIMAL_IDS)),
        "probability": uniform(AI_MIN_PROBABILITY, 1.0),
    }
