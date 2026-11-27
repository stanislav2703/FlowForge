import asyncio
import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from socket import gaierror
from traceback import extract_tb
from typing import Annotated, Literal
from uuid import UUID, uuid4

import aio_pika
import structlog
from aio_pika.exceptions import AMQPConnectionError
from cryptography.fernet import Fernet
from fastapi import APIRouter, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import Field
from sqlalchemy import Select, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import RequestResponseEndpoint
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import auth, engine
from app.auth import CurrentUser, sessions, settings
from app.core import BODY_LIMIT, Settings, database, digest, logging, now, validate_json_strings
from app.db import (
    Attempt,
    Credential,
    Event,
    Execution,
    NodeExecution,
    Session,
    Version,
    Webhook,
    Workflow,
)
from app.graph import Graph, InvalidGraph, Model, Plan, compile_graph
from app.nodes import GRAPH_TYPES, REGISTRY
from app.outbound import reject_constant

api = APIRouter(prefix="/api/v1")
api.include_router(auth.router)
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
type Kind = Literal["api_key", "telegram"]
type RunStatus = Literal["pending", "running", "succeeded", "failed"]


class Limits:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in {"POST", "PATCH", "PUT"}:
            await self.app(scope, receive, send)
            return
        body = bytearray()
        try:
            async with asyncio.timeout(10):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    body.extend(message.get("body", b""))
                    if len(body) > BODY_LIMIT:
                        await JSONResponse({"error": "Request too large"}, 413)(
                            scope, receive, send
                        )
                        return
                    if not message.get("more_body"):
                        break
        except TimeoutError:
            await JSONResponse({"error": "Request timed out"}, 408)(scope, receive, send)
            return
        pending = True

        async def replay() -> Message:
            nonlocal pending
            if pending:
                pending = False
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        if body:
            try:
                parsed = json.loads(body, parse_constant=reject_constant)
                json.dumps(parsed, ensure_ascii=False, allow_nan=False).encode("utf-8")
                validate_json_strings(parsed)
            except (ValueError, RecursionError):
                await JSONResponse({"error": "Invalid JSON"}, 400)(scope, receive, send)
                return
        await self.app(scope, replay, send)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    config = Settings.load()
    app.state.settings = config
    app.state.cipher = Fernet(config.encryption_key)
    app.state.db = database(config)
    app.state.login_slots = asyncio.Semaphore(4)
    app.state.dummy_hash = await run_in_threadpool(auth.HASHER.hash, secrets.token_urlsafe(32))
    app.state.log = logging("api")
    try:
        yield
    finally:
        await app.state.db.kw["bind"].dispose()


app = FastAPI(title="FlowForge", version="0.1.0", lifespan=lifespan, docs_url="/docs")
app.add_middleware(Limits)


@app.middleware("http")
async def correlation(request: Request, call_next: RequestResponseEndpoint) -> Response:
    request_id = str(uuid4())
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)
    started = asyncio.get_running_loop().time()
    try:
        response = await call_next(request)
    except Exception as exc:
        if dependency_unavailable(exc):
            request.app.state.log.warning("request.unavailable", error_type=type(exc).__name__)
            response = JSONResponse({"error": "Service unavailable"}, 503)
        else:
            frames = extract_tb(exc.__traceback__, limit=-1)
            failure = frames[-1] if frames else None
            request.app.state.log.error(
                "request.failed",
                error_type=type(exc).__name__,
                function=failure.name if failure else None,
                line=failure.lineno if failure else None,
            )
            response = JSONResponse({"error": "Internal server error"}, 500)
    response.headers["X-Request-ID"] = request_id
    response.headers["Cache-Control"] = "no-store"
    request.app.state.log.info(
        "request.completed",
        status=response.status_code,
        duration_ms=round((asyncio.get_running_loop().time() - started) * 1000),
    )
    return response


