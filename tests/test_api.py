from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from app.main import create_app, get_now


def buy(client, client_id, plan_id=1):
    return client.post(f"/clients/{client_id}/memberships", json={"plan_id": plan_id})


def visit(client, client_id):
    return client.post(f"/clients/{client_id}/visits")


def test_plans(client):
    response = client.get("/plans")
    assert response.status_code == 200
    assert response.json() == [
        {"id": 1, "name": "Разовое", "lessons": 1, "days": 7, "price": 1000},
        {"id": 2, "name": "8 занятий", "lessons": 8, "days": 30, "price": 6000},
        {"id": 3, "name": "Безлимит", "lessons": None, "days": 30, "price": 9000},
    ]


@pytest.mark.parametrize("phone", ["+79991234567", "8 (999) 123-45-67", "79991234567"])
def test_duplicate_phone(client, client_id, phone):
    response = client.post("/clients", json={"name": "Другой клиент", "phone": phone})
    assert response.status_code == 409


def test_client_details_and_purchase(client, client_id):
    detail = client.get(f"/clients/{client_id}").json()
    assert detail == {
        "id": client_id,
        "name": "Иван",
        "phone": "+79991234567",
        "active_membership": None,
    }
    response = buy(client, client_id, 2)
    assert response.status_code == 201
    membership = response.json()
    assert membership["remaining_lessons"] == 8
    assert membership["purchased_at"] == "2026-12-01T15:00:00Z"
    assert membership["expires_at"] == "2026-12-31T15:00:00Z"
    assert client.get(f"/clients/{client_id}").json()["active_membership"] == membership


@pytest.mark.parametrize("plan_id, lessons", [(1, 1), (2, 8)])
def test_visits_exhaust_membership(client, client_id, plan_id, lessons):
    assert buy(client, client_id, plan_id).status_code == 201
    for remaining in reversed(range(lessons)):
        response = visit(client, client_id)
        assert response.status_code == 201
        assert response.json()["remaining_lessons"] == remaining
    rejected = visit(client, client_id)
    assert rejected.status_code == 400
    assert rejected.json() == {"detail": "Нет активного абонемента"}
    assert client.get(f"/clients/{client_id}").json()["active_membership"] is None
    assert len(client.get(f"/clients/{client_id}/visits").json()) == lessons
    assert buy(client, client_id).status_code == 201


def test_unlimited_visits(client, client_id):
    assert buy(client, client_id, 3).status_code == 201
    for _ in range(10):
        response = visit(client, client_id)
        assert response.status_code == 201
        assert response.json()["remaining_lessons"] is None
    membership = client.get(f"/clients/{client_id}").json()["active_membership"]
    assert membership["remaining_lessons"] is None
    assert len(client.get(f"/clients/{client_id}/visits").json()) == 10


def test_second_active_membership_rejected(client, client_id):
    assert buy(client, client_id).status_code == 201
    assert buy(client, client_id, 3).status_code == 409


@pytest.mark.parametrize("plan_id, days", [(1, 7), (3, 30)])
def test_expiration_boundary(client, client_id, clock, plan_id, days):
    assert buy(client, client_id, plan_id).status_code == 201
    clock[0] += timedelta(days=days, microseconds=-1)
    assert client.get(f"/clients/{client_id}").json()["active_membership"] is not None
    clock[0] += timedelta(microseconds=1)
    assert client.get(f"/clients/{client_id}").json()["active_membership"] is None
    assert visit(client, client_id).status_code == 400
    assert client.get(f"/clients/{client_id}/visits").json() == []
    assert buy(client, client_id).status_code == 201


