from enum import IntEnum
from math import isfinite
from os import environ
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = Path(environ.get("CAT_DATA_DIR", PROJECT_DIR / "data"))
DB_PATH = DATA_DIR / "cat.sqlite3"
# Normalized uploads live at IMAGE_DIR/<uuid>.jpg; the db stores the path relative to IMAGE_DIR.
IMAGE_DIR = Path(environ.get("CAT_IMAGE_DIR", PROJECT_DIR / "512"))
IMAGE_SIZE = 512
# The encyclopedia's large copy of each upload: LARGE_IMAGE_DIR/<same file name as in IMAGE_DIR>.
LARGE_IMAGE_DIR = Path(environ.get("CAT_LARGE_IMAGE_DIR", PROJECT_DIR / "1024"))
LARGE_IMAGE_SIZE = 2048
RECENT_IMAGE_WINDOW_SECONDS = 60 * 60
CORS_ORIGINS = tuple(
    origin.strip()
    for origin in environ.get(
        "CAT_CORS_ORIGINS",
        "http://localhost:3000,http://localhost:5173,http://127.0.0.1:3000,http://127.0.0.1:5173",
    ).split(",")
    if origin.strip()
)
# Uploads whose client-reported GPS error radius (meters) exceeds this are rejected.
GPS_ACCURACY_THRESHOLD = 10.0
GOOGLE_CLIENT_ID = environ.get("GOOGLE_CLIENT_ID", "")
ALLOWED_EMAIL_DOMAIN = "knu.ac.kr"
AUTH_SECRET = environ.get("CAT_AUTH_SECRET", "")
ACCESS_TOKEN_TTL = 60 * 60 * 24 * 7  
SIGNUP_TOKEN_TTL = 60 * 10  

UINT32_MAX = 2 ** 32 - 1
AI_IDENTIFY_PATH = "/api/v1/identify"
AI_BASE_URL = environ.get("AI_BASE_URL", "").rstrip("/")
AI_SERVICE_TOKEN = environ.get("AI_SERVICE_TOKEN", "")
AI_TIMEOUT_SECONDS = float(environ.get("AI_TIMEOUT_SECONDS", "20"))
AI_MIN_PROBABILITY = float(environ.get("AI_MIN_PROBABILITY", "0.8"))
AI_ANIMAL_IDS = frozenset(
    int(value) for value in environ.get("AI_ANIMAL_IDS", "").split(",") if value.strip()
)

if not isfinite(AI_TIMEOUT_SECONDS) or AI_TIMEOUT_SECONDS <= 0:
    raise ValueError("AI_TIMEOUT_SECONDS must be finite and positive")
if not 0 <= AI_MIN_PROBABILITY <= 1:
    raise ValueError("AI_MIN_PROBABILITY must be between 0 and 1")
if any(not 0 <= animal_id <= UINT32_MAX for animal_id in AI_ANIMAL_IDS):
    raise ValueError("AI_ANIMAL_IDS must contain unsigned 32-bit integers")


class StatusCode(IntEnum):
    SUCCESS = 0
    INVALID_UPLOAD = 1
    LOCATION_CHECK_FAILED = 2
    RECOGNITION_FAILED = 3
    IMAGE_SAVE_FAILED = 4
    DATABASE_SAVE_FAILED = 5
    GPS_INACCURATE = 6
    DATABASE_READ_FAILED = 7
    IMAGE_NOT_FOUND = 8
    INVALID_IMAGE_ID = 9
    IMAGE_READ_FAILED = 10
    NICKNAME_DUPLICATED = 11
    INVALID_NICKNAME = 12
    INVALID_GOOGLE_TOKEN = 13
    GOOGLE_AUTH_FAILED = 14
    EMAIL_NOT_ALLOWED = 15
    INVALID_SIGNUP_TOKEN = 16
    UNAUTHORIZED = 17
