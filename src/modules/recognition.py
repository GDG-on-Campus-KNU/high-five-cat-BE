import logging

import httpx2
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..config import (
    AI_ANIMAL_IDS,
    AI_BASE_URL,
    AI_IDENTIFY_PATH,
    AI_SERVICE_TOKEN,
    AI_TIMEOUT_SECONDS,
    UINT32_MAX,
)

logger = logging.getLogger(__name__)


class RecognitionResult(BaseModel):
    model_config = ConfigDict(strict=True)

    code: int = Field(ge=0, le=0)
    animal_id: int | None = Field(alias="animalId", ge=0, le=UINT32_MAX)
    probability: float | None = Field(ge=0, le=1, allow_inf_nan=False)


async def recognition_identify(client: httpx2.AsyncClient, jpeg: bytes) -> RecognitionResult | None:
    if not AI_BASE_URL or not AI_SERVICE_TOKEN or not AI_ANIMAL_IDS:
        logger.error("AI_BASE_URL, AI_SERVICE_TOKEN and AI_ANIMAL_IDS must be configured")
        return None

    try:
        url = httpx2.URL(f"{AI_BASE_URL}{AI_IDENTIFY_PATH}")
        loopback_http = url.scheme == "http" and url.host in {"127.0.0.1", "::1", "localhost"}
        if not url.host or (url.scheme != "https" and not loopback_http):
            logger.error("AI_BASE_URL must use HTTPS or loopback HTTP")
            return None

        response = await client.post(
            url,
            content=jpeg,
            headers={
                "Authorization": f"Bearer {AI_SERVICE_TOKEN}",
                "Content-Type": "image/jpeg",
            },
            timeout=AI_TIMEOUT_SECONDS,
        )
        content_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        if response.status_code != 200 or content_type != "application/json":
            logger.warning("Unexpected AI response status or content type: %d", response.status_code)
            return None
        result = RecognitionResult.model_validate_json(response.content)

    except (httpx2.HTTPError, httpx2.InvalidURL, ValidationError) as error:
        logger.warning("AI request failed: %s", type(error).__name__)
        return None

    if (result.animal_id is None) != (result.probability is None):
        logger.warning("AI response has inconsistent animalId and probability")
        return None
    if result.animal_id is not None and result.animal_id not in AI_ANIMAL_IDS:
        logger.warning("AI response contains an unknown animal ID: %d", result.animal_id)
        return None

    return result
