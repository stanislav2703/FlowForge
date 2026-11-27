import json
import random
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import now, validate_json_strings
from app.db import Attempt, Event, Execution, NodeExecution, Outbox, Version
from app.graph import (
    TERMINAL,
    Graph,
    Node,
    Outcome,
    Plan,
    Status,
    active_parents,
    compile_graph,
    transition,
)
from app.nodes import GRAPH_TYPES, REGISTRY, Result, max_attempts
from app.outbound import NodeFailure

LEASE = timedelta(seconds=15)
OUTPUT_LIMIT = 256 * 1024


def event(db: AsyncSession, run: Execution, kind: str, **data: object) -> None:
    db.add(Event(execution_id=run.id, kind=kind, data=data))


def move(db: AsyncSession, run: Execution, state: NodeExecution, status: Status) -> None:
    state.status = transition(state.status, status)
    kind = {
        Status.QUEUED: "queued",
        Status.RUNNING: "started",
        Status.SUCCEEDED: "completed",
        Status.FAILED: "failed",
        Status.RETRY: "retry_scheduled",
        Status.SKIPPED: "skipped",
    }[status]
    event(db, run, f"node.{kind}", node_id=state.node_id, status=status, attempt=state.attempts)
    if status == Status.QUEUED:
        db.add(Outbox(node_execution_id=state.id, attempt=state.attempts + 1))


async def plan_for(db: AsyncSession, run: Execution) -> Plan:
    version = await db.get_one(Version, run.version_id)
    return compile_graph(Graph.model_validate(version.graph), GRAPH_TYPES)


async def advance(db: AsyncSession, run: Execution, plan: Plan) -> None:
    states = {
        state.node_id: state
        for state in await db.scalars(
            select(NodeExecution).where(NodeExecution.execution_id == run.id)
        )
    }
    outcomes: dict[str, Outcome] = dict(states)
    for key in plan.order:
        state = states[key]
        if state.status != Status.PENDING:
            continue
        edges = plan.parents[key]
        if not edges:
            state.input = run.input
            move(db, run, state, Status.QUEUED)
            continue
        inputs = active_parents(edges, outcomes)
        if inputs is None:
            continue
        if not inputs:
            move(db, run, state, Status.SKIPPED)
            continue
        state.input = inputs if plan.nodes[key].type == "merge" or len(inputs) > 1 else inputs[0]
        move(db, run, state, Status.QUEUED)

    if run.status == "running" and all(s.status in TERMINAL for s in states.values()):
        failed = any(s.status == Status.FAILED for s in states.values())
        run.status = "failed" if failed else "succeeded"
        run.finished_at = now()
        event(db, run, "execution.failed" if failed else "execution.completed", status=run.status)


async def start(
    db: AsyncSession,
    version: Version,
    payload: object,
    *,
    webhook: UUID | None = None,
    idempotency_key: str | None = None,
) -> Execution:
    run = Execution(
        workflow_id=version.workflow_id,
        version_id=version.id,
        input=payload,
        webhook_id=webhook,
        idempotency_key=idempotency_key,
    )
    db.add(run)
    await db.flush()
    plan = compile_graph(Graph.model_validate(version.graph), GRAPH_TYPES)
    db.add_all(NodeExecution(execution_id=run.id, node_id=key) for key in plan.order)
    await db.flush()
    await advance(db, run, plan)
    return run


async def locked(db: AsyncSession, node_id: UUID) -> tuple[Execution, NodeExecution] | None:
    execution_id = await db.scalar(
        select(NodeExecution.execution_id).where(NodeExecution.id == node_id)
    )
    if execution_id is None:
        return None
    run = await db.get_one(Execution, execution_id, with_for_update=True)
    state = await db.get_one(NodeExecution, node_id, with_for_update=True)
    return run, state


@dataclass(frozen=True)
class Task:
    run_id: UUID
    workflow_id: UUID
    state_id: UUID
    attempt_id: UUID
    number: int
    node: Node
    input: object


