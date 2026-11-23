import json
from pathlib import Path

from shapely import Point, STRtree
from shapely.geometry import shape

AREA_PATH = Path(__file__).resolve().parents[2] / "resources" / "campus.geojson"


def _load_areas() -> tuple[dict, STRtree, list[int]]:
    with AREA_PATH.open(encoding="utf-8") as file:
        geojson = json.load(file)

    features = geojson.get("features")
    if geojson.get("type") != "FeatureCollection" or not isinstance(features, list):
        raise ValueError(f"Expected a GeoJSON FeatureCollection in {AREA_PATH}")

    seen_ids = set()
    geometries = []
    location_ids = []

    for feature in features:
        location_id = feature["properties"]["locationId"]
        if (
            type(location_id) is not int
            or not 0 <= location_id < 2 ** 32
            or location_id in seen_ids
        ):
            raise ValueError(f"Invalid or duplicate locationId in {AREA_PATH}: {location_id!r}")

        geometry = shape(feature["geometry"])
        if (
            geometry.geom_type not in {"Polygon", "MultiPolygon"}
            or geometry.is_empty
            or not geometry.is_valid
        ):
            raise ValueError(f"Invalid area geometry for locationId {location_id} in {AREA_PATH}")

        seen_ids.add(location_id)
        geometries.append(geometry)
        location_ids.append(location_id)

    return geojson, STRtree(geometries), location_ids


_geojson, _area_tree, _location_ids = _load_areas()


def area_list() -> dict:
    return _geojson


def area_check_location(latitude: float, longitude: float) -> int | None:
    point = Point(longitude, latitude)
    matches = _area_tree.query(point, predicate="covered_by")
    return min((_location_ids[index] for index in matches), default=None)
