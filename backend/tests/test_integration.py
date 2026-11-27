import asyncio
import secrets
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Iterator
from datetime import timedelta

import aio_pika
import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from testcontainers.core.container import DockerContainer

from app import engine
from app.api import app
from app.auth import HASHER
from app.core import Settings, database, digest, now
from app.db import NodeExecution, Outbox, User, Version, Webhook, Workflow
from app.graph import Edge, Graph, Node
from app.nodes import Result
from app.processes import QUEUE, Message, declare, recovery, relay, worker

pytestmark = pytest.mark.integration
ORIGIN = "http://flowforge.test"
PASSWORD = "integration-only-password"


def wait_healthy(service: DockerContainer, command: list[str]) -> None:
    until = time.monotonic() + 60
    while time.monotonic() < until:
        result = service.get_wrapped_container().exec_run(command)
        if result.exit_code == 0:
            return
        time.sleep(1)
    raise TimeoutError(f"{command[0]} did not report readiness")


@pytest.fixture(scope="module")
def infrastructure() -> Iterator[Settings]:
    user = "flowforge"
    password = secrets.token_urlsafe(20)
    with (
        DockerContainer("postgres:17-alpine")
        .with_env("POSTGRES_USER", user)
        .with_env("POSTGRES_PASSWORD", password)
        .with_env("POSTGRES_DB", user)
        .with_exposed_ports(5432) as postgres,
        DockerContainer("rabbitmq:4-management-alpine")
        .with_env("RABBITMQ_DEFAULT_USER", user)
        .with_env("RABBITMQ_DEFAULT_PASS", password)
        .with_exposed_ports(5672) as rabbit,
    ):
        wait_healthy(postgres, ["pg_isready", "-U", user, "-d", user, "-h", "127.0.0.1"])
        wait_healthy(rabbit, ["rabbitmq-diagnostics", "-q", "check_port_connectivity"])
        yield Settings(
            f"postgresql+asyncpg://{user}:{password}@{postgres.get_container_host_ip()}:{postgres.get_exposed_port(5432)}/{user}",
            f"amqp://{user}:{password}@{rabbit.get_container_host_ip()}:{rabbit.get_exposed_port(5672)}/",
            Fernet.generate_key().decode(),
            ORIGIN,
            False,
            frozenset(),
            False,
        )


