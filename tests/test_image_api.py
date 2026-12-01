import asyncio
import json
from io import BytesIO
from threading import Event, get_ident

import httpx2
import pytest
from anyio.to_thread import current_default_thread_limiter
from fastapi.responses import JSONResponse
from PIL import Image

from mocks import ai_server
from src.config import CAT_CATALOG, StatusCode
from src.modules import auth, db, image, recognition


@pytest.fixture
def headers(client):
    user = db.db_create_user("google-sub", "cat@knu.ac.kr", "테스트")
    return {"Authorization": f"Bearer {auth.auth_create_access_token(user.id)}"}


def upload(client, headers, size=(30, 20)):
    photo = BytesIO()
    Image.new("RGB", size).save(photo, format="JPEG")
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
        {
            "imageId": row.id,
            "uploadedAt": row.uploaded_at,
            "locationId": 1,
            "animalId": row.cat_id,
            "name": CAT_CATALOG[row.cat_id],
        }
        for row in (same_second, latest, boundary)
    ]
    assert client.get(f"/api/v1/image/content/{boundary.id}").status_code == 200
    response = client.get(f"/api/v1/image/content/{expired.id}")
    assert (response.status_code, response.json()) == (404, {"code": StatusCode.IMAGE_NOT_FOUND})

    now += 1
    response = client.get(f"/api/v1/image/content/{boundary.id}")
    assert (response.status_code, response.json()) == (404, {"code": StatusCode.IMAGE_NOT_FOUND})
    assert [item["imageId"] for item in client.get("/api/v1/image/list").json()] == [
        same_second.id, latest.id
    ]
    assert db.db_get_image(boundary.id) is not None
    assert (image.IMAGE_DIR / boundary.file_name).is_file()


@pytest.mark.parametrize(
    ("path", "db_operation", "slot_name"),
    [
        ("/api/v1/image/list", "db_list_images", "image_list_slots"),
        ("/api/v1/encyclopedia/list", "db_list_encyclopedia", "encyclopedia_list_slots"),
    ],
)
def test_concurrent_list_requests_wait_before_borrowing_a_thread(
    backend_app, monkeypatch, path, db_operation, slot_name
):
    async def run():
        async with (
            backend_app.router.lifespan_context(backend_app),
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=backend_app), base_url="http://backend.test"
            ) as backend,
        ):
            user = db.db_create_user("list-owner", "owner@knu.ac.kr", "사진 주인")
            assert isinstance(user, db.User)
            headers = {"Authorization": f"Bearer {auth.auth_create_access_token(user.id)}"}
            loop = asyncio.get_running_loop()
            entered_db = asyncio.Event()
            waiting_for_slot = asyncio.Event()
            release_db = Event()
            slots = getattr(backend_app.state, slot_name)
            acquire = slots.acquire

            async def observe_acquire():
                if slots.locked():
                    waiting_for_slot.set()
                return await acquire()

            def blocked_list(*_args, **_kwargs):
                loop.call_soon_threadsafe(entered_db.set)
                assert release_db.wait(timeout=3)
                return []

            monkeypatch.setattr(slots, "acquire", observe_acquire)
            monkeypatch.setattr(db, db_operation, blocked_list)

            async with asyncio.timeout(3), asyncio.TaskGroup() as tasks:
                try:
                    first = tasks.create_task(backend.get(path, headers=headers))
                    await entered_db.wait()
                    second = tasks.create_task(backend.get(path, headers=headers))
                    await waiting_for_slot.wait()
                    limiter = current_default_thread_limiter().statistics()
                    assert (limiter.borrowed_tokens, limiter.tasks_waiting) == (1, 0)
                    assert (await backend.get("/api/v1/area/list")).status_code == 200
                finally:
                    release_db.set()

            assert first.result().json() == second.result().json() == []

    asyncio.run(run())


def test_auth_and_image_reads_keep_blocking_calls_off_the_event_loop(backend_app, monkeypatch):
    async def run():
        async with (
            backend_app.router.lifespan_context(backend_app),
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=backend_app), base_url="http://backend.test"
            ) as backend,
        ):
            owner = db.db_create_user("owner", "owner@knu.ac.kr", "사진 주인")
            assert isinstance(owner, db.User)
            photo = store_photo(owner.id, db.now(), "cat.jpg")
            image.LARGE_IMAGE_DIR.mkdir()
            (image.LARGE_IMAGE_DIR / photo.file_name).write_bytes(
                (image.IMAGE_DIR / photo.file_name).read_bytes()
            )
            event_loop_thread = get_ident()

            def check_worker(function):
                def call(*args, **kwargs):
                    assert get_ident() != event_loop_thread
                    return function(*args, **kwargs)

                return call

            monkeypatch.setattr(db, "db_get_user", check_worker(db.db_get_user))
            monkeypatch.setattr(db, "db_create_user", check_worker(db.db_create_user))
            monkeypatch.setattr(image, "image_read", check_worker(image.image_read))
            monkeypatch.setattr(
                auth, "auth_verify_google_token",
                check_worker(lambda _: ("new-user", "new@knu.ac.kr")),
            )

            login = await backend.post("/api/v1/auth/google", json={"credential": "google-token"})
            assert login.status_code == 200
            signup = await backend.post(
                "/api/v1/auth/signup",
                json={"signupToken": login.json()["signupToken"], "nickname": "새 사용자"},
            )
            assert signup.status_code == 200

            public = await backend.get(f"/api/v1/image/content/{photo.id}")
            assert public.status_code == 200
            headers = {"Authorization": f"Bearer {auth.auth_create_access_token(owner.id)}"}
            private = await backend.get(f"/api/v1/encyclopedia/{photo.id}", headers=headers)
            assert private.status_code == 200

    asyncio.run(run())


