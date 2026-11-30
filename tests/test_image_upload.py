import json
import time
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from shapely.geometry import shape

from src.main import app
from src.modules import area, auth, db, recognition
from src.modules import image as image_module

SECRET = "test-secret-" + "x" * 32
URL = "/api/v1/image/upload"


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    thumbnail_dir, large_dir = tmp_path / "512", tmp_path / "1024"
    monkeypatch.setattr(image_module, "IMAGE_DIR", thumbnail_dir)
    monkeypatch.setattr(image_module, "LARGE_IMAGE_DIR", large_dir)
    return thumbnail_dir, large_dir


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_init = db.db_init
    monkeypatch.setattr(db, "db_init", lambda: db_init(tmp_path / "test.sqlite3"))
    monkeypatch.setattr(auth, "AUTH_SECRET", SECRET)
    monkeypatch.setattr(auth, "GOOGLE_CLIENT_ID", "test-client")

    async def identify(_client, _jpeg):
        return recognition.RecognitionResult(code=0, animalId=1, probability=0.95)

    monkeypatch.setattr(recognition, "recognition_identify", identify)
    with TestClient(app) as client:
        yield client


@pytest.fixture
def me(client) -> db.User:
    user = db.db_create_user("sub-a", "a@knu.ac.kr", "나야")
    assert isinstance(user, db.User)
    return user


@pytest.fixture
def campus():
    feature = area.area_list()["features"][0]
    point = shape(feature["geometry"]).representative_point()
    return {"latitude": point.y, "longitude": point.x, "locationId": feature["properties"]["locationId"]}


def jpeg(size=(1600, 1200)) -> bytes:
    out = BytesIO()
    Image.new("RGB", size, (200, 120, 40)).save(out, format="JPEG")
    return out.getvalue()


def post(client, user, metadata, content: bytes | None = None, filename="cat.jpg"):
    headers = {"Authorization": f"Bearer {auth.auth_create_access_token(user.id)}"} if user else {}
    data = {} if metadata is None else {"metadata": metadata if isinstance(metadata, str) else json.dumps(metadata)}
    files = {"image": (filename, jpeg() if content is None else content, "image/jpeg")}
    return client.post(URL, headers=headers, data=data, files=files)


def meta(campus, **overrides) -> dict:
    return {"latitude": campus["latitude"], "longitude": campus["longitude"], "accuracy": 5.0, **overrides}


def files_in(path) -> list:
    return sorted(p.name for p in path.iterdir()) if path.exists() else []


def assert_nothing_saved(dirs) -> None:
    assert db.db_list_images(since=0) == []
    assert files_in(dirs[0]) == [] and files_in(dirs[1]) == []


def test_upload_saves_row_thumbnail_and_large_copy(client, dirs, me, campus):
    before = int(time.time())
    response = post(client, me, meta(campus))
    after = int(time.time())

    assert response.status_code == 200
    assert response.json() == {"code": 0}

    [(image_id, _, _)] = db.db_list_images(since=0)
    row = db.db_get_image(image_id)
    assert (row.user_id, row.location_id, row.cat_id, row.ai_score) == (me.id, campus["locationId"], 1, 0.95)
    assert before <= row.uploaded_at <= after

    thumbnail_dir, large_dir = dirs
    assert files_in(thumbnail_dir) == files_in(large_dir) == [row.file_name]
    assert Image.open(thumbnail_dir / row.file_name).size == (512, 512)
    assert Image.open(large_dir / row.file_name).size == (1024, 1024)


def test_upload_requires_login(client, dirs, campus):
    response = post(client, None, meta(campus))

    assert response.status_code == 401
    assert response.json() == {"code": 17}
    assert_nothing_saved(dirs)


@pytest.mark.parametrize(
    "metadata",
    [
        None,  # metadata 없음
        "not json",
        {"latitude": 91, "longitude": 128.6, "accuracy": 5.0},
        {"latitude": 35.89, "longitude": 128.6},  # accuracy 없음
        {"latitude": 35.89, "longitude": 128.6, "accuracy": -1},
    ],
)
def test_invalid_metadata_is_422_code_1(client, dirs, me, metadata):
    response = post(client, me, metadata)

    assert response.status_code == 422
    assert response.json() == {"code": 1}
    assert_nothing_saved(dirs)


def test_not_an_image_is_422_code_1(client, dirs, me, campus):
    response = post(client, me, meta(campus), content=b"not an image")

    assert response.status_code == 422
    assert response.json() == {"code": 1}
    assert_nothing_saved(dirs)


def test_accuracy_over_10_meters_is_422_code_6(client, dirs, me, campus):
    response = post(client, me, meta(campus, accuracy=10.01))

    assert response.status_code == 422
    assert response.json() == {"code": 6}
    assert_nothing_saved(dirs)


def test_accuracy_of_exactly_10_meters_is_accepted(client, dirs, me, campus):
    assert post(client, me, meta(campus, accuracy=10.0)).status_code == 200


def test_captured_at_from_old_clients_is_ignored(client, dirs, me, campus):
    assert post(client, me, meta(campus, capturedAt=1795084200)).status_code == 200


def test_outside_campus_is_403_code_2(client, dirs, me):
    response = post(client, me, {"latitude": 0.0, "longitude": 0.0, "accuracy": 5.0})

    assert response.status_code == 403
    assert response.json() == {"code": 2}
    assert_nothing_saved(dirs)


def test_recognition_failure_is_502_code_3(client, dirs, me, campus, monkeypatch):
    async def identify(_client, _jpeg):
        return None

    monkeypatch.setattr(recognition, "recognition_identify", identify)
    response = post(client, me, meta(campus))

    assert response.status_code == 502
    assert response.json() == {"code": 3}
    assert_nothing_saved(dirs)


def test_large_copy_write_failure_removes_thumbnail(client, dirs, me, campus):
    dirs[1].write_bytes(b"")  # 1024 폴더 자리에 파일이 있어 큰 이미지를 쓸 수 없다
    response = post(client, me, meta(campus))

    assert response.status_code == 500
    assert response.json() == {"code": 4}
    assert db.db_list_images(since=0) == []
    assert files_in(dirs[0]) == []


def test_database_failure_removes_both_files(client, dirs, me, campus, monkeypatch):
    monkeypatch.setattr(db, "db_save_image", lambda **_: None)
    response = post(client, me, meta(campus))

    assert response.status_code == 500
    assert response.json() == {"code": 5}
    assert files_in(dirs[0]) == [] and files_in(dirs[1]) == []
