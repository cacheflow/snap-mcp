"""Tests for the live USDA ArcGIS backend.

External calls are mocked with httpx.MockTransport. ``FakeArcGIS`` loads
features into an in-memory SQLite table using the layer's real field names and
runs the WHERE / ORDER BY / paging / statistics parameters we send against it,
so these tests check that the generated SQL actually selects the right rows,
not just that some string was built.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from app.usda import client as client_module
from app.usda import queries as usda
from app.usda.client import ArcGISClient, ArcGISConfig, ArcGISError
from main import create_app
from tests.test_mcp import McpClient, structured

LAYER = "https://arcgis.test/FeatureServer/0"
FIELDS = [
    "Record_ID", "Store_Name", "Store_Street_Address", "Additonal_Address", "City",
    "State", "Zip_Code", "Zip4", "County", "Store_Type", "Latitude", "Longitude",
    "Incentive_Program", "Grantee_Name", "ObjectId",
]  # fmt: skip
DATA_LAST_EDIT_MS = 1796242813686  # 2026-12-02T...Z


def feature(object_id: int, record_id: int, name: str, store_type: str, **kw: Any) -> dict:
    return {
        "Record_ID": record_id,
        "Store_Name": name,
        "Store_Street_Address": kw.get("street", "1 Main St"),
        "Additonal_Address": kw.get("additional"),
        "City": kw.get("city", "Los Angeles"),
        "State": kw.get("state", "CA"),
        "Zip_Code": kw.get("zip_code", "90001"),
        "Zip4": kw.get("zip4", "    "),
        "County": kw.get("county", "LOS ANGELES"),
        "Store_Type": store_type,
        "Latitude": 34.0,
        "Longitude": -118.0,
        "Incentive_Program": kw.get("incentive"),
        "Grantee_Name": None,
        "ObjectId": object_id,
    }


FEATURES = [
    feature(1, 100, "Taco Spot", "Restaurant Meals Program"),
    feature(2, 101, "Burger Hut", "Restaurant Meals Program", state="NY", city="Albany", county="ALBANY"),
    feature(3, 200, "Big Market", "Supermarket"),
    feature(4, 201, "Corner 100%_Deli", "Convenience Store"),
    feature(5, 202, "O'Brien's Grocery", "Grocery Store", city="Glendale"),
    feature(6, 203, "Cheese Shop", "Specialty Store"),
    feature(7, 204, "Mega Store", "Super Store", state="MS", city="Madison", county="MADISON"),
    feature(8, 205, "Farm Stand", "Farmers and Markets", incentive="Waiver"),
    # USDA lists this Record_ID twice: as a store and as an RMP restaurant.
    feature(9, 300, "Dual Listing", "Convenience Store"),
    feature(10, 300, "Dual Listing", "Restaurant Meals Program"),
]  # fmt: skip


class FakeArcGIS:
    def __init__(self, features: list[dict]) -> None:
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.execute(f"CREATE TABLE layer ({', '.join(FIELDS)})")
        self.db.executemany(
            f"INSERT INTO layer VALUES ({', '.join('?' * len(FIELDS))})",
            [[f[name] for name in FIELDS] for f in features],
        )
        self.requests: list[dict[str, str]] = []
        self.fail_next: list[httpx.Response] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.fail_next:
            return self.fail_next.pop(0)
        if request.method == "POST":
            params = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        else:
            params = dict(request.url.params)
        self.requests.append(params)
        assert params.get("f") == "json"
        if request.url.path.endswith("/query"):
            return httpx.Response(200, json=self.query(params))
        return httpx.Response(
            200,
            json={
                "maxRecordCount": 1000,
                "editingInfo": {
                    "dataLastEditDate": DATA_LAST_EDIT_MS,
                    "schemaLastEditDate": DATA_LAST_EDIT_MS,
                },
                "fields": [{"name": n} for n in FIELDS],
            },
        )

    def query(self, p: dict[str, str]) -> dict:
        where = p["where"]
        if p.get("returnCountOnly") == "true":
            (n,) = self.db.execute(f"SELECT COUNT(*) FROM layer WHERE {where}").fetchone()
            return {"count": n}
        if group := p.get("groupByFieldsForStatistics"):
            stat = json.loads(p["outStatistics"])[0]
            rows = self.db.execute(
                f"SELECT {group}, COUNT({stat['onStatisticField']}) FROM layer "
                f"WHERE {where} GROUP BY {group} ORDER BY {group}"
            ).fetchall()
            return {"features": [{"attributes": {group: g, "N": n}} for g, n in rows]}
        sql = f"SELECT {', '.join(FIELDS)} FROM layer WHERE {where}"
        if order := p.get("orderByFields"):
            sql += f" ORDER BY {order}"
        sql += f" LIMIT {int(p['resultRecordCount'])} OFFSET {int(p.get('resultOffset', 0))}"
        rows = self.db.execute(sql).fetchall()
        return {"features": [{"attributes": dict(zip(FIELDS, row))} for row in rows]}


def make_client(fake: FakeArcGIS, **config: Any) -> ArcGISClient:
    sleeps: list[float] = []
    client = ArcGISClient(
        ArcGISConfig(layer_url=LAYER, **config),
        transport=httpx.MockTransport(fake.handler),
        sleep=sleeps.append,
    )
    client.sleeps = sleeps  # type: ignore[attr-defined]
    return client


@pytest.fixture
def fake() -> FakeArcGIS:
    return FakeArcGIS(FEATURES)


@pytest.fixture
def arcgis(fake: FakeArcGIS) -> ArcGISClient:
    return make_client(fake, cache_ttl_seconds=0)


# -- client ------------------------------------------------------------------


def test_metadata_reads_data_last_edit_date(arcgis: ArcGISClient) -> None:
    meta = arcgis.metadata()
    assert meta.data_last_edit_date is not None
    assert int(meta.data_last_edit_date.timestamp() * 1000) == DATA_LAST_EDIT_MS
    assert meta.max_record_count == 1000
    assert "Record_ID" in meta.field_names


def test_arcgis_error_object_in_http_200_is_raised(fake: FakeArcGIS) -> None:
    fake.fail_next = [
        httpx.Response(
            200,
            json={"error": {"code": 400, "message": "Invalid query", "details": ["bad where"]}},
        )
    ]
    client = make_client(fake, cache_ttl_seconds=0)
    with pytest.raises(ArcGISError) as exc:
        client.count("1=1")
    assert exc.value.code == 400 and not exc.value.transient
    assert "bad where" in str(exc.value)
    assert client.sleeps == []  # type: ignore[attr-defined]  # not retried


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(429),
        httpx.Response(503),
        httpx.Response(200, json={"error": {"code": 504, "message": "timeout"}}),
        httpx.Response(200, text="<html>gateway</html>"),
    ],
)
def test_transient_failures_are_retried_with_backoff(
    fake: FakeArcGIS, failure: httpx.Response
) -> None:
    fake.fail_next = [failure, failure]
    client = make_client(fake, cache_ttl_seconds=0, max_retries=3)
    assert client.count("1=1") == len(FEATURES)
    sleeps = client.sleeps  # type: ignore[attr-defined]
    assert len(sleeps) == 2
    assert 0 <= sleeps[0] <= 0.5 and 0 <= sleeps[1] <= 1.0


def test_retries_give_up_after_max_retries(fake: FakeArcGIS) -> None:
    fake.fail_next = [httpx.Response(503)] * 5
    client = make_client(fake, cache_ttl_seconds=0, max_retries=2)
    with pytest.raises(ArcGISError) as exc:
        client.count("1=1")
    assert exc.value.code == 503
    assert len(client.sleeps) == 2  # type: ignore[attr-defined]


def test_transport_errors_are_retried() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectTimeout("slow", request=request)
        return httpx.Response(200, json={"count": 7})

    client = ArcGISClient(
        ArcGISConfig(layer_url=LAYER, cache_ttl_seconds=0),
        transport=httpx.MockTransport(handler),
        sleep=lambda _: None,
    )
    assert client.count("1=1") == 7
    assert calls == 2


def test_client_errors_are_not_retried(fake: FakeArcGIS) -> None:
    fake.fail_next = [httpx.Response(404)]
    client = make_client(fake, cache_ttl_seconds=0)
    with pytest.raises(ArcGISError):
        client.count("1=1")
    assert client.sleeps == []  # type: ignore[attr-defined]


def test_responses_are_cached(fake: FakeArcGIS) -> None:
    client = make_client(fake, cache_ttl_seconds=60)
    client.count("1=1")
    client.count("1=1")
    client.count("State = 'NY'")
    assert len(fake.requests) == 2


def test_errors_are_not_cached(fake: FakeArcGIS) -> None:
    fake.fail_next = [httpx.Response(400)]
    client = make_client(fake, cache_ttl_seconds=60)
    with pytest.raises(ArcGISError):
        client.count("1=1")
    assert client.count("1=1") == len(FEATURES)


def test_large_limits_are_fetched_in_pages(fake: FakeArcGIS) -> None:
    client = make_client(fake, cache_ttl_seconds=0, max_record_count=3)
    rows = client.query_features(where="1=1", order_by="ObjectId ASC", limit=8)
    assert [r["ObjectId"] for r in rows] == [1, 2, 3, 4, 5, 6, 7, 8]
    pages = [(r["resultOffset"], r["resultRecordCount"]) for r in fake.requests]
    assert pages == [("0", "3"), ("3", "3"), ("6", "2")]


def test_queries_are_posted_so_long_where_clauses_fit(fake: FakeArcGIS) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.method)
        return fake.handler(request)

    client = ArcGISClient(
        ArcGISConfig(layer_url=LAYER, cache_ttl_seconds=0),
        transport=httpx.MockTransport(handler),
    )
    usda.search_stores(client, q="x" * 100, state="CA", city="Los Angeles")
    assert set(seen) == {"POST"}


# -- WHERE clauses -------------------------------------------------------------


def test_quotes_in_values_cannot_break_out_of_strings(arcgis: ArcGISClient) -> None:
    where = usda.build_where(q="O'Brien")
    assert "'%O''BRIEN%'" in where
    hits = usda.search_stores(arcgis, q="o'brien")
    assert [s.store_name for s in hits.items] == ["O'Brien's Grocery"]

    injected = usda.search_stores(arcgis, city="x' OR '1'='1")
    assert injected.total == 0


def test_like_wildcards_in_search_are_literal(arcgis: ArcGISClient) -> None:
    # As wildcards these would match every row; as literals, only one name has them.
    assert usda.search_stores(arcgis, q="%").total == 1
    assert usda.search_stores(arcgis, q="_").total == 1
    assert usda.search_stores(arcgis, q="100%_").total == 1


def test_no_filters_selects_everything() -> None:
    assert usda.build_where() == "1=1"


# -- query behavior --------------------------------------------------------------


def test_store_type_values_keep_the_existing_codes(arcgis: ArcGISClient) -> None:
    types = {s.store_type for s in usda.search_stores(arcgis, limit=100).items}
    assert types == {
        "restaurant_meals_program", "supermarket", "convenience_store", "grocery_store",
        "specialty_store", "super_store", "farmers_and_markets",
    }  # fmt: skip


def test_rmp_search_uses_the_usda_rmp_classification(arcgis: ArcGISClient) -> None:
    result = usda.search_stores(arcgis, store_type=usda.store_type_code("Restaurant Meals Program"))
    assert {s.store_name for s in result.items} == {"Taco Spot", "Burger Hut", "Dual Listing"}
    # Specialty stores and other food retailers are never RMP results.
    assert all(s.store_type == "restaurant_meals_program" for s in result.items)


@pytest.mark.parametrize(
    ("store_type", "expected"),
    [
        ("Supermarket", {"Big Market"}),
        ("supermarket", {"Big Market"}),
        ("convenience_store", {"Corner 100%_Deli", "Dual Listing"}),
        ("Convenience Store", {"Corner 100%_Deli", "Dual Listing"}),
        ("market", {"Big Market", "Farm Stand"}),
        ("farmers_and_markets", {"Farm Stand"}),
    ],
)
def test_store_type_filter_matches_codes_labels_and_partials(
    arcgis: ArcGISClient, store_type: str, expected: set[str]
) -> None:
    result = usda.search_stores(arcgis, store_type=store_type)
    assert {s.store_name for s in result.items} == expected


def test_grocery_tool_types_map_to_usda_labels(arcgis: ArcGISClient) -> None:
    result = usda.search_stores(
        arcgis, store_type=["grocery_store", "super_store", "supermarket"]
    )
    assert {s.store_name for s in result.items} == {
        "Big Market", "O'Brien's Grocery", "Mega Store",
    }  # fmt: skip


def test_city_and_county_match_case_insensitively(arcgis: ArcGISClient) -> None:
    assert usda.search_stores(arcgis, county="Madison").total == 1
    assert usda.search_stores(arcgis, city="GLENDALE").total == 1
    assert usda.search_stores(arcgis, state="ny").total == 1


def test_search_pages_and_orders_by_name(arcgis: ArcGISClient) -> None:
    first = usda.search_stores(arcgis, state="CA", limit=3)
    second = usda.search_stores(arcgis, state="CA", limit=3, offset=3)
    names = [s.store_name for s in first.items + second.items]
    assert first.total == second.total == 8
    assert names == sorted(names)
    beyond = usda.search_stores(arcgis, state="CA", offset=50)
    assert beyond.items == [] and beyond.total == 8


def test_records_are_mapped_to_the_existing_response_shape(arcgis: ArcGISClient) -> None:
    store = usda.get_store(arcgis, 205)
    assert store is not None
    assert store.id == store.record_id == 205
    assert store.object_id == 8
    assert store.zip4 is None  # USDA pads empty Zip4 with spaces
    assert store.incentive_program == "Waiver"
    assert store.store_type == "farmers_and_markets"


def test_get_store_with_duplicate_record_ids(arcgis: ArcGISClient) -> None:
    rmp = usda.get_store(arcgis, 300, store_type="restaurant_meals_program")
    assert rmp is not None and rmp.store_type == "restaurant_meals_program"
    any_listing = usda.get_store(arcgis, 300)
    assert any_listing is not None and any_listing.object_id == 9
    assert usda.get_store(arcgis, 200, store_type="restaurant_meals_program") is None
    assert usda.get_store(arcgis, 999) is None


def test_list_states(arcgis: ArcGISClient) -> None:
    assert usda.list_states(arcgis).model_dump() == {
        "total": 3,
        "items": [
            {"state": "CA", "name": "California", "store_count": 8},
            {"state": "MS", "name": "Mississippi", "store_count": 1},
            {"state": "NY", "name": "New York", "store_count": 1},
        ],
    }
    rmp = usda.list_states(arcgis, rmp_only=True)
    assert [(s.state, s.store_count) for s in rmp.items] == [("CA", 2), ("NY", 1)]


def test_list_rmp_counties(arcgis: ArcGISClient) -> None:
    result = usda.list_rmp_counties(arcgis, state="ca")
    assert result.model_dump() == {
        "state": "CA",
        "state_name": "California",
        "total": 1,
        "items": [{"county": "LOS ANGELES", "state": "CA", "store_count": 2}],
    }
    assert usda.list_rmp_counties(arcgis, state="MS").items == []


# -- REST and MCP through the app -------------------------------------------------


@pytest.fixture
def app_client(
    fake: FakeArcGIS, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    client = make_client(fake, cache_ttl_seconds=0)
    monkeypatch.setenv("DATA_SOURCE", "arcgis")
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "0")
    monkeypatch.delenv("MCP_ALLOWED_HOSTS", raising=False)
    monkeypatch.setattr("app.backends.get_arcgis_client", lambda: client)
    # No database is configured, so any accidental Postgres access would fail.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with TestClient(create_app(), base_url="http://localhost:8000") as test_client:
        yield test_client


@pytest.fixture
def mcp(app_client: TestClient) -> McpClient:
    return McpClient(app_client)


def test_rest_routes_use_arcgis(app_client: TestClient) -> None:
    assert app_client.get("/stores", params={"state": "CA", "limit": 2}).json()["total"] == 8
    rmp = app_client.get("/rmp", params={"state": "CA"}).json()
    assert {s["store_name"] for s in rmp["items"]} == {"Taco Spot", "Dual Listing"}
    assert app_client.get("/rmp/200").status_code == 404
    assert app_client.get("/rmp/300").json()["store_type"] == "restaurant_meals_program"
    assert app_client.get("/stores/200").json()["store_name"] == "Big Market"
    assert app_client.get("/stores/999").status_code == 404


def test_freshness_endpoint(app_client: TestClient) -> None:
    body = app_client.get("/metadata/freshness").json()
    assert body["data_mode"] == "live"
    assert body["sync_status"] == "live"
    assert body["source_url"] == LAYER
    assert body["source_updated_at"].startswith("2026-12-")
    assert "terminal" in body["note"]


def test_mcp_tools_use_arcgis(mcp: McpClient) -> None:
    rmp = structured(mcp.call_tool("search_rmp_restaurants", {"state": "NY"}))
    assert [s["store_name"] for s in rmp["items"]] == ["Burger Hut"]

    grocery = structured(mcp.call_tool("search_grocery_stores", {"state": "MS"}))
    assert [s["store_name"] for s in grocery["items"]] == ["Mega Store"]

    conv = structured(mcp.call_tool("search_convenience_stores", {"city": "Los Angeles"}))
    assert conv["total"] == 2

    store = structured(mcp.call_tool("get_store", {"record_id": 203}))
    assert store["store_type"] == "specialty_store"

    not_rmp = mcp.call_tool("get_rmp_restaurant", {"record_id": 203})
    assert not_rmp["isError"] is True

    counties = structured(mcp.call_tool("list_rmp_counties", {"state": "NY"}))
    assert counties["items"] == [{"county": "ALBANY", "state": "NY", "store_count": 1}]

    fresh = structured(mcp.call_tool("get_dataset_freshness", {}))
    assert fresh["data_mode"] == "live"


def test_mcp_instructions_mention_terminals(mcp: McpClient) -> None:
    init = mcp.request(
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "0"},
        },
    )
    assert "payment terminal" in init["result"]["instructions"]


def test_upstream_failures_become_clean_errors(
    app_client: TestClient,
    mcp: McpClient,
    fake: FakeArcGIS,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake.fail_next = [
        httpx.Response(200, json={"error": {"code": 400, "message": "secret detail"}})
    ]
    response = app_client.get("/stores", params={"state": "CA"})
    assert response.status_code == 503
    assert "secret detail" not in response.text

    fake.fail_next = [httpx.Response(404)]
    result = mcp.call_tool("search_stores", {"state": "CA"})
    assert result["isError"] is True
    assert "temporarily unavailable" in result["content"][0]["text"]
    assert "secret detail" in caplog.text  # still logged for the operator


def test_default_data_source_is_arcgis(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import backends

    monkeypatch.delenv("DATA_SOURCE", raising=False)
    assert isinstance(backends.get_backend(), backends.ArcGISBackend)
    monkeypatch.setenv("DATA_SOURCE", "postgres")
    assert isinstance(backends.get_backend(), backends.PostgresBackend)
    monkeypatch.setenv("DATA_SOURCE", "mongo")
    with pytest.raises(RuntimeError):
        backends.get_backend()


def test_config_reads_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USDA_ARCGIS_LAYER_URL", "https://example.test/layer/0/")
    monkeypatch.setenv("USDA_ARCGIS_TIMEOUT_SECONDS", "4")
    monkeypatch.setenv("USDA_ARCGIS_CACHE_TTL_SECONDS", "0")
    config = ArcGISConfig.from_env()
    assert config.layer_url == "https://example.test/layer/0"
    assert config.timeout_seconds == 4 and config.cache_ttl_seconds == 0
    assert client_module.DEFAULT_LAYER_URL.endswith("/FeatureServer/0")


