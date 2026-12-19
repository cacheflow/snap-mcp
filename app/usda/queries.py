"""Store queries against the live USDA ArcGIS layer.

Mirrors ``app.queries`` (the Postgres implementation) function for function and
returns the same response models, so REST and MCP clients see no difference.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from app.queries import STATE_NAMES
from app.routers.utils import clean
from app.schemas import (
    CountyListResponse,
    CountyRead,
    DatasetFreshness,
    StateListResponse,
    StateRead,
    StoreListResponse,
    StoreRead,
)
from app.usda.client import ArcGISClient

SOURCE_NAME = "USDA SNAP Retailer Locator (ArcGIS feature layer)"

# USDA Store_Type value -> the snake_case code this API has always returned.
STORE_TYPE_CODES: dict[str, str] = {
    "Convenience Store": "convenience_store",
    "Farmers and Markets": "farmers_and_markets",
    "Grocery Store": "grocery_store",
    "Other": "other",
    "Restaurant Meals Program": "restaurant_meals_program",
    "Specialty Store": "specialty_store",
    "Super Store": "super_store",
    "Supermarket": "supermarket",
}
STORE_TYPE_LABELS = {code: label for label, code in STORE_TYPE_CODES.items()}

# Same fields the Postgres `q` search covers.
TEXT_SEARCH_FIELDS = (
    "Store_Name",
    "Store_Street_Address",
    "City",
    "State",
    "Zip_Code",
    "Zip4",
    "County",
    "Store_Type",
)
DEFAULT_ORDER = "Store_Name ASC, Record_ID ASC"


def store_type_code(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    return STORE_TYPE_CODES.get(value) or re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def store_type_label(code: str) -> str:
    """Map a code (or a label in any case) back to USDA's Store_Type value."""
    cleaned = code.strip()
    normalized = re.sub(r"[^a-z0-9]+", "_", cleaned.lower()).strip("_")
    return STORE_TYPE_LABELS.get(normalized) or cleaned


# -- SQL fragments --------------------------------------------------------
# ArcGIS "standardized queries" accept a SQL-92 subset. Every user value goes
# through these helpers: strings are quoted with '' escaping, LIKE patterns
# escape their wildcards, and integers are formatted from real ints.


def sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _like_pattern(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return sql_string(f"%{escaped.upper()}%")


def _ci_equals(field: str, value: str) -> str:
    return f"UPPER({field}) = {sql_string(value.upper())}"


def _ci_contains(field: str, value: str) -> str:
    return f"UPPER({field}) LIKE {_like_pattern(value)} ESCAPE '\\'"


def build_where(
    *,
    state: str | None = None,
    city: str | None = None,
    zip_code: str | None = None,
    county: str | None = None,
    store_type: str | Sequence[str] | None = None,
    q: str | None = None,
) -> str:
    state = clean(state)
    city = clean(city)
    zip_code = clean(zip_code)
    county = clean(county)
    q = clean(q)

    clauses: list[str] = []
    if state:
        clauses.append(f"State = {sql_string(state.upper())}")
    if city:
        clauses.append(_ci_equals("City", city))
    if zip_code:
        clauses.append(f"Zip_Code = {sql_string(zip_code)}")
    if county:
        clauses.append(_ci_equals("County", county))

    if isinstance(store_type, str):
        if cleaned := clean(store_type):
            label = store_type_label(cleaned)
            # Partial matches, as before: 'market' finds Supermarket and
            # Farmers and Markets; 'convenience_store' finds Convenience Store.
            parts = {_ci_contains("Store_Type", label)}
            spaced = re.sub(r"[_\s]+", " ", cleaned)
            parts.add(_ci_contains("Store_Type", spaced))
            clauses.append("(" + " OR ".join(sorted(parts)) + ")")
    elif store_type:
        labels = sorted(
            {store_type_label(item) for item in store_type if isinstance(item, str) and clean(item)}
        )
        if labels:
            clauses.append(
                "Store_Type IN (" + ", ".join(sql_string(label) for label in labels) + ")"
            )

    if q:
        clauses.append(
            "(" + " OR ".join(_ci_contains(field, q) for field in TEXT_SEARCH_FIELDS) + ")"
        )

    return " AND ".join(clauses) if clauses else "1=1"


# -- mapping ---------------------------------------------------------------


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _float(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def to_store(attrs: dict[str, Any]) -> StoreRead:
    record_id = attrs.get("Record_ID")
    object_id = attrs.get("ObjectId")
    state = _text(attrs.get("State"))
    normalized_state = state.upper() if state else None
    return StoreRead(
        # ArcGIS ObjectIds are reassigned when USDA republishes the layer, so
        # `id` uses the stable USDA Record_ID.
        id=record_id if isinstance(record_id, int) else object_id or 0,
        record_id=record_id if isinstance(record_id, int) else None,
        store_name=_text(attrs.get("Store_Name")),
        store_street_address=_text(attrs.get("Store_Street_Address")),
        additional_address=_text(attrs.get("Additonal_Address")),
        city=_text(attrs.get("City")),
        state=normalized_state,
        zip_code=_text(attrs.get("Zip_Code")),
        zip4=_text(attrs.get("Zip4")),
        county=_text(attrs.get("County")),
        store_type=store_type_code(_text(attrs.get("Store_Type"))),
        latitude=_float(attrs.get("Latitude")),
        longitude=_float(attrs.get("Longitude")),
        incentive_program=_text(attrs.get("Incentive_Program")),
        grantee_name=_text(attrs.get("Grantee_Name")),
        object_id=object_id if isinstance(object_id, int) else None,
    )


# -- queries ----------------------------------------------------------------

RMP_WHERE = f"Store_Type = {sql_string(STORE_TYPE_LABELS['restaurant_meals_program'])}"


def search_stores(
    client: ArcGISClient,
    *,
    state: str | None = None,
    city: str | None = None,
    zip_code: str | None = None,
    county: str | None = None,
    store_type: str | Sequence[str] | None = None,
    q: str | None = None,
    limit: int = 25,
    offset: int = 0,
) -> StoreListResponse:
    where = build_where(
        state=state, city=city, zip_code=zip_code, county=county, store_type=store_type, q=q
    )
    total = client.count(where)
    items = []
    if offset < total: 
        stores = client.query_features(
            where=where, order_by=DEFAULT_ORDER, offset=offset, limit=limit
        )
        for store_attrs in stores:
            items.append(to_store(store_attrs))

    return StoreListResponse(total=total, limit=limit, offset=offset, items=items)


def get_store(
    client: ArcGISClient, record_id: int, *, store_type: str | None = None
) -> StoreRead | None:
    where = f"Record_ID = {int(record_id)}"
    if store_type is not None:
        where += f" AND Store_Type = {sql_string(store_type_label(store_type))}"
    rows = client.query_features(where=where, order_by="ObjectId ASC", limit=1)
    return to_store(rows[0]) if rows else None


def list_states(client: ArcGISClient, *, rmp_only: bool = False) -> StateListResponse:
    where = "State IS NOT NULL AND State <> ''"
    if rmp_only:
        where += f" AND {RMP_WHERE}"
    counts: dict[str, int] = {}
    items = []
    for state, ind in client.count_by("State", where):
        if code := _text(state):
            counts[code.upper()] = counts.get(code.upper(), 0) + ind

    for code, n in counts.items():
        items.append(StateRead(state=code, name=STATE_NAMES.get(code, code), store_count=n))
    return StateListResponse(total=len(items), items=items)


def list_rmp_counties(client: ArcGISClient, *, state: str) -> CountyListResponse:
    state_code = state.strip().upper()
    where = (
        f"{RMP_WHERE} AND State = {sql_string(state_code)} "
        "AND County IS NOT NULL AND County <> ''"
    )
    items = []
    for raw, n in client.count_by("County", where):
        if (county := _text(raw)):
            items.append(CountyRead(county=county, state=state_code, store_count=n))

    return CountyListResponse(
        state=state_code,
        state_name=STATE_NAMES.get(state_code, state_code),
        total=len(items),
        items=items,
    )


def dataset_freshness(client: ArcGISClient) -> DatasetFreshness:
    meta = client.metadata()
    return DatasetFreshness(
        source=SOURCE_NAME,
        source_url=client.config.layer_url,
        data_mode="live",
        source_updated_at=meta.data_last_edit_date,
        last_synced_at=None,
        sync_status="live",
        note=(
            "Queried live from USDA on each request (cached up to "
            f"{int(client.config.cache_ttl_seconds)}s). USDA publishes updates "
            "about every two weeks. An authorization record does not guarantee "
            "that a retailer currently accepts EBT or that its terminal works."
        ),
    )
