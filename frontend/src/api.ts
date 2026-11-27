import { z } from "zod";

export type GraphNode = {
  id: string;
  type: string;
  config: Record<string, unknown>;
  position: { x: number; y: number };
};

export type Graph = {
  nodes: GraphNode[];
  edges: {
    id: string;
    source: string;
    target: string;
    source_port: string;
    target_port: string;
  }[];
};

export type Hook = { id: string; active: boolean; token: string | null };

export type Workflow = {
  id: string;
  name: string;
  graph: Graph;
  revision: number;
  updated_at: string;
  published: number | null;
  last_status: string | null;
  webhook: Hook | null;
};

export type NodeSpec = {
  type: string;
  title: string;
  category: string;
  description: string;
  inputs: string[];
  outputs: string[];
  config_schema: {
    required?: string[];
    properties?: Record<string, SchemaField>;
    $defs?: Record<string, SchemaField>;
  };
};

export type SchemaField = {
  type?: string;
  anyOf?: SchemaField[];
  $ref?: string;
  default?: unknown;
  enum?: string[];
};

export type Execution = {
  id: string;
  workflow_id: string;
  workflow_name: string;
  status: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
};

export type ExecutionDetails = Execution & {
  graph: Graph;
  input: unknown;
  version_id: string;
};
export type NodeExecution = {
  node_id: string;
  status: string;
  input: unknown;
  output: unknown;
  error: string | null;
  attempts: {
    id: string;
    number: number;
    worker_id: string;
    started_at: string;
    finished_at: string | null;
    error: string | null;
  }[];
};

export type Credential = {
  id: string;
  name: string;
  kind: "api_key" | "telegram";
  masked: string;
};

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

const errorShape = z.object({ error: z.string() });

export async function api<T>(
  path: string,
  method = "GET",
  body?: unknown,
): Promise<T> {
  const csrf = document.cookie
    .split("; ")
    .find((cookie) => cookie.startsWith("flowforge_csrf="))
    ?.split("=")[1];
  const headers = new Headers();
  if (csrf && method !== "GET")
    headers.set("X-CSRF-Token", decodeURIComponent(csrf));
  if (body !== undefined) headers.set("Content-Type", "application/json");
  const response = await fetch(`/api/v1${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const payload = errorShape.safeParse(
      await response.json().catch(() => null),
    );
    if (
      response.status === 401 &&
      path !== "/auth/login" &&
      path !== "/auth/me"
    ) {
      window.dispatchEvent(new Event("flowforge:session-expired"));
    }
    throw new ApiError(
      response.status,
      payload.success
        ? payload.data.error
        : `Request failed (${response.status})`,
    );
  }
  return response.status === 204
    ? (undefined as T)
    : (response.json() as Promise<T>);
}

export function formatDate(date: string | null): string {
  if (!date) return "—";
  return new Intl.DateTimeFormat("en", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(date));
}

export function formatDuration(duration: number | null): string {
  if (duration === null) return "—";
  if (duration >= 1000) return `${(duration / 1000).toFixed(1)} s`;
  return `${duration} ms`;
}
