import { Button } from "./components/ui/button";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Background,
  Controls,
  Handle,
  MiniMap,
  Position,
  ReactFlow,
  ReactFlowProvider,
  addEdge,
  useEdgesState,
  useNodesState,
  useReactFlow,
  type Connection,
  type NodeProps,
} from "@xyflow/react";
import {
  ArrowLeft,
  BellRing,
  Cable,
  GitBranch,
  GitMerge,
  Globe2,
  Play,
  Plus,
  Save,
  Braces,
  Trash2,
  Webhook,
  Zap,
} from "lucide-react";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type DragEvent,
  type FormEvent,
} from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  api,
  formatDate,
  formatDuration,
  type Credential,
  type ExecutionDetails,
  type Hook,
  type NodeExecution,
  type NodeSpec,
  type SchemaField,
  type Workflow,
} from "./api";
import { fromFlow, toFlow, type FlowNode } from "./graph";
import { ErrorState, Modal, Skeleton, Status, notify } from "./ui";
import "@xyflow/react/dist/style.css";

const icons = {
  manual: Zap,
  webhook: Webhook,
  http: Globe2,
  condition: GitBranch,
  transform: Braces,
  merge: GitMerge,
  telegram: BellRing,
};
const Catalog = createContext<NodeSpec[]>([]);
const RunStates = createContext<NodeExecution[]>([]);
const nodeTypes = { workflow: WorkflowNode };

function NodeIcon({ type, size = 17 }: { type: string; size?: number }) {
  const Icon = icons[type as keyof typeof icons] ?? Cable;
  return <Icon size={size} aria-hidden="true" />;
}

function WorkflowNode({ data, id, selected }: NodeProps<FlowNode>) {
  const spec = useContext(Catalog).find((node) => node.type === data.nodeType);
  const state = useContext(RunStates).find((node) => node.node_id === id);
  return (
    <div className={`graph-node ${selected ? "selected" : ""}`}>
      {spec?.inputs.map((port) => (
        <Handle key={port} id={port} type="target" position={Position.Left} />
      ))}
      <div
        className={`node-symbol node-${spec?.category.toLowerCase() ?? "logic"}`}
      >
        <NodeIcon type={data.nodeType} />
      </div>
      <div className="node-name">
        <strong>{spec?.title ?? data.nodeType}</strong>
        {state ? <Status status={state.status} /> : <small>{id}</small>}
      </div>
      {spec?.outputs.map((port, index, all) => (
        <div key={port}>
          {all.length > 1 && (
            <span
              className="port-label"
              style={{ top: `${((index + 1) * 100) / (all.length + 1)}%` }}
            >
              {port}
            </span>
          )}
          <Handle
            id={port}
            type="source"
            position={Position.Right}
            style={{ top: `${((index + 1) * 100) / (all.length + 1)}%` }}
          />
        </div>
      ))}
    </div>
  );
}

function useCatalog() {
  return useQuery({
    queryKey: ["nodes"],
    queryFn: () => api<NodeSpec[]>("/nodes"),
    staleTime: Infinity,
  });
}

export function EditorRoute() {
  const { id } = useParams();
  const workflow = useQuery({
    queryKey: ["workflow", id],
    queryFn: () => api<Workflow>(`/workflows/${id}`),
  });
  const catalog = useCatalog();
  if (workflow.error || catalog.error)
    return (
      <div className="page">
        <ErrorState
          error={workflow.error ?? catalog.error}
          retry={() => {
            void workflow.refetch();
            void catalog.refetch();
          }}
        />
      </div>
    );
  if (!workflow.data || !catalog.data)
    return (
      <div className="page">
        <Skeleton />
      </div>
    );
  return (
    <ReactFlowProvider key={id}>
      <Catalog.Provider value={catalog.data}>
        <Editor workflow={workflow.data} />
      </Catalog.Provider>
    </ReactFlowProvider>
  );
}

function fieldLabel(key: string) {
  if (key === "url") return "URL";
  if (key === "chat_id") return "Chat ID";
  return key.replaceAll("_", " ").replace(/^./, (char) => char.toUpperCase());
}