def test_signup_upload_and_read_public_and_personal_photos(client, monkeypatch):
    def choose_cat(ids):
        assert 6 in ids
        return 6

    monkeypatch.setattr(ai_server, "choice", choose_cat)
    monkeypatch.setattr(ai_server, "uniform", lambda lower, upper: lower)
    monkeypatch.setattr(
        auth.id_token,
        "verify_oauth2_token",
        lambda *_args, **_kwargs: {
            "sub": "google-sub",
            "email": "cat@knu.ac.kr",
            "email_verified": True,
            "hd": "knu.ac.kr",
        },
    )
    login = client.post("/api/v1/auth/google", json={"credential": "google-token"})
    assert login.status_code == 200
    assert login.json()["registered"] is False
    signup = client.post(
        "/api/v1/auth/signup",
        json={"signupToken": login.json()["signupToken"], "nickname": "테스트"},
    )
    assert signup.status_code == 200
    owner_headers = {"Authorization": f"Bearer {signup.json()['accessToken']}"}
    response = upload(client, owner_headers, size=(2560, 2160))
    assert response.status_code == 200
    uploaded = response.json()

    listing = client.get("/api/v1/image/list")
    assert listing.status_code == 200
    items = listing.json()
    assert len(items) == 1
    row = db.db_get_image(uploaded["imageId"])
    assert row is not None
    assert uploaded == {"code": StatusCode.SUCCESS, "imageId": row.id, "animalId": 6}
    assert row.user_id == signup.json()["user"]["id"]
    assert row.cat_id == uploaded["animalId"]
    assert row.ai_score == 0.8
    assert items == [
        {
            "imageId": row.id,
            "uploadedAt": row.uploaded_at,
            "locationId": 1,
            "animalId": 6,
            "name": CAT_CATALOG[6],
        }
    ]

    response = client.get(f"/api/v1/image/content/{row.id}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"] == "attachment"
    with Image.open(BytesIO(response.content)) as photo:
        assert (photo.format, photo.size) == ("JPEG", (512, 512))


    encyclopedia_url = "/api/v1/encyclopedia"
    own_list = client.get(f"{encyclopedia_url}/list", headers=owner_headers)
    assert own_list.status_code == 200
    own_items = own_list.json()
    assert len(own_items) == len(CAT_CATALOG)
    assert [item for item in own_items if item["discovered"]] == [
        {
            "animalId": row.cat_id,
            "name": CAT_CATALOG[6],
            "species": "고양이",
            "discovered": True,
            "photos": [
                {"imageId": row.id, "uploadedAt": row.uploaded_at, "locationId": row.location_id}
            ],
        }
    ]
    assert all(
        item["photos"] == [] for item in own_items if item["animalId"] != row.cat_id
    )
    photo_url = f"{encyclopedia_url}/{row.id}"
    own_photo = client.get(photo_url, headers=owner_headers)
    assert own_photo.status_code == 200
    assert own_photo.headers["content-type"] == "image/jpeg"
    assert own_photo.content == (image.LARGE_IMAGE_DIR / row.file_name).read_bytes()
    with Image.open(BytesIO(own_photo.content)) as photo:
        assert (photo.format, photo.size) == ("JPEG", (2048, 2048))

    other = db.db_create_user("other-sub", "other@knu.ac.kr", "다른 사용자")
    assert isinstance(other, db.User)
    other_headers = {"Authorization": f"Bearer {auth.auth_create_access_token(other.id)}"}
    other_items = client.get(f"{encyclopedia_url}/list", headers=other_headers).json()
    assert len(other_items) == len(CAT_CATALOG)
    assert all(item["discovered"] is False and item["photos"] == [] for item in other_items)
    forbidden = client.get(photo_url, headers=other_headers)
    assert (forbidden.status_code, forbidden.json()) == (404, {"code": StatusCode.IMAGE_NOT_FOUND})
    anonymous = client.get(photo_url)
    assert (anonymous.status_code, anonymous.json()) == (401, {"code": StatusCode.UNAUTHORIZED})


