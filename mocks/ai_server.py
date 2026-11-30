from asyncio import sleep
from contextlib import asynccontextmanager
from hmac import compare_digest
from io import BytesIO
from math import isfinite
from os import environ
from random import choice, uniform
from time import monotonic

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from PIL import Image

from src.config import AI_ANIMAL_IDS, AI_IDENTIFY_PATH, AI_MIN_PROBABILITY, AI_SERVICE_TOKEN, IMAGE_SIZE


def _timing_seconds(name: str, default: str) -> float:
    seconds = float(environ.get(name, default))
    if not isfinite(seconds) or seconds < 0:
        raise ValueError(f"{name} must be finite and non-negative")
    return seconds


FAKE_AI_COLD_BOOT_SECONDS = _timing_seconds("FAKE_AI_COLD_BOOT_SECONDS", "10")
FAKE_AI_INFERENCE_SECONDS = _timing_seconds("FAKE_AI_INFERENCE_SECONDS", "1")
FAKE_AI_IDLE_TIMEOUT_SECONDS = _timing_seconds("FAKE_AI_IDLE_TIMEOUT_SECONDS", "300")


class FakeAITiming:
    def __init__(
        self, cold_boot_seconds: float, inference_seconds: float, idle_timeout_seconds: float
    ) -> None:
        self.cold_boot_seconds = cold_boot_seconds
        self.inference_seconds = inference_seconds
        self.idle_timeout_seconds = idle_timeout_seconds
        self.ready_at = 0.0
        self.active_requests = 0
        self.idle_since: float | None = None

    async def wait_for_inference(self) -> None:
        now = monotonic()
        if self.active_requests == 0 and (
            self.idle_since is None or now - self.idle_since >= self.idle_timeout_seconds
        ):
            # Concurrent requests share the same boot deadline.
            self.ready_at = now + self.cold_boot_seconds

        self.active_requests += 1
        try:
            remaining_boot = max(0.0, self.ready_at - now)
            await sleep(remaining_boot + self.inference_seconds)
        finally:
            self.active_requests -= 1
            if self.active_requests == 0:
                self.idle_since = monotonic()


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.timing = FakeAITiming(
        FAKE_AI_COLD_BOOT_SECONDS, FAKE_AI_INFERENCE_SECONDS, FAKE_AI_IDLE_TIMEOUT_SECONDS
    )
    yield


app = FastAPI(lifespan=lifespan)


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

    await request.app.state.timing.wait_for_inference()
    return {
        "code": 0,
        "animalId": choice(sorted(AI_ANIMAL_IDS)),
        "probability": uniform(AI_MIN_PROBABILITY, 1.0),
    }
