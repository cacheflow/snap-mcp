"""Regression tests for HTTP and query hardening controls."""

from collections.abc import Iterator
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import database
from app.models import Base, Store
from app.queries import RMP_STORE_TYPE as RMP
from main import create_app

MCP_HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all(
            [
                Store(
                    id=1,
                    record_id=100,
                    store_name="Taco Spot",
                    store_type=RMP,
                    state="CA",
                    city="Los Angeles",
                    zip_code="90001",
                    county="Los Angeles",
                ),
                Store(
                    id=2,
                    record_id=200,
                    store_name="Big Market",
                    store_type="supermarket",
                    state="NY",
                    city="Albany",
                    zip_code="12207",
                    county="Albany",
                ),
            ]
        )
        session.commit()
    monkeypatch.setattr(database, "get_engine", lambda: engine)
    # These tests cover the Postgres backend; tests/test_arcgis.py covers ArcGIS.
    monkeypatch.setenv("DATA_SOURCE", "postgres")
    monkeypatch.delenv("MCP_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("MAX_REQUEST_BODY_BYTES", raising=False)
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "0")
    with TestClient(create_app(), base_url="http://localhost:8000") as test_client:
        yield test_client


@pytest.mark.parametrize("params", [{"q": "%"}, {"q": "___"}, {"store_type": "%"}])
def test_like_wildcards_are_escaped(
    client: TestClient, params: dict[str, str]
) -> None:
    response = client.get("/stores", params=params)
    assert response.status_code == 200
    assert response.json()["total"] == 0


def test_state_filter_is_exact_and_case_insensitive(client: TestClient) -> None:
    assert client.get("/stores", params={"state": "ca"}).json()["total"] == 1
    assert client.get("/stores", params={"state": "C"}).json()["total"] == 0


@pytest.mark.parametrize(
    "params",
    [
        {"offset": 10_001},
        {"q": "x" * 101},
        {"city": "x" * 101},
        {"county": "x" * 101},
        {"state": "x" * 11},
        {"zip_code": "1" * 11},
        {"store_type": "x" * 101},
    ],
)
def test_rest_rejects_oversized_filters_and_offset(
    client: TestClient, params: dict[str, object]
) -> None:
    assert client.get("/stores", params=params).status_code == 422


def test_mcp_rejects_oversized_offset_and_query(client: TestClient) -> None:
    for arguments in ({"offset": 10_001}, {"query": "x" * 101}):
        response = client.post(
            "/mcp",
            headers=MCP_HEADERS,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "search_stores", "arguments": arguments},
            },
        )
        assert response.status_code == 200
        assert response.json()["result"]["isError"] is True


def test_body_size_limit_rejects_oversized_mcp_request(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAX_REQUEST_BODY_BYTES", "256")
    with TestClient(create_app(), base_url="http://localhost:8000") as limited:
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "search_stores", "arguments": {"query": "a" * 300}},
            }
        ).encode()

        response = limited.post("/mcp", headers=MCP_HEADERS, content=payload)
        assert response.status_code == 413
        body = response.json()
        assert body["error"]["code"] == -32600
        assert "too large" in body["error"]["message"].lower()

        # Also verify streamed / chunked bodies without Content-Length are capped.
        def chunks() -> Iterator[bytes]:
            yield payload[:128]
            yield payload[128:]

        streamed = limited.post("/mcp", headers=MCP_HEADERS, content=chunks())
        assert streamed.status_code == 413
        assert streamed.json()["error"]["code"] == -32600


def test_security_headers_are_set_on_normal_and_error_responses(
    client: TestClient,
) -> None:
    for response in (
        client.get("/"),
        client.get("/stores"),
        client.post(
            "/mcp",
            headers=MCP_HEADERS,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        ),
    ):
        assert response.status_code == 200
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-frame-options"] == "DENY"


def test_rest_database_errors_return_503_without_leaking_details(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken = create_engine("postgresql+psycopg://dbuser:secretpw@127.0.0.1:1/db")
    monkeypatch.setattr(database, "get_engine", lambda: broken)

    response = client.get("/stores", params={"state": "CA"})
    assert response.status_code == 503
    text = response.text
    assert "temporarily unavailable" in text
    for detail in ("127.0.0.1", "dbuser", "secretpw", "psycopg", "sqlalche"):
        assert detail not in text
