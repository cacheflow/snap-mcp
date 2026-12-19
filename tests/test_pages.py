import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from main import create_app


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.delenv("CONTACT_EMAIL", raising=False)
    monkeypatch.delenv("MCP_ALLOWED_HOSTS", raising=False)
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "0")
    with TestClient(create_app()) as client:
        yield client


def test_home_page(client: TestClient) -> None:
    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "https://ebtapi.com/mcp" in response.text
    for href in (
        "/privacy",
        "/terms",
        "/docs",
        "https://github.com/cacheflow/ebt-snap-api",
    ):
        assert f'href="{href}"' in response.text


def test_privacy_page(client: TestClient) -> None:
    response = client.get("/privacy")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "ebtapi.com" in response.text
    assert "snapapi.com" not in response.text
    assert re.search(r"Effective \w+ \d+, \d{4}", response.text)
    for processor in ("Cloudflare", "Railway", "Supabase"):
        assert processor in response.text


def test_privacy_contact(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "ebt-snap-api/issues" in client.get("/privacy").text

    monkeypatch.setenv("CONTACT_EMAIL", "hi@example.com")
    assert 'href="mailto:hi@example.com"' in client.get("/privacy").text


def test_terms_page(client: TestClient) -> None:
    response = client.get("/terms")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "ebtapi.com" in response.text
    assert "not affiliated with" in response.text
    assert re.search(r"Effective \w+ \d+, \d{4}", response.text)
    assert 'href="/privacy"' in response.text


@pytest.mark.parametrize("path", ["/", "/privacy", "/terms"])
def test_pages_are_self_contained_and_set_no_cookies(
    client: TestClient, path: str
) -> None:
    response = client.get(path)

    assert "set-cookie" not in response.headers
    assert not re.search(r"<script|<img|<link|\bsrc=|url\(|@import", response.text)
    assert client.head(path).status_code == 200


def test_pages_do_not_shadow_the_mcp_mount(client: TestClient) -> None:
    response = client.post(
        "/mcp",
        headers={"accept": "application/json, text/event-stream"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        follow_redirects=False,
    )
    assert response.status_code == 200
    assert len(response.json()["result"]["tools"]) == 9


@pytest.mark.parametrize(
    "token", ["verify-token-123", "bHvroiSNz54U3RnG6lj7hS9wRo4rgZvjxGsFocoN7qc"]
)
def test_openai_domain_challenge(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, token: str
) -> None:
    monkeypatch.delenv("OPENAI_APPS_CHALLENGE", raising=False)
    assert client.get("/.well-known/openai-apps-challenge").status_code == 404

    monkeypatch.setenv("OPENAI_APPS_CHALLENGE", token)
    response = client.get("/.well-known/openai-apps-challenge", follow_redirects=False)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.content == token.encode("ascii")
    head = client.head("/.well-known/openai-apps-challenge")
    assert head.status_code == 200
    assert head.content == b""


def test_openapi_schema_is_ready_for_chatgpt_actions(client: TestClient) -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()

    assert spec["servers"][0]["url"] == "https://ebtapi.com"
    assert "/health" not in spec["paths"]
    assert "/" not in spec["paths"]
    assert "/terms" not in spec["paths"]
    operation_ids = {
        op["operationId"]
        for path_item in spec["paths"].values()
        for op in path_item.values()
        if isinstance(op, dict) and "operationId" in op
    }
    assert operation_ids == {
        "list_stores",
        "get_store",
        "list_rmp_restaurants",
        "get_rmp_restaurant",
        "get_dataset_freshness",
    }