def dependency_unavailable(exc: Exception) -> bool:
    if isinstance(exc, (ConnectionError, gaierror, PoolTimeout)):
        return True
    if isinstance(exc, DBAPIError):
        sqlstate = getattr(exc.orig, "sqlstate", "") or ""
        return (
            exc.connection_invalidated
            or sqlstate.startswith("08")
            or sqlstate
            in {
                "53300",
                "57P01",
                "57P02",
                "57P03",
            }
        )
    return False


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return JSONResponse({"error": exc.detail}, exc.status_code, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        {
            "error": "Invalid request",
            "fields": [{"location": error["loc"], "type": error["type"]} for error in exc.errors()],
        },
        422,
    )


@app.get("/health/live", tags=["system"])
async def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", tags=["system"])
async def ready(request: Request) -> dict[str, str]:
    try:
        async with asyncio.timeout(3):
            async with sessions(request)() as db:
                await db.execute(text("SELECT 1"))
            connection = await aio_pika.connect(settings(request).rabbit_url, timeout=2)
            await connection.close()
    except (AMQPConnectionError, OSError, TimeoutError):
        raise HTTPException(503, "Service unavailable") from None
    return {"status": "ok"}


class WorkflowCreate(Model):
    name: str = Field(min_length=1, max_length=120)
    graph: Graph = Field(default_factory=Graph)


class WorkflowUpdate(Model):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    graph: Graph | None = None
    revision: int = Field(ge=1)


class WebhookView(Model):
    id: UUID
    active: bool
    token: str | None = None


class WorkflowView(Model):
    id: UUID
    name: str
    graph: Graph
    revision: int
    updated_at: datetime
    published: int | None = None
    last_status: str | None = None
    webhook: WebhookView | None = None


class VersionView(Model):
    id: UUID
    number: int
    created_at: datetime


class ExecutionView(Model):
    id: UUID
    workflow_id: UUID
    workflow_name: str
    version_id: UUID
    status: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None


class ExecutionDetails(ExecutionView):
    input: object
    graph: Graph


class AttemptView(Model):
    id: UUID
    number: int
    worker_id: str
    started_at: datetime
    finished_at: datetime | None
    error: str | None


class NodeView(Model):
    node_id: str
    status: str
    input: object
    output: object
    error: str | None
    attempts: list[AttemptView]


class RunRequest(Model):
    input: object = None


class Started(Model):
    id: UUID


class WebhookUpdate(Model):
    active: bool
    rotate: bool = False


async def owned_workflow(
    db: AsyncSession, key: UUID, current: CurrentUser, *, lock: bool = False
) -> Workflow:
    query = select(Workflow).where(
        Workflow.id == key, Workflow.owner_id == current.user.id, Workflow.deleted_at.is_(None)
    )
    row = await db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise HTTPException(404, "Workflow not found")
    return row


async def latest(db: AsyncSession, key: UUID) -> Version | None:
    return (
        await db.scalars(
            select(Version)
            .where(Version.workflow_id == key)
            .order_by(Version.number.desc())
            .limit(1)
        )
    ).first()


def workflow_view_query() -> Select[tuple[Workflow, int, str, UUID, bool]]:
    published = (
        select(Version.number)
        .where(Version.workflow_id == Workflow.id)
        .order_by(Version.number.desc())
        .limit(1)
        .correlate(Workflow)
        .scalar_subquery()
    )
    last_status = (
        select(Execution.status)
        .where(Execution.workflow_id == Workflow.id)
        .order_by(Execution.created_at.desc(), Execution.id)
        .limit(1)
        .correlate(Workflow)
        .scalar_subquery()
    )
    return select(Workflow, published, last_status, Webhook.id, Webhook.active).outerjoin(
        Webhook, Webhook.workflow_id == Workflow.id
    )


