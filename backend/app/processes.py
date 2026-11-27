import asyncio
import signal
import sys
from collections.abc import Awaitable, Callable
from contextlib import suppress
from uuid import UUID, uuid4

import aio_pika
import httpx
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage, AbstractQueue
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app import engine
from app.core import Settings, database, logging, now
from app.db import Credential, NodeExecution, Outbox, Workflow
from app.graph import Status
from app.nodes import REGISTRY, Context, Result
from app.outbound import NodeFailure

QUEUE = "flowforge.nodes"
CONCURRENCY = 8


class Message(BaseModel):
    node_id: UUID
    attempt: int = Field(ge=1, le=5)


async def declare(channel: AbstractChannel) -> AbstractQueue:
    await channel.declare_queue(f"{QUEUE}.dead", durable=True)
    return await channel.declare_queue(
        QUEUE,
        durable=True,
        arguments={
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": f"{QUEUE}.dead",
        },
    )


async def pause(stop: asyncio.Event, seconds: float) -> None:
    with suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), seconds)


async def relay(
    settings: Settings, db: async_sessionmaker[AsyncSession], stop: asyncio.Event
) -> None:
    log = logging("outbox-relay")
    while not stop.is_set():
        try:
            async with await aio_pika.connect_robust(settings.rabbit_url, timeout=5) as connection:
                async with connection.channel(
                    publisher_confirms=True, on_return_raises=True
                ) as channel:
                    await declare(channel)
                    while not stop.is_set():
                        async with db.begin() as session:
                            row = await session.scalar(
                                select(Outbox)
                                .where(Outbox.published_at.is_(None))
                                .order_by(Outbox.created_at)
                                .limit(1)
                                .with_for_update(skip_locked=True)
                            )
                            if row is not None:
                                await channel.default_exchange.publish(
                                    aio_pika.Message(
                                        Message(node_id=row.node_execution_id, attempt=row.attempt)
                                        .model_dump_json()
                                        .encode(),
                                        delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                                        message_id=str(row.id),
                                    ),
                                    routing_key=QUEUE,
                                    mandatory=True,
                                    timeout=5,
                                )
                                row.published_at = now()
                                state = await session.get_one(NodeExecution, row.node_execution_id)
                                log.info(
                                    "outbox.published",
                                    execution_id=str(state.execution_id),
                                    node_id=state.node_id,
                                    attempt=row.attempt,
                                )
                        if row is None:
                            await pause(stop, 0.3)
        except Exception as exc:
            log.warning("outbox.unavailable", error_type=type(exc).__name__)
            await pause(stop, 2)


async def recovery(
    settings: Settings, db: async_sessionmaker[AsyncSession], stop: asyncio.Event
) -> None:
    log = logging("recovery")
    while not stop.is_set():
        try:
            timestamp = now()
            async with db() as session:
                ids = list(
                    await session.scalars(
                        select(NodeExecution.id)
                        .where(
                            or_(
                                and_(
                                    NodeExecution.status == Status.RUNNING,
                                    NodeExecution.lease_until <= timestamp,
                                ),
                                and_(
                                    NodeExecution.status == Status.RETRY,
                                    NodeExecution.next_attempt_at <= timestamp,
                                ),
                            )
                        )
                        .limit(100)
                    )
                )
            for node_id in ids:
                async with db.begin() as session:
                    await engine.recover(session, node_id)
        except Exception as exc:
            log.warning("recovery.unavailable", error_type=type(exc).__name__)
        await pause(stop, 1)


