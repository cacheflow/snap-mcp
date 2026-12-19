from contextlib import contextmanager
from functools import lru_cache
from typing import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import QueuePool

from app.config import get_settings


def get_ssl_connect_args() -> dict[str, str | None]:
    settings = get_settings()
    url = make_url(settings.database_url)
    sslmode = url.query.get("sslmode")
    sslrootcert = url.query.get("sslrootcert")

    if not (url.host and url.host.endswith(".pooler.supabase.com")):
        return {}

    ssl_args = {"sslmode": sslmode or "require"}
    if sslrootcert:
        ssl_args["sslrootcert"] = sslrootcert
    return ssl_args


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    return create_engine(
        settings.database_url,
        poolclass=QueuePool,
        pool_pre_ping=True,
        hide_parameters=True,
        pool_size=5,
        max_overflow=5,
        pool_recycle=300,
        pool_timeout=10,
        connect_args={
            "prepare_threshold": None,
            "connect_timeout": 15,
            **get_ssl_connect_args(),
        },
    )


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session


@contextmanager
def session_scope() -> Iterator[Session]:
    """get_session for code outside FastAPI dependency injection (MCP tools)."""
    with Session(get_engine()) as session:
        yield session
