from fastapi.testclient import TestClient

from config import ConfigLoader
from server.app import build_app


def test_health_and_request_validation():
    client = TestClient(build_app(ConfigLoader(None)))

    assert client.get("/api/v1/health").json() == {"status": "ok"}
    response = client.post(
        "/api/v1/crawl-topic",
        json={"topic": "shoes", "limit": 10, "candidate_limit": 5},
    )
    assert response.status_code == 422