async def worker(
    settings: Settings, db: async_sessionmaker[AsyncSession], stop: asyncio.Event
) -> None:
    worker_id = str(uuid4())
    log = logging("worker").bind(worker_id=worker_id)
    cipher = Fernet(settings.encryption_key)

    async def maintain(task: engine.Task) -> None:
        while True:
            await asyncio.sleep(engine.LEASE.total_seconds() / 3)
            async with db.begin() as session:
                if not await engine.heartbeat(session, task):
                    return

    async with httpx.AsyncClient(
        trust_env=False,
        limits=httpx.Limits(max_connections=CONCURRENCY, max_keepalive_connections=0),
    ) as client:

        async def execute(task: engine.Task) -> Result:
            async def secret(id_: UUID, kind: str) -> str:
                async with db() as session:
                    workflow = await session.get_one(Workflow, task.workflow_id)
                    credential = await session.scalar(
                        select(Credential).where(
                            Credential.id == id_,
                            Credential.owner_id == workflow.owner_id,
                            Credential.kind == kind,
                        )
                    )
                if credential is None:
                    raise NodeFailure("credential_unavailable")
                try:
                    return cipher.decrypt(credential.encrypted).decode()
                except (InvalidToken, UnicodeError):
                    raise NodeFailure("credential_unavailable") from None

            spec = REGISTRY[task.node.type]
            config = spec.config.model_validate(task.node.config)
            async with asyncio.timeout(32):
                return await spec.handle(
                    config, Context(task.input, client, settings, secret, task.number)
                )

        async def process(message: AbstractIncomingMessage) -> None:
            try:
                if len(message.body) > 1024:
                    raise ValueError("Oversized message")
                job = Message.model_validate_json(message.body)
            except (ValueError, ValidationError):
                await message.reject(requeue=False)
                return
            try:
                async with db.begin() as session:
                    task = await engine.claim(session, job.node_id, job.attempt, worker_id)
                if task is None:
                    await message.ack()
                    return
                context_log = log.bind(
                    workflow_id=str(task.workflow_id),
                    execution_id=str(task.run_id),
                    node_id=task.node.id,
                    attempt_id=str(task.attempt_id),
                )
                context_log.info("node.started")
                started = asyncio.get_running_loop().time()
                lease = asyncio.create_task(maintain(task))
                action = asyncio.create_task(execute(task))
                try:
                    completed, _ = await asyncio.wait(
                        {lease, action}, return_when=asyncio.FIRST_COMPLETED
                    )
                    if lease in completed:
                        lease.result()
                        raise NodeFailure("lease_lost")
                    outcome: Result | NodeFailure = action.result()
                except NodeFailure as exc:
                    outcome = exc
                except TimeoutError:
                    outcome = NodeFailure("timeout", retryable=True)
                finally:
                    lease.cancel()
                    action.cancel()
                    await asyncio.gather(lease, action, return_exceptions=True)
                async with db.begin() as session:
                    accepted = await engine.finish(session, task, outcome)
                context_log.info(
                    "node.result_saved" if accepted else "node.stale_result",
                    duration_ms=round((asyncio.get_running_loop().time() - started) * 1000),
                    error_type=outcome.code if isinstance(outcome, NodeFailure) else None,
                )
                await message.ack()
            except Exception as exc:
                log.warning("worker.delivery_failed", error_type=type(exc).__name__)
                await pause(stop, 1)
                if not message.processed:
                    with suppress(Exception):
                        await message.nack(requeue=True)

        active: set[asyncio.Task[None]] = set()
        slots = asyncio.Semaphore(CONCURRENCY)

        async def consume(message: AbstractIncomingMessage) -> None:
            task = asyncio.current_task()
            if task is None:
                return
            active.add(task)
            try:
                async with slots:
                    await process(message)
            finally:
                active.discard(task)

        while not stop.is_set():
            try:
                async with await aio_pika.connect_robust(
                    settings.rabbit_url, timeout=5
                ) as connection:
                    async with connection.channel() as channel:
                        await channel.set_qos(prefetch_count=CONCURRENCY)
                        queue = await declare(channel)
                        tag = await queue.consume(consume)
                        await stop.wait()
                        with suppress(Exception):
                            await queue.cancel(tag, timeout=3)
                        if active:
                            _, pending = await asyncio.wait(active.copy(), timeout=20)
                            for task in pending:
                                task.cancel()
                            await asyncio.gather(*pending, return_exceptions=True)
            except Exception as exc:
                log.warning("worker.unavailable", error_type=type(exc).__name__)
                await pause(stop, 2)


async def main() -> None:
    actions: dict[
        str, Callable[[Settings, async_sessionmaker[AsyncSession], asyncio.Event], Awaitable[None]]
    ] = {
        "worker": worker,
        "relay": relay,
        "recovery": recovery,
    }
    action = actions[sys.argv[1]]
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
    settings = Settings.load()
    db = database(settings)
    try:
        await action(settings, db, stop)
    finally:
        bind = db.kw.get("bind")
        if isinstance(bind, AsyncEngine):
            await bind.dispose()


if __name__ == "__main__":
    asyncio.run(main())
