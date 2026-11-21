from fastapi import APIRouter

from ..modules import area

router = APIRouter(prefix="/area")


@router.get("/list")
def area_list():
    return area.area_list()
