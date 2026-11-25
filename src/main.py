from contextlib import asynccontextmanager

from fastapi import FastAPI

from .api.router import router
from .modules import area, db


@asynccontextmanager
async def main_lifespan(_app: FastAPI):
    if not db.db_init():
        raise RuntimeError("Failed to initialize database")

    db.db_verify_reference_ids(area.area_location_ids())

    yield


app = FastAPI(lifespan=main_lifespan)
app.include_router(router)
