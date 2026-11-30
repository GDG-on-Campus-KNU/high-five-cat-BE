from fastapi import APIRouter

from .area import router as areas_router
from .auth import router as auth_router
from .encyclopedia import router as encyclopedia_router
from .image import router as images_router
from .ranking import router as ranking_router

router = APIRouter(prefix="/api/v1")
router.include_router(areas_router)
router.include_router(auth_router)
router.include_router(encyclopedia_router)
router.include_router(images_router)
router.include_router(ranking_router)
