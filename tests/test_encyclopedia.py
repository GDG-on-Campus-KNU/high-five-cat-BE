import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest
from sqlalchemy import update
from sqlalchemy.exc import OperationalError

from src.modules import auth, db

URL = "/api/v1/encyclopedia/list"


@pytest.fixture(autouse=True)
def catalog(client):
    with db._session() as session, session.begin():
        for cat in (
            db.Cat(cat_id=1, cat_name="치즈", species="고양이"),
            db.Cat(cat_id=2, cat_name="콩이", species="고양이"),
            db.Cat(cat_id=3, cat_name="나비", species="고양이"),
        ):
            session.merge(cat)


def make_user(sub: str, nickname: str) -> db.User:
    user = db.db_create_user(sub, f"{sub}@knu.ac.kr", nickname)
    assert isinstance(user, db.User)
    return user


def photo(user: db.User, cat_id: int, uploaded_at: int, location_id: int = 1) -> int:
    image = db.db_save_image(
        user_id=user.id,
        location_id=location_id,
        file_name=f"{uuid4()}.jpg",
        cat_id=cat_id,
        ai_score=0.9,
    )
    assert image is not None
    with db._session() as session, session.begin():
        session.execute(update(db.Image).where(db.Image.id == image.id).values(uploaded_at=uploaded_at))
    return image.id


def bearer(user: db.User) -> dict:
    return {"Authorization": f"Bearer {auth.auth_create_access_token(user.id)}"}


def test_lists_all_cats_with_my_photos_newest_first_and_undiscovered_marked(client):
    me = make_user("sub-a", "나야")
    other = make_user("sub-b", "남이")
    cheese_old = photo(me, 1, 1000, location_id=1)
    cheese_new = photo(me, 1, 2000, location_id=2)
    kong = photo(me, 2, 1500, location_id=3)
    photo(other, 1, 4000)  # 남의 치즈 사진은 내 photos에 없다
    photo(other, 3, 4000)  # 남만 찾은 나비는 내 도감에서 미발견 상태다

    response = client.get(URL, headers=bearer(me))

    assert response.status_code == 200
    items = response.json()
    assert items[:3] == [
        {
            "animalId": 1,
            "name": "치즈",
            "species": "고양이",
            "discovered": True,
            "photos": [
                {"imageId": cheese_new, "uploadedAt": 2000, "locationId": 2},
                {"imageId": cheese_old, "uploadedAt": 1000, "locationId": 1},
            ],
        },
        {
            "animalId": 2,
            "name": "콩이",
            "species": "고양이",
            "discovered": True,
            "photos": [{"imageId": kong, "uploadedAt": 1500, "locationId": 3}],
        },
        {
            "animalId": 3,
            "name": "나비",
            "species": "고양이",
            "discovered": False,
            "photos": [],
        },
    ]
    assert all(item["discovered"] is False and item["photos"] == [] for item in items[3:])


def test_same_upload_time_puts_larger_image_id_first(client):
    me = make_user("sub-a", "나야")
    first = photo(me, 1, 1000)
    second = photo(me, 1, 1000)

    entry = client.get(URL, headers=bearer(me)).json()[0]

    assert "thumbnailImageId" not in entry
    assert entry["discovered"] is True
    assert [p["imageId"] for p in entry["photos"]] == [second, first]


def test_nothing_discovered_lists_all_catalog_cats_as_undiscovered(client):
    me = make_user("sub-a", "나야")

    response = client.get(URL, headers=bearer(me))

    assert response.status_code == 200
    items = response.json()
    assert len(items) == 6
    assert all(item["discovered"] is False and item["photos"] == [] for item in items)


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer not-a-token"}])
def test_requires_login(client, headers):
    response = client.get(URL, headers=headers)

    assert response.status_code == 401
    assert response.json() == {"code": 17}


@pytest.mark.parametrize("path", [URL, "/api/v1/encyclopedia/invalid-id"])
def test_rejects_token_for_user_missing_from_database(client, path):
    token = auth.auth_create_access_token(999)

    response = client.get(path, headers={"Authorization": f"Bearer {token}"})

    assert (response.status_code, response.json()) == (401, {"code": 17})


def test_database_failure_is_500_code_7(client, monkeypatch):
    me = make_user("sub-a", "나야")

    def broken(_user_id):
        raise OperationalError("SELECT", {}, Exception("disk I/O error"))

    monkeypatch.setattr(db, "db_list_encyclopedia", broken)
    response = client.get(URL, headers=bearer(me))

    assert response.status_code == 500
    assert response.json() == {"code": 7}


# ── GET /encyclopedia/{imageId} ────────────────────────


@pytest.fixture
def large_dir(image_dirs):
    _, path = image_dirs
    path.mkdir()
    return path


