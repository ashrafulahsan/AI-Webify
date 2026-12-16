"""The root, health and documentation endpoints."""

from fastapi.testclient import TestClient

from tests.integration.support import API


def test_root_names_the_api(client: TestClient) -> None:
    body = client.get("/").json()

    assert body["success"] is True
    assert body["message"] == "Webify API is running."
    assert body["data"]["docs"] == "/docs"


def test_liveness(client: TestClient) -> None:
    response = client.get(f"{API}/health")

    assert response.status_code == 200
    assert response.json()["message"] == "Service is healthy."


def test_readiness_reaches_the_database(client: TestClient) -> None:
    response = client.get(f"{API}/health/ready")

    assert response.status_code == 200
    assert response.json()["message"] == "Service is ready."


def test_docs_are_served(client: TestClient) -> None:
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").json()["info"]["title"] == "Webify API"