def render_workflow(
    row: Workflow,
    published: int | None,
    last_status: str | None,
    webhook_id: UUID | None,
    webhook_active: bool | None,
) -> WorkflowView:
    webhook = (
        WebhookView(id=webhook_id, active=webhook_active)
        if webhook_id is not None and webhook_active is not None
        else None
    )
    return WorkflowView(
        id=row.id,
        name=row.name,
        graph=Graph.model_validate(row.draft),
        revision=row.revision,
        updated_at=row.updated_at,
        published=published,
        last_status=last_status,
        webhook=webhook,
    )


async def workflow_view(db: AsyncSession, row: Workflow) -> WorkflowView:
    result = await db.execute(workflow_view_query().where(Workflow.id == row.id))
    return render_workflow(*result.one())


def compiled(graph: Graph) -> Plan:
    try:
        return compile_graph(graph, GRAPH_TYPES)
    except InvalidGraph as exc:
        raise HTTPException(422, str(exc)) from None


@api.get("/workflows", tags=["workflows"])
async def workflows(
    request: Request, current: CurrentUser, limit: Limit = 50, offset: Offset = 0
) -> list[WorkflowView]:
    async with sessions(request)() as db:
        rows = await db.execute(
            workflow_view_query()
            .where(Workflow.owner_id == current.user.id, Workflow.deleted_at.is_(None))
            .order_by(Workflow.updated_at.desc(), Workflow.id)
            .limit(limit)
            .offset(offset)
        )
        return [render_workflow(*row) for row in rows]


@api.post("/workflows", status_code=201, tags=["workflows"])
async def create(body: WorkflowCreate, request: Request, current: CurrentUser) -> WorkflowView:
    async with sessions(request).begin() as db:
        row = Workflow(
            owner_id=current.user.id, name=body.name, draft=body.graph.model_dump(mode="json")
        )
        db.add(row)
        await db.flush()
        return await workflow_view(db, row)


@api.get("/workflows/{key}", tags=["workflows"])
async def workflow(key: UUID, request: Request, current: CurrentUser) -> WorkflowView:
    async with sessions(request)() as db:
        return await workflow_view(db, await owned_workflow(db, key, current))


@api.patch("/workflows/{key}", tags=["workflows"])
async def update(
    key: UUID, body: WorkflowUpdate, request: Request, current: CurrentUser
) -> WorkflowView:
    async with sessions(request).begin() as db:
        row = await owned_workflow(db, key, current, lock=True)
        if row.revision != body.revision:
            raise HTTPException(409, "The draft has changed. Reload before saving.")
        if body.graph is not None:
            row.draft = body.graph.model_dump(mode="json")
        if body.name is not None:
            row.name = body.name
        row.updated_at = now()
        row.revision += 1
        return await workflow_view(db, row)


@api.delete("/workflows/{key}", status_code=204, tags=["workflows"])
async def remove(key: UUID, request: Request, current: CurrentUser) -> None:
    async with sessions(request).begin() as db:
        row = await owned_workflow(db, key, current, lock=True)
        row.deleted_at = now()


@api.post("/workflows/{key}/duplicate", status_code=201, tags=["workflows"])
async def duplicate(key: UUID, request: Request, current: CurrentUser) -> WorkflowView:
    async with sessions(request).begin() as db:
        source = await owned_workflow(db, key, current)
        row = Workflow(
            owner_id=current.user.id, name=f"{source.name[:115]} copy", draft=source.draft
        )
        db.add(row)
        await db.flush()
        return await workflow_view(db, row)


@api.post("/workflows/{key}/validate", tags=["workflows"])
async def validate(
    key: UUID, request: Request, current: CurrentUser, graph: Graph | None = None
) -> dict[str, list[str]]:
    async with sessions(request)() as db:
        row = await owned_workflow(db, key, current)
        return {
            "order": compiled(graph if graph is not None else Graph.model_validate(row.draft)).order
        }


