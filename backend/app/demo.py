import argparse
import asyncio
import os

from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.concurrency import run_in_threadpool

from app.auth import HASHER
from app.core import Settings, database, digest
from app.db import Credential, User, Version, Webhook, Workflow
from app.graph import Edge, Graph, Node, Position, compile_graph
from app.nodes import GRAPH_TYPES


def service_monitor(credential_id: str) -> Graph:
    graph = Graph(nodes=[Node(id="start", type="webhook", position=Position(x=20, y=160))])
    services = ("catalog", "checkout", "identity")
    for index, service in enumerate(services):
        graph.nodes.append(
            Node(
                id=service,
                type="http",
                position=Position(x=245, y=index * 125 + 35),
                config={
                    "url": f"http://demo-upstreams:8001/services/{service}",
                    "timeout": 3,
                    "max_attempts": 3,
                    "report_failure": True,
                },
            )
        )
        graph.edges.extend(
            [
                Edge(id=f"start-{service}", source="start", target=service),
                Edge(id=f"{service}-merge", source=service, target="merge"),
            ]
        )
    graph.nodes.extend(
        [
            Node(id="merge", type="merge", position=Position(x=475, y=160)),
            Node(
                id="summary",
                type="transform",
                position=Position(x=695, y=160),
                config={
                    "mapping": {
                        "healthy": "length([?ok])",
                        "failed": "length([?!ok])",
                        "checks": "@",
                    },
                },
            ),
            Node(
                id="needs-alert",
                type="condition",
                position=Position(x=915, y=160),
                config={
                    "path": "failed",
                    "operation": "gt",
                    "value": 0,
                },
            ),
            Node(
                id="alert",
                type="telegram",
                position=Position(x=1135, y=160),
                config={
                    "credential_id": credential_id,
                    "chat_id": "demo",
                    "text": "Service Health Monitor found {{ failed }} failing services.",
                },
            ),
        ]
    )
    graph.edges.extend(
        [
            Edge(id="merge-summary", source="merge", target="summary"),
            Edge(id="summary-condition", source="summary", target="needs-alert"),
            Edge(id="condition-alert", source="needs-alert", target="alert", source_port="true"),
        ]
    )
    compile_graph(graph, GRAPH_TYPES)
    return graph


async def seed(with_workflow: bool) -> None:
    settings = Settings.load()
    email = os.environ["DEMO_EMAIL"].strip().lower()
    password = os.environ["DEMO_PASSWORD"]
    if not email or len(email) > 254 or not 16 <= len(password) <= 256:
        raise SystemExit("Set DEMO_EMAIL and a DEMO_PASSWORD of at least 16 characters.")
    token = os.environ.get("DEMO_WEBHOOK_TOKEN", "")
    if with_workflow and (not settings.demo or not 24 <= len(token) <= 256):
        raise SystemExit("Set FLOWFORGE_DEMO=1 and a DEMO_WEBHOOK_TOKEN of at least 24 characters.")

    db = database(settings)
    try:
        async with db.begin() as session:
            user = await session.scalar(select(User).where(User.email == email))
            if user is None:
                user = User(
                    email=email, password_hash=await run_in_threadpool(HASHER.hash, password)
                )
                session.add(user)
                await session.flush()
            if not with_workflow:
                print("Local account is ready.")
                return
            workflow = await session.scalar(
                select(Workflow)
                .where(
                    Workflow.owner_id == user.id,
                    Workflow.name == "Service Health Monitor",
                    Workflow.deleted_at.is_(None),
                )
                .order_by(Workflow.updated_at)
                .limit(1)
            )
            if workflow is None:
                credential = Credential(
                    owner_id=user.id,
                    name="Demo Telegram",
                    kind="telegram",
                    encrypted=Fernet(settings.encryption_key).encrypt(b"123:local_mock_token"),
                )
                session.add(credential)
                await session.flush()
                graph = service_monitor(str(credential.id)).model_dump(mode="json")
                workflow = Workflow(owner_id=user.id, name="Service Health Monitor", draft=graph)
                session.add(workflow)
                await session.flush()
                session.add(Version(workflow_id=workflow.id, graph=graph, number=1))
            hook = await session.scalar(select(Webhook).where(Webhook.workflow_id == workflow.id))
            if hook is None:
                hook = Webhook(workflow_id=workflow.id, token_hash=digest(token))
                session.add(hook)
                await session.flush()
        print(f"Service Health Monitor: {settings.origin}/webhooks/{hook.id}")
    finally:
        bind = db.kw.get("bind")
        if isinstance(bind, AsyncEngine):
            await bind.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed a local account and optional demo workflow.")
    parser.add_argument("--workflow", action="store_true", help="Seed Service Health Monitor")
    asyncio.run(seed(parser.parse_args().workflow))
