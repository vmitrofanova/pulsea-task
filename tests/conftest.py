from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import create_app, get_now


@pytest.fixture
def clock():
    return [datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)]


@pytest.fixture
def client(tmp_path, clock):
    app = create_app(f"sqlite:///{tmp_path / 'test.db'}")
    app.dependency_overrides[get_now] = lambda: clock[0]
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def client_id(client):
    response = client.post("/clients", json={"name": "Иван", "phone": "+79991234567"})
    assert response.status_code == 201
    return response.json()["id"]