@pytest.fixture
async def db(
    infrastructure: Settings, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    monkeypatch.setenv("DATABASE_URL", infrastructure.database_url)
    monkeypatch.setenv("RABBITMQ_URL", infrastructure.rabbit_url)
    monkeypatch.setenv("FLOWFORGE_KEY", infrastructure.encryption_key)
    monkeypatch.setenv("FLOWFORGE_ORIGIN", ORIGIN)
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
    factory = database(infrastructure)
    try:
        yield factory
    finally:
        bind = factory.kw.get("bind")
        if isinstance(bind, AsyncEngine):
            await bind.dispose()


async def account(db: async_sessionmaker[AsyncSession]) -> str:
    email = f"{secrets.token_hex(8)}@flowforge.test"
    async with db.begin() as session:
        session.add(User(email=email, password_hash=HASHER.hash(PASSWORD)))
    return email


async def sign_in(client: httpx.AsyncClient, email: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN},
        json={"email": email, "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    assert "HttpOnly" in response.headers["Set-Cookie"]
    return {"Origin": ORIGIN, "X-CSRF-Token": client.cookies["flowforge_csrf"]}


async def test_workflow_list_uses_one_query_for_the_page(
    db: async_sessionmaker[AsyncSession],
) -> None:
    email = await account(db)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client,
    ):
        headers = await sign_in(client, email)
        created = await client.post(
            "/api/v1/workflows",
            headers=headers,
            json={"name": "Published", "graph": {"nodes": [{"id": "hook", "type": "webhook"}]}},
        )
        assert created.status_code == 201, created.text
        workflow_id = created.json()["id"]
        path = f"/api/v1/workflows/{workflow_id}"
        published = await client.post(f"{path}/publish?revision=1", headers=headers)
        assert published.status_code == 201, published.text
        webhook = await client.patch(f"{path}/webhook", headers=headers, json={"active": True})
        assert webhook.status_code == 200, webhook.text
        run = await client.post(f"{path}/run", headers=headers, json={"input": {"ready": True}})
        assert run.status_code == 202, run.text
        draft = await client.post("/api/v1/workflows", headers=headers, json={"name": "Draft"})
        assert draft.status_code == 201, draft.text

        selects: list[str] = []

        def count_selects(connection, cursor, statement, parameters, context, executemany):
            if statement.lstrip().startswith("SELECT"):
                selects.append(statement)

        bind = app.state.db.kw["bind"].sync_engine
        event.listen(bind, "before_cursor_execute", count_selects)
        try:
            response = await client.get("/api/v1/workflows")
        finally:
            event.remove(bind, "before_cursor_execute", count_selects)

        assert response.status_code == 200, response.text
        assert len(selects) == 3  # Session, user, and the entire page of workflows.
        draft_row, published_row = response.json()
        assert draft_row["id"] == draft.json()["id"]
        assert draft_row["published"] is None
        assert draft_row["last_status"] is None
        assert draft_row["webhook"] is None
        assert published_row["id"] == workflow_id
        assert published_row["published"] == 1
        assert published_row["last_status"] == "pending"
        assert published_row["webhook"] == {
            "id": webhook.json()["id"],
            "active": True,
            "token": None,
        }


async def test_api_broker_worker_and_branching(
    db: async_sessionmaker[AsyncSession],
    infrastructure: Settings,
) -> None:
    email = await account(db)
    graph = {
        "nodes": [
            {"id": "start", "type": "manual"},
            {"id": "if", "type": "condition", "config": {"path": "ok", "value": True}},
            {"id": "yes", "type": "transform", "config": {"mapping": {"accepted": "ok"}}},
            {"id": "no", "type": "transform", "config": {"mapping": {"rejected": "ok"}}},
            {"id": "join", "type": "merge"},
        ],
        "edges": [
            {"id": "1", "source": "start", "target": "if"},
            {"id": "2", "source": "if", "target": "yes", "source_port": "true"},
            {"id": "3", "source": "if", "target": "no", "source_port": "false"},
            {"id": "4", "source": "yes", "target": "join"},
            {"id": "5", "source": "no", "target": "join"},
        ],
    }
    stop = asyncio.Event()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=ORIGIN,
        ) as client,
    ):
        headers = await sign_in(client, email)
        async with asyncio.TaskGroup() as group:
            for component in (worker, relay, recovery):
                group.create_task(component(infrastructure, db, stop))
            try:
                created = await client.post(
                    "/api/v1/workflows",
                    headers=headers,
                    json={"name": "Branch test", "graph": graph},
                )
                assert created.status_code == 201, created.text
                key = created.json()["id"]
                publish = await client.post(
                    f"/api/v1/workflows/{key}/publish?revision=1", headers=headers
                )
                assert publish.status_code == 201, publish.text
                started = await client.post(
                    f"/api/v1/workflows/{key}/run", headers=headers, json={"input": {"ok": True}}
                )
                assert started.status_code == 202, started.text
                execution = started.json()["id"]
                async with asyncio.timeout(20):
                    while True:
                        response = await client.get(f"/api/v1/executions/{execution}")
                        assert response.status_code == 200, response.text
                        if response.json()["status"] in ("succeeded", "failed"):
                            break
                        await asyncio.sleep(0.2)
                assert response.json()["status"] == "succeeded", response.text
                assert response.json()["version_id"] == publish.json()["id"]
                result = await client.get(f"/api/v1/executions/{execution}/nodes")
                nodes = {node["node_id"]: node for node in result.json()}
                assert nodes["no"]["status"] == "skipped" and nodes["no"]["attempts"] == []
                assert nodes["join"]["output"] == [{"accepted": True}]
            finally:
                stop.set()


