import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from app.api import correlation
from app.core import logging


@pytest.mark.parametrize(
    ("error", "status", "message"),
    [
        (ConnectionRefusedError("private connection details"), 503, "Service unavailable"),
        (PoolTimeout("private pool details"), 503, "Service unavailable"),
        (RuntimeError("private application details"), 500, "Internal server error"),
        (ProgrammingError("SELECT secret", {}, ValueError()), 500, "Internal server error"),
    ],
)
async def test_api_distinguishes_dependency_failures(
    error: Exception,
    status: int,
    message: str,
) -> None:
    app = FastAPI()
    app.state.log = logging("api-test")
    app.middleware("http")(correlation)

    @app.get("/failure")
    async def fail() -> None:
        raise error

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://flowforge.test",
    ) as client:
        response = await client.get("/failure")

    assert response.status_code == status
    assert response.json() == {"error": message}
    assert response.headers["X-Request-ID"]
