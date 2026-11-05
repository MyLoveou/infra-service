from fastapi.testclient import TestClient

from infra.api.deps import settings
from infra.api.main import app
from infra.core.errors import Code


def test_validation_errors_use_envelope():
    response = TestClient(app).get("/api/v1/novels/search")

    assert response.status_code == 422
    payload = response.json()
    assert payload["code"] == Code.INVALID_PARAMS
    assert payload["message"] == "invalid request"
    assert payload["data"]["errors"]


def test_unknown_route_uses_envelope():
    response = TestClient(app).get("/missing")

    assert response.status_code == 404
    payload = response.json()
    assert payload["code"] == Code.NOT_FOUND
    assert payload["data"] == {}


def test_api_key_is_enforced_when_configured(monkeypatch):
    monkeypatch.setattr(settings.service, "api_key", "test-secret")
    client = TestClient(app)

    missing = client.get("/api/v1/novels/platforms")
    wrong = client.get("/api/v1/novels/platforms", headers={"X-API-Key": "wrong"})
    accepted = client.get("/api/v1/novels/platforms", headers={"X-API-Key": "test-secret"})

    assert missing.status_code == 401
    assert missing.json()["code"] == Code.UNAUTHORIZED
    assert wrong.status_code == 401
    assert accepted.status_code == 200
