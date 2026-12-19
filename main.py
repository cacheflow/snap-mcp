from contextlib import asynccontextmanager
import logging
import os

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.access_log import redact_access_log
from app.config import Settings
from app.mcp_server import create_mcp_server
from app.pages import router as pages_router
from app.usda.client import ArcGISError
from app.rate_limit import RateLimit, RateLimitMiddleware
from app.routers.metadata import router as metadata_router
from app.routers.rmp import router as rmp_router
from app.routers.stores import router as stores_router
from app.security import (
    BodySizeLimitMiddleware,
    SecurityHeadersMiddleware,
    max_request_body_bytes_from_env,
)

logger = logging.getLogger(__name__)
DEFAULT_PUBLIC_BASE_URL = "https://ebtapi.com"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings(database_url="")
    mcp = create_mcp_server()
    public_base_url = (
        os.getenv("PUBLIC_BASE_URL", DEFAULT_PUBLIC_BASE_URL).strip().rstrip("/")
        or DEFAULT_PUBLIC_BASE_URL
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # The Streamable HTTP session manager must be running to serve /mcp.
        async with mcp.session_manager.run():
            yield

    app = FastAPI(
        title=settings.app_name,
        description=(
            "API for querying public USDA EBT/SNAP-authorized retailers and "
            "Restaurant Meals Program locations. Independent third-party project; "
            "not affiliated with or endorsed by the USDA."
        ),
        version=settings.app_version,
        servers=[{"url": public_base_url, "description": "Production"}],
        lifespan=lifespan,
    )
    redact_access_log()
    # Middleware wraps the whole app, so this covers the /mcp mount too.
    # Added innermost-first: body cap -> rate limit -> security headers (outermost).
    app.add_middleware(
        BodySizeLimitMiddleware, max_bytes=max_request_body_bytes_from_env()
    )
    if (rate_limit := RateLimit.from_env()).enabled:
        app.add_middleware(RateLimitMiddleware, limit=rate_limit)
    app.add_middleware(SecurityHeadersMiddleware)

    @app.exception_handler(SQLAlchemyError)
    async def handle_database_error(
        request: Request, exc: SQLAlchemyError
    ) -> JSONResponse:
        logger.exception("Database query failed on %s", request.url.path)
        return JSONResponse(
            {
                "detail": "The SNAP retailer database is temporarily unavailable. "
                "Try again in a minute."
            },
            status_code=503,
        )

    @app.exception_handler(ArcGISError)
    async def handle_usda_error(request: Request, exc: ArcGISError) -> JSONResponse:
        logger.exception("USDA ArcGIS query failed on %s", request.url.path)
        return JSONResponse(
            {
                "detail": "The USDA SNAP retailer service is temporarily "
                "unavailable. Try again in a minute."
            },
            status_code=503,
        )

    app.include_router(stores_router)
    app.include_router(metadata_router)
    app.include_router(rmp_router)
    app.include_router(pages_router)

    @app.get("/health", include_in_schema=False)
    def health() -> dict[str, str]:
        return {"status": "ok"}

    # MCP at /mcp. Mounted at the root (after all routes, so they match first)
    # rather than at "/mcp": a Starlette Mount at "/mcp" only matches "/mcp/...",
    # and POST /mcp would get a 307 redirect that many MCP clients won't follow.
    app.mount("/", mcp.streamable_http_app())

    return app


app = create_app()