def test_history_across_memberships_and_tied_timestamps(client, client_id, clock):
    assert client.get(f"/clients/{client_id}/visits").json() == []
    first_membership = buy(client, client_id).json()["id"]
    first = visit(client, client_id).json()
    second_membership = buy(client, client_id, 2).json()["id"]
    second = visit(client, client_id).json()
    clock[0] += timedelta(seconds=1)
    third = visit(client, client_id).json()
    response = client.get(f"/clients/{client_id}/visits")
    assert response.status_code == 200
    history = response.json()
    assert [item["id"] for item in history] == [third["id"], second["id"], first["id"]]
    assert [item["membership_id"] for item in history] == [
        second_membership,
        second_membership,
        first_membership,
    ]


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("GET", "/clients/999", None),
        ("POST", "/clients/999/memberships", {"plan_id": 1}),
        ("GET", "/clients/999/visits", None),
        ("POST", "/clients/999/visits", None),
    ],
)
def test_missing_client(client, method, path, body):
    assert client.request(method, path, json=body).status_code == 404


def test_missing_plan_and_no_membership(client, client_id):
    assert buy(client, client_id, 999).status_code == 404
    assert visit(client, client_id).status_code == 400


@pytest.mark.parametrize(
    "body",
    [
        {"name": "", "phone": "+79991234567"},
        {"name": "   ", "phone": "+79991234567"},
        {"name": "x" * 101, "phone": "+79991234567"},
        {"name": None, "phone": "+79991234567"},
        {"name": "Иван", "phone": "123"},
        {"name": "Иван", "phone": "+19991234567"},
        {"name": "Иван", "phone": "+89991234567"},
        {"name": "Иван", "phone": "abc79991234567"},
        {"name": "Иван", "phone": 79991234567},
        {"name": "Иван"},
    ],
)
def test_client_validation(client, body):
    response = client.post("/clients", json=body)
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)


@pytest.mark.parametrize("plan_id", [0, -1, "1", True, None, 2**63, 10**100])
def test_plan_id_validation(client, client_id, plan_id):
    assert buy(client, client_id, plan_id).status_code == 422


@pytest.mark.parametrize("client_id", [0, -1, 2**63, 10**100])
@pytest.mark.parametrize(
    "method,suffix,body",
    [
        ("GET", "", None),
        ("GET", "/visits", None),
        ("POST", "/visits", None),
        ("POST", "/memberships", {"plan_id": 1}),
    ],
)
def test_client_id_validation(client, client_id, method, suffix, body):
    response = client.request(method, f"/clients/{client_id}{suffix}", json=body)
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)


def test_largest_valid_ids_are_missing_not_invalid(client, client_id):
    assert client.get(f"/clients/{2**63 - 1}").status_code == 404
    assert buy(client, client_id, 2**63 - 1).status_code == 404


@pytest.mark.parametrize("whitespace", ["\t", "\n", "\r", "\u00a0", "\u2003"])
@pytest.mark.parametrize("position", ["before", "inside", "after"])
def test_phone_rejects_non_ascii_whitespace(client, whitespace, position):
    phone = {
        "before": whitespace + "89991234567",
        "inside": "8999" + whitespace + "1234567",
        "after": "89991234567" + whitespace,
    }[position]
    registration = client.post("/clients", json={"name": "Иван", "phone": phone})
    search = client.get("/clients", params={"phone": phone})
    assert registration.status_code == search.status_code == 422


def test_phone_allows_ascii_spaces_at_edges(client):
    created = client.post(
        "/clients", json={"name": "Иван", "phone": "  +7 (999) 123-45-67  "}
    )
    assert created.status_code == 201
    assert created.json()["phone"] == "+79991234567"
    assert client.get("/clients", params={"phone": "  89991234567  "}).json() == [
        created.json()
    ]


def test_phone_search_and_name_trimming(client):
    created = client.post(
        "/clients", json={"name": "  Анна  ", "phone": "8 (999) 123-45-67"}
    )
    assert created.status_code == 201
    assert created.json()["name"] == "Анна"
    response = client.get("/clients", params={"phone": "+79991234567"})
    assert response.status_code == 200
    assert response.json() == [created.json()]
    assert client.get("/clients", params={"phone": "89991234568"}).json() == []
    assert client.get("/clients", params={"phone": "bad"}).status_code == 422
    assert client.get("/clients").status_code == 422


