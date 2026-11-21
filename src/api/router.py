from fastapi import APIRouter

from .area import router as areas_router
from .image import router as images_router

router = APIRouter(prefix="/api/v1")
router.include_router(areas_router)
router.include_router(images_router)
