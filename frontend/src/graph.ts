import type { Edge, Node } from "@xyflow/react";
import type { Graph, GraphNode } from "./api";

export type FlowNode = Node<
  { nodeType: string; config: GraphNode["config"] },
  "workflow"
>;

export function toFlow(graph: Graph): { nodes: FlowNode[]; edges: Edge[] } {
  return {
    nodes: graph.nodes.map((node) => ({
      id: node.id,
      type: "workflow",
      position: node.position,
      data: { nodeType: node.type, config: node.config },
    })),
    edges: graph.edges.map((edge) => ({
      id: edge.id,
      source: edge.source,
      target: edge.target,
      sourceHandle: edge.source_port,
      targetHandle: edge.target_port,
      type: "smoothstep",
    })),
  };
}

export function fromFlow(nodes: FlowNode[], edges: Edge[]): Graph {
  return {
    nodes: nodes.map((node) => ({
      id: node.id,
      type: node.data.nodeType,
      config: node.data.config,
      position: node.position,
    })),
    edges: edges.map((edge) => ({
      id: edge.id,
      source: edge.source,
      target: edge.target,
      source_port: edge.sourceHandle ?? "out",
      target_port: edge.targetHandle ?? "in",
    })),
  };
}
