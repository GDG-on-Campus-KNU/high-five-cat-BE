from uuid import uuid4

import pytest
from sqlalchemy.exc import OperationalError

from src.modules import db


@pytest.fixture
def image_dir(image_dirs):
    path, _ = image_dirs
    path.mkdir()
    return path


def save_image(file_name: str | None = None) -> db.Image:
    user = db.db_get_user_by_google_sub("sub-a") or db.db_create_user("sub-a", "a@knu.ac.kr", "나야")
    saved = db.db_save_image(
        user_id=user.id,
        location_id=1,
        file_name=file_name or f"{uuid4()}.jpg",
        cat_id=1,
        ai_score=0.9,
    )
    assert saved is not None
    return saved


def url(image_id: int | str) -> str:
    return f"/api/v1/image/content/{image_id}"


def test_returns_thumbnail_as_attachment(client, image_dir):
    saved = save_image()
    data = b"\xff\xd8thumbnail\xff\xd9"
    (image_dir / saved.file_name).write_bytes(data)

    response = client.get(url(saved.id))

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"] == "attachment"
    assert response.content == data


@pytest.mark.parametrize("image_id", ["999", str(2**70)])
def test_unknown_id_is_404_code_8(client, image_id):
    response = client.get(url(image_id))

    assert response.status_code == 404
    assert response.json() == {"code": 8}


def test_missing_file_is_404_code_8(client, image_dir):
    saved = save_image()

    response = client.get(url(saved.id))

    assert response.status_code == 404
    assert response.json() == {"code": 8}


@pytest.mark.parametrize("image_id", ["abc", "-1", "1.5"])
def test_invalid_id_is_422_code_9(client, image_id):
    response = client.get(url(image_id))

    assert response.status_code == 422
    assert response.json() == {"code": 9}


def test_unreadable_file_is_404_code_10(client, image_dir):
    saved = save_image()
    (image_dir / saved.file_name).mkdir()  # 파일 자리에 폴더가 있어 읽기 실패

    response = client.get(url(saved.id))

    assert response.status_code == 404
    assert response.json() == {"code": 10}


def test_database_failure_is_500_code_7(client, monkeypatch):
    def broken():
        raise OperationalError("SELECT", {}, Exception("disk I/O error"))

    monkeypatch.setattr(db, "_session", broken)
    response = client.get(url(1))

    assert response.status_code == 500
    assert response.json() == {"code": 7}
