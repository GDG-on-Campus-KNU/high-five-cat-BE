import logging
from pathlib import Path
from shutil import copyfileobj
from typing import BinaryIO
from uuid import uuid4

from ..config import DATA_DIR, StatusCode
from . import db

logger = logging.getLogger(__name__)


def image_save(source: BinaryIO) -> str | None:
    relative_path = (Path("images") / str(uuid4())).as_posix()
    path = DATA_DIR / relative_path

    created = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as file:
            created = True
            copyfileobj(source, file)

    except OSError:
        logger.exception("Failed to save image file")
        if created:
            image_delete(relative_path)

        return None

    return relative_path


def image_delete(relative_path: str) -> bool:
    try:
        (DATA_DIR / relative_path).unlink(missing_ok=True)

    except OSError:
        logger.exception("Failed to delete image file")
        return False

    return True


def image_content(image_id: int) -> bytes | StatusCode:
    relative_path = db.db_get_image_path(image_id)
    if relative_path is None:
        return StatusCode.IMAGE_NOT_FOUND

    if isinstance(relative_path, StatusCode):
        return relative_path

    try:
        path = (DATA_DIR / relative_path).resolve()
        if not path.is_relative_to((DATA_DIR / "images").resolve()):
            return StatusCode.IMAGE_NOT_FOUND

        return path.read_bytes()

    except (FileNotFoundError, NotADirectoryError):
        return StatusCode.IMAGE_NOT_FOUND

    except OSError:
        logger.exception("Failed to read image file")
        return StatusCode.IMAGE_READ_FAILED
