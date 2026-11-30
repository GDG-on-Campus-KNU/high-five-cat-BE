import json

import pytest
from fastapi.responses import JSONResponse

from src.modules.area import area_check_location


@pytest.mark.parametrize(
    ("latitude", "longitude", "expected_location_id"),
    [
        pytest.param(35.89045575, 128.612157, 1, id="main-building"),
        pytest.param(35.8879853, 128.606702, 85, id="athletic-field"),
        pytest.param(35.88847835, 128.61646, 116, id="east-gate"),

        # 본관을 포함한 세 구역이 공유하는 꼭짓점
        pytest.param(35.8905974, 128.6115284, 1, id="shared-boundary"),

        # 대강당의 경계 상자 안에 있지만 어느 구역에도 속하지 않는 좌표
        pytest.param(35.8931, 128.61, None, id="outside-polygon-within-bounds"),
        pytest.param(0.0, 0.0, None, id="outside-campus"),
    ],
)
def test_area_check_location(
    latitude: float, longitude: float, expected_location_id: int | None
):
    assert area_check_location(latitude, longitude) == expected_location_id


def test_public_area_list_serves_compact_geojson_without_rendering_again(client, monkeypatch):
    def unexpected_render(*_args):
        pytest.fail("The GeoJSON body should already be serialized at startup")

    monkeypatch.setattr(JSONResponse, "render", unexpected_render)
    response = client.get("/api/v1/area/list")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/geo+json"
    campus = response.json()
    assert response.content == json.dumps(campus, ensure_ascii=False, separators=(",", ":")).encode()
    assert campus["type"] == "FeatureCollection"
    assert {1, 85, 116} <= {
        feature["properties"]["locationId"] for feature in campus["features"]
    }
