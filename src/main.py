from contextlib import asynccontextmanager

from fastapi import FastAPI

from .api.router import router
from .modules import db


@asynccontextmanager
async def main_lifespan(_app: FastAPI):
    if not db.db_create_tables():
        raise RuntimeError("Failed to initialize SQLite tables")

    yield


app = FastAPI(lifespan=main_lifespan)
app.include_router(router)
