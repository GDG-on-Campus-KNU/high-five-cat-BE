from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from src.main import app
from src.modules import auth, db

URL = "/api/v1/image/list"
NOW = 5000


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_init = db.db_init
    monkeypatch.setattr(db, "db_init", lambda: db_init(tmp_path / "test.sqlite3"))
    monkeypatch.setattr(db, "now", lambda: NOW)
    monkeypatch.setattr(auth, "AUTH_SECRET", "test-secret-" + "x" * 32)
    monkeypatch.setattr(auth, "GOOGLE_CLIENT_ID", "test-client")
    with TestClient(app) as client:
        yield client


def make_user(sub: str, nickname: str) -> db.User:
    user = db.db_create_user(sub, f"{sub}@knu.ac.kr", nickname)
    assert isinstance(user, db.User)
    return user


def photo(user: db.User, cat_id: int, uploaded_at: int, location_id: int) -> int:
    saved = db.db_save_image(
        user_id=user.id,
        location_id=location_id,
        file_name=f"{uuid4()}.jpg",
        cat_id=cat_id,
        ai_score=0.9,
        uploaded_at=uploaded_at,
    )
    assert saved is not None
    return saved.id


def test_lists_recent_photos_newest_first(client):
    me = make_user("sub-a", "나야")
    other = make_user("sub-b", "남이")
    newest = photo(me, 1, 3000, location_id=2)
    photo(other, 1, 1000, location_id=1)
    middle = photo(other, 1, 2000, location_id=3)

    response = client.get(URL)

    assert response.status_code == 200
    assert response.json() == [
        {"id": newest, "uploadedAt": 3000, "locationId": 2},
        {"id": middle, "uploadedAt": 2000, "locationId": 3},
    ]


def test_same_upload_time_lists_larger_id_first(client):
    me = make_user("sub-a", "나야")
    first = photo(me, 1, NOW, location_id=1)
    second = photo(me, 1, NOW, location_id=1)

    assert [item["id"] for item in client.get(URL).json()] == [second, first]


def test_no_photos_is_empty_list(client):
    response = client.get(URL)

    assert response.status_code == 200
    assert response.json() == []


def test_database_failure_is_500_code_7(client, monkeypatch):
    def broken():
        raise OperationalError("SELECT", {}, Exception("disk I/O error"))

    monkeypatch.setattr(db, "_session", broken)
    response = client.get(URL)

    assert response.status_code == 500
    assert response.json() == {"code": 7}
