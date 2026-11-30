from io import BytesIO

import pytest
from PIL import Image, ImageCms

from src.modules.image import image_normalize

ORIENTATION = 0x0112
MAKE = 0x010F
GPS_IFD = 0x8825
GPS_LATITUDE_REF, GPS_LATITUDE = 1, 2


def make_exif() -> Image.Exif:
    exif = Image.Exif()
    exif[MAKE] = "SecretPhone"
    gps = exif.get_ifd(GPS_IFD)
    gps[GPS_LATITUDE_REF] = "N"
    gps[GPS_LATITUDE] = (35.0, 53.0, 24.0)
    return exif


def make_photo() -> Image.Image:
    # 40x20: left half red, right half blue, so rotation is observable.
    photo = Image.new("RGB", (40, 20), (0, 0, 255))
    photo.paste((255, 0, 0), (0, 0, 20, 20))
    return photo


def jpeg_with_metadata() -> bytes:
    exif = make_exif()
    exif[ORIENTATION] = 6  # display rotated 90 degrees clockwise
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    out = BytesIO()
    make_photo().save(out, format="JPEG", exif=exif, icc_profile=srgb,
                      xmp=b"<x:xmpmeta>secret-xmp</x:xmpmeta>", comment=b"secret-comment")
    return out.getvalue()


def heic_with_metadata() -> bytes:
    out = BytesIO()
    make_photo().save(out, format="HEIF", exif=make_exif().tobytes())
    return out.getvalue()


def png_bytes() -> bytes:
    out = BytesIO()
    make_photo().save(out, format="PNG")
    return out.getvalue()


def assert_clean_jpeg(data: bytes) -> Image.Image:
    result = Image.open(BytesIO(data))
    assert result.format == "JPEG"
    assert result.mode == "RGB"
    assert not result.getexif()
    for key in ("exif", "icc_profile", "xmp", "comment"):
        assert key not in result.info, key
    for marker in (b"Exif\x00\x00", b"SecretPhone", b"secret-xmp", b"secret-comment", b"ICC_PROFILE"):
        assert marker not in data, marker
    return result


@pytest.mark.parametrize("rendition", ["thumbnail", "large"])
def test_jpeg_metadata_is_removed_and_orientation_applied(rendition):
    normalized = image_normalize(BytesIO(jpeg_with_metadata()), "IMG_0001.jpg")

    result = assert_clean_jpeg(getattr(normalized, rendition))
    # Rotated to 20x40 portrait by the EXIF orientation before it was dropped, then center-cropped.
    assert result.size == (20, 20)
    red, _, blue = result.getpixel((10, 3))  # the red left half is now on top
    assert red > 200 and blue < 60
    red, _, blue = result.getpixel((10, 16))
    assert blue > 200 and red < 60


@pytest.mark.parametrize("filename", ["IMG_0002.HEIC", "img_0002.heic"])
def test_heic_becomes_jpeg_without_metadata(filename):
    normalized = image_normalize(BytesIO(heic_with_metadata()), filename)

    for data in (normalized.thumbnail, normalized.large):
        assert assert_clean_jpeg(data).size == (20, 20)  # 40x20 center-cropped, not enlarged


@pytest.mark.parametrize(
    ("size", "thumbnail", "large"),
    [
        ((2560, 2160), 512, 2048),  # cropped to 2160x2160, both shrunk
        ((2000, 1500), 512, 1500),  # large keeps the 1500 crop
        ((1000, 800), 512, 800),  # large keeps the 800 crop, thumbnail shrinks
        ((600, 2000), 512, 600),
        ((512, 700), 512, 512),  # crop alone reaches 512
        ((300, 200), 200, 200),  # smaller: cropped only, never enlarged
        ((100, 100), 100, 100),
    ],
)
def test_outputs_are_squares_within_their_limits(size, thumbnail, large):
    out = BytesIO()
    Image.new("RGB", size, (200, 100, 50)).save(out, format="JPEG")

    normalized = image_normalize(BytesIO(out.getvalue()), "photo.jpg")
    assert assert_clean_jpeg(normalized.thumbnail).size == (thumbnail, thumbnail)
    assert assert_clean_jpeg(normalized.large).size == (large, large)


@pytest.mark.parametrize("filename", ["photo.JPG", "photo.jpeg", "photo.JPEG"])
def test_jpeg_extension_variants_are_accepted(filename):
    assert image_normalize(BytesIO(jpeg_with_metadata()), filename) is not None


@pytest.mark.parametrize(
    ("content", "filename"),
    [
        (png_bytes(), "photo.png"),  # extension not allowed
        (png_bytes(), "photo.jpg"),  # PNG renamed to .jpg
        (jpeg_with_metadata(), "photo.heic"),  # JPEG renamed to .heic
        (heic_with_metadata(), "photo.jpg"),  # HEIC renamed to .jpg
        (b"not an image", "photo.jpg"),
        (b"", "photo.heic"),
        (jpeg_with_metadata()[:200], "photo.jpg"),  # truncated
        (jpeg_with_metadata(), "photo"),  # no extension
        (jpeg_with_metadata(), None),  # no filename
        (jpeg_with_metadata(), "photo.jpg.exe"),
    ],
)
def test_rejected_uploads(content, filename):
    assert image_normalize(BytesIO(content), filename) is None
