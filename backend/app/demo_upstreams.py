import asyncio
from collections import Counter
from typing import Literal

from fastapi import FastAPI, Response

app = FastAPI(title="FlowForge demo upstreams")
Service = Literal["catalog", "checkout", "identity"]
Mode = Literal["ok", "unavailable", "slow", "timeout", "transient"]
modes: dict[Service, Mode] = {}
requests: Counter[Service] = Counter()


@app.get("/health")
async def health() -> dict[str, bool]:
    return {"ok": True}


@app.put("/control/{service}/{mode}")
async def set_mode(service: Service, mode: Mode) -> dict[str, str]:
    modes[service] = mode
    requests[service] = 0
    return {"service": service, "mode": mode}


@app.get("/services/{service}")
async def check(service: Service, response: Response) -> dict[str, object]:
    mode = modes.get(service, "ok")
    requests[service] += 1
    if mode in ("slow", "timeout"):
        await asyncio.sleep(2 if mode == "slow" else 8)
    if mode == "unavailable" or (mode == "transient" and requests[service] == 1):
        response.status_code = 503
    return {"service": service, "healthy": response.status_code != 503, "checks": requests[service]}


@app.post("/bot123:local_mock_token/sendMessage")
async def telegram(body: dict[str, str]) -> dict[str, bool]:
    return {"ok": bool(body.get("chat_id") and body.get("text"))}