function schemaType(
  field: SchemaField,
  definitions: Record<string, SchemaField>,
): string | undefined {
  if (field.type) return field.type;
  if (field.$ref?.startsWith("#/$defs/")) {
    return definitions[field.$ref.slice("#/$defs/".length)]?.type;
  }
  return field.anyOf
    ?.map((option) => schemaType(option, definitions))
    .find((type) => type && type !== "null");
}

function ConfigField({
  name,
  field,
  definitions,
  initial,
  draft,
  invalid,
  onChange,
  onDraft,
  credentials,
  required,
}: {
  name: string;
  field: SchemaField;
  definitions: Record<string, SchemaField>;
  initial: unknown;
  onChange: (value: unknown) => void;
  draft: string | undefined;
  invalid: boolean;
  onDraft: (value: string, invalid: boolean) => void;
  credentials: Credential[];
  required: boolean;
}) {
  const type = schemaType(field, definitions);
  const label = fieldLabel(name);
  const raw =
    draft ??
    (initial === undefined || initial === null
      ? ""
      : type === "object" || !type
        ? JSON.stringify(initial, null, 2)
        : String(initial));
  function read(value: string) {
    try {
      let parsed: unknown = value || undefined;
      if (value && (type === "object" || !type)) parsed = JSON.parse(value);
      if (
        type === "object" &&
        value &&
        (parsed === null || typeof parsed !== "object" || Array.isArray(parsed))
      ) {
        throw new Error("Expected a JSON object");
      }
      if (value && (type === "number" || type === "integer"))
        parsed = Number(value);
      onChange(parsed);
      onDraft(value, false);
    } catch {
      onDraft(value, true);
    }
  }
  if (name === "credential_id")
    return (
      <label>
        {label}
        <select value={raw} onChange={(event) => read(event.target.value)}>
          <option value="">{required ? "Choose a credential" : "None"}</option>
          {raw && !credentials.some((credential) => credential.id === raw) && (
            <option value={raw}>Unavailable credential</option>
          )}
          {credentials.map((credential) => (
            <option key={credential.id} value={credential.id}>
              {credential.name}
            </option>
          ))}
        </select>
      </label>
    );
  if (field.enum)
    return (
      <label>
        {label}
        <select value={raw} onChange={(event) => read(event.target.value)}>
          {field.enum.map((option) => (
            <option key={option}>{option}</option>
          ))}
        </select>
      </label>
    );
  if (type === "boolean")
    return (
      <label className="inline-label">
        <input
          type="checkbox"
          defaultChecked={initial === true}
          onChange={(event) => onChange(event.target.checked)}
        />
        {label}
      </label>
    );
  if (type === "object" || !type)
    return (
      <label>
        {label} <span className="muted">JSON</span>
        <textarea
          rows={4}
          value={raw}
          aria-invalid={invalid}
          onChange={(event) => read(event.target.value)}
          spellCheck={false}
        />
        {invalid && (
          <span className="field-error">
            Enter valid {type === "object" ? "JSON object" : "JSON"}.
          </span>
        )}
      </label>
    );
  return (
    <label>
      {label}
      <input
        value={raw}
        type={type === "integer" || type === "number" ? "number" : "text"}
        step={type === "number" ? "any" : undefined}
        onChange={(event) => read(event.target.value)}
      />
    </label>
  );
}