async def test_crash_redelivery_fencing_and_dead_letters(
    db: async_sessionmaker[AsyncSession],
    infrastructure: Settings,
) -> None:
    email = await account(db)
    graph = Graph(
        nodes=[
            Node(id="start", type="webhook"),
            Node(id="call", type="http", config={"url": "https://upstream.example"}),
        ],
        edges=[Edge(id="edge", source="start", target="call")],
    )
    async with db.begin() as s:
        owner = (await s.scalars(select(User).where(User.email == email))).one()
        workflow = Workflow(
            owner_id=owner.id, name="Crash test", draft=graph.model_dump(mode="json")
        )
        s.add(workflow)
        await s.flush()
        version = Version(workflow_id=workflow.id, number=1, graph=workflow.draft)
        s.add(version)
        await s.flush()
        run = await engine.start(s, version, {})
    async with db.begin() as s:
        trigger = (
            await s.scalars(
                select(NodeExecution).where(
                    NodeExecution.execution_id == run.id,
                    NodeExecution.node_id == "start",
                )
            )
        ).one()
        task = await engine.claim(s, trigger.id, 1, "worker-1")
        assert task
        assert await engine.finish(s, task, Result({}))

    async with db.begin() as s:
        state = (
            await s.scalars(
                select(NodeExecution).where(
                    NodeExecution.execution_id == run.id,
                    NodeExecution.node_id == "call",
                )
            )
        ).one()
        key = state.id
        stale = await engine.claim(s, key, 1, "crashed")
        assert stale
        state.lease_until = now() - timedelta(seconds=1)

    async with db.begin() as s:
        assert await engine.claim(s, key, 1, "retry") is None
        await engine.recover(s, key)
        state = await s.get_one(NodeExecution, key)
        assert state.status == "retry_scheduled"
        state.next_attempt_at = now() - timedelta(seconds=1)
    async with db.begin() as s:
        await engine.recover(s, key)
        current = await engine.claim(s, key, 2, "recovered")
        assert current
        assert not await engine.finish(s, stale, Result("wrong"))
        assert await engine.finish(s, current, Result("correct"))

    stop = asyncio.Event()
    async with (
        await aio_pika.connect(infrastructure.rabbit_url) as connection,
        connection.channel() as channel,
    ):
        await declare(channel)
        dead = await channel.get_queue(f"{QUEUE}.dead")
        async with asyncio.TaskGroup() as group:
            group.create_task(worker(infrastructure, db, stop))
            try:
                for body in (
                    Message(node_id=key, attempt=2).model_dump_json().encode(),
                    b"invalid",
                ):
                    await channel.default_exchange.publish(
                        aio_pika.Message(body), routing_key=QUEUE
                    )
                async with asyncio.timeout(10):
                    while (letter := await dead.get(fail=False)) is None:
                        await asyncio.sleep(0.1)
                assert letter.body == b"invalid"
                await letter.ack()
                async with db() as s:
                    assert (await s.get_one(NodeExecution, key)).output == "correct"
                    queued = list(
                        await s.scalars(
                            select(Outbox.attempt).where(Outbox.node_execution_id == key)
                        )
                    )
                    assert sorted(queued) == [1, 2]
            finally:
                stop.set()


async def test_authorization_webhook_dedup_and_credential_masking(
    db: async_sessionmaker[AsyncSession],
) -> None:
    email = await account(db)
    stranger = await account(db)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=ORIGIN,
        ) as client,
    ):
        assert (await client.get("/api/v1/workflows")).status_code == 401
        headers = await sign_in(client, email)
        assert (
            await client.post(
                "/api/v1/workflows", headers={"Origin": ORIGIN}, json={"name": "Denied"}
            )
        ).status_code == 403
        secret = "credential-value-that-must-not-be-exposed"
        credential = await client.post(
            "/api/v1/credentials",
            headers=headers,
            json={"name": "Demo", "kind": "api_key", "secret": secret},
        )
        assert credential.status_code == 201
        assert secret not in credential.text and "masked" in credential.json()
        assert secret not in (await client.get("/api/v1/credentials")).text

        async with db.begin() as session:
            owner = (await session.scalars(select(User).where(User.email == email))).one()
            graph = Graph(nodes=[Node(id="start", type="webhook")]).model_dump(mode="json")
            flow = Workflow(owner_id=owner.id, name="Webhook", draft=graph)
            session.add(flow)
            await session.flush()
            session.add(Version(workflow_id=flow.id, number=1, graph=graph))
            session.add(Webhook(workflow_id=flow.id, token_hash=digest("webhook-secret")))

        hook = (await client.get(f"/api/v1/workflows/{flow.id}")).json()["webhook"]
        path = f"/webhooks/{hook['id']}"
        assert (await client.post(path, json={"ok": True})).status_code == 401
        assert (await client.post(path, json="x" * (256 * 1024))).status_code == 413
        webhook_headers = {"X-Webhook-Token": "webhook-secret", "Idempotency-Key": "one"}
        a, b = await asyncio.gather(
            client.post(path, headers=webhook_headers, json={"ok": True}),
            client.post(path, headers=webhook_headers, json={"ok": False}),
        )
        assert a.status_code == b.status_code == 202
        assert a.json() == b.json()
        await sign_in(client, stranger)
        assert (await client.get(f"/api/v1/workflows/{flow.id}")).status_code == 404
        assert (await client.get(f"/api/v1/executions/{a.json()['id']}")).status_code == 404
        assert (await client.get("/api/v1/credentials")).json() == []
