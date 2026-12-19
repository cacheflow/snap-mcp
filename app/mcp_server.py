"""MCP tools for the EBT/SNAP store data.

Tools call the same query functions as the HTTP routes (app.queries) directly,
not via the HTTP API. The server is served over Streamable HTTP at /mcp; see
main.create_app for how it's mounted.
"""

import os
from typing import Annotated, Callable, TypeVar

import anyio.to_thread
import logging
from sqlalchemy.exc import SQLAlchemyError
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field
from app.backends import (
    CONVENIENCE_STORE_TYPE,
    GROCERY_STORE_TYPES,
    RMP_STORE_TYPE,
    StoreBackend,
    get_backend,
)
from app.schemas import (
    CountyListResponse,
    DatasetFreshness,
    StateListResponse,
    StoreListResponse,
    StoreRead,
)
from app.usda.client import ArcGISError
from app.utils.clamp import clamp

T = TypeVar("T")

# All tools only read public data.
logger = logging.getLogger(__name__)
MIN_LIMIT = 1
DEFAULT_LIMIT = 25
MAX_LIMIT = 100

def _read_only(title: str) -> ToolAnnotations:
    return ToolAnnotations(
        title=title,
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )

State = Annotated[
    str | None,
    Field(max_length=10, description="Two-letter US state code, e.g. 'CA'."),
]
City = Annotated[
    str | None, Field(max_length=100, description="City name, e.g. 'Glendale'")
]
ZipCode = Annotated[
    str | None, Field(max_length=10, description="Five-digit ZIP code, e.g. '90001'.")
]
County = Annotated[
    str | None, Field(max_length=100, description="County name, e.g. 'Los Angeles'")
]
Query = Annotated[
    str | None,
    Field(
        max_length=100,
        description="Free-text search across name, address, city, state, ZIP, "
        "county, and store type, e.g. 'tacos'.",
    ),
]
Limit = Annotated[int, Field(ge=1, le=100, description="Max results to return.")]
Offset = Annotated[
    int, Field(ge=0, le=10_000, description="Results to skip, for paging past `limit`.")
]
RecordId = Annotated[int, Field(description="USDA record_id of the location.")]


def _env_list(name: str) -> list[str]:
    return [value for item in os.getenv(name, "").split(",") if (value := item.strip())]


# Always accepted when Host checks are enabled, so local dev keeps working.
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")


def _host_patterns(host: str) -> list[str]:
    # The SDK matches Host exactly, or "name:*" for "name:<any port>"; accept both.
    return [host] if ":" in host.replace("[::1]", "") else [host, f"{host}:*"]


def _transport_security() -> TransportSecuritySettings:
    """Host/Origin checks for /mcp (DNS-rebinding protection). Off by default.

    This server only serves public, read-only data with no auth, so there is
    nothing for DNS-rebinding protection to guard: any MCP client (Claude,
    ChatGPT, Claude Code, the Inspector, browser-based clients) can connect,
    whatever hostname or Origin it arrives with.

    To lock it down, set MCP_ALLOWED_HOSTS (comma-separated hostnames, any
    port). Then only those, localhost, and RAILWAY_PUBLIC_DOMAIN are accepted
    (others get 421), and browser Origins must be in MCP_ALLOWED_ORIGINS
    (others get 403; requests without an Origin header always pass).
    """
    extra_hosts = _env_list("MCP_ALLOWED_HOSTS")
    if not extra_hosts or "*" in extra_hosts:
        return TransportSecuritySettings(enable_dns_rebinding_protection=False)

    hosts = [*LOCAL_HOSTS, *extra_hosts]
    if railway_domain := os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip():
        hosts.append(railway_domain)

    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[p for h in dict.fromkeys(hosts) for p in _host_patterns(h)],
        allowed_origins=_env_list("MCP_ALLOWED_ORIGINS"),
    )


async def _run(fn: Callable[[StoreBackend], T]) -> T:
    # Both backends are synchronous (httpx / SQLAlchemy); FastMCP would call a
    # sync tool directly on the event loop, so run it on a worker thread.
    def call() -> T:
        return fn(get_backend())

    try:
        return await anyio.to_thread.run_sync(call)
    except ArcGISError:
        logger.exception("USDA ArcGIS query failed")
        raise ToolError(
            "The USDA SNAP retailer service is temporarily unavailable. "
            "Try again in a minute."
        ) from None
    except SQLAlchemyError:
        # The driver's message includes the database host, so don't return it.
        logger.exception("Database query failed")
        raise ToolError(
            "The SNAP retailer database is temporarily unavailable. "
            "Try again in a minute."
        ) from None