def test_upload_rejects_a_text_image_field_with_code_1(client, headers):
    response = client.post(
        "/api/v1/image/upload", headers=headers, files={"image": (None, "not a file")}
    )
    assert (response.status_code, response.json()) == (422, {"code": StatusCode.INVALID_UPLOAD})


@pytest.mark.parametrize(
    ("animal_id", "probability", "expected_status"),
    [
        (1, 0.79, 422),
        (None, None, 422),
        (None, 0.95, 502),
        (99, 0.95, 502),
        (1, "0.95", 502),
    ],
)
def test_upload_rejects_ai_result_before_saving(
    client, headers, fake_ai, animal_id, probability, expected_status
):
    async def reply(_request):
        return JSONResponse({"code": 0, "animalId": animal_id, "probability": probability})

    fake_ai.reply = reply
    response = upload(client, headers)

    assert (response.status_code, response.json()) == (expected_status, {"code": StatusCode.RECOGNITION_FAILED})
    assert not image.IMAGE_DIR.exists()
    assert client.get("/api/v1/image/list").json() == []


def test_upload_does_not_save_when_fake_ai_is_unavailable(client, headers, monkeypatch):
    monkeypatch.setattr(ai_server, "AI_ANIMAL_IDS", frozenset())

    response = upload(client, headers)

    assert (response.status_code, response.json()) == (502, {"code": StatusCode.RECOGNITION_FAILED})
    assert not image.IMAGE_DIR.exists()
    assert not image.LARGE_IMAGE_DIR.exists()
    assert db.db_list_images(since=0) == []


def test_upload_does_not_save_after_ai_timeout(client, headers, fake_ai):
    async def reply(_request):
        raise httpx2.ReadTimeout("Simulated AI read timeout")

    fake_ai.reply = reply
    response = upload(client, headers)

    assert (response.status_code, response.json()) == (502, {"code": StatusCode.RECOGNITION_FAILED})
    assert not image.IMAGE_DIR.exists()
    assert client.get("/api/v1/image/list").json() == []


def test_upload_rejects_allowed_ai_id_missing_from_catalog(client, headers, monkeypatch):
    monkeypatch.setattr(recognition, "AI_ANIMAL_IDS", {7})
    monkeypatch.setattr(ai_server, "AI_ANIMAL_IDS", {7})

    response = upload(client, headers)

    assert (response.status_code, response.json()) == (502, {"code": StatusCode.RECOGNITION_FAILED})
    assert not image.IMAGE_DIR.exists()
    assert not image.LARGE_IMAGE_DIR.exists()
    assert db.db_list_images(since=0) == []


def test_backend_accepts_multiple_uploads_and_serves_lists_during_ai_cold_boot(
    backend_app, monkeypatch
):
    async def run():
        upload_started_at = 1796000000
        now = upload_started_at
        boot_delays = asyncio.Queue()
        ai_ready = asyncio.Event()

        async def wait_for_boot_and_inference(delay):
            boot_delays.put_nowait(delay)
            await ai_ready.wait()

        monkeypatch.setattr(db, "now", lambda: now)
        monkeypatch.setattr(ai_server, "FAKE_AI_COLD_BOOT_SECONDS", 10)
        monkeypatch.setattr(ai_server, "FAKE_AI_INFERENCE_SECONDS", 1)
        monkeypatch.setattr(ai_server, "monotonic", lambda: 0.0)
        monkeypatch.setattr(ai_server, "sleep", wait_for_boot_and_inference)

        transport = httpx2.ASGITransport(app=backend_app)
        async with (
            backend_app.router.lifespan_context(backend_app),
            httpx2.AsyncClient(transport=transport, base_url="http://backend.test") as backend,
        ):
            current_default_thread_limiter().total_tokens = 1
            user = db.db_create_user("google-sub", "cat@knu.ac.kr", "테스트")
            headers = {"Authorization": f"Bearer {auth.auth_create_access_token(user.id)}"}

            async with asyncio.timeout(3), asyncio.TaskGroup() as tasks:
                first_upload = tasks.create_task(upload(backend, headers))
                assert await boot_delays.get() == 11
                second_upload = tasks.create_task(upload(backend, headers))
                assert await boot_delays.get() == 11
                assert current_default_thread_limiter().borrowed_tokens == 0
                image_list = await backend.get("/api/v1/image/list")
                assert (image_list.status_code, image_list.json()) == (200, [])
                assert not first_upload.done()
                assert not second_upload.done()
                now += 11
                ai_ready.set()

            photos = (await backend.get("/api/v1/image/list")).json()
            assert len(photos) == 2
            assert {photo["uploadedAt"] for photo in photos} == {upload_started_at}
            uploaded_ids = set()
            for pending_upload in (first_upload, second_upload):
                response = pending_upload.result()
                assert response.status_code == 200
                assert response.json()["code"] == StatusCode.SUCCESS
                assert response.json()["animalId"] == 1
                uploaded_ids.add(response.json()["imageId"])
            assert uploaded_ids == {photo["imageId"] for photo in photos}

    asyncio.run(run())
