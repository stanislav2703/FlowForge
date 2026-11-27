from collections import deque
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field

type Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Position(Model):
    x: float = 0
    y: float = 0


class Node(Model):
    id: Identifier
    type: Identifier
    config: dict[str, object] = Field(default_factory=dict)
    position: Position = Field(default_factory=Position)


class Edge(Model):
    id: Identifier
    source: Identifier
    target: Identifier
    source_port: Identifier = "out"
    target_port: Identifier = "in"


class Graph(Model):
    nodes: list[Node] = Field(default_factory=list, max_length=100)
    edges: list[Edge] = Field(default_factory=list, max_length=400)


class NodeType(Protocol):
    @property
    def inputs(self) -> tuple[str, ...]: ...
    @property
    def outputs(self) -> tuple[str, ...]: ...
    @property
    def config(self) -> type[Model]: ...


class InvalidGraph(ValueError):
    pass


@dataclass(frozen=True)
class Plan:
    order: list[str]
    nodes: dict[str, Node]
    parents: dict[str, list[Edge]]


def compile_graph(graph: Graph, registry: dict[str, NodeType]) -> Plan:
    nodes = {node.id: node for node in graph.nodes}
    if len(nodes) != len(graph.nodes) or len({e.id for e in graph.edges}) != len(graph.edges):
        raise InvalidGraph("Node and edge IDs must be unique")
    specs = {}
    for node in graph.nodes:
        if node.type not in registry:
            raise InvalidGraph(f"{node.id}: unknown node type")
        spec = registry[node.type]
        try:
            spec.config.model_validate(node.config)
        except ValueError as exc:
            raise InvalidGraph(f"{node.id}: invalid configuration") from exc
        specs[node.id] = spec

    starts = [key for key, spec in specs.items() if not spec.inputs]
    if len(starts) != 1:
        raise InvalidGraph("The graph must contain exactly one trigger")

    parents: dict[str, list[Edge]] = {key: [] for key in nodes}
    successors: dict[str, list[str]] = {key: [] for key in nodes}
    connections = set()
    for edge in graph.edges:
        if edge.source not in nodes or edge.target not in nodes:
            raise InvalidGraph(f"{edge.id}: missing source or target")
        if (
            edge.source_port not in specs[edge.source].outputs
            or edge.target_port not in specs[edge.target].inputs
        ):
            raise InvalidGraph(f"{edge.id}: invalid port")
        connection = (edge.source, edge.target, edge.source_port, edge.target_port)
        if connection in connections:
            raise InvalidGraph(f"{edge.id}: duplicate connection")
        connections.add(connection)
        parents[edge.target].append(edge)
        successors[edge.source].append(edge.target)

    counts = {key: len(edges) for key, edges in parents.items()}
    ready = deque(key for key, count in counts.items() if not count)
    order = []
    while ready:
        key = ready.popleft()
        order.append(key)
        for child in successors[key]:
            counts[child] -= 1
            if not counts[child]:
                ready.append(child)
    if len(order) != len(nodes):
        raise InvalidGraph("The graph contains a cycle")
    if any(key != starts[0] and not edges for key, edges in parents.items()):
        raise InvalidGraph("Every node must be reachable from the trigger")
    return Plan(order, nodes, parents)


class Status(StrEnum):
    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    RETRY = "retry_scheduled"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


TERMINAL = {Status.SUCCEEDED, Status.FAILED, Status.SKIPPED}
TRANSITIONS = {
    Status.PENDING: {Status.QUEUED, Status.SKIPPED},
    Status.QUEUED: {Status.RUNNING},
    Status.RUNNING: {Status.RETRY, Status.SUCCEEDED, Status.FAILED},
    Status.RETRY: {Status.QUEUED},
}


def transition(current: str, target: Status) -> str:
    if target not in TRANSITIONS.get(Status(current), set()):
        raise ValueError(f"Invalid transition {current} → {target}")
    return target


class Outcome(Protocol):
    status: str
    output_port: str | None
    output: object


def active_parents(edges: list[Edge], outcomes: dict[str, Outcome]) -> list[object] | None:
    parents = [outcomes[edge.source] for edge in edges]
    if any(parent.status not in TERMINAL for parent in parents):
        return None
    if any(parent.status == Status.FAILED for parent in parents):
        return []
    return [
        parent.output
        for edge, parent in zip(edges, parents, strict=True)
        if parent.status == Status.SUCCEEDED and parent.output_port == edge.source_port
    ]
