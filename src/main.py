from asyncio import Semaphore
from contextlib import asynccontextmanager

from fastapi import FastAPI
from httpx2 import AsyncClient

from .api.auth import UnauthorizedError, auth_unauthorized_handler
from .api.router import router
from .modules import area, auth, db


@asynccontextmanager
async def main_lifespan(app: FastAPI):
    auth.auth_check_config()

    if not db.db_init():
        raise RuntimeError("Failed to initialize database")

    location_ids = {
        feature["properties"]["locationId"] for feature in area.area_list()["features"]
    }
    db.db_verify_reference_ids(location_ids)

    app.state.image_list_slots = Semaphore(1)
    app.state.image_normalization_slots = Semaphore(2)
    app.state.image_save_slots = Semaphore(1)
    async with AsyncClient(trust_env=False) as ai_client:
        app.state.ai_client = ai_client
        yield


app = FastAPI(lifespan=main_lifespan)
app.add_exception_handler(UnauthorizedError, auth_unauthorized_handler)
app.include_router(router)
