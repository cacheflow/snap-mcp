"""End-to-end tests for the MCP server.

These speak JSON-RPC to the real /mcp Streamable HTTP endpoint. The database is
an in-memory SQLite stand-in for Postgres so the real query code runs; it's
swapped in at app.database.get_engine, which both the HTTP routes and the MCP
tools go through.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import database
from app.queries import RMP_STORE_TYPE as RMP
from app.models import Base, Store
from main import create_app

MCP_HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
}
TOOL_NAMES = {
    "search_stores",
    "get_store",
    "search_rmp_restaurants",
    "get_rmp_restaurant",
    "search_convenience_stores",
    "search_grocery_stores",
    "list_states",
    "list_rmp_counties",
    "get_dataset_freshness",
}


class McpClient:
    def __init__(self, client: TestClient) -> None:
        self._client = client
        self._next_id = 1
        init = self.request(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "0"},
            },
        )
        assert "result" in init, init

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict:
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": self._next_id,
            "method": method,
        }
        if params is not None:
            payload["params"] = params
        self._next_id += 1
        response = self._client.post("/mcp", headers=MCP_HEADERS, json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict:
        return self.request("tools/call", {"name": name, "arguments": arguments})[
            "result"
        ]


def make_store(id: int, record_id: int, name: str, store_type: str, **kw) -> Store:
    return Store(
        id=id,
        record_id=record_id,
        store_name=name,
        store_type=store_type,
        state=kw.get("state", "CA"),
        city=kw.get("city", "Los Angeles"),
        zip_code=kw.get("zip_code", "90001"),
        county=kw.get("county", "Los Angeles"),
    )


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
                make_store(1, 100, "Taco Spot", RMP),
                make_store(
                    2,
                    101,
                    "Burger Hut",
                    RMP,
                    state="NY",
                    city="Albany",
                    county="Albany",
                ),
                make_store(3, 200, "Big Market", "Supermarket"),
            ]
        )
        session.commit()
    monkeypatch.setattr(database, "get_engine", lambda: engine)
    # These tests cover the Postgres backend; tests/test_arcgis.py covers ArcGIS.
    monkeypatch.setenv("DATA_SOURCE", "postgres")

    # Default config: no MCP_ALLOWED_HOSTS, so /mcp is open to any client.
    monkeypatch.delenv("MCP_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("RAILWAY_PUBLIC_DOMAIN", raising=False)
    # Rate limiting has its own tests.
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "0")
    with TestClient(create_app(), base_url="http://localhost:8000") as client:
        yield client


@pytest.fixture
def mcp(client: TestClient) -> McpClient:
    return McpClient(client)


def structured(result: dict) -> Any:
    assert result.get("isError") is not True, result
    return result["structuredContent"]


def test_lists_tools_with_schemas_and_read_only_hints(mcp: McpClient) -> None:
    tools = {t["name"]: t for t in mcp.request("tools/list")["result"]["tools"]}

    assert set(tools) == TOOL_NAMES
    assert all(t["annotations"]["readOnlyHint"] is True for t in tools.values())
    assert all(t["description"] for t in tools.values())

    search = tools["search_stores"]["inputSchema"]
    assert {
        "state",
        "city",
        "zip_code",
        "county",
        "store_type",
        "query",
        "limit",
        "offset",
    } == set(search["properties"])
    assert search["properties"]["limit"]["maximum"] == 100
    # RMP search can't be widened to other store types.
    assert (
        "store_type" not in tools["search_rmp_restaurants"]["inputSchema"]["properties"]
    )
    assert tools["get_store"]["inputSchema"]["required"] == ["record_id"]
    assert "outputSchema" in tools["get_store"]


def test_every_tool_has_title_and_explicit_hints(mcp: McpClient) -> None:
    # Required by the Claude and ChatGPT directories.
    tools = mcp.request("tools/list")["result"]["tools"]

    assert {t["name"]: t.get("title") for t in tools} == {
        "search_stores": "Search SNAP retailers",
        "get_store": "Get SNAP retailer",
        "search_rmp_restaurants": "Search Restaurant Meals Program restaurants",
        "get_rmp_restaurant": "Get Restaurant Meals Program restaurant",
        "search_convenience_stores": "Search convenience stores",
        "search_grocery_stores": "Search grocery stores",
        "list_states": "List states with SNAP or RMP coverage",
        "list_rmp_counties": "List Restaurant Meals Program counties",
        "get_dataset_freshness": "Get dataset freshness",
    }
    for tool in tools:
        assert tool["annotations"] == {
            "title": tool["title"],
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }


def test_city_description_is_well_formed(mcp: McpClient) -> None:
    tools = {t["name"]: t for t in mcp.request("tools/list")["result"]["tools"]}
    for name in ("search_stores", "search_rmp_restaurants"):
        city = tools[name]["inputSchema"]["properties"]["city"]
        assert city["description"] == "City name, e.g. 'Glendale'"


def test_search_stores_applies_filters(mcp: McpClient) -> None:
    body = structured(mcp.call_tool("search_stores", {"state": "CA"}))

    assert body["total"] == 2
    assert {s["record_id"] for s in body["items"]} == {100, 200}


def test_search_stores_pages_with_limit_and_offset(mcp: McpClient) -> None:
    first = structured(mcp.call_tool("search_stores", {"limit": 2}))
    second = structured(mcp.call_tool("search_stores", {"limit": 2, "offset": 2}))

    assert first["total"] == second["total"] == 3
    assert len(first["items"]) == 2 and len(second["items"]) == 1


def test_search_rmp_restaurants_returns_only_rmp(mcp: McpClient) -> None:
    body = structured(mcp.call_tool("search_rmp_restaurants", {}))

    assert body["total"] == 2
    assert {s["store_type"] for s in body["items"]} == {RMP}


def test_get_store_returns_record(mcp: McpClient) -> None:
    body = structured(mcp.call_tool("get_store", {"record_id": 200}))

    assert body["store_name"] == "Big Market"


def test_get_rmp_restaurant_reports_non_rmp_as_tool_error(mcp: McpClient) -> None:
    # 200 exists but is not an RMP location.
    result = mcp.call_tool("get_rmp_restaurant", {"record_id": 200})

    assert result["isError"] is True
    assert "200" in result["content"][0]["text"]


def test_list_states_returns_all_states_with_counts(mcp: McpClient) -> None:
    body = structured(mcp.call_tool("list_states", {}))

    assert body == {
        "total": 2,
        "items": [
            {"state": "CA", "name": "California", "store_count": 2},
            {"state": "NY", "name": "New York", "store_count": 1},
        ],
    }


def test_list_states_rmp_only_filters_to_rmp_locations(mcp: McpClient) -> None:
    body = structured(mcp.call_tool("list_states", {"rmp_only": True}))

    assert body == {
        "total": 2,
        "items": [
            {"state": "CA", "name": "California", "store_count": 1},
            {"state": "NY", "name": "New York", "store_count": 1},
        ],
    }


def test_list_rmp_counties_returns_participating_counties(mcp: McpClient) -> None:
    body = structured(mcp.call_tool("list_rmp_counties", {"state": "ca"}))

    assert body == {
        "state": "CA",
        "state_name": "California",
        "total": 1,
        "items": [{"county": "Los Angeles", "state": "CA", "store_count": 1}],
    }


def test_list_rmp_counties_returns_empty_for_non_rmp_state(mcp: McpClient) -> None:
    body = structured(mcp.call_tool("list_rmp_counties", {"state": "MS"}))

    assert body == {
        "state": "MS",
        "state_name": "Mississippi",
        "total": 0,
        "items": [],
    }


def test_list_rmp_counties_rejects_full_state_name(mcp: McpClient) -> None:
    result = mcp.call_tool("list_rmp_counties", {"state": "California"})

    assert result["isError"] is True


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("search_stores", {"city": "Glendale"}),
        ("get_store", {"record_id": 200}),
        ("search_rmp_restaurants", {"city": "Glendale"}),
        ("get_rmp_restaurant", {"record_id": 100}),
        ("list_states", {}),
        ("list_rmp_counties", {"state": "CA"}),
    ],
)
def test_database_errors_do_not_reach_the_client(
    mcp: McpClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tool: str,
    arguments: dict[str, Any],
) -> None:
    # Nothing listens on port 1, so this is a real driver connection error.
    broken = create_engine("postgresql+psycopg://dbuser:secretpw@127.0.0.1:1/db")
    monkeypatch.setattr(database, "get_engine", lambda: broken)

    result = mcp.call_tool(tool, arguments)

    assert result["isError"] is True
    text = result["content"][0]["text"]
    assert "temporarily unavailable" in text
    for detail in ("127.0.0.1", "dbuser", "psycopg", "sqlalche"):
        assert detail not in text
    # The cause is still there for whoever runs the server.
    assert "127.0.0.1" in caplog.text


def test_invalid_arguments_are_rejected(mcp: McpClient) -> None:
    result = mcp.call_tool("search_stores", {"limit": 1000})

    assert result["isError"] is True


def _tools_list_status(client: TestClient, host: str, origin: str | None = None) -> int:
    headers = {**MCP_HEADERS, "host": host}
    if origin:
        headers["origin"] = origin
    return client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    ).status_code


@pytest.mark.parametrize(
    ("host", "origin"),
    [
        ("localhost:8000", None),
        ("ebt-rmp-api-production.up.railway.app", None),
        ("api.some-custom-domain.com", None),
        ("api.some-custom-domain.com", "https://chatgpt.com"),
        ("api.some-custom-domain.com", "https://claude.ai"),
        ("api.some-custom-domain.com", "http://localhost:6274"),
    ],
)
def test_open_to_any_client_by_default(
    client: TestClient, host: str, origin: str | None
) -> None:
    assert _tools_list_status(client, host, origin) == 200


@pytest.mark.parametrize("value", ["", "*", " * "])
def test_empty_or_wildcard_allowed_hosts_stays_open(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", value)
    with TestClient(create_app(), base_url="http://localhost:8000") as app_client:
        assert _tools_list_status(app_client, "anything.example.com") == 200


@pytest.fixture
def locked(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", " a.example.com , b.example.com ")
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", "ebt.up.railway.app")
    monkeypatch.setenv("MCP_ALLOWED_ORIGINS", "https://claude.ai")
    with TestClient(create_app(), base_url="http://localhost:8000") as app_client:
        yield app_client


@pytest.mark.parametrize(
    "host",
    [
        "a.example.com",
        "b.example.com:443",
        "ebt.up.railway.app",
        "localhost",
        "127.0.0.1:9999",
    ],
)
def test_locked_down_allows_listed_hosts(locked: TestClient, host: str) -> None:
    assert _tools_list_status(locked, host) == 200


def test_locked_down_rejects_unlisted_host(locked: TestClient) -> None:
    assert _tools_list_status(locked, "evil.example.com") == 421


def test_locked_down_checks_origin(locked: TestClient) -> None:
    assert _tools_list_status(locked, "a.example.com", "https://claude.ai") == 200
    assert (
        _tools_list_status(locked, "a.example.com", "https://evil.example.com") == 403
    )


def test_search_stores_filters_by_county(mcp: McpClient) -> None:
    result = structured(mcp.call_tool("search_stores", {"county": "Albany"}))
    assert [s["store_name"] for s in result["items"]] == ["Burger Hut"]


def test_http_routes_still_work(client: TestClient) -> None:
    # The routes and tools share app.queries; guard the refactor.
    assert client.get("/stores", params={"state": "CA"}).json()["total"] == 2
    assert client.get("/rmp").json()["total"] == 2
    assert client.get("/rmp/200").status_code == 404
    assert client.get("/stores/200").json()["store_name"] == "Big Market"
    assert client.get("/health").json() == {"status": "ok"}
