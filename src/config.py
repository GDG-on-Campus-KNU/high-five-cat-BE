from enum import IntEnum
from os import environ
from pathlib import Path

DATA_DIR = Path(environ.get("CAT_DATA_DIR", Path(__file__).resolve().parents[1] / "data"))
DB_PATH = DATA_DIR / "cat.sqlite3"


class StatusCode(IntEnum):
    SUCCESS = 0
    INVALID_UPLOAD = 1
    LOCATION_CHECK_FAILED = 2
    RECOGNITION_FAILED = 3
    IMAGE_SAVE_FAILED = 4
    DATABASE_SAVE_FAILED = 5
    DATABASE_READ_FAILED = 7
    IMAGE_NOT_FOUND = 8
    INVALID_IMAGE_ID = 9
    IMAGE_READ_FAILED = 10
    NICKNAME_DUPLICATED = 11
    INVALID_NICKNAME = 12
