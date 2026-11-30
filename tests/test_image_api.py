import asyncio
import json
from io import BytesIO
from threading import Event

import httpx2
import pytest
from anyio.to_thread import current_default_thread_limiter
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.exc import OperationalError

from mocks import ai_server
from src import main
from src.api import image as image_api
from src.config import StatusCode
from src.modules import auth, db, image, recognition

ANIMAL_IDS = frozenset({1, 2, 3, 4, 5})
MIN_PROBABILITY = 0.8


@pytest.fixture
def configured_apps(tmp_path, monkeypatch):
    database_path = tmp_path / "cat.sqlite3"
    db_init = db.db_init
    monkeypatch.setattr(db, "db_init", lambda: db_init(database_path))
    monkeypatch.setattr(image, "IMAGE_DIR", tmp_path / "512")
    monkeypatch.setattr(image, "LARGE_IMAGE_DIR", tmp_path / "1024")
    monkeypatch.setattr(auth, "AUTH_SECRET", "test-auth-secret-" + "x" * 32)
    monkeypatch.setattr(auth, "GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setattr(recognition, "AI_BASE_URL", "http://127.0.0.1:8001")
    monkeypatch.setattr(recognition, "AI_SERVICE_TOKEN", "ai-token")
    monkeypatch.setattr(recognition, "AI_ANIMAL_IDS", ANIMAL_IDS)
    monkeypatch.setattr(image_api, "AI_MIN_PROBABILITY", MIN_PROBABILITY)
    monkeypatch.setattr(ai_server, "AI_SERVICE_TOKEN", "ai-token")
    monkeypatch.setattr(ai_server, "AI_ANIMAL_IDS", ANIMAL_IDS)
    monkeypatch.setattr(ai_server, "AI_MIN_PROBABILITY", MIN_PROBABILITY)
    monkeypatch.setattr(ai_server, "FAKE_AI_COLD_BOOT_SECONDS", 0)
    monkeypatch.setattr(ai_server, "FAKE_AI_INFERENCE_SECONDS", 0)

    def ai_client(**kwargs):
        return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=ai_server.app), **kwargs)

    monkeypatch.setattr(main, "AsyncClient", ai_client)


@pytest.fixture
def client(configured_apps):
    with TestClient(ai_server.app), TestClient(main.app) as client:
        yield client


@pytest.fixture
def headers(client):
    user = db.db_create_user("google-sub", "cat@knu.ac.kr", "테스트")
    return {"Authorization": f"Bearer {auth.auth_create_access_token(user.id)}"}


def upload(client, headers=None):
    photo = BytesIO()
    Image.new("RGB", (30, 20)).save(photo, format="JPEG")
    return client.post(
        "/api/v1/image/upload",
        data={"metadata": json.dumps({"latitude": 35.89045575, "longitude": 128.612157, "accuracy": 8})},
        files={"image": ("cat.jpg", photo.getvalue(), "image/jpeg")},
        headers=headers,
    )


def store_photo(user_id, uploaded_at, filename):
    image.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (20, 20)).save(image.IMAGE_DIR / filename, format="JPEG")
    row = db.db_save_image(
        user_id=user_id,
        location_id=1,
        file_name=filename,
        cat_id=1,
        ai_score=0.9,
        uploaded_at=uploaded_at,
    )
    assert row is not None
    return row


def test_public_images_expire_after_one_hour(client, monkeypatch):
    now = 1796000000
    monkeypatch.setattr(db, "now", lambda: now)
    user = db.db_create_user("photo-owner", "owner@knu.ac.kr", "사진 주인")
    expired = store_photo(user.id, now - 3601, "expired.jpg")
    boundary = store_photo(user.id, now - 3600, "boundary.jpg")
    latest = store_photo(user.id, now, "latest.jpg")
    same_second = store_photo(user.id, now, "same-second.jpg")

    listing = client.get("/api/v1/image/list")
    assert listing.status_code == 200
    assert listing.json() == [
        {"id": row.id, "uploadedAt": row.uploaded_at, "locationId": 1}
        for row in (same_second, latest, boundary)
    ]
    assert client.get(f"/api/v1/image/content/{boundary.id}").status_code == 200
    response = client.get(f"/api/v1/image/content/{expired.id}")
    assert (response.status_code, response.json()) == (404, {"code": StatusCode.IMAGE_NOT_FOUND})

    now += 1
    response = client.get(f"/api/v1/image/content/{boundary.id}")
    assert (response.status_code, response.json()) == (404, {"code": StatusCode.IMAGE_NOT_FOUND})
    assert [item["id"] for item in client.get("/api/v1/image/list").json()] == [
        same_second.id, latest.id
    ]
    assert db.db_get_image(boundary.id) is not None
    assert (image.IMAGE_DIR / boundary.file_name).is_file()


