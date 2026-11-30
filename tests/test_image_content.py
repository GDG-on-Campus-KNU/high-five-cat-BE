from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from src.api.router import router
from src.modules import db
from src.modules import image as image_module


@pytest.fixture(autouse=True)
def database(tmp_path):
    assert db.db_init(tmp_path / "test.sqlite3")


@pytest.fixture
def image_dir(tmp_path, monkeypatch):
    path = tmp_path / "512"
    path.mkdir()
    monkeypatch.setattr(image_module, "IMAGE_DIR", path)
    return path


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def save_image(file_name: str | None = None) -> db.Image:
    user = db.db_get_user_by_google_sub("sub-a") or db.db_create_user("sub-a", "a@knu.ac.kr", "나야")
    saved = db.db_save_image(
        user_id=user.id,
        location_id=1,
        file_name=file_name or f"{uuid4()}.jpg",
        cat_id=None,
        ai_score=None,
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
def test_unknown_id_is_404_code_8(client, image_dir, image_id):
    response = client.get(url(image_id))

    assert response.status_code == 404
    assert response.json() == {"code": 8}


def test_missing_file_is_404_code_8(client, image_dir):
    saved = save_image()

    response = client.get(url(saved.id))

    assert response.status_code == 404
    assert response.json() == {"code": 8}


@pytest.mark.parametrize("image_id", ["abc", "-1", "1.5"])
def test_invalid_id_is_422_code_9(client, image_dir, image_id):
    response = client.get(url(image_id))

    assert response.status_code == 422
    assert response.json() == {"code": 9}


def test_file_name_outside_image_dir_is_not_served(client, image_dir, tmp_path):
    (tmp_path / "outside.jpg").write_bytes(b"secret")
    saved = save_image("../outside.jpg")

    response = client.get(url(saved.id))

    assert response.status_code == 404
    assert response.json() == {"code": 8}


def test_unreadable_file_is_404_code_10(client, image_dir):
    saved = save_image()
    (image_dir / saved.file_name).mkdir()  # 파일 자리에 폴더가 있어 읽기 실패

    response = client.get(url(saved.id))

    assert response.status_code == 404
    assert response.json() == {"code": 10}


def test_database_failure_is_404_code_7(client, image_dir, monkeypatch):
    def broken(_image_id):
        raise OperationalError("SELECT", {}, Exception("disk I/O error"))

    monkeypatch.setattr(db, "db_get_image", broken)
    response = client.get(url(1))

    assert response.status_code == 404
    assert response.json() == {"code": 7}