@api.post("/workflows/{key}/publish", status_code=201, tags=["workflows"])
async def publish(
    key: UUID, request: Request, current: CurrentUser, revision: Annotated[int, Query(ge=1)]
) -> VersionView:
    async with sessions(request).begin() as db:
        row = await owned_workflow(db, key, current, lock=True)
        if row.revision != revision:
            raise HTTPException(409, "The draft has changed. Reload before publishing.")
        compiled(Graph.model_validate(row.draft))
        previous = await latest(db, key)
        version = Version(
            workflow_id=key, graph=row.draft, number=previous.number + 1 if previous else 1
        )
        db.add(version)
        await db.flush()
        return version_view(version)


def version_view(version: Version) -> VersionView:
    return VersionView(id=version.id, number=version.number, created_at=version.created_at)


@api.get("/workflows/{key}/versions", tags=["workflows"])
async def versions(
    key: UUID, request: Request, current: CurrentUser, limit: Limit = 50, offset: Offset = 0
) -> list[VersionView]:
    async with sessions(request)() as db:
        await owned_workflow(db, key, current)
        return [
            version_view(v)
            for v in await db.scalars(
                select(Version)
                .where(Version.workflow_id == key)
                .order_by(Version.number.desc())
                .limit(limit)
                .offset(offset)
            )
        ]


@api.post("/workflows/{key}/run", status_code=202, tags=["workflows"])
async def run(key: UUID, body: RunRequest, request: Request, current: CurrentUser) -> Started:
    async with sessions(request).begin() as db:
        await owned_workflow(db, key, current, lock=True)
        version = await latest(db, key)
        if version is None:
            raise HTTPException(409, "Publish a version first")
        execution = await engine.start(db, version, body.input)
        request.app.state.log.info(
            "execution.accepted", workflow_id=str(key), execution_id=str(execution.id)
        )
        return Started(id=execution.id)


@api.patch("/workflows/{key}/webhook", tags=["workflows"])
async def configure_webhook(
    key: UUID, body: WebhookUpdate, request: Request, current: CurrentUser
) -> WebhookView:
    async with sessions(request).begin() as db:
        await owned_workflow(db, key, current, lock=True)
        version = await latest(db, key)
        if body.active and (
            version is None
            or not any(n.type == "webhook" for n in Graph.model_validate(version.graph).nodes)
        ):
            raise HTTPException(409, "Publish a Webhook Trigger first")
        webhook = await db.scalar(select(Webhook).where(Webhook.workflow_id == key))
        token = None
        if webhook is None or body.rotate:
            token = secrets.token_urlsafe(32)
        if webhook is None:
            assert token is not None
            webhook = Webhook(workflow_id=key, token_hash=digest(token))
            db.add(webhook)
        elif token:
            webhook.token_hash = digest(token)
        webhook.active = body.active
        await db.flush()
        return WebhookView(id=webhook.id, active=webhook.active, token=token)


@app.post("/webhooks/{key}", status_code=202, tags=["webhooks"])
async def webhook(
    key: UUID,
    request: Request,
    token: Annotated[str, Header(alias="X-Webhook-Token", max_length=256)] = "",
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=128)] = None,
) -> Started:
    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(400, "Expected JSON") from None
    async with sessions(request).begin() as db:
        workflow_id = await db.scalar(select(Webhook.workflow_id).where(Webhook.id == key))
        if workflow_id is None:
            raise HTTPException(404, "Webhook not found")
        workflow_row = await db.get_one(Workflow, workflow_id, with_for_update=True)
        hook = await db.get_one(Webhook, key)
        if not hook.active or workflow_row.deleted_at:
            raise HTTPException(404, "Webhook not found")
        if not secrets.compare_digest(digest(token), hook.token_hash):
            raise HTTPException(401, "Invalid webhook token")
        if idempotency_key:
            existing = await db.scalar(
                select(Execution.id).where(
                    Execution.webhook_id == key,
                    Execution.idempotency_key == idempotency_key,
                )
            )
            if existing:
                return Started(id=existing)
        version = await latest(db, hook.workflow_id)
        if version is None or not any(
            n.type == "webhook" for n in Graph.model_validate(version.graph).nodes
        ):
            raise HTTPException(409, "Webhook is no longer published")
        execution = await engine.start(
            db, version, payload, webhook=key, idempotency_key=idempotency_key
        )
        request.app.state.log.info(
            "execution.accepted", workflow_id=str(workflow_id), execution_id=str(execution.id)
        )
        return Started(id=execution.id)