def test_concurrent_image_lists_wait_before_borrowing_a_thread(configured_apps, monkeypatch):
    async def run():
        async with (
            main.app.router.lifespan_context(main.app),
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=main.app), base_url="http://backend.test"
            ) as backend,
        ):
            loop = asyncio.get_running_loop()
            entered_db = asyncio.Event()
            waiting_for_slot = asyncio.Event()
            release_db = Event()
            slots = main.app.state.image_list_slots
            acquire = slots.acquire

            async def observe_acquire():
                if slots.locked():
                    waiting_for_slot.set()
                return await acquire()

            def list_images(*, since):
                loop.call_soon_threadsafe(entered_db.set)
                assert release_db.wait(timeout=3)
                return []

            monkeypatch.setattr(slots, "acquire", observe_acquire)
            monkeypatch.setattr(db, "db_list_images", list_images)

            async with asyncio.timeout(3), asyncio.TaskGroup() as tasks:
                try:
                    first = tasks.create_task(backend.get("/api/v1/image/list"))
                    await entered_db.wait()
                    second = tasks.create_task(backend.get("/api/v1/image/list"))
                    await waiting_for_slot.wait()
                    limiter = current_default_thread_limiter().statistics()
                    assert (limiter.borrowed_tokens, limiter.tasks_waiting) == (1, 0)
                finally:
                    release_db.set()

            assert first.result().json() == second.result().json() == []

    asyncio.run(run())


