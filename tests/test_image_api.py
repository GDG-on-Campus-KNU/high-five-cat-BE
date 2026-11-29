import json
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from src.config import StatusCode
from src.main import app
from src.modules import auth, db, image


@pytest.fixture
def client(tmp_path, monkeypatch):
    database_path = tmp_path / "cat.sqlite3"
    db_init = db.db_init
    monkeypatch.setattr(db, "db_init", lambda: db_init(database_path))
    monkeypatch.setattr(image, "IMAGE_DIR", tmp_path / "512")
    monkeypatch.setattr(auth, "AUTH_SECRET", "test-auth-secret-" + "x" * 32)
    monkeypatch.setattr(auth, "GOOGLE_CLIENT_ID", "test-client")
    with TestClient(app) as client:
        yield client


def upload(client, headers=None):
    photo = BytesIO()
    Image.new("RGB", (30, 20)).save(photo, format="JPEG")
    return client.post(
        "/api/v1/image/upload",
        data={"metadata": json.dumps({"latitude": 35.89045575, "longitude": 128.612157, "accuracy": 8})},
        files={"image": ("cat.jpg", photo.getvalue(), "image/jpeg")},
        headers=headers,
    )


def test_authenticated_upload_is_immediately_listed_and_readable(client):
    response = upload(client)
    assert (response.status_code, response.json()) == (401, {"code": StatusCode.UNAUTHORIZED})
    assert client.get("/api/v1/image/list").json() == []

    signup_token = auth.auth_create_signup_token("google-sub", "cat@knu.ac.kr")
    signup = client.post(
        "/api/v1/auth/signup", json={"signupToken": signup_token, "nickname": "테스트"}
    ).json()
    response = upload(client, headers={"Authorization": f"Bearer {signup['accessToken']}"})
    assert (response.status_code, response.json()) == (200, {"code": StatusCode.SUCCESS})

    items = client.get("/api/v1/image/list").json()
    assert len(items) == 1
    row = db.db_get_image(items[0]["id"])
    assert row.user_id == signup["user"]["id"]
    assert row.cat_id is None
    assert row.ai_score is None
    assert items == [{"id": row.id, "uploadedAt": row.uploaded_at, "locationId": 1}]

    response = client.get(f"/api/v1/image/content/{row.id}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/octet-stream"
    with Image.open(BytesIO(response.content)) as photo:
        assert (photo.format, photo.size) == ("JPEG", (20, 20))


def test_upload_cleans_up_the_file_when_saving_metadata_fails(client, monkeypatch):
    user = db.db_create_user("google-sub", "cat@knu.ac.kr", "테스트")
    headers = {"Authorization": f"Bearer {auth.auth_create_access_token(user.id)}"}
    monkeypatch.setattr(db, "db_save_image", lambda **kwargs: None)

    response = upload(client, headers)

    assert (response.status_code, response.json()) == (500, {"code": StatusCode.DATABASE_SAVE_FAILED})
    assert list(image.IMAGE_DIR.glob("*.jpg")) == []
    assert client.get("/api/v1/image/list").json() == []
