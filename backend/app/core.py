import os
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import cast

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

BODY_LIMIT = 256 * 1024


def now() -> datetime:
    return datetime.now(UTC)


def digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def validate_json_strings(value: object) -> None:
    if isinstance(value, str) and "\x00" in value:
        raise ValueError("JSON strings cannot contain NUL")
    if isinstance(value, list):
        for item in value:
            validate_json_strings(item)
    if isinstance(value, dict):
        for key, item in value.items():
            validate_json_strings(key)
            validate_json_strings(item)


@dataclass(frozen=True)
class Settings:
    database_url: str
    rabbit_url: str
    encryption_key: str
    origin: str
    secure_cookie: bool
    upstreams: frozenset[str]
    demo: bool

    @classmethod
    def load(cls) -> "Settings":
        origin = os.getenv("FLOWFORGE_ORIGIN", "http://localhost:18080")
        return cls(
            os.environ["DATABASE_URL"],
            os.environ["RABBITMQ_URL"],
            os.environ["FLOWFORGE_KEY"],
            origin,
            origin.startswith("https://"),
            frozenset(os.getenv("FLOWFORGE_UPSTREAMS", "").lower().split()),
            os.getenv("FLOWFORGE_DEMO") == "1",
        )


def database(settings: Settings) -> async_sessionmaker[AsyncSession]:
    engine = create_async_engine(settings.database_url, pool_pre_ping=True, hide_parameters=True)
    return async_sessionmaker(engine, expire_on_commit=False)


def logging(service: str) -> structlog.stdlib.BoundLogger:
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
    )
    return cast(structlog.stdlib.BoundLogger, structlog.get_logger(service=service))