def test_authenticated_upload_saves_fake_ai_result_and_is_readable(client, monkeypatch):
    monkeypatch.setattr(ai_server, "uniform", lambda lower, upper: lower)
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
    assert row.cat_id in ANIMAL_IDS
    assert row.ai_score == MIN_PROBABILITY
    assert items == [{"id": row.id, "uploadedAt": row.uploaded_at, "locationId": 1}]

    response = client.get(f"/api/v1/image/content/{row.id}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/octet-stream"
    with Image.open(BytesIO(response.content)) as photo:
        assert (photo.format, photo.size) == ("JPEG", (20, 20))


def test_upload_cleans_up_the_file_when_saving_metadata_fails(client, headers, monkeypatch):
    monkeypatch.setattr(db, "db_save_image", lambda **kwargs: None)

    response = upload(client, headers)

    assert (response.status_code, response.json()) == (500, {"code": StatusCode.DATABASE_SAVE_FAILED})
    assert list(image.IMAGE_DIR.glob("*.jpg")) == []
    assert client.get("/api/v1/image/list").json() == []


def test_upload_rejects_a_text_image_field_with_code_1(client, headers):
    response = client.post(
        "/api/v1/image/upload", headers=headers, files={"image": (None, "not a file")}
    )
    assert (response.status_code, response.json()) == (422, {"code": StatusCode.INVALID_UPLOAD})


@pytest.mark.parametrize(
    ("method", "path", "operation", "code"),
    [
        ("POST", "/auth/google", "db_get_user_by_google_sub", StatusCode.DATABASE_READ_FAILED),
        ("POST", "/auth/signup", "db_create_user", StatusCode.DATABASE_SAVE_FAILED),
        ("GET", "/auth/me", "db_get_user", StatusCode.DATABASE_READ_FAILED),
        ("GET", "/encyclopedia/list", "db_get_user", StatusCode.DATABASE_READ_FAILED),
    ],
)
def test_auth_database_failure_returns_json(client, headers, monkeypatch, method, path, operation, code):
    def broken(*_args):
        raise OperationalError("SQL", {}, OSError("disk I/O error"))

    monkeypatch.setattr(db, operation, broken)
    monkeypatch.setattr(auth, "auth_verify_google_token", lambda _: ("google-sub", "cat@knu.ac.kr"))
    bodies = {
        "/auth/google": {"credential": "google-token"},
        "/auth/signup": {
            "signupToken": auth.auth_create_signup_token("new-sub", "new@knu.ac.kr"),
            "nickname": "신규 사용자",
        },
    }
    response = client.request(method, f"/api/v1{path}", headers=headers, json=bodies.get(path))
    assert (response.status_code, response.json()) == (500, {"code": code})


@pytest.mark.parametrize(
    ("upstream_status", "animal_id", "probability", "expected_status"),
    [
        (200, 1, 0.79, 422),
        (200, None, None, 422),
        (200, None, 0.95, 502),
        (200, 99, 0.95, 502),
        (200, 1, "0.95", 502),
        (503, None, None, 502),
    ],
)
def test_upload_rejects_ai_result_before_saving(
    client, headers, monkeypatch, upstream_status, animal_id, probability, expected_status
):
    async def post(*args, **kwargs):
        return httpx2.Response(
            upstream_status, json={"code": 0, "animalId": animal_id, "probability": probability}
        )

    monkeypatch.setattr(main.app.state.ai_client, "post", post)
    response = upload(client, headers)

    assert (response.status_code, response.json()) == (expected_status, {"code": StatusCode.RECOGNITION_FAILED})
    assert not image.IMAGE_DIR.exists()
    assert client.get("/api/v1/image/list").json() == []


def test_upload_does_not_save_after_ai_timeout(client, headers, monkeypatch):
    async def post(url, *, timeout, **kwargs):
        assert timeout == 0.01
        raise httpx2.ReadTimeout("Test AI timed out")

    monkeypatch.setattr(main.app.state.ai_client, "post", post)
    monkeypatch.setattr(recognition, "AI_TIMEOUT_SECONDS", 0.01)
    response = upload(client, headers)

    assert (response.status_code, response.json()) == (502, {"code": StatusCode.RECOGNITION_FAILED})
    assert not image.IMAGE_DIR.exists()
    assert client.get("/api/v1/image/list").json() == []


def test_upload_rejects_allowed_ai_id_missing_from_catalog(client, headers, monkeypatch):
    monkeypatch.setattr(recognition, "AI_ANIMAL_IDS", ANIMAL_IDS | {7})

    async def post(*args, **kwargs):
        return httpx2.Response(200, json={"code": 0, "animalId": 7, "probability": 0.95})

    monkeypatch.setattr(main.app.state.ai_client, "post", post)

    response = upload(client, headers)

    assert (response.status_code, response.json()) == (502, {"code": StatusCode.RECOGNITION_FAILED})
    assert not image.IMAGE_DIR.exists()
    assert not image.LARGE_IMAGE_DIR.exists()
    assert db.db_list_images(since=0) == []


def test_image_list_can_complete_while_upload_waits_for_ai(configured_apps, monkeypatch):
    async def run():
        transport = httpx2.ASGITransport(app=main.app)
        async with (
            ai_server.app.router.lifespan_context(ai_server.app),
            main.app.router.lifespan_context(main.app),
            httpx2.AsyncClient(transport=transport, base_url="http://backend.test") as backend,
        ):
            current_default_thread_limiter().total_tokens = 1
            user = db.db_create_user("google-sub", "cat@knu.ac.kr", "테스트")
            headers = {"Authorization": f"Bearer {auth.auth_create_access_token(user.id)}"}
            ai_started = asyncio.Event()
            ai_ready = asyncio.Event()
            post_to_ai = main.app.state.ai_client.post

            async def wait_for_ai(*args, **kwargs):
                ai_started.set()
                await ai_ready.wait()
                return await post_to_ai(*args, **kwargs)

            monkeypatch.setattr(main.app.state.ai_client, "post", wait_for_ai)
            async with asyncio.timeout(3), asyncio.TaskGroup() as tasks:
                pending_upload = tasks.create_task(upload(backend, headers))
                await ai_started.wait()
                assert current_default_thread_limiter().borrowed_tokens == 0
                image_list = await backend.get("/api/v1/image/list")
                assert (image_list.status_code, image_list.json()) == (200, [])
                assert not pending_upload.done()
                ai_ready.set()

            response = pending_upload.result()
            assert (response.status_code, response.json()) == (200, {"code": StatusCode.SUCCESS})
            assert len((await backend.get("/api/v1/image/list")).json()) == 1

    asyncio.run(run())
