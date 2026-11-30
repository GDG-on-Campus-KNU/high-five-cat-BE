from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager

import httpx2
import pytest
from fastapi import Request, Response
from fastapi.testclient import TestClient
from starlette.types import Receive, Scope, Send

from mocks import ai_server
from src import main
from src.api import encyclopedia as encyclopedia_api
from src.api import image as image_api
from src.config import CAT_CATALOG
from src.modules import auth, db, image, recognition

class FakeAI:
    """Handle a test-specific response or let the fake AI route process the request."""

    reply: Callable[[Request], Awaitable[Response | None]] | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.reply is not None:
            response = await self.reply(Request(scope, receive))
            if response is not None:
                await response(scope, receive, send)
                return
        await ai_server.app(scope, receive, send)


@pytest.fixture
def auth_config(monkeypatch):
    monkeypatch.setattr(auth, "AUTH_SECRET", "test-secret-" + "x" * 32)
    monkeypatch.setattr(auth, "GOOGLE_CLIENT_ID", "test-client.apps.googleusercontent.com")


@pytest.fixture
def image_dirs(tmp_path, monkeypatch):
    thumbnail_dir = tmp_path / "512"
    large_dir = tmp_path / "1024"
    monkeypatch.setattr(image, "IMAGE_DIR", thumbnail_dir)
    monkeypatch.setattr(image, "LARGE_IMAGE_DIR", large_dir)
    monkeypatch.setattr(encyclopedia_api, "LARGE_IMAGE_DIR", large_dir)
    return thumbnail_dir, large_dir


@pytest.fixture
def fake_ai(monkeypatch):
    token = "test-ai-token"
    animal_ids = frozenset(CAT_CATALOG)
    min_probability = 0.8
    monkeypatch.setattr(recognition, "AI_BASE_URL", "https://fake-ai.test")
    monkeypatch.setattr(recognition, "AI_SERVICE_TOKEN", token)
    monkeypatch.setattr(recognition, "AI_ANIMAL_IDS", animal_ids)
    monkeypatch.setattr(image_api, "AI_MIN_PROBABILITY", min_probability)
    monkeypatch.setattr(ai_server, "AI_SERVICE_TOKEN", token)
    monkeypatch.setattr(ai_server, "AI_ANIMAL_IDS", animal_ids)
    monkeypatch.setattr(ai_server, "AI_MIN_PROBABILITY", min_probability)
    monkeypatch.setattr(ai_server, "FAKE_AI_COLD_BOOT_SECONDS", 0)
    monkeypatch.setattr(ai_server, "FAKE_AI_INFERENCE_SECONDS", 0)
    monkeypatch.setattr(ai_server, "choice", lambda ids: ids[0])
    monkeypatch.setattr(ai_server, "uniform", lambda lower, upper: 0.95)

    server = FakeAI()

    def ai_client(**kwargs):
        return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=server), **kwargs)

    monkeypatch.setattr(main, "AsyncClient", ai_client)
    return server


@pytest.fixture
def backend_app(tmp_path, monkeypatch, auth_config, image_dirs, fake_ai):
    db_init = db.db_init
    monkeypatch.setattr(db, "db_init", lambda: db_init(tmp_path / "test.sqlite3"))
    backend_lifespan = main.app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        async with ai_server.app.router.lifespan_context(ai_server.app), backend_lifespan(app):
            yield

    monkeypatch.setattr(main.app.router, "lifespan_context", lifespan)
    return main.app


@pytest.fixture
def client(backend_app):
    with TestClient(backend_app) as client:
        yield client
