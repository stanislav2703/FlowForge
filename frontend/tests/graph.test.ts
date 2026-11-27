import { describe, expect, it } from "vitest";
import { fromFlow, toFlow } from "../src/graph";

describe("workflow graph serialization", () => {
  it("preserves positions, configuration, and explicit branch ports", () => {
    const graph = {
      nodes: [
        {
          id: "condition",
          type: "condition",
          config: { path: "ok", value: true },
          position: { x: 20, y: 50 },
        },
        { id: "merge", type: "merge", config: {}, position: { x: 240, y: 50 } },
      ],
      edges: [
        {
          id: "a",
          source: "condition",
          target: "merge",
          source_port: "false",
          target_port: "in",
        },
      ],
    };
    const flow = toFlow(graph);
    expect(flow.edges[0].sourceHandle).toBe("false");
    expect(fromFlow(flow.nodes, flow.edges)).toEqual(graph);
  });
});
