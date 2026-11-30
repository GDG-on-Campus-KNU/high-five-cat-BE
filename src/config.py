from enum import IntEnum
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
LARGE_IMAGE_SIZE = 1024
# Uploads whose client-reported GPS error radius (meters) exceeds this are rejected.
GPS_ACCURACY_THRESHOLD = 10.0
GOOGLE_CLIENT_ID = environ.get("GOOGLE_CLIENT_ID", "")
ALLOWED_EMAIL_DOMAIN = "knu.ac.kr"
AUTH_SECRET = environ.get("CAT_AUTH_SECRET", "")
ACCESS_TOKEN_TTL = 60 * 60 * 24 * 7  
SIGNUP_TOKEN_TTL = 60 * 10  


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