def store_large(large_dir, image_id: int, data: bytes = b"\xff\xd8large-jpeg\xff\xd9") -> bytes:
    (large_dir / db.db_get_image(image_id).file_name).write_bytes(data)
    return data


def large_url(image_id: int | str) -> str:
    return f"/api/v1/encyclopedia/{image_id}"


def test_old_representative_photo_uses_encyclopedia_image_route(client, large_dir):
    owner = make_user("sub-a", "나야")
    other = make_user("sub-b", "남이")
    image_id = photo(owner, 1, db.now() - 3601)
    data = store_large(large_dir, image_id)
    listing = client.get(URL, headers=bearer(owner))
    assert listing.status_code == 200
    representative_id = listing.json()[0]["photos"][0]["imageId"]
    assert representative_id == image_id

    public = client.get(f"/api/v1/image/content/{representative_id}")
    assert (public.status_code, public.json()) == (404, {"code": 8})

    url = large_url(representative_id)
    response = client.get(url, headers=bearer(owner))
    assert (response.status_code, response.content) == (200, data)
    assert response.headers["content-type"] == "image/jpeg"
    response = client.get(url, headers=bearer(other))
    assert (response.status_code, response.json()) == (404, {"code": 8})
    response = client.get(url)
    assert (response.status_code, response.json()) == (401, {"code": 17})


def test_returns_my_large_image_as_jpeg(client, large_dir):
    me = make_user("sub-a", "나야")
    image_id = photo(me, 1, 1000)
    data = store_large(large_dir, image_id)

    response = client.get(large_url(image_id), headers=bearer(me))

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content == data


def test_other_users_photo_is_not_found(client, large_dir):
    me = make_user("sub-a", "나야")
    other = make_user("sub-b", "남이")
    image_id = photo(other, 1, 1000)
    store_large(large_dir, image_id)

    response = client.get(large_url(image_id), headers=bearer(me))

    assert response.status_code == 404
    assert response.json() == {"code": 8}


def test_legacy_photo_without_registered_cat_is_not_in_my_encyclopedia(client, large_dir, tmp_path):
    me = make_user("sub-a", "나야")
    image_id = photo(me, 1, 1000)
    store_large(large_dir, image_id)
    with closing(sqlite3.connect(tmp_path / "test.sqlite3")) as connection, connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("UPDATE images SET cat_id = 99 WHERE id = ?", (image_id,))

    listing = client.get(URL, headers=bearer(me))
    assert listing.status_code == 200
    assert all(item["discovered"] is False and item["photos"] == [] for item in listing.json())
    assert 99 not in {item["animalId"] for item in listing.json()}
    response = client.get(large_url(image_id), headers=bearer(me))

    assert response.status_code == 404
    assert response.json() == {"code": 8}


def test_missing_large_file_is_not_found(client, large_dir):
    me = make_user("sub-a", "나야")
    image_id = photo(me, 1, 1000)

    response = client.get(large_url(image_id), headers=bearer(me))

    assert response.status_code == 404
    assert response.json() == {"code": 8}


@pytest.mark.parametrize("image_id", ["999", str(2**70)])
def test_unknown_image_id_is_not_found(client, large_dir, image_id):
    me = make_user("sub-a", "나야")

    response = client.get(large_url(image_id), headers=bearer(me))

    assert response.status_code == 404
    assert response.json() == {"code": 8}


@pytest.mark.parametrize("image_id", ["abc", "-1", "1.5"])
def test_invalid_image_id_is_422(client, large_dir, image_id):
    me = make_user("sub-a", "나야")

    response = client.get(large_url(image_id), headers=bearer(me))

    assert response.status_code == 422
    assert response.json() == {"code": 9}


def test_unreadable_large_file_is_404_code_10(client, large_dir):
    me = make_user("sub-a", "나야")
    image_id = photo(me, 1, 1000)
    (large_dir / db.db_get_image(image_id).file_name).mkdir()  # 파일 자리에 폴더가 있어 읽기 실패

    response = client.get(large_url(image_id), headers=bearer(me))

    assert response.status_code == 404
    assert response.json() == {"code": 10}


def test_large_image_requires_login(client, large_dir):
    response = client.get(large_url(1))

    assert response.status_code == 401
    assert response.json() == {"code": 17}


def test_large_image_database_failure_is_500_code_7(client, large_dir, monkeypatch):
    me = make_user("sub-a", "나야")

    def broken(_image_id, _user_id):
        raise OperationalError("SELECT", {}, Exception("disk I/O error"))

    monkeypatch.setattr(db, "db_get_encyclopedia_image_path", broken)
    response = client.get(large_url(1), headers=bearer(me))

    assert response.status_code == 500
    assert response.json() == {"code": 7}
