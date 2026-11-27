import asyncio
import ipaddress
import json
import socket
from urllib.parse import urlsplit

import httpx

from app.core import Settings

RESPONSE_LIMIT = 64 * 1024
SAFE_HEADERS = {"content-type", "content-language", "retry-after"}


class NodeFailure(Exception):
    def __init__(self, code: str, *, retryable: bool = False, output: object = None) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.output = output


async def destination(url: str, settings: Settings) -> tuple[httpx.URL, str]:
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        port = parsed.port
        if not host or parsed.username is not None or parsed.fragment:
            raise ValueError
        demo_host = settings.demo and host == "demo-upstreams" and port == 8001
        if not (
            (parsed.scheme == "https" and port in (None, 443) and host in settings.upstreams)
            or (demo_host and parsed.scheme == "http")
        ):
            raise ValueError
        port = port or 443
        target = httpx.URL(url)
        if target.host != host:
            raise ValueError
    except (ValueError, httpx.InvalidURL):
        raise NodeFailure("destination_denied") from None

    try:
        answers = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise NodeFailure("dns_failed", retryable=True) from None
    for answer in answers:
        address = ipaddress.ip_address(str(answer[4][0]))
        mapped = getattr(address, "ipv4_mapped", None)
        address = mapped or address
        if not demo_host and (
            not address.is_global
            or address.is_multicast
            or address.is_reserved
            or str(address) == "168.63.129.16"
        ):
            raise NodeFailure("destination_denied")
    if not answers:
        raise NodeFailure("dns_failed", retryable=True)
    pinned = target.copy_with(host=str(answers[0][4][0]))
    return pinned, host if port == 443 else f"{host}:{port}"


async def request(
    client: httpx.AsyncClient,
    settings: Settings,
    method: str,
    url: str,
    headers: dict[str, str],
    query: dict[str, str],
    body: object,
    *,
    telegram: bool = False,
) -> dict[str, object]:
    if telegram:
        target = httpx.URL(url)
        host = target.host
    else:
        target, host = await destination(url, settings)
    outbound_headers = {key: value for key, value in headers.items() if key.lower() != "host"}
    outbound_headers["Host"] = host
    outbound_headers["Accept-Encoding"] = "identity"
    try:
        async with client.stream(
            method,
            target,
            headers=outbound_headers,
            params=query or None,
            json=body,
            follow_redirects=False,
            timeout=None,
            extensions={"sni_hostname": host.split(":")[0]},
        ) as response:
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise NodeFailure("unsupported_response_encoding")
            raw = bytearray()
            async for chunk in response.aiter_raw():
                if len(raw) + len(chunk) > RESPONSE_LIMIT:
                    raise NodeFailure("response_too_large")
                raw.extend(chunk)
            try:
                parsed = json.loads(raw, parse_constant=reject_constant)
                json.dumps(parsed, allow_nan=False)
            except (ValueError, RecursionError):
                parsed = raw.decode("utf-8", "replace")
            return {
                "status": response.status_code,
                "headers": {k: v for k, v in response.headers.items() if k in SAFE_HEADERS},
                "body": parsed,
            }
    except httpx.TransportError:
        raise NodeFailure("transport_error", retryable=True) from None
    except (ValueError, httpx.InvalidURL):
        raise NodeFailure("invalid_http_request") from None


def reject_constant(value: str) -> object:
    raise ValueError(value)
