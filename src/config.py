from enum import IntEnum
from os import environ
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = Path(environ.get("CAT_DATA_DIR", PROJECT_DIR / "data"))
DB_PATH = DATA_DIR / "cat.sqlite3"
# Normalized uploads live at IMAGE_DIR/<uuid>.jpg; the db stores the path relative to IMAGE_DIR.
IMAGE_DIR = Path(environ.get("CAT_IMAGE_DIR", PROJECT_DIR / "512"))
IMAGE_SIZE = 512
# Uploads whose client-reported GPS error radius (meters) exceeds this are rejected.
GPS_ACCURACY_THRESHOLD = 10.0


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
