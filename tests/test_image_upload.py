import json
import time
from io import BytesIO

import pytest
from PIL import Image
from shapely.geometry import shape

from src.api.image import image_parse_metadata
from src.config import CAT_CATALOG
from src.modules import area, auth, db

URL = "/api/v1/image/upload"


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


def assert_nothing_saved(image_dirs) -> None:
    assert db.db_list_images(since=0) == []
    assert files_in(image_dirs[0]) == [] and files_in(image_dirs[1]) == []


def test_upload_saves_both_image_versions_with_metadata(client, image_dirs, me, campus):
    before = int(time.time())
    response = post(client, me, meta(campus))
    after = int(time.time())

    assert response.status_code == 200
    [(image_id, _, _, _, _)] = db.db_list_images(since=0)
    assert response.json() == {"code": 0, "imageId": image_id, "animalId": 1}
    row = db.db_get_image(image_id)
    assert (row.user_id, row.location_id, row.cat_id, row.ai_score) == (me.id, campus["locationId"], 1, 0.95)
    assert before <= row.uploaded_at <= after

    thumbnail_dir, large_dir = image_dirs
    assert files_in(thumbnail_dir) == files_in(large_dir) == [row.file_name]


def test_upload_without_login_appears_in_public_list_only(client, image_dirs, me, campus):
    response = post(client, None, meta(campus))

    assert response.status_code == 200
    [(image_id, uploaded_at, location_id, cat_id, cat_name)] = db.db_list_images(since=0)
    assert response.json() == {"code": 0, "imageId": image_id, "animalId": 1}
    row = db.db_get_image(image_id)
    assert (row.user_id, row.location_id, row.cat_id) == (None, campus["locationId"], 1)

    public_list = client.get("/api/v1/image/list")
    assert public_list.status_code == 200
    assert public_list.json() == [
        {
            "imageId": image_id,
            "uploadedAt": uploaded_at,
            "locationId": location_id,
            "animalId": cat_id,
            "name": CAT_CATALOG[1],
        }
    ]
    assert client.get(f"/api/v1/image/content/{image_id}").status_code == 200

    me_headers = {"Authorization": f"Bearer {auth.auth_create_access_token(me.id)}"}
    enc_items = client.get("/api/v1/encyclopedia/list", headers=me_headers).json()
    assert all(item["discovered"] is False and item["photos"] == [] for item in enc_items)
    enc_image = client.get(f"/api/v1/encyclopedia/{image_id}", headers=me_headers)
    assert (enc_image.status_code, enc_image.json()) == (404, {"code": 8})


def test_upload_rejects_invalid_authorization_header(client, image_dirs, campus):
    response = client.post(
        URL,
        headers={"Authorization": "Bearer invalid-token"},
        data={"metadata": json.dumps(meta(campus))},
        files={"image": ("cat.jpg", jpeg(), "image/jpeg")},
    )

    assert response.status_code == 401
    assert response.json() == {"code": 17}
    assert_nothing_saved(image_dirs)


@pytest.mark.parametrize(
    "metadata",
    [
        "not json",
        '{"latitude": 91, "longitude": 128.6, "accuracy": 5.0}',
        '{"latitude": 35.89, "longitude": 128.6}',
        '{"latitude": 35.89, "longitude": 128.6, "accuracy": -1}',
        '{"latitude": "35.89", "longitude": 128.6, "accuracy": 8}',
        '{"latitude": 35.89, "longitude": "128.6", "accuracy": 8}',
        '{"latitude": 35.89, "longitude": 128.6, "accuracy": "8"}',
        '{"latitude": 35.89, "longitude": 128.6, "accuracy": true}',
        '{"latitude": 35.89, "longitude": 128.6, "accuracy": 1e999}',
    ],
)
def test_parse_metadata_rejects_invalid_values(metadata):
    assert image_parse_metadata(metadata) is None


@pytest.mark.parametrize("metadata", [None, "not json"], ids=["missing", "malformed"])
def test_invalid_metadata_is_422_code_1(client, image_dirs, me, metadata):
    response = post(client, me, metadata)

    assert response.status_code == 422
    assert response.json() == {"code": 1}
    assert_nothing_saved(image_dirs)


def test_multipart_without_boundary_is_422_code_1(client, image_dirs, me):
    response = client.post(
        URL,
        headers={
            "Authorization": f"Bearer {auth.auth_create_access_token(me.id)}",
            "Content-Type": "multipart/form-data",
        },
        content=b"missing boundary",
    )

    assert (response.status_code, response.json()) == (422, {"code": 1})
    assert_nothing_saved(image_dirs)


def test_not_an_image_is_422_code_1(client, image_dirs, me, campus):
    response = post(client, me, meta(campus), content=b"not an image")

    assert response.status_code == 422
    assert response.json() == {"code": 1}
    assert_nothing_saved(image_dirs)


def test_accuracy_over_50_meters_is_422_code_6(client, image_dirs, me, campus):
    response = post(client, me, meta(campus, accuracy=50.01))

    assert response.status_code == 422
    assert response.json() == {"code": 6}
    assert_nothing_saved(image_dirs)


def test_accuracy_of_exactly_50_meters_is_accepted(client, image_dirs, me, campus):
    assert post(client, me, meta(campus, accuracy=50.0)).status_code == 200


def test_captured_at_from_old_clients_is_ignored(client, image_dirs, me, campus):
    assert post(client, me, meta(campus, capturedAt=1795084200)).status_code == 200


def test_outside_campus_is_403_code_2(client, image_dirs, me):
    response = post(client, me, {"latitude": 0.0, "longitude": 0.0, "accuracy": 5.0})

    assert response.status_code == 403
    assert response.json() == {"code": 2}
    assert_nothing_saved(image_dirs)


def test_file_write_failure_is_500_code_4(client, image_dirs, me, campus):
    _, large_dir = image_dirs
    large_dir.write_bytes(b"")

    response = post(client, me, meta(campus))

    assert (response.status_code, response.json()) == (500, {"code": 4})
    assert db.db_list_images(since=0) == []


def test_database_failure_removes_both_files(client, image_dirs, me, campus, monkeypatch):
    monkeypatch.setattr(db, "db_save_image", lambda **_: None)
    response = post(client, me, meta(campus))

    assert response.status_code == 500
    assert response.json() == {"code": 5}
    assert files_in(image_dirs[0]) == [] and files_in(image_dirs[1]) == []