def execution_view(run: Execution, name: str) -> ExecutionView:
    duration = (
        round((run.finished_at - run.started_at).total_seconds() * 1000)
        if run.finished_at and run.started_at
        else None
    )
    return ExecutionView(
        id=run.id,
        workflow_id=run.workflow_id,
        workflow_name=name,
        version_id=run.version_id,
        status=run.status,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        duration_ms=duration,
    )


async def owned_execution(
    db: AsyncSession, key: UUID, current: CurrentUser
) -> tuple[Execution, Workflow]:
    row = (
        await db.execute(
            select(Execution, Workflow)
            .join(Workflow, Workflow.id == Execution.workflow_id)
            .where(Execution.id == key, Workflow.owner_id == current.user.id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Execution not found")
    return row[0], row[1]


@api.get("/executions", tags=["executions"])
async def executions(
    request: Request,
    current: CurrentUser,
    status: RunStatus | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> list[ExecutionView]:
    async with sessions(request)() as db:
        query = (
            select(Execution, Workflow.name)
            .join(Workflow, Workflow.id == Execution.workflow_id)
            .where(Workflow.owner_id == current.user.id)
        )
        if status:
            query = query.where(Execution.status == status)
        rows = await db.execute(
            query.order_by(Execution.created_at.desc(), Execution.id).limit(limit).offset(offset)
        )
        return [execution_view(run, name) for run, name in rows]


@api.get("/executions/{key}", tags=["executions"])
async def execution(key: UUID, request: Request, current: CurrentUser) -> ExecutionDetails:
    async with sessions(request)() as db:
        run, row = await owned_execution(db, key, current)
        version = await db.get_one(Version, run.version_id)
        return ExecutionDetails(
            **execution_view(run, row.name).model_dump(),
            input=run.input,
            graph=Graph.model_validate(version.graph),
        )


@api.get("/executions/{key}/nodes", tags=["executions"])
async def node_executions(key: UUID, request: Request, current: CurrentUser) -> list[NodeView]:
    async with sessions(request)() as db:
        await owned_execution(db, key, current)
        nodes = await db.scalars(select(NodeExecution).where(NodeExecution.execution_id == key))
        attempts: dict[UUID, list[AttemptView]] = {}
        for attempt in await db.scalars(
            select(Attempt)
            .join(NodeExecution, NodeExecution.id == Attempt.node_execution_id)
            .where(NodeExecution.execution_id == key)
            .order_by(Attempt.number)
        ):
            attempts.setdefault(attempt.node_execution_id, []).append(
                AttemptView.model_validate(attempt, from_attributes=True)
            )
        return [
            NodeView(
                node_id=n.node_id,
                status=n.status,
                input=n.input,
                output=n.output,
                error=n.error,
                attempts=attempts.get(n.id, []),
            )
            for n in nodes
        ]


@api.post("/executions/{key}/rerun", status_code=202, tags=["executions"])
async def rerun(key: UUID, request: Request, current: CurrentUser) -> Started:
    async with sessions(request).begin() as db:
        run, _ = await owned_execution(db, key, current)
        version = await db.get_one(Version, run.version_id)
        retry = await engine.start(db, version, run.input)
        return Started(id=retry.id)


@api.get("/executions/{key}/events", tags=["executions"])
async def events(
    key: UUID,
    request: Request,
    current: CurrentUser,
    last_event_id: Annotated[int, Header(ge=0, le=2147483647)] = 0,
) -> StreamingResponse:
    factory = sessions(request)
    async with factory() as db:
        await owned_execution(db, key, current)

    async def stream() -> AsyncIterator[str]:
        cursor = last_event_id
        yield "retry: 1500\n\n"
        while not await request.is_disconnected():
            async with factory() as db:
                session = await db.get(Session, current.session.id)
                if session is None or session.expires_at <= now():
                    return
                batch = list(
                    await db.scalars(
                        select(Event)
                        .where(Event.execution_id == key, Event.id > cursor)
                        .order_by(Event.id)
                        .limit(100)
                    )
                )
            for event in batch:
                cursor = event.id
                yield f"id: {cursor}\nevent: {event.kind}\ndata: {json.dumps(event.data)}\n\n"
            if not batch:
                yield ": heartbeat\n\n"
                await asyncio.sleep(1)

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


class CredentialCreate(Model):
    name: str = Field(min_length=1, max_length=120)
    kind: Kind
    secret: str = Field(min_length=1, max_length=2048)


class CredentialUpdate(Model):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    secret: str | None = Field(default=None, min_length=1, max_length=2048)


class CredentialView(Model):
    id: UUID
    name: str
    kind: Kind
    masked: str = "••••••••"


def credential_view(credential: Credential) -> CredentialView:
    return CredentialView.model_validate(credential, from_attributes=True)


async def owned_credential(db: AsyncSession, key: UUID, current: CurrentUser) -> Credential:
    row = await db.scalar(
        select(Credential)
        .where(
            Credential.id == key,
            Credential.owner_id == current.user.id,
        )
        .with_for_update()
    )
    if row is None:
        raise HTTPException(404, "Credential not found")
    return row


@api.get("/credentials", tags=["credentials"])
async def credentials(
    request: Request, current: CurrentUser, limit: Limit = 50, offset: Offset = 0
) -> list[CredentialView]:
    async with sessions(request)() as db:
        return [
            credential_view(row)
            for row in await db.scalars(
                select(Credential)
                .where(Credential.owner_id == current.user.id)
                .order_by(Credential.name, Credential.id)
                .limit(limit)
                .offset(offset)
            )
        ]


@api.post("/credentials", status_code=201, tags=["credentials"])
async def create_credential(
    body: CredentialCreate, request: Request, current: CurrentUser
) -> CredentialView:
    async with sessions(request).begin() as db:
        cipher: Fernet = request.app.state.cipher
        row = Credential(
            owner_id=current.user.id,
            name=body.name,
            kind=body.kind,
            encrypted=cipher.encrypt(body.secret.encode()),
        )
        db.add(row)
        await db.flush()
        return credential_view(row)


@api.patch("/credentials/{key}", tags=["credentials"])
async def edit_credential(
    key: UUID, body: CredentialUpdate, request: Request, current: CurrentUser
) -> CredentialView:
    async with sessions(request).begin() as db:
        cipher: Fernet = request.app.state.cipher
        row = await owned_credential(db, key, current)
        if body.name is not None:
            row.name = body.name
        if body.secret is not None:
            row.encrypted = cipher.encrypt(body.secret.encode())
        return credential_view(row)


@api.delete("/credentials/{key}", status_code=204, tags=["credentials"])
async def delete_credential(key: UUID, request: Request, current: CurrentUser) -> None:
    async with sessions(request).begin() as db:
        await db.delete(await owned_credential(db, key, current))


class NodeSpec(Model):
    type: str
    title: str
    description: str
    category: str
    version: int
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    config_schema: dict[str, object]


@api.get("/nodes", tags=["nodes"])
async def nodes(current: CurrentUser) -> list[NodeSpec]:
    return [NodeSpec.model_validate(spec.metadata(key)) for key, spec in REGISTRY.items()]


@api.get("/nodes/{key}", tags=["nodes"])
async def node(key: str, current: CurrentUser) -> NodeSpec:
    if key not in REGISTRY:
        raise HTTPException(404, "Node type not found")
    return NodeSpec.model_validate(REGISTRY[key].metadata(key))


app.include_router(api)
