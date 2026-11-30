import pytest

from src.config import CORS_ORIGINS


@pytest.mark.parametrize(
    ("path", "method", "request_headers"),
    [
        ("/api/v1/auth/google", "POST", "content-type"),
        ("/api/v1/image/upload", "POST", "authorization, content-type"),
        ("/api/v1/encyclopedia/1", "GET", "authorization"),
    ],
)
@pytest.mark.parametrize("origin", CORS_ORIGINS[:1])
def test_browser_preflight_allows_frontend(client, origin, path, method, request_headers):
    response = client.options(
        path,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": request_headers,
        },
    )

    assert response.status_code == 200
    assert response.headers["Access-Control-Allow-Origin"] == origin
    assert method in response.headers["Access-Control-Allow-Methods"].split(", ")
    allowed_headers = response.headers["Access-Control-Allow-Headers"].lower().split(", ")
    assert set(request_headers.split(", ")) <= set(allowed_headers)


def test_browser_preflight_rejects_other_origins(client):
    response = client.options(
        "/api/v1/image/upload",
        headers={
            "Origin": "https://unlisted.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization",
        },
    )

    assert response.status_code == 400
    assert "Access-Control-Allow-Origin" not in response.headers


@pytest.mark.parametrize("origin", CORS_ORIGINS[:1])
def test_frontend_can_read_api_responses_including_auth_errors(client, origin):
    public = client.get("/api/v1/area/list", headers={"Origin": origin})
    assert public.status_code == 200
    assert public.headers["Access-Control-Allow-Origin"] == origin

    private = client.get("/api/v1/encyclopedia/1", headers={"Origin": origin})
    assert private.status_code == 401
    assert private.headers["Access-Control-Allow-Origin"] == origin
    assert "WWW-Authenticate" in private.headers["Access-Control-Expose-Headers"].split(", ")
