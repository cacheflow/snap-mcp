from datetime import datetime

from pydantic import BaseModel, ConfigDict


class StoreRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    record_id: int | None
    store_name: str | None
    store_street_address: str | None
    additional_address: str | None
    city: str | None
    state: str | None
    zip_code: str | None
    zip4: str | None
    county: str | None
    store_type: str | None
    latitude: float | None
    longitude: float | None
    incentive_program: str | None
    grantee_name: str | None
    object_id: int | None


class StoreListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[StoreRead]


class StateRead(BaseModel):
    state: str
    name: str
    store_count: int


class StateListResponse(BaseModel):
    total: int
    items: list[StateRead]


class CountyRead(BaseModel):
    county: str
    state: str
    store_count: int


class CountyListResponse(BaseModel):
    state: str
    state_name: str
    total: int
    items: list[CountyRead]


class DatasetFreshness(BaseModel):
    source: str
    source_url: str | None
    # "live": every request queries USDA ArcGIS. "snapshot": served from the
    # Postgres copy loaded by scripts/import_stores.py.
    data_mode: str
    # When USDA last edited the data (ArcGIS editingInfo.dataLastEditDate).
    source_updated_at: datetime | None
    last_synced_at: datetime | None
    sync_status: str
    note: str
