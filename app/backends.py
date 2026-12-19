"""Data source for the REST routes and MCP tools.

``DATA_SOURCE=arcgis`` (the default) queries the USDA ArcGIS layer live.
``DATA_SOURCE=postgres`` serves the existing Postgres/Supabase copy through
``app.queries``, unchanged, as a fallback and for rollback.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Protocol

from app import queries as pg_queries
from app.database import session_scope
from app.schemas import (
    CountyListResponse,
    DatasetFreshness,
    StateListResponse,
    StoreListResponse,
    StoreRead,
)
from app.usda import queries as usda_queries
from app.usda.client import ArcGISClient, get_arcgis_client

RMP_STORE_TYPE = pg_queries.RMP_STORE_TYPE
CONVENIENCE_STORE_TYPE = pg_queries.CONVENIENCE_STORE_TYPE
GROCERY_STORE_TYPES = [
    pg_queries.GROCERY_STORE_TYPE,
    pg_queries.SUPER_STORE_TYPE,
    pg_queries.SUPER_MARKET_TYPE,
]


class StoreBackend(Protocol):
    name: str

    def search_stores(
        self,
        *,
        state: str | None = None,
        city: str | None = None,
        zip_code: str | None = None,
        county: str | None = None,
        store_type: str | Sequence[str] | None = None,
        q: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> StoreListResponse: ...

    def get_store(self, record_id: int, *, store_type: str | None = None) -> StoreRead | None: ...

    def list_states(self, *, rmp_only: bool = False) -> StateListResponse: ...

    def list_rmp_counties(self, *, state: str) -> CountyListResponse: ...

    def dataset_freshness(self) -> DatasetFreshness: ...


class ArcGISBackend:
    name = "arcgis"

    def __init__(self, client: ArcGISClient) -> None:
        self.client = client

    def search_stores(self, **filters) -> StoreListResponse:
        return usda_queries.search_stores(self.client, **filters)

    def get_store(self, record_id: int, *, store_type: str | None = None) -> StoreRead | None:
        return usda_queries.get_store(self.client, record_id, store_type=store_type)

    def list_states(self, *, rmp_only: bool = False) -> StateListResponse:
        return usda_queries.list_states(self.client, rmp_only=rmp_only)

    def list_rmp_counties(self, *, state: str) -> CountyListResponse:
        return usda_queries.list_rmp_counties(self.client, state=state)

    def dataset_freshness(self) -> DatasetFreshness:
        return usda_queries.dataset_freshness(self.client)


class PostgresBackend:
    name = "postgres"

    def search_stores(self, **filters) -> StoreListResponse:
        with session_scope() as session:
            result = pg_queries.search_stores(session, **filters)
            # Materialize while the session is open.
            return StoreListResponse.model_validate(result.model_dump())

    def get_store(self, record_id: int, *, store_type: str | None = None) -> StoreRead | None:
        with session_scope() as session:
            store = pg_queries.get_store(session, record_id, store_type=store_type)
            return StoreRead.model_validate(store) if store is not None else None

    def list_states(self, *, rmp_only: bool = False) -> StateListResponse:
        with session_scope() as session:
            return pg_queries.list_states(session, rmp_only=rmp_only)

    def list_rmp_counties(self, *, state: str) -> CountyListResponse:
        with session_scope() as session:
            return pg_queries.list_rmp_counties(session, state=state)

    def dataset_freshness(self) -> DatasetFreshness:
        return DatasetFreshness(
            source=usda_queries.SOURCE_NAME,
            source_url=None,
            data_mode="snapshot",
            source_updated_at=None,
            last_synced_at=None,
            sync_status="unknown",
            note=(
                "Served from a Postgres copy of the USDA data. The copy's import "
                "date is not tracked, so it may be out of date. An authorization "
                "record does not guarantee that a retailer currently accepts EBT "
                "or that its terminal works."
            ),
        )


def data_source() -> str:
    value = os.getenv("DATA_SOURCE", "arcgis").strip().lower() or "arcgis"
    if value not in {"arcgis", "postgres"}:
        raise RuntimeError("DATA_SOURCE must be 'arcgis' or 'postgres'")
    return value


def get_backend() -> StoreBackend:
    if data_source() == "postgres":
        return PostgresBackend()
    return ArcGISBackend(get_arcgis_client())