function Editor({ workflow }: { workflow: Workflow }) {
  const catalog = useContext(Catalog);
  const initial = useMemo(() => toFlow(workflow.graph), [workflow.graph]);
  const [nodes, setNodes, onNodesChange] = useNodesState(initial.nodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState(initial.edges);
  const [selected, setSelected] = useState<string | null>(null);
  const [name, setName] = useState(workflow.name);
  const [revision, setRevision] = useState(workflow.revision);
  const [published, setPublished] = useState(workflow.published);
  const [hook, setHook] = useState(workflow.webhook);
  const [hookPanel, setHookPanel] = useState(false);
  const [runPanel, setRunPanel] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [invalidFields, setInvalidFields] = useState<Set<string>>(new Set());
  const [fieldDrafts, setFieldDrafts] = useState<Record<string, string>>({});
  const { screenToFlowPosition } = useReactFlow();
  const navigate = useNavigate();
  const cache = useQueryClient();
  const current = nodes.find((node) => node.id === selected);
  const spec = catalog.find((node) => node.type === current?.data.nodeType);
  const credentials = useQuery({
    queryKey: ["editor-credentials"],
    queryFn: async () => {
      const result: Credential[] = [];
      for (let offset = 0; ; offset += 100) {
        const batch = await api<Credential[]>(
          `/credentials?limit=100&offset=${offset}`,
        );
        result.push(...batch);
        if (batch.length < 100) return result;
      }
    },
    enabled:
      current?.data.nodeType === "telegram" ||
      current?.data.nodeType === "http",
  });

  function add(
    type: string,
    position = {
      x: 65 + (nodes.length % 2) * 225,
      y: 100 + Math.floor(nodes.length / 2) * 100,
    },
  ) {
    const id = crypto.randomUUID().slice(0, 8);
    const definition = catalog.find((item) => item.type === type);
    if (!definition) return;
    setNodes((previous) => [
      ...previous.map((node) => ({ ...node, selected: false })),
      {
        id,
        type: "workflow",
        data: { nodeType: type, config: {} },
        position,
        selected: true,
      },
    ]);
    setSelected(id);
  }
  function remove() {
    setNodes((previous) => previous.filter((node) => node.id !== selected));
    setEdges((previous) =>
      previous.filter(
        (edge) => edge.source !== selected && edge.target !== selected,
      ),
    );
    setInvalidFields(
      (previous) =>
        new Set([...previous].filter((key) => !key.startsWith(`${selected}:`))),
    );
    setSelected(null);
  }
  function drop(event: DragEvent) {
    event.preventDefault();
    add(
      event.dataTransfer.getData("application/flowforge"),
      screenToFlowPosition({
        x: event.clientX,
        y: event.clientY,
      }),
    );
  }
  const connect = useCallback(
    (connection: Connection) => {
      setEdges((previous) =>
        addEdge(
          { ...connection, id: crypto.randomUUID(), type: "smoothstep" },
          previous,
        ),
      );
    },
    [setEdges],
  );

  const destinations = nodes.flatMap((candidate) => {
    if (candidate.id === selected) return [];
    const type = catalog.find((item) => item.type === candidate.data.nodeType);
    return (type?.inputs ?? []).map((port) => ({
      node: candidate.id,
      port,
      label: `${type?.title ?? candidate.data.nodeType} · ${candidate.id} · ${port}`,
    }));
  });

  function connectFromInspector(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!current) return;
    const form = new FormData(event.currentTarget);
    const destination = destinations.find(
      (item) => `${item.node}:${item.port}` === form.get("target"),
    );
    if (!destination) return;
    connect({
      source: current.id,
      target: destination.node,
      sourceHandle: String(form.get("output")),
      targetHandle: destination.port,
    });
  }

  async function action(callback: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await callback();
    } catch (err) {
      setError(err instanceof Error ? err : new Error("Request failed"));
    } finally {
      setBusy(false);
    }
  }
  async function save() {
    if (!name.trim()) throw new Error("Enter a workflow name.");
    if (invalidFields.size)
      throw new Error("Fix invalid JSON fields before saving.");
    const updated = await api<Workflow>(`/workflows/${workflow.id}`, "PATCH", {
      revision,
      name: name.trim(),
      graph: fromFlow(nodes, edges),
    });
    setRevision(updated.revision);
    cache.setQueryData(["workflow", workflow.id], updated);
    await cache.invalidateQueries({ queryKey: ["workflows"] });
    return updated.revision;
  }
  function run(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const raw = String(new FormData(event.currentTarget).get("input")).trim();
    void action(async () => {
      let input: unknown = null;
      try {
        if (raw) input = JSON.parse(raw);
      } catch {
        throw new Error("Enter a valid JSON input.");
      }
      const result = await api<{ id: string }>(
        `/workflows/${workflow.id}/run`,
        "POST",
        { input },
      );
      await cache.invalidateQueries({ queryKey: ["executions"] });
      navigate(`/executions/${result.id}`);
    });
  }
  function updateHook(active: boolean, rotate = false) {
    void action(async () => {
      const updated = await api<Hook>(
        `/workflows/${workflow.id}/webhook`,
        "PATCH",
        { active, rotate },
      );
      setHook(updated);
      cache.setQueryData<Workflow>(
        ["workflow", workflow.id],
        (data) =>
          data && {
            ...data,
            webhook: { ...updated, token: null },
          },
      );
      await cache.invalidateQueries({ queryKey: ["workflows"] });
    });
  }
  function updateFieldDraft(key: string, value: string, invalid: boolean) {
    setFieldDrafts((previous) => ({ ...previous, [key]: value }));
    setInvalidFields((previous) => {
      const next = new Set(previous);
      if (invalid) next.add(key);
      else next.delete(key);
      return next;
    });
  }
  function configure(nodeId: string, key: string, value: unknown) {
    setNodes((previous) =>
      previous.map((node) => {
        if (node.id !== nodeId) return node;
        const config = { ...node.data.config };
        if (value === undefined) delete config[key];
        else config[key] = value;
        return { ...node, data: { ...node.data, config } };
      }),
    );
  }
  return (
    <section className="editor-page">
      <header className="editor-header">
        <div className="breadcrumbs">
          <Link to="/workflows">
            <ArrowLeft size={15} /> Workflows
          </Link>
          <span>/</span>
          <strong>{name}</strong>
        </div>
        <div className="toolbar">
          <span className="tag">
            {published ? `Published v${published}` : "Draft"}
          </span>
          <button
            disabled={busy}
            onClick={() => {
              setError(null);
              setHookPanel(true);
            }}
          >
            <Webhook size={15} />
            Webhook
          </button>
          <button
            disabled={busy}
            onClick={() =>
              void action(async () => {
                if (invalidFields.size)
                  throw new Error("Fix invalid JSON fields before validating.");
                await api(
                  `/workflows/${workflow.id}/validate`,
                  "POST",
                  fromFlow(nodes, edges),
                );
                notify("Graph is valid");
              })
            }
          >
            Validate
          </button>
          <button
            disabled={busy}
            onClick={() =>
              void action(async () => {
                await save();
                notify("Draft saved");
              })
            }
          >
            <Save size={15} />
            Save
          </button>
          <button
            disabled={busy}
            onClick={() =>
              void action(async () => {
                const currentRevision = await save();
                const result = await api<{ number: number }>(
                  `/workflows/${workflow.id}/publish?revision=${currentRevision}`,
                  "POST",
                );
                setPublished(result.number);
                cache.setQueryData<Workflow>(
                  ["workflow", workflow.id],
                  (data) =>
                    data && {
                      ...data,
                      published: result.number,
                    },
                );
                await cache.invalidateQueries({ queryKey: ["workflows"] });
                notify(`Published v${result.number}`);
              })
            }
          >
            Publish
          </button>
          <Button
            disabled={!published || busy}
            onClick={() => {
              setError(null);
              setRunPanel(true);
            }}
          >
            <Play size={15} />
            Run
          </Button>
        </div>
      </header>
      {error && !hookPanel && !runPanel && <ErrorState error={error} />}
      <div className="editor-layout">
        <aside className="palette" aria-label="Node library">
          <h2>Node library</h2>
          {["Trigger", "Logic", "Integration"].map((category) => (
            <div className="palette-group" key={category}>
              <h3>{category}</h3>
              {catalog
                .filter((item) => item.category === category)
                .map((item) => (
                  <button
                    key={item.type}
                    title={item.description}
                    draggable
                    onDragStart={(event) => {
                      event.dataTransfer.setData(
                        "application/flowforge",
                        item.type,
                      );
                      event.dataTransfer.effectAllowed = "copy";
                    }}
                    onClick={() => add(item.type)}
                  >
                    <NodeIcon type={item.type} /> <span>{item.title}</span>
                    <Plus size={13} className="palette-add" />
                  </button>
                ))}
            </div>
          ))}
        </aside>
        <div
          className="canvas"
          aria-label="Workflow canvas"
          onDrop={drop}
          onDragOver={(event) => {
            event.preventDefault();
            event.dataTransfer.dropEffect = "copy";
          }}
        >
          <ReactFlow
            colorMode="dark"
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            onNodesChange={(changes) => {
              const removed = changes
                .filter((change) => change.type === "remove")
                .map((change) => change.id);
              if (removed.length)
                setInvalidFields(
                  (previous) =>
                    new Set(
                      [...previous].filter(
                        (key) => !removed.includes(key.split(":")[0]),
                      ),
                    ),
                );
              onNodesChange(changes);
            }}
            onEdgesChange={onEdgesChange}
            onConnect={connect}
            onNodeClick={(_, node) => setSelected(node.id)}
            onSelectionChange={({ nodes: selection }) =>
              setSelected(selection[0]?.id ?? null)
            }
            onPaneClick={() => setSelected(null)}
            fitView
            minZoom={0.25}
            maxZoom={1.8}
          >
            <Background gap={20} size={1} />
            <Controls showInteractive={false} />
            <MiniMap pannable zoomable />
          </ReactFlow>
          {nodes.length === 0 && (
            <div className="canvas-empty">
              <Cable size={25} />
              <strong>Add a trigger</strong>
              <span>Choose a node from the library to begin.</span>
            </div>
          )}
        </div>
        <aside className="inspector" aria-label="Configuration">
          {current && spec ? (
            <>
              <div className="inspector-heading">
                <h2>
                  <NodeIcon type={spec.type} />
                  {spec.title}
                </h2>
                <button
                  className="icon-button"
                  aria-label="Remove selected node"
                  onClick={remove}
                >
                  <Trash2 size={16} />
                </button>
              </div>
              <p>{spec.description}</p>
              <div className="form-stack">
                {Object.entries(spec.config_schema.properties ?? {}).map(
                  ([key, field]) => (
                    <ConfigField
                      key={`${current.id}:${key}`}
                      name={key}
                      field={field}
                      definitions={spec.config_schema.$defs ?? {}}
                      initial={current.data.config[key] ?? field.default}
                      required={
                        spec.config_schema.required?.includes(key) ?? false
                      }
                      draft={fieldDrafts[`${current.id}:${key}`]}
                      invalid={invalidFields.has(`${current.id}:${key}`)}
                      credentials={(credentials.data ?? []).filter(
                        (item) =>
                          item.kind ===
                          (spec.type === "telegram" ? "telegram" : "api_key"),
                      )}
                      onChange={(value) => configure(current.id, key, value)}
                      onDraft={(value, invalid) =>
                        updateFieldDraft(`${current.id}:${key}`, value, invalid)
                      }
                    />
                  ),
                )}
              </div>
              {credentials.error && (
                <ErrorState
                  error={credentials.error}
                  retry={() => void credentials.refetch()}
                />
              )}
              {spec.outputs.length > 0 && destinations.length > 0 && (
                <details className="connection-tools" key={current.id}>
                  <summary>Connect nodes</summary>
                  <form className="form-stack" onSubmit={connectFromInspector}>
                    <label>
                      Output
                      <select name="output">
                        {spec.outputs.map((port) => (
                          <option key={port}>{port}</option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Target
                      <select name="target" required defaultValue="">
                        <option value="">Choose a target</option>
                        {destinations.map((item) => (
                          <option
                            key={item.label}
                            value={`${item.node}:${item.port}`}
                          >
                            {item.label}
                          </option>
                        ))}
                      </select>
                    </label>
                    <button type="submit">Add connection</button>
                  </form>
                </details>
              )}
            </>
          ) : (
            <>
              <h2>Workflow settings</h2>
              <label>
                Name
                <input
                  value={name}
                  maxLength={120}
                  onChange={(event) => setName(event.target.value)}
                />
              </label>
              <p>Select a node on the canvas to configure it.</p>
            </>
          )}
        </aside>
      </div>
      {hookPanel && (
        <Modal
          title="Webhook trigger"
          description="Publish a Webhook Trigger before enabling its endpoint."
          onClose={() => setHookPanel(false)}
        >
          <div className="form-stack">
            {error && <ErrorState error={error} />}
            {hook && (
              <label>
                Endpoint
                <input
                  readOnly
                  value={`${location.origin}/webhooks/${hook.id}`}
                />
              </label>
            )}
            {hook?.token && (
              <label>
                Webhook token (shown once)
                <input readOnly value={hook.token} />
              </label>
            )}
            <div className="dialog-actions">
              {hook && (
                <button
                  disabled={busy}
                  onClick={() => updateHook(hook.active, true)}
                >
                  Rotate token
                </button>
              )}
              <Button disabled={busy} onClick={() => updateHook(!hook?.active)}>
                {hook?.active ? "Disable webhook" : "Enable webhook"}
              </Button>
            </div>
          </div>
        </Modal>
      )}
      {runPanel && (
        <Modal
          title="Run workflow"
          description={`Run published version v${published} with optional JSON input.`}
          onClose={() => setRunPanel(false)}
        >
          <form className="form-stack" onSubmit={run}>
            <label>
              Input JSON
              <textarea
                name="input"
                rows={5}
                defaultValue="{}"
                spellCheck={false}
              />
            </label>
            {error && <ErrorState error={error} />}
            <Button disabled={busy}>
              <Play size={15} />
              Run workflow
            </Button>
          </form>
        </Modal>
      )}
    </section>
  );
}

const eventTypes = [
  "execution.started",
  "execution.completed",
  "execution.failed",
  "node.queued",
  "node.started",
  "node.completed",
  "node.failed",
  "node.retry_scheduled",
  "node.skipped",
];

export function ExecutionRoute() {
  const { id } = useParams();
  return <ExecutionScreen key={id} id={id ?? ""} />;
}

function ExecutionScreen({ id }: { id: string }) {
  const navigate = useNavigate();
  const cache = useQueryClient();
  const catalog = useCatalog();
  const run = useQuery({
    queryKey: ["execution", id],
    queryFn: () => api<ExecutionDetails>(`/executions/${id}`),
  });
  const nodes = useQuery({
    queryKey: ["execution-nodes", id],
    queryFn: () => api<NodeExecution[]>(`/executions/${id}/nodes`),
    enabled: !!run.data,
  });
  const [selected, setSelected] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);
  const [busy, setBusy] = useState(false);
  const terminal =
    run.data?.status === "succeeded" || run.data?.status === "failed";
  const running = !!run.data && !terminal;
  useEffect(() => {
    if (terminal) {
      void cache.invalidateQueries({ queryKey: ["workflows"] });
      void cache.invalidateQueries({ queryKey: ["executions"] });
    }
  }, [cache, terminal]);

  useEffect(() => {
    if (!running) return;
    const source = new EventSource(`/api/v1/executions/${id}/events`);
    let refreshTimer: number | undefined;
    const refresh = () => {
      if (refreshTimer !== undefined) return;
      refreshTimer = window.setTimeout(() => {
        refreshTimer = undefined;
        void cache.invalidateQueries({ queryKey: ["execution", id] });
        void cache.invalidateQueries({ queryKey: ["execution-nodes", id] });
      }, 120);
    };
    source.onopen = () => {
      setConnected(true);
      refresh();
    };
    source.onerror = () => setConnected(false);
    for (const name of eventTypes) source.addEventListener(name, refresh);
    return () => {
      source.close();
      window.clearTimeout(refreshTimer);
    };
  }, [cache, id, running]);

  async function rerun() {
    setBusy(true);
    try {
      const result = await api<{ id: string }>(
        `/executions/${id}/rerun`,
        "POST",
      );
      await cache.invalidateQueries({ queryKey: ["executions"] });
      navigate(`/executions/${result.id}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "Rerun failed", true);
    } finally {
      setBusy(false);
    }
  }

  if (run.error || nodes.error || catalog.error)
    return (
      <div className="page">
        <ErrorState
          error={run.error ?? nodes.error ?? catalog.error}
          retry={() => {
            void run.refetch();
            void nodes.refetch();
            void catalog.refetch();
          }}
        />
      </div>
    );
  if (!run.data || !nodes.data || !catalog.data)
    return (
      <div className="page">
        <Skeleton />
      </div>
    );
  const detail = run.data;
  const graph = toFlow(detail.graph);
  const current = nodes.data.find((node) => node.node_id === selected);
  const title = catalog.data.find(
    (item) =>
      item.type ===
      detail.graph.nodes.find((node) => node.id === selected)?.type,
  )?.title;

  return (
    <section className="execution-page">
      <header className="editor-header">
        <div className="breadcrumbs">
          <Link to="/executions">
            <ArrowLeft size={15} /> Executions
          </Link>
          <span>/</span>
          <strong>{id.slice(0, 8)}</strong>
        </div>
        <button disabled={busy} onClick={() => void rerun()}>
          <Play size={15} /> Rerun workflow
        </button>
      </header>
      <div className="execution-summary">
        <div>
          <h1>{detail.workflow_name}</h1>
          <Status status={detail.status} />
          {running && (
            <span className="live-label">
              {connected ? "Live updates" : "Connecting…"}
            </span>
          )}
        </div>
        <dl>
          <div>
            <dt>Started</dt>
            <dd>{formatDate(detail.started_at)}</dd>
          </div>
          <div>
            <dt>Finished</dt>
            <dd>{formatDate(detail.finished_at)}</dd>
          </div>
          <div>
            <dt>Duration</dt>
            <dd>{formatDuration(detail.duration_ms)}</dd>
          </div>
        </dl>
      </div>
      <div className="execution-layout">
        <div className="canvas" aria-label="Executed workflow">
          <Catalog.Provider value={catalog.data}>
            <RunStates.Provider value={nodes.data}>
              <ReactFlow
                colorMode="dark"
                nodes={graph.nodes.map((node) => ({
                  ...node,
                  selected: node.id === selected,
                }))}
                edges={graph.edges}
                nodeTypes={nodeTypes}
                fitView
                minZoom={0.25}
                nodesDraggable={false}
                nodesConnectable={false}
                onNodeClick={(_, node) => setSelected(node.id)}
              >
                <Background gap={20} size={1} />
                <Controls showInteractive={false} />
              </ReactFlow>
            </RunStates.Provider>
          </Catalog.Provider>
        </div>
        <aside className="inspector run-inspector">
          <h2>{title ?? "Execution data"}</h2>
          <label>
            Node
            <select
              aria-label="Node"
              value={selected ?? ""}
              onChange={(event) => setSelected(event.target.value || null)}
            >
              <option value="">Workflow input</option>
              {detail.graph.nodes.map((node) => (
                <option key={node.id} value={node.id}>
                  {catalog.data?.find((spec) => spec.type === node.type)
                    ?.title ?? node.type}{" "}
                  · {node.id}
                </option>
              ))}
            </select>
          </label>
          {current && <Status status={current.status} />}
          {current?.error && (
            <div className="error-state" role="alert">
              {current.error}
            </div>
          )}
          <h3>JSON input</h3>
          <pre>
            {JSON.stringify(current ? current.input : detail.input, null, 2)}
          </pre>
          {current && (
            <>
              <h3>JSON output</h3>
              <pre>{JSON.stringify(current.output, null, 2)}</pre>
              <h3>Attempts</h3>
              {current.attempts.length ? (
                <ol className="attempts">
                  {current.attempts.map((attempt) => (
                    <li key={attempt.id}>
                      <strong>Attempt {attempt.number}</strong>
                      <span>{formatDate(attempt.started_at)}</span>
                      <code>{attempt.worker_id.slice(0, 8)}</code>
                      <span className={attempt.error ? "field-error" : ""}>
                        {attempt.error ??
                          (attempt.finished_at ? "Completed" : "Running")}
                      </span>
                    </li>
                  ))}
                </ol>
              ) : (
                <p>No attempts recorded.</p>
              )}
            </>
          )}
        </aside>
      </div>
    </section>
  );
}
