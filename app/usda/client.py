"""Typed client for the USDA SNAP retailer ArcGIS feature layer.

The layer is public and unauthenticated. ArcGIS has two failure styles: normal
HTTP errors (429, 5xx), and an ``{"error": {...}}`` object returned with HTTP
200. Both are surfaced as ``ArcGISError``; transient ones are retried with
exponential backoff and jitter.
"""

from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any
from app.cache.lru_cache import LRUCache

import httpx

logger = logging.getLogger(__name__)

DEFAULT_LAYER_URL = (
    "https://services1.arcgis.com/RLQu0rK7h4kbsBq5/arcgis/rest/services/"
    "snap_retailer_location_data/FeatureServer/0"
)
# ArcGIS reports these error codes in-body for overload and timeouts.
TRANSIENT_ARCGIS_CODES = {429, 500, 502, 503, 504}
TRANSIENT_HTTP_STATUSES = {429, 500, 502, 503, 504}


class ArcGISError(Exception):
    """The USDA ArcGIS service failed or returned an error object."""

    def __init__(self, message: str, *, code: int | None = None, transient: bool = False):
        super().__init__(message)
        self.code = code
        self.transient = transient


@dataclass(frozen=True)
class ArcGISConfig:
    layer_url: str = DEFAULT_LAYER_URL
    timeout_seconds: float = 15.0
    max_retries: int = 3
    backoff_base_seconds: float = 0.5
    backoff_max_seconds: float = 8.0
    cache_ttl_seconds: float = 300.0
    cache_max_entries: int = 512
    max_record_count: int = 1000

    @classmethod
    def from_env(cls) -> "ArcGISConfig":
        def num(name: str, default: float) -> float:
            raw = os.getenv(name, "").strip()
            return float(raw) if raw else default

        return cls(
            layer_url=(os.getenv("USDA_ARCGIS_LAYER_URL", "").strip().rstrip("/"))
            or DEFAULT_LAYER_URL,
            timeout_seconds=num("USDA_ARCGIS_TIMEOUT_SECONDS", cls.timeout_seconds),
            max_retries=int(num("USDA_ARCGIS_MAX_RETRIES", cls.max_retries)),
            cache_ttl_seconds=num("USDA_ARCGIS_CACHE_TTL_SECONDS", cls.cache_ttl_seconds),
        )


@dataclass(frozen=True)
class LayerMetadata:
    data_last_edit_date: datetime | None
    schema_last_edit_date: datetime | None
    max_record_count: int | None
    field_names: tuple[str, ...]


def _epoch_ms(value: Any) -> datetime | None:
    if isinstance(value, (int, float)) and value > 0:
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    return None


