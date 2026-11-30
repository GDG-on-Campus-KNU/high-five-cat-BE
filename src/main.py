from asyncio import Semaphore
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from httpx2 import AsyncClient
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware

from .api.auth import (
    AuthDatabaseError,
    UnauthorizedError,
    auth_database_error_handler,
    auth_unauthorized_handler,
)
from .api.image import image_request_validation_handler, image_upload_http_exception_handler
from .api.router import router
from .config import CORS_ORIGINS
from .modules import area, auth, db


@asynccontextmanager
async def main_lifespan(app: FastAPI):
    auth.auth_check_config()

    if not db.db_init():
        raise RuntimeError("Failed to initialize database")

    campus = area.area_list()
    location_ids = {feature["properties"]["locationId"] for feature in campus["features"]}
    db.db_verify_reference_ids(location_ids)

    app.state.area_geojson = JSONResponse(campus).body
    app.state.image_list_slots = Semaphore(1)
    app.state.encyclopedia_list_slots = Semaphore(1)
    app.state.ranking_list_slots = Semaphore(1)
    app.state.image_normalization_slots = Semaphore(2)
    app.state.image_save_slots = Semaphore(1)
    async with AsyncClient(trust_env=False) as ai_client:
        app.state.ai_client = ai_client
        yield


app = FastAPI(lifespan=main_lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["Content-Disposition", "WWW-Authenticate"],
)
app.add_exception_handler(UnauthorizedError, auth_unauthorized_handler)
app.add_exception_handler(AuthDatabaseError, auth_database_error_handler)
app.add_exception_handler(RequestValidationError, image_request_validation_handler)
app.add_exception_handler(HTTPException, image_upload_http_exception_handler)
app.include_router(router)