def create_mcp_server() -> FastMCP:
    mcp = FastMCP(
        "EBT SNAP API",
        instructions=(
            "Look up public USDA EBT/SNAP-authorized retailers and Restaurant Meals "
            "Program (RMP) locations in the US. Independent third-party tool; not "
            "affiliated with or endorsed by the USDA. Use the RMP tools when the user "
            "wants a prepared/restaurant meal paid with EBT, or `list_states` with "
            "`rmp_only=True` and `list_rmp_counties` to check where RMP is available; "
            "use the store tools for groceries, convenience stores, and other "
            "retailers. Search tools return `total`, so page with `offset` if "
            "total > limit. Results come from USDA authorization records: a "
            "listing does not guarantee that a retailer currently accepts EBT or "
            "that its payment terminal is working, so suggest confirming with the "
            "store before relying on it. Use `get_dataset_freshness` to see when "
            "USDA last updated the data."
        ),
        # Read-only, no server-initiated messages: no need for sessions, and
        # plain JSON responses are simpler for clients and load balancers.
        stateless_http=True,
        json_response=True,
        # Mounted at the app root; this is the full public path.
        streamable_http_path="/mcp",
        transport_security=_transport_security(),
    )

    @mcp.tool(title="Search SNAP retailers", annotations=_read_only("Search SNAP retailers"))
    async def search_stores(
        state: State = None,
        city: City = None,
        zip_code: ZipCode = None,
        county: County = None,
        store_type: Annotated[
            str | None,
            Field(
                max_length=100,
                description="USDA store type, e.g. 'Supermarket', 'Convenience "
                "Store', 'Farmers and Markets'. Partial matches allowed.",
            ),
        ] = None,
        query: Query = None,
        limit: Limit = DEFAULT_LIMIT,
        offset: Offset = 0,
    ) -> StoreListResponse:
        """Search EBT/SNAP-authorized retailers (grocery stores, supermarkets,
        convenience stores, farmers markets, etc.). Filters combine with AND."""
        try:
            return await _run(
                lambda b: b.search_stores(
                    state=state,
                    city=city,
                    zip_code=zip_code,
                    county=county,
                    store_type=store_type,
                    q=query,
                    limit=clamp(limit, MIN_LIMIT, MAX_LIMIT),
                    offset=offset,
                )
            )
        except ToolError:
            raise
        except Exception:
            logger.exception("Error searching SNAP retailers")
            raise ToolError("Unexpected error searching SNAP retailers.") from None

    @mcp.tool(
        title="Search Restaurant Meals Program restaurants",
        annotations=_read_only("Search Restaurant Meals Program restaurants"),
    )
    async def search_rmp_restaurants(
        state: State = None,
        city: City = None,
        zip_code: ZipCode = None,
        county: County = None,
        query: Query = None,
        limit: Limit = DEFAULT_LIMIT,
        offset: Offset = 0,
    ) -> StoreListResponse:
        """Search Restaurant Meals Program (RMP) locations: restaurants where
        eligible SNAP recipients (e.g. elderly, disabled, or homeless) can buy
        prepared meals with EBT. Filters combine with AND."""
        try:
            return await _run(
                lambda b: b.search_stores(
                    state=state,
                    city=city,
                    zip_code=zip_code,
                    county=county,
                    store_type=RMP_STORE_TYPE,
                    q=query,
                    limit=clamp(limit, MIN_LIMIT, MAX_LIMIT),
                    offset=offset,
                )
            )
        except ToolError:
            raise
        except Exception:
            logger.exception("Error searching RMP restaurants")
            raise ToolError("Unexpected error searching RMP restaurants.") from None

    @mcp.tool(
        title="Search convenience stores",
        annotations=_read_only("Search convenience stores"),
    )
    async def search_convenience_stores(
        state: State = None,
        city: City = None,
        zip_code: ZipCode = None,
        county: County = None,
        query: Query = None,
        limit: Limit = DEFAULT_LIMIT,
        offset: Offset = 0,
    ) -> StoreListResponse:
        """Search convenience stores where eligible SNAP recipients can buy
        EBT-eligible items. Filters combine with AND."""
        try:
            clamped_limit = clamp(limit, MIN_LIMIT, MAX_LIMIT)
            return await _run(
                lambda b: b.search_stores(
                    state=state,
                    city=city,
                    zip_code=zip_code,
                    county=county,
                    store_type=CONVENIENCE_STORE_TYPE,
                    q=query,
                    limit=clamped_limit,
                    offset=offset,
                )
            )
        except ToolError:
            raise
        except Exception:
            logger.exception("Error searching convenience stores")
            raise ToolError("Unexpected error searching convenience stores.") from None

    @mcp.tool(
        title="Get SNAP retailer",
        annotations=_read_only("Get SNAP retailer"),
    )
    async def get_store(record_id: RecordId) -> StoreRead:
        """Get full details for one EBT/SNAP-authorized retailer by record_id
        (from search_stores results)."""
        try:
            def _fetch(b: StoreBackend) -> StoreRead:
                store = b.get_store(record_id)
                if store is None:
                    raise ToolError(
                        f"No SNAP retailer with record_id {record_id}."
                    )
                return store

            result = await _run(_fetch)
            return result
        except ToolError:
            raise
        except Exception:
            logger.exception("Error getting store with record_id %s", record_id)
            raise ToolError(
                f"Unexpected error getting store with record_id {record_id}."
            ) from None

    @mcp.tool(
        title="Search grocery stores",
        annotations=_read_only("Search grocery stores"),
    )
    async def search_grocery_stores(
        state: State = None,
        city: City = None,
        zip_code: ZipCode = None,
        county: County = None,
        query: Query = None,
        limit: Limit = DEFAULT_LIMIT,
        offset: Offset = 0,
    ) -> StoreListResponse:
        """Search grocery stores where eligible SNAP recipients can buy
        EBT-eligible items. Filters combine with AND."""
        try:
            return await _run(
                lambda b: b.search_stores(
                    state=state,
                    city=city,
                    zip_code=zip_code,
                    county=county,
                    store_type=GROCERY_STORE_TYPES,
                    q=query,
                    limit=clamp(limit, MIN_LIMIT, MAX_LIMIT),
                    offset=offset,
                )
            )
        except ToolError:
            raise
        except Exception:
            logger.exception("Error searching grocery stores")
            raise ToolError("Unexpected error searching grocery stores.") from None

    @mcp.tool(
        title="Get Restaurant Meals Program restaurant",
        annotations=_read_only("Get Restaurant Meals Program restaurant"),
    )
    async def get_rmp_restaurant(record_id: RecordId) -> StoreRead:
        """Get full details for one Restaurant Meals Program location by
        record_id (from search_rmp_restaurants results)."""
        try:
            def _fetch(b: StoreBackend) -> StoreRead:
                store = b.get_store(record_id, store_type=RMP_STORE_TYPE)
                if store is None:
                    raise ToolError(
                        f"No Restaurant Meals Program location with record_id {record_id}."
                    )
                return store

            return await _run(_fetch)
        except ToolError:
            raise
        except Exception:
            logger.exception(
                "Error getting Restaurant Meals Program location %s", record_id
            )
            raise ToolError(
                f"Unexpected error getting Restaurant Meals Program location with record_id {record_id}."
            ) from None

    @mcp.tool(
        title="List states with SNAP or RMP coverage",
        annotations=_read_only("List states with SNAP or RMP coverage"),
    )
    async def list_states(
        rmp_only: Annotated[
            bool,
            Field(
                description="If true, return only states with Restaurant Meals "
                "Program (RMP) locations."
            ),
        ] = False,
    ) -> StateListResponse:
        """List US states and territories in the USDA SNAP dataset with retailer
        counts. Set rmp_only=True to see which states participate in the
        Restaurant Meals Program (RMP)."""
        try:
            return await _run(lambda b: b.list_states(rmp_only=rmp_only))
        except ToolError:
            raise
        except Exception:
            logger.exception("Error listing states")
            raise ToolError("Unexpected error listing states.") from None

    @mcp.tool(
        title="List Restaurant Meals Program counties",
        annotations=_read_only("List Restaurant Meals Program counties"),
    )
    async def list_rmp_counties(
        state: Annotated[
            str,
            Field(
                min_length=2,
                max_length=2,
                description="Two-letter US state code, e.g. 'CA'.",
            ),
        ],
    ) -> CountyListResponse:
        """List counties in a state that have Restaurant Meals Program (RMP)
        locations, with location counts. Returns an empty list if the state does
        not participate in RMP."""
        try:
            return await _run(lambda b: b.list_rmp_counties(state=state))
        except ToolError:
            raise
        except Exception:
            logger.exception("Error listing RMP counties for state %s", state)
            raise ToolError(
                f"Unexpected error listing RMP counties for state {state}."
            ) from None

    @mcp.tool(
        title="Get dataset freshness",
        annotations=_read_only("Get dataset freshness"),
    )
    async def get_dataset_freshness() -> DatasetFreshness:
        """Report where the SNAP retailer data comes from and when USDA last
        updated it. USDA publishes updates about every two weeks; an
        authorization record does not guarantee a retailer's EBT terminal is
        working."""
        try:
            return await _run(lambda b: b.dataset_freshness())
        except ToolError:
            raise
        except Exception:
            logger.exception("Error getting dataset freshness")
            raise ToolError("Unexpected error getting dataset freshness.") from None

    return mcp
