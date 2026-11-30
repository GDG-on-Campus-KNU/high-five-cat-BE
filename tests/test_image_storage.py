import pytest

from src.config import StatusCode
from src.modules.image import NormalizedImage, image_read, image_save


def test_image_save_removes_thumbnail_if_large_copy_cannot_be_written(image_dirs):
    thumbnail_dir, large_dir = image_dirs
    large_dir.write_bytes(b"")

    result = image_save(NormalizedImage(thumbnail=b"thumbnail", large=b"large"))

    assert result is None
    assert list(thumbnail_dir.iterdir()) == []
    assert large_dir.is_file()


@pytest.mark.parametrize("file_name", ["../outside.jpg", "symlink.jpg"])
def test_image_read_rejects_paths_outside_its_directory(tmp_path, file_name):
    directory = tmp_path / "images"
    directory.mkdir()
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(b"secret")
    (directory / "symlink.jpg").symlink_to(outside)

    assert image_read(directory, file_name) == StatusCode.IMAGE_NOT_FOUND