class ArcGISClient:
    def __init__(
        self,
        config: ArcGISConfig | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
    ) -> None:
        self.config = config or ArcGISConfig()
        self._http = httpx.Client(
            timeout=self.config.timeout_seconds,
            transport=transport,
            headers={"user-agent": "ebtapi.com"},
        )
        self._cache = LRUCache(self.config.cache_ttl_seconds, self.config.cache_max_entries)
        self._sleep = sleep

    def close(self) -> None:
        self._http.close()

    # -- low level -------------------------------------------------------

    def _get_json(
        self, url: str, params: dict[str, Any], *, method: str = "POST"
    ) -> dict[str, Any]:
        params = {**params, "f": "json"}
        cache_key = method + " " + url + "?" + json.dumps(params, sort_keys=True, default=str)
        if (cached := self._cache.get(cache_key)) is not None:
            return cached

        attempts = self.config.max_retries + 1
        last_error: ArcGISError | None = None
        for attempt in range(attempts):
            try:
                body = self._request_once(method, url, params)
            except ArcGISError as exc:
                last_error = exc
                if not exc.transient or attempt == attempts - 1:
                    raise
                delay = min(
                    self.config.backoff_max_seconds,
                    self.config.backoff_base_seconds * (2**attempt),
                )
                delay = random.uniform(0, delay)  # full jitter
                logger.warning(
                    "USDA ArcGIS request failed (%s); retry %d/%d in %.2fs",
                    exc, attempt + 1, attempts - 1, delay,
                )
                self._sleep(delay)
                continue
            self._cache.set(cache_key, body)
            return body
        raise last_error or ArcGISError("USDA ArcGIS request failed")

    def _request_once(
        self, method: str, url: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            if method == "GET":
                response = self._http.get(url, params=params)
            else:
                # POST form-encodes parameters, so long WHERE clauses never hit
                # URL length limits.
                response = self._http.post(url, data=params)
        except httpx.TimeoutException as exc:
            raise ArcGISError("USDA ArcGIS request timed out", transient=True) from exc
        except httpx.TransportError as exc:
            raise ArcGISError("Could not reach USDA ArcGIS", transient=True) from exc

        if response.status_code >= 400:
            raise ArcGISError(
                f"USDA ArcGIS returned HTTP {response.status_code}",
                code=response.status_code,
                transient=response.status_code in TRANSIENT_HTTP_STATUSES,
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise ArcGISError("USDA ArcGIS returned invalid JSON", transient=True) from exc
        if not isinstance(body, dict):
            raise ArcGISError("USDA ArcGIS returned an unexpected response")

        if isinstance(error := body.get("error"), dict):
            code = error.get("code")
            code = code if isinstance(code, int) else None
            details = "; ".join(str(d) for d in error.get("details") or [] if d)
            message = str(error.get("message") or "ArcGIS error")
            raise ArcGISError(
                f"USDA ArcGIS error {code}: {message}" + (f" ({details})" if details else ""),
                code=code,
                transient=code in TRANSIENT_ARCGIS_CODES,
            )
        return body

    # -- layer API ---------------------------------------------------------

    def metadata(self) -> LayerMetadata:
        body = self._get_json(self.config.layer_url, {}, method="GET")
        editing = body.get("editingInfo") or {}
        return LayerMetadata(
            data_last_edit_date=_epoch_ms(editing.get("dataLastEditDate")),
            schema_last_edit_date=_epoch_ms(editing.get("schemaLastEditDate")),
            max_record_count=body.get("maxRecordCount"),
            field_names=tuple(f.get("name") for f in body.get("fields") or [] if f.get("name")),
        )

    def query(self, params: dict[str, Any]) -> dict[str, Any]:
        return self._get_json(f"{self.config.layer_url}/query", params)

    def query_features(
        self,
        *,
        where: str,
        order_by: str | None = None,
        offset: int = 0,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        """Return attribute dicts. Pages internally if limit > maxRecordCount."""
        features: list[dict[str, Any]] = []
        page_size = self.config.max_record_count
        while len(features) < limit:
            want = min(page_size, limit - len(features))
            params: dict[str, Any] = {
                "where": where,
                "outFields": "*",
                "returnGeometry": "false",
                "resultOffset": offset + len(features),
                "resultRecordCount": want,
            }
            if order_by:
                params["orderByFields"] = order_by
            body = self.query(params)
            page = [f.get("attributes") or {} for f in body.get("features") or []]
            features.extend(page)
            if len(page) < want:
                break
        return features

    def count(self, where: str) -> int:
        body = self.query({"where": where, "returnCountOnly": "true"})
        count = body.get("count")
        if not isinstance(count, int):
            raise ArcGISError("USDA ArcGIS count response was missing `count`")
        return count

    def count_by(self, field: str, where: str) -> list[tuple[Any, int]]:
        stats = [
            {
                "statisticType": "count",
                "onStatisticField": "ObjectId",
                "outStatisticFieldName": "n",
            }
        ]
        body = self.query(
            {
                "where": where,
                "groupByFieldsForStatistics": field,
                "outStatistics": json.dumps(stats),
                "orderByFields": f"{field} ASC",
            }
        )
        rows: list[tuple[Any, int]] = []
        for feature in body.get("features") or []:
            attrs = feature.get("attributes") or {}
            # ArcGIS may echo the stat name in a different case.
            n = next((v for k, v in attrs.items() if k.lower() == "n"), None)
            value = next((v for k, v in attrs.items() if k.lower() == field.lower()), None)
            if isinstance(n, int):
                rows.append((value, n))
        return rows


@lru_cache
def get_arcgis_client() -> ArcGISClient:
    return ArcGISClient(ArcGISConfig.from_env())
