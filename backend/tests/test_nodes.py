import asyncio
import socket
from typing import Any
from uuid import UUID

import httpx
import pytest

from app.core import Settings
from app.nodes import (
    REGISTRY,
    ConditionConfig,
    Context,
    HttpConfig,
    TelegramConfig,
    TransformConfig,
)
from app.outbound import NodeFailure, destination

SETTINGS = Settings("", "", "", "", False, frozenset({"upstream.example"}), False)


@pytest.fixture
async def pinned(monkeypatch: pytest.MonkeyPatch) -> None:
    async def dns(*args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", dns)


async def lookup(key: UUID, kind: str) -> str:
    return "123:local_mock_token" if kind == "telegram" else "testing-secret"


@pytest.mark.parametrize(
    "url",
    [
        "http://upstream.example",
        "https://localhost",
        "https://169.254.169.254",
        "https://127.0.0.1",
        "https://[::1]",
        "file:///tmp/file",
        "https://upstream.example@localhost",
        "https://upstream.example:8443",
        "https://upstream.example.evil",
    ],
)
async def test_denied_destinations(url: str) -> None:
    with pytest.raises(NodeFailure, match="destination_denied"):
        await destination(url, SETTINGS)


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.4.0.5", "169.254.169.254", "168.63.129.16", "::ffff:192.168.0.1", "fe80::1"],
)
async def test_private_dns_answers_are_denied(
    monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    async def dns(*args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", (address, 443))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", dns)
    with pytest.raises(NodeFailure, match="destination_denied"):
        await destination("https://upstream.example", SETTINGS)


class Body(httpx.AsyncByteStream):
    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    async def __aiter__(self) -> Any:
        yield self.raw


@pytest.mark.usefixtures("pinned")
async def test_http_pins_address_blocks_redirect_and_masks_secret() -> None:
    calls: list[str] = []

    def transport(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        assert request.url.host == "93.184.216.34"
        assert request.headers["Host"] == "upstream.example"
        assert request.extensions["sni_hostname"] == "upstream.example"
        assert all(value is None for value in request.extensions["timeout"].values())
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1"}, stream=Body(b""))
        return httpx.Response(
            200,
            headers={"Set-Cookie": "internal", "Content-Type": "application/json"},
            stream=Body(b'{"reflected":"testing-secret"}'),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        context = Context({}, client, SETTINGS, lookup, 1)
        config = HttpConfig(url="https://upstream.example/echo", credential_id=UUID(int=1))
        result = await REGISTRY["http"].handle(config, context)
        assert result.output == {
            "status": 200,
            "headers": {"content-type": "application/json"},
            "body": {"reflected": "[redacted]"},
            "ok": True,
        }
        with pytest.raises(NodeFailure, match="http_302"):
            await REGISTRY["http"].handle(
                HttpConfig(url="https://upstream.example/redirect"), context
            )
    assert calls == ["/echo", "/redirect"]


@pytest.mark.usefixtures("pinned")
async def test_http_reports_status_and_transport_timeouts() -> None:
    async def transport(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/slow":
            await asyncio.sleep(2)
        if request.url.path == "/large":
            return httpx.Response(200, stream=Body(b"x" * 70000))
        return httpx.Response(503, stream=Body(b"unavailable"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        context = Context(None, client, SETTINGS, lookup, 1)
        handler = REGISTRY["http"].handle
        with pytest.raises(NodeFailure, match="http_503") as status:
            await handler(HttpConfig(url="https://upstream.example"), context)
        assert status.value.retryable
        with pytest.raises(NodeFailure, match="timeout") as timeout:
            await handler(HttpConfig(url="https://upstream.example/slow", timeout=0.1), context)
        assert timeout.value.retryable
        with pytest.raises(NodeFailure, match="response_too_large"):
            await handler(HttpConfig(url="https://upstream.example/large"), context)
        context.attempt = 3
        report = await handler(
            HttpConfig(url="https://upstream.example", report_failure=True), context
        )
        assert report.output == {
            "ok": False,
            "error": "http_503",
            "status": 503,
            "headers": {},
            "body": "unavailable",
        }


async def test_transform_condition_and_telegram() -> None:
    def transport(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.telegram.org"
        assert request.url.path.endswith("/sendMessage")
        assert b"Found 1 service" in request.content
        return httpx.Response(200, stream=Body(b'{"ok":true}'))

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        context = Context([{"ok": True}, {"ok": False}], client, SETTINGS, lookup, 1)
        result = await REGISTRY["transform"].handle(
            TransformConfig(mapping={"failed": "length([?!ok])"}), context
        )
        context.input = result.output
        result = await REGISTRY["condition"].handle(
            ConditionConfig(path="failed", operation="gt", value=0), context
        )
        assert result.port == "true"
        config = TelegramConfig(
            credential_id=UUID(int=1), chat_id="test", text="Found {{ failed }} service"
        )
        assert (await REGISTRY["telegram"].handle(config, context)).output == {"sent": True}
