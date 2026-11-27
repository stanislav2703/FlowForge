from dataclasses import dataclass

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.graph import (
    Edge,
    Graph,
    InvalidGraph,
    Node,
    Outcome,
    Status,
    active_parents,
    compile_graph,
    transition,
)
from app.nodes import GRAPH_TYPES


def node(key: str, type_: str = "merge") -> Node:
    return Node(id=key, type=type_)


def edge(source: str, target: str, source_port: str = "out") -> Edge:
    return Edge(id=f"{source}-{target}", source=source, target=target, source_port=source_port)


@given(st.integers(min_value=1, max_value=25), st.data())
def test_topological_order(count: int, data: st.DataObject) -> None:
    graph = Graph(nodes=[node("0", "manual"), *(node(str(i)) for i in range(1, count))])
    for child in range(1, count):
        parents = data.draw(st.sets(st.integers(0, child - 1), min_size=1))
        graph.edges.extend(edge(str(parent), str(child)) for parent in sorted(parents))
    plan = compile_graph(graph, GRAPH_TYPES)
    assert set(plan.order) == set(plan.nodes)
    positions = {key: index for index, key in enumerate(plan.order)}
    assert all(positions[item.source] < positions[item.target] for item in graph.edges)


@pytest.mark.parametrize(
    ("edges", "message"),
    [
        ([edge("0", "1"), edge("1", "2"), edge("2", "1")], "cycle"),
        ([edge("0", "1")], "reachable"),
        ([edge("0", "1", "other"), edge("1", "2")], "invalid port"),
        ([edge("0", "1"), edge("1", "missing")], "missing source or target"),
        ([edge("0", "1"), edge("0", "1")], "unique"),
    ],
)
def test_invalid_graph(edges: list[Edge], message: str) -> None:
    with pytest.raises(InvalidGraph, match=message):
        compile_graph(
            Graph(nodes=[node("0", "manual"), node("1"), node("2")], edges=edges), GRAPH_TYPES
        )


def test_invalid_config_and_multiple_triggers() -> None:
    with pytest.raises(InvalidGraph, match="invalid configuration"):
        compile_graph(
            Graph(nodes=[node("0", "manual"), node("1", "http")], edges=[edge("0", "1")]),
            GRAPH_TYPES,
        )
    with pytest.raises(InvalidGraph, match="exactly one"):
        compile_graph(Graph(nodes=[node("0", "manual"), node("1", "webhook")]), GRAPH_TYPES)


@dataclass
class State:
    status: str
    output_port: str | None = "out"
    output: object = None


def test_active_dependencies_and_merge_order() -> None:
    edges = [edge("a", "merge"), edge("b", "merge", "true"), edge("c", "merge"), edge("d", "merge")]
    outcomes: dict[str, Outcome] = {
        "a": State("succeeded", output=0),
        "b": State("succeeded", "false", 1),
        "c": State("skipped"),
        "d": State("running"),
    }
    assert active_parents(edges, outcomes) is None
    outcomes["d"] = State("succeeded", output=False)
    assert active_parents(edges, outcomes) == [0, False]
    outcomes["d"] = State("failed")
    assert active_parents(edges, outcomes) == []


def test_terminal_states_reject_mutation() -> None:
    assert transition("queued", Status.RUNNING) == "running"
    for status in ("succeeded", "failed", "skipped"):
        with pytest.raises(ValueError, match="Invalid transition"):
            transition(status, Status.QUEUED)