def test_restart_preserves_data_and_seeds_once(tmp_path):
    url = f"sqlite:///{tmp_path / 'persistent.db'}"
    with TestClient(create_app(url)) as client:
        created = client.post("/clients", json={"name": "Иван", "phone": "89991234567"})
        client_id = created.json()["id"]
        membership = buy(client, client_id, 2).json()
        assert visit(client, client_id).status_code == 201
    with TestClient(create_app(url)) as client:
        assert len(client.get("/plans").json()) == 3
        detail = client.get(f"/clients/{client_id}").json()
        assert detail["active_membership"]["id"] == membership["id"]
        assert detail["active_membership"]["remaining_lessons"] == 7
        assert len(client.get(f"/clients/{client_id}/visits").json()) == 1


def concurrent_requests(operation):
    barrier = Barrier(2)

    def run(_):
        barrier.wait(timeout=5)
        return operation().status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        return sorted(pool.map(run, range(2)))


def test_concurrent_membership_purchases(client, client_id):
    assert concurrent_requests(lambda: buy(client, client_id)) == [201, 409]
    assert visit(client, client_id).status_code == 201
    # A second successful visit here would expose a hidden second membership.
    assert visit(client, client_id).status_code == 400


def test_concurrent_last_visit(client, client_id):
    assert buy(client, client_id).status_code == 201
    assert concurrent_requests(lambda: visit(client, client_id)) == [201, 400]
    assert len(client.get(f"/clients/{client_id}/visits").json()) == 1


def test_concurrent_registration(client):
    def operation():
        return client.post("/clients", json={"name": "Иван", "phone": "89991234567"})

    assert concurrent_requests(operation) == [201, 409]


def test_failed_visit_rolls_back_lesson_and_history(client, client_id):
    assert buy(client, client_id, 2).status_code == 201
    engine = client.app.state.engine

    def fail_after_visit_insert(connection, cursor, statement, parameters, context, many):
        if statement.startswith("INSERT INTO visits"):
            raise RuntimeError("Simulated visit storage failure")

    event.listen(engine, "after_cursor_execute", fail_after_visit_insert)
    try:
        with pytest.raises(RuntimeError, match="Simulated visit storage failure"):
            visit(client, client_id)
    finally:
        event.remove(engine, "after_cursor_execute", fail_after_visit_insert)

    membership = client.get(f"/clients/{client_id}").json()["active_membership"]
    assert membership["remaining_lessons"] == 8
    assert client.get(f"/clients/{client_id}/visits").json() == []
    assert visit(client, client_id).json()["remaining_lessons"] == 7
    assert len(client.get(f"/clients/{client_id}/visits").json()) == 1


@pytest.mark.parametrize("operation", ["visit", "purchase"])
def test_expiration_is_checked_after_writer_lock(client, client_id, clock, operation):
    assert buy(client, client_id).status_code == 201
    clock[0] += timedelta(days=7, microseconds=-1)
    attempting_lock = Event()
    time_read = Event()
    engine = client.app.state.engine

    def now():
        time_read.set()
        return clock[0]

    def before_statement(connection, cursor, statement, parameters, context, many):
        if statement == "BEGIN IMMEDIATE":
            attempting_lock.set()

    client.app.dependency_overrides[get_now] = now
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            with engine.connect() as blocker:
                blocker.info["write_transaction"] = True
                try:
                    with blocker.begin():
                        event.listen(engine, "before_cursor_execute", before_statement)
                        request = visit if operation == "visit" else buy
                        future = pool.submit(request, client, client_id)
                        assert attempting_lock.wait(timeout=5)
                        assert not time_read.is_set()
                        clock[0] += timedelta(microseconds=1)
                finally:
                    blocker.info.pop("write_transaction", None)
            response = future.result(timeout=5)
        finally:
            event.remove(engine, "before_cursor_execute", before_statement)

    assert response.status_code == (400 if operation == "visit" else 201)
    assert client.get(f"/clients/{client_id}/visits").json() == []
    if operation == "purchase":
        assert response.json()["purchased_at"] == "2026-12-08T15:00:00Z"
