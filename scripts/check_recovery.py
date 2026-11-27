"""Exercise failures on a dedicated local Compose demo deployment."""

import os
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import requests

ROOT = Path(__file__).resolve().parent.parent


def compose(*args: str) -> None:
    subprocess.run(["docker", "compose", *args], cwd=ROOT, check=True, timeout=90)


def until(check: Callable[[], Any], timeout: float = 45) -> Any:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(0.15)
    raise TimeoutError("Expected state transition did not occur")


def mode(value: str, service: str = "catalog") -> None:
    compose(
        "exec",
        "-T",
        "api",
        "python",
        "-c",
        "import sys,httpx; "
        "httpx.put(f'http://demo-upstreams:8001/control/{sys.argv[1]}/{sys.argv[2]}').raise_for_status()",
        service,
        value,
    )


@contextmanager
def stopped(service: str) -> Iterator[None]:
    compose("stop", service)
    try:
        yield
    finally:
        compose("start", service)


def replay(client: requests.Session, path: str, cursor: str | None = None) -> tuple[str, str]:
    headers = {"Last-Event-ID": cursor} if cursor else {}
    with client.get(path, headers=headers, stream=True, timeout=6) as response:
        response.raise_for_status()
        event_id = ""
        for line in response.iter_lines(decode_unicode=True):
            if line.startswith("id: "):
                event_id = line[4:]
            if line.startswith("event: "):
                return event_id, line[7:]
    raise AssertionError("No SSE event")


def main() -> None:
    for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
        key, equals, value = line.partition("=")
        if equals:
            os.environ.setdefault(key, value)
    origin = os.environ["FLOWFORGE_ORIGIN"]
    with requests.Session() as client:
        client.post(
            f"{origin}/api/v1/auth/login",
            headers={"Origin": origin},
            json={"email": os.environ["DEMO_EMAIL"], "password": os.environ["DEMO_PASSWORD"]},
            timeout=10,
        ).raise_for_status()
        flows = client.get(f"{origin}/api/v1/workflows", timeout=10)
        flows.raise_for_status()
        demo = next(flow for flow in flows.json() if flow["name"] == "Service Health Monitor")

        def start() -> str:
            response = client.post(
                f"{origin}/webhooks/{demo['webhook']['id']}",
                headers={
                    "X-Webhook-Token": os.environ["DEMO_WEBHOOK_TOKEN"],
                    "Idempotency-Key": str(uuid4()),
                },
                json={"source": "recovery-check"},
                timeout=5,
            )
            assert response.status_code == 202, response.text
            return str(response.json()["id"])

        def detail(key: str, suffix: str = "") -> Any:
            response = client.get(f"{origin}/api/v1/executions/{key}{suffix}", timeout=5)
            if response.status_code != 200:
                return None
            return response.json()

        def node(key: str, name: str) -> dict[str, Any]:
            return next(
                (item for item in detail(key, "/nodes") or [] if item["node_id"] == name), {}
            )

        def completed(key: str) -> None:
            def terminal() -> Any:
                row = detail(key)
                return row if row and row["status"] in {"succeeded", "failed"} else None

            result = until(terminal)
            assert result["status"] == "succeeded", result

        def state(key: str) -> str | None:
            row = detail(key)
            return str(row["status"]) if row else None

        try:
            services = ("catalog", "checkout", "identity")
            for service in services:
                mode("slow", service)
            run = start()
            completed(run)
            first_attempts = [node(run, service)["attempts"][0] for service in services]
            assert max(entry["started_at"] for entry in first_attempts) < min(
                entry["finished_at"] for entry in first_attempts
            )
            for service in services:
                mode("ok", service)
            print("Three independent HTTP attempts overlapped", flush=True)

            mode("transient")
            run = start()
            completed(run)
            attempts = node(run, "catalog")["attempts"]
            assert [entry["error"] for entry in attempts] == ["http_503", None]
            print("503 followed by successful retry", flush=True)

            mode("unavailable")
            run = start()
            completed(run)
            assert node(run, "catalog")["output"]["status"] == 503
            assert node(run, "alert")["output"] == {"sent": True}
            print("Exhausted HTTP attempts produced a report and a mock Telegram alert", flush=True)

            mode("timeout")
            run = start()
            until(lambda: node(run, "catalog").get("status") == "running")
            compose("kill", "-s", "SIGKILL", "worker")
            try:
                mode("slow")
            finally:
                compose("start", "worker")
            completed(run)
            attempts = node(run, "catalog")["attempts"]
            assert attempts[0]["error"] == "lease_expired" and attempts[-1]["error"] is None
            print("Worker SIGKILL recovered after lease expiration", flush=True)

            mode("ok")
            with stopped("rabbitmq"):
                run = start()
                assert state(run) == "pending"
            completed(run)
            print("RabbitMQ outage preserved pending outbox work", flush=True)

            mode("timeout")
            run = start()
            until(lambda: node(run, "catalog").get("status") == "running")
            with stopped("postgres"):
                unavailable = client.get(f"{origin}/health/ready", timeout=5)
                assert unavailable.status_code == 503
                mode("ok")
            completed(run)
            print("PostgreSQL outage recovered without losing execution", flush=True)

            path = f"{origin}/api/v1/executions/{run}/events"
            first, kind = replay(client, path)
            second, resumed = replay(client, path, first)
            assert (
                kind == "node.queued"
                and resumed == "execution.started"
                and int(second) > int(first)
            )
            print("SSE resumes strictly after Last-Event-ID", flush=True)
        finally:
            for service in ("catalog", "checkout", "identity"):
                mode("ok", service)


if __name__ == "__main__":
    main()
