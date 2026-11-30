from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.exc import OperationalError

from src.api.router import router
from src.modules import db

URL = "/api/v1/image/list"


@pytest.fixture(autouse=True)
def database(tmp_path):
    assert db.db_init(tmp_path / "test.sqlite3")
    with db._session() as session, session.begin():
        session.add(db.Cat(cat_id=1, cat_name="치즈", species="고양이"))


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def make_user(sub: str, nickname: str) -> db.User:
    user = db.db_create_user(sub, f"{sub}@knu.ac.kr", nickname)
    assert isinstance(user, db.User)
    return user


def photo(user: db.User, cat_id: int | None, uploaded_at: int, location_id: int) -> int:
    saved = db.db_save_image(
        user_id=user.id,
        location_id=location_id,
        file_name=f"{uuid4()}.jpg",
        cat_id=cat_id,
        ai_score=0.9,
    )
    assert saved is not None
    with db._session() as session, session.begin():
        session.execute(update(db.Image).where(db.Image.id == saved.id).values(uploaded_at=uploaded_at))
    return saved.id


def test_lists_every_photo_oldest_first(client):
    me = make_user("sub-a", "나야")
    other = make_user("sub-b", "남이")
    newest = photo(me, 1, 3000, location_id=2)
    oldest = photo(other, None, 1000, location_id=1)  # 모르는 고양이, 남의 사진도 포함
    middle = photo(other, 1, 2000, location_id=3)

    response = client.get(URL)

    assert response.status_code == 200
    assert response.json() == [
        {"id": oldest, "uploadedAt": 1000, "locationId": 1},
        {"id": middle, "uploadedAt": 2000, "locationId": 3},
        {"id": newest, "uploadedAt": 3000, "locationId": 2},
    ]


def test_same_upload_time_lists_smaller_id_first(client):
    me = make_user("sub-a", "나야")
    first = photo(me, 1, 1000, location_id=1)
    second = photo(me, 1, 1000, location_id=1)

    assert [item["id"] for item in client.get(URL).json()] == [first, second]


def test_no_photos_is_empty_list(client):
    response = client.get(URL)

    assert response.status_code == 200
    assert response.json() == []


def test_database_failure_is_500_code_7(client, monkeypatch):
    def broken(_since):
        raise OperationalError("SELECT", {}, Exception("disk I/O error"))

    monkeypatch.setattr(db, "db_list_recent_images", broken)
    response = client.get(URL)

    assert response.status_code == 500
    assert response.json() == {"code": 7}
