import logging
from io import BytesIO
from pathlib import Path, PurePath
from typing import BinaryIO
from uuid import uuid4

from PIL import Image, ImageCms, ImageOps
from pillow_heif import register_heif_opener
from sqlalchemy.exc import SQLAlchemyError

from ..config import IMAGE_DIR, IMAGE_SIZE, StatusCode
from . import db

logger = logging.getLogger(__name__)

register_heif_opener()

# Upload file extension -> the only Pillow decoder allowed for it, so a renamed PNG etc. is rejected.
IMAGE_ALLOWED_FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".heic": "HEIF"}
IMAGE_JPEG_QUALITY = 90
IMAGE_SRGB_PROFILE = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))


def image_normalize(source: BinaryIO, filename: str | None) -> bytes | None:
    """Decode an uploaded .jpg/.jpeg/.heic file and re-encode it as a metadata-free sRGB JPEG,
    center-cropped to a square and shrunk to IMAGE_SIZE x IMAGE_SIZE if larger (never enlarged).

    Returns None when the extension is not allowed or the content is not a decodable image of that type.
    """
    expected_format = IMAGE_ALLOWED_FORMATS.get(PurePath(filename or "").suffix.lower())
    if expected_format is None:
        return None

    try:
        with Image.open(source, formats=[expected_format]) as original:
            # Apply the EXIF orientation to the pixels before the EXIF block is dropped.
            oriented = ImageOps.exif_transpose(original)
            rgb = image_to_srgb(oriented)
            side = min(*rgb.size, IMAGE_SIZE)
            square = ImageOps.fit(rgb, (side, side), Image.Resampling.LANCZOS)
            # A fresh image carries pixels only: no EXIF (GPS, device), XMP, ICC profile or comments.
            clean = Image.frombytes("RGB", square.size, square.tobytes())

        output = BytesIO()
        clean.save(output, format="JPEG", quality=IMAGE_JPEG_QUALITY, optimize=True)
        return output.getvalue()

    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        logger.info("Rejected upload %r: not a decodable %s image", filename, expected_format)
        return None


def image_to_srgb(image: Image.Image) -> Image.Image:
    # Phones often embed a wide-gamut profile (e.g. Display P3). Convert to sRGB so colors survive
    # dropping the profile; without a usable profile the pixels are treated as sRGB already.
    icc_profile = image.info.get("icc_profile")
    if icc_profile:
        try:
            source_profile = ImageCms.ImageCmsProfile(BytesIO(icc_profile))
            return ImageCms.profileToProfile(image, source_profile, IMAGE_SRGB_PROFILE, outputMode="RGB")

        except ImageCms.PyCMSError:
            logger.info("Ignoring unusable ICC profile in upload")

    return image.convert("RGB")


def image_save(data: bytes) -> str | None:
    """Write data to IMAGE_DIR/<uuid>.jpg and return that path relative to IMAGE_DIR."""
    relative_path = f"{uuid4()}.jpg"
    path = IMAGE_DIR / relative_path

    created = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as file:
            created = True
            file.write(data)

    except OSError:
        logger.exception("Failed to save image file")
        if created:
            image_delete(relative_path)

        return None

    return relative_path


def image_delete(relative_path: str) -> bool:
    try:
        (IMAGE_DIR / relative_path).unlink(missing_ok=True)

    except OSError:
        logger.exception("Failed to delete image file")
        return False

    return True


def image_content(image_id: int) -> bytes | StatusCode:
    try:
        row = db.db_get_image(image_id)

    except OverflowError:
        return StatusCode.IMAGE_NOT_FOUND

    except SQLAlchemyError:
        logger.exception("Failed to read image metadata")
        return StatusCode.DATABASE_READ_FAILED

    if row is None:
        return StatusCode.IMAGE_NOT_FOUND

    return image_read(IMAGE_DIR, row.file_name)


def image_read(directory: Path, file_name: str) -> bytes | StatusCode:
    """directory 안의 file_name을 읽는다. directory 밖을 가리키는 이름은 없는 파일로 취급한다."""
    try:
        path = (directory / file_name).resolve()
        if not path.is_relative_to(directory.resolve()):
            return StatusCode.IMAGE_NOT_FOUND

        return path.read_bytes()

    except (FileNotFoundError, NotADirectoryError):
        return StatusCode.IMAGE_NOT_FOUND

    except OSError:
        logger.exception("Failed to read image file")
        return StatusCode.IMAGE_READ_FAILED