async def claim(db: AsyncSession, node_id: UUID, number: int, worker_id: str) -> Task | None:
    rows = await locked(db, node_id)
    if rows is None:
        return None
    run, state = rows
    if state.status != Status.QUEUED or state.attempts + 1 != number:
        return None
    if run.status == "pending":
        run.status = "running"
        run.started_at = now()
        event(db, run, "execution.started", status=run.status)
    state.attempts = number
    state.lease_until = now() + LEASE
    move(db, run, state, Status.RUNNING)
    attempt = Attempt(node_execution_id=state.id, number=number, worker_id=worker_id)
    db.add(attempt)
    await db.flush()
    plan = await plan_for(db, run)
    return Task(
        run.id,
        run.workflow_id,
        state.id,
        attempt.id,
        number,
        plan.nodes[state.node_id],
        state.input,
    )


async def heartbeat(db: AsyncSession, task: Task) -> bool:
    timestamp = now()
    result = await db.execute(
        update(NodeExecution)
        .where(
            NodeExecution.id == task.state_id,
            NodeExecution.status == Status.RUNNING,
            NodeExecution.attempts == task.number,
            NodeExecution.lease_until > timestamp,
        )
        .values(lease_until=timestamp + LEASE)
        .returning(NodeExecution.id)
    )
    return result.scalar_one_or_none() is not None


async def failure(
    db: AsyncSession,
    run: Execution,
    state: NodeExecution,
    attempt: Attempt,
    node: Node,
    problem: NodeFailure,
) -> None:
    attempt.error = state.error = problem.code
    spec = REGISTRY[node.type]
    maximum = max_attempts(spec.config.model_validate(node.config))
    if problem.retryable and state.attempts < maximum:
        state.next_attempt_at = now() + timedelta(
            seconds=min(30.0, 2 ** (state.attempts - 1)) * random.uniform(0.8, 1.2)
        )
        move(db, run, state, Status.RETRY)
    else:
        move(db, run, state, Status.FAILED)


async def finish(db: AsyncSession, task: Task, outcome: Result | NodeFailure) -> bool:
    rows = await locked(db, task.state_id)
    if rows is None:
        return False
    run, state = rows
    stamp = now()
    if (
        state.status != Status.RUNNING
        or state.attempts != task.number
        or state.lease_until is None
        or state.lease_until <= stamp
    ):
        return False
    attempt = await db.get_one(Attempt, task.attempt_id)
    attempt.finished_at = stamp
    state.lease_until = None
    try:
        validate_json_strings(outcome.output)
        encoded = json.dumps(
            outcome.output, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode()
        if len(encoded) > OUTPUT_LIMIT:
            outcome = NodeFailure("output_too_large")
    except (ValueError, TypeError, RecursionError):
        outcome = NodeFailure("invalid_output")
    if isinstance(outcome, NodeFailure):
        state.output = outcome.output
        await failure(db, run, state, attempt, task.node, outcome)
    else:
        state.output, state.output_port, state.error = outcome.output, outcome.port, None
        move(db, run, state, Status.SUCCEEDED)
    await advance(db, run, await plan_for(db, run))
    return True


async def recover(db: AsyncSession, node_id: UUID) -> None:
    rows = await locked(db, node_id)
    if rows is None:
        return
    run, state = rows
    stamp = now()
    if (
        state.status == Status.RETRY
        and state.next_attempt_at is not None
        and state.next_attempt_at <= stamp
    ):
        state.next_attempt_at = None
        move(db, run, state, Status.QUEUED)
    elif (
        state.status == Status.RUNNING
        and state.lease_until is not None
        and state.lease_until <= stamp
    ):
        attempt = (
            await db.scalars(
                select(Attempt).where(
                    Attempt.node_execution_id == state.id, Attempt.number == state.attempts
                )
            )
        ).one()
        state.lease_until = None
        attempt.finished_at = stamp
        plan = await plan_for(db, run)
        await failure(
            db,
            run,
            state,
            attempt,
            plan.nodes[state.node_id],
            NodeFailure("lease_expired", retryable=True),
        )
        await advance(db, run, plan)
