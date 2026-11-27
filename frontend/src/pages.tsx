import { Button } from "./components/ui/button";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  ArrowRight,
  Copy,
  GitFork,
  KeyRound,
  Plus,
  Trash2,
} from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  api,
  formatDate,
  formatDuration,
  type Credential,
  type Execution,
  type Workflow,
} from "./api";
import { ErrorState, Modal, Pagination, Skeleton, Status, notify } from "./ui";

function Page({
  title,
  description,
  action,
  children,
}: {
  title: string;
  description: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="page">
      <header className="page-header">
        <div>
          <h1>{title}</h1>
          <p>{description}</p>
        </div>
        {action}
      </header>
      {children}
    </section>
  );
}

function Empty({ icon, children }: { icon: ReactNode; children: ReactNode }) {
  return (
    <div className="empty">
      {icon}
      <p>{children}</p>
    </div>
  );
}

export function Workflows() {
  const [offset, setOffset] = useState(0);
  const [creating, setCreating] = useState(false);
  const [removing, setRemoving] = useState<Workflow | null>(null);
  const [busy, setBusy] = useState(false);
  const cache = useQueryClient();
  const navigate = useNavigate();
  const query = useQuery({
    queryKey: ["workflows", offset],
    queryFn: () => api<Workflow[]>(`/workflows?offset=${offset}`),
  });

  async function mutate(path: string, method: string, body?: unknown) {
    setBusy(true);
    try {
      const result = await api<Workflow | undefined>(path, method, body);
      await cache.invalidateQueries({ queryKey: ["workflows"] });
      if (result) navigate(`/workflows/${result.id}`);
      if (method === "DELETE") {
        setRemoving(null);
        notify("Workflow deleted");
      }
    } catch (error) {
      notify(error instanceof Error ? error.message : "Request failed", true);
    } finally {
      setBusy(false);
    }
  }
  function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = String(new FormData(event.currentTarget).get("name")).trim();
    if (name) void mutate("/workflows", "POST", { name });
  }
  return (
    <Page
      title="Workflows"
      description="Build, publish, and run your automations."
      action={
        <Button onClick={() => setCreating(true)}>
          <Plus size={16} /> New workflow
        </Button>
      }
    >
      {query.isPending && <Skeleton />}
      {query.error && (
        <ErrorState error={query.error} retry={() => void query.refetch()} />
      )}
      {query.data && (
        <div className="table-wrap">
          {query.data.length ? (
            <table>
              <thead>
                <tr>
                  <th>Workflow</th>
                  <th>Version</th>
                  <th>Last execution</th>
                  <th>Updated</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {query.data.map((workflow) => (
                  <tr key={workflow.id}>
                    <td>
                      <Link
                        className="row-link"
                        to={`/workflows/${workflow.id}`}
                      >
                        <GitFork size={17} />
                        {workflow.name}
                      </Link>
                    </td>
                    <td>
                      {workflow.published ? (
                        <span className="tag">v{workflow.published}</span>
                      ) : (
                        "Draft"
                      )}
                    </td>
                    <td>
                      <Status status={workflow.last_status} />
                    </td>
                    <td className="muted">{formatDate(workflow.updated_at)}</td>
                    <td>
                      <div className="row-actions">
                        <button
                          className="icon-button"
                          aria-label={`Duplicate ${workflow.name}`}
                          disabled={busy}
                          onClick={() =>
                            void mutate(
                              `/workflows/${workflow.id}/duplicate`,
                              "POST",
                            )
                          }
                        >
                          <Copy size={16} />
                        </button>
                        <button
                          className="icon-button"
                          aria-label={`Delete ${workflow.name}`}
                          onClick={() => setRemoving(workflow)}
                        >
                          <Trash2 size={16} />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <Empty icon={<GitFork size={26} />}>
              No workflows on this page.
            </Empty>
          )}
          {(offset > 0 || query.data.length === 50) && (
            <Pagination
              offset={offset}
              count={query.data.length}
              change={setOffset}
            />
          )}
        </div>
      )}
      {creating && (
        <Modal title="New workflow" onClose={() => setCreating(false)}>
          <form className="form-stack" onSubmit={create}>
            <label>
              Name
              <input name="name" maxLength={120} required autoFocus />
            </label>
            <Button disabled={busy}>Create workflow</Button>
          </form>
        </Modal>
      )}
      {removing && (
        <Modal
          title="Delete workflow?"
          description={`Delete “${removing.name}” from the workflow list. Execution history remains available.`}
          onClose={() => setRemoving(null)}
        >
          <div className="dialog-actions">
            <button onClick={() => setRemoving(null)}>Cancel</button>
            <button
              className="destructive"
              disabled={busy}
              onClick={() => void mutate(`/workflows/${removing.id}`, "DELETE")}
            >
              Delete workflow
            </button>
          </div>
        </Modal>
      )}
    </Page>
  );
}

export function Executions() {
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const query = useQuery({
    queryKey: ["executions", status, offset],
    queryFn: () =>
      api<Execution[]>(
        `/executions?offset=${offset}${status ? `&status=${status}` : ""}`,
      ),
  });
  return (
    <Page
      title="Executions"
      description="Inspect workflow runs, outcomes, and timings."
      action={
        <label className="inline-label">
          Status
          <select
            value={status}
            onChange={(event) => {
              setStatus(event.target.value);
              setOffset(0);
            }}
          >
            <option value="">All statuses</option>
            <option value="pending">Pending</option>
            <option value="running">Running</option>
            <option value="succeeded">Succeeded</option>
            <option value="failed">Failed</option>
          </select>
        </label>
      }
    >
      {query.isPending && <Skeleton />}
      {query.error && (
        <ErrorState error={query.error} retry={() => void query.refetch()} />
      )}
      {query.data && (
        <div className="table-wrap">
          {query.data.length ? (
            <table>
              <thead>
                <tr>
                  <th>Workflow</th>
                  <th>Status</th>
                  <th>Started</th>
                  <th>Duration</th>
                  <th aria-label="Open" />
                </tr>
              </thead>
              <tbody>
                {query.data.map((run) => (
                  <tr key={run.id}>
                    <td>
                      <Link className="row-link" to={`/executions/${run.id}`}>
                        <Activity size={16} />
                        {run.workflow_name}
                        <small>{run.id.slice(0, 8)}</small>
                      </Link>
                    </td>
                    <td>
                      <Status status={run.status} />
                    </td>
                    <td>{formatDate(run.started_at)}</td>
                    <td>{formatDuration(run.duration_ms)}</td>
                    <td>
                      <Link
                        className="icon-button"
                        aria-label={`Open execution ${run.id.slice(0, 8)}`}
                        to={`/executions/${run.id}`}
                      >
                        <ArrowRight size={16} />
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <Empty icon={<Activity size={26} />}>
              No executions match this view.
            </Empty>
          )}
          {(offset > 0 || query.data.length === 50) && (
            <Pagination
              offset={offset}
              count={query.data.length}
              change={setOffset}
            />
          )}
        </div>
      )}
    </Page>
  );
}

export function Credentials() {
  const [offset, setOffset] = useState(0);
  const [editing, setEditing] = useState<Credential | "new" | null>(null);
  const [removing, setRemoving] = useState<Credential | null>(null);
  const [busy, setBusy] = useState(false);
  const cache = useQueryClient();
  const query = useQuery({
    queryKey: ["credentials", offset],
    queryFn: () => api<Credential[]>(`/credentials?offset=${offset}`),
  });
  const existing = editing && editing !== "new" ? editing : null;

  async function mutate(method: string, id?: string, body?: unknown) {
    setBusy(true);
    try {
      await api(`/credentials${id ? `/${id}` : ""}`, method, body);
      await cache.invalidateQueries({ queryKey: ["credentials"] });
      setEditing(null);
      setRemoving(null);
      notify(method === "DELETE" ? "Credential deleted" : "Credential saved");
    } catch (error) {
      notify(error instanceof Error ? error.message : "Request failed", true);
    } finally {
      setBusy(false);
    }
  }
  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const input = new FormData(event.currentTarget);
    const name = String(input.get("name")).trim();
    const secret = String(input.get("secret"));
    if (!name) return;
    if (existing)
      void mutate("PATCH", existing.id, {
        name,
        ...(secret ? { secret } : {}),
      });
    else
      void mutate("POST", undefined, { name, kind: input.get("kind"), secret });
  }
  return (
    <Page
      title="Credentials"
      description="Manage encrypted connections used by integration nodes."
      action={
        <Button onClick={() => setEditing("new")}>
          <Plus size={16} /> Add credential
        </Button>
      }
    >
      {query.isPending && <Skeleton />}
      {query.error && (
        <ErrorState error={query.error} retry={() => void query.refetch()} />
      )}
      {query.data && (
        <div className="table-wrap">
          {query.data.length ? (
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Type</th>
                  <th>Secret</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {query.data.map((item) => (
                  <tr key={item.id}>
                    <td>
                      <button
                        className="row-link link-button"
                        onClick={() => setEditing(item)}
                      >
                        <KeyRound size={16} />
                        {item.name}
                      </button>
                    </td>
                    <td>
                      {item.kind === "telegram" ? "Telegram bot" : "API key"}
                    </td>
                    <td className="muted">{item.masked}</td>
                    <td>
                      <button
                        className="icon-button"
                        aria-label={`Delete ${item.name}`}
                        onClick={() => setRemoving(item)}
                      >
                        <Trash2 size={16} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <Empty icon={<KeyRound size={26} />}>
              No credentials on this page.
            </Empty>
          )}
          {(offset > 0 || query.data.length === 50) && (
            <Pagination
              offset={offset}
              count={query.data.length}
              change={setOffset}
            />
          )}
        </div>
      )}
      {editing && (
        <Modal
          title={existing ? "Edit credential" : "Add credential"}
          onClose={() => setEditing(null)}
        >
          <form className="form-stack" onSubmit={save}>
            <label>
              Name
              <input
                name="name"
                required
                maxLength={120}
                defaultValue={existing?.name}
              />
            </label>
            {!existing && (
              <label>
                Type
                <select name="kind">
                  <option value="api_key">API key</option>
                  <option value="telegram">Telegram bot</option>
                </select>
              </label>
            )}
            <label>
              {existing ? "New secret (optional)" : "Secret"}
              <input
                name="secret"
                type="password"
                required={!existing}
                maxLength={2048}
                autoComplete="new-password"
              />
            </label>
            <Button disabled={busy}>Save credential</Button>
          </form>
        </Modal>
      )}
      {removing && (
        <Modal
          title="Delete credential?"
          description={`Workflows that use “${removing.name}” will need another credential.`}
          onClose={() => setRemoving(null)}
        >
          <div className="dialog-actions">
            <button onClick={() => setRemoving(null)}>Cancel</button>
            <button
              className="destructive"
              disabled={busy}
              onClick={() => void mutate("DELETE", removing.id)}
            >
              Delete credential
            </button>
          </div>
        </Modal>
      )}
    </Page>
  );
}
