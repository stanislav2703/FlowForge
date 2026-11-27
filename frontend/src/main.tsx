import { Button } from "./components/ui/button";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  Activity,
  ArrowUpRight,
  GitFork,
  KeyRound,
  LogOut,
} from "lucide-react";
import { StrictMode, Suspense, lazy, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { useForm } from "react-hook-form";
import {
  BrowserRouter,
  Link,
  NavLink,
  Navigate,
  Outlet,
  Route,
  Routes,
  useNavigate,
} from "react-router-dom";
import { z } from "zod";
import { ApiError, api } from "./api";
import { Credentials, Executions, Workflows } from "./pages";
import { ErrorState, Skeleton, Toast, notify } from "./ui";
import "./style.css";

const loginSchema = z.object({
  email: z.email(),
  password: z.string().min(1, "Enter your password"),
});
const EditorRoute = lazy(() =>
  import("./editor").then(({ EditorRoute }) => ({ default: EditorRoute })),
);
const ExecutionRoute = lazy(() =>
  import("./editor").then(({ ExecutionRoute }) => ({
    default: ExecutionRoute,
  })),
);
type Account = { email: string };
const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: false, staleTime: 10_000 } },
});

function Login() {
  const cache = useQueryClient();
  const navigate = useNavigate();
  const form = useForm<z.infer<typeof loginSchema>>({
    resolver: zodResolver(loginSchema),
  });
  async function submit(data: z.infer<typeof loginSchema>) {
    try {
      const account = await api<Account>("/auth/login", "POST", data);
      cache.setQueryData(["account"], account);
      navigate("/workflows", { replace: true });
    } catch (error) {
      form.setError("root", {
        message: error instanceof Error ? error.message : "Sign in failed",
      });
    }
  }
  return (
    <main className="login-frame">
      <div className="login-card">
        <div className="brand">
          <img src="/logo.svg" alt="" />
          FlowForge
        </div>
        <h1>Sign in</h1>
        <p className="muted">Access your workflows and execution history.</p>
        <form
          className="form-stack"
          onSubmit={form.handleSubmit(submit)}
          noValidate
        >
          <label>
            Email
            <input
              type="email"
              autoComplete="username"
              {...form.register("email")}
            />
          </label>
          {form.formState.errors.email && (
            <ErrorState error={new Error("Enter a valid email address")} />
          )}
          <label>
            Password
            <input
              type="password"
              autoComplete="current-password"
              {...form.register("password")}
            />
          </label>
          {form.formState.errors.password && (
            <ErrorState error={new Error("Enter your password")} />
          )}
          {form.formState.errors.root && (
            <ErrorState error={new Error(form.formState.errors.root.message)} />
          )}
          <Button disabled={form.formState.isSubmitting}>Sign in</Button>
        </form>
      </div>
    </main>
  );
}

function Workspace() {
  const cache = useQueryClient();
  const navigate = useNavigate();
  const account = useQuery({
    queryKey: ["account"],
    queryFn: () => api<Account>("/auth/me"),
  });
  useEffect(() => {
    function expire() {
      cache.clear();
      navigate("/login", { replace: true });
    }
    window.addEventListener("flowforge:session-expired", expire);
    return () =>
      window.removeEventListener("flowforge:session-expired", expire);
  }, [cache, navigate]);

  if (account.isPending)
    return (
      <main className="workspace">
        <Skeleton />
      </main>
    );
  if (account.error instanceof ApiError && account.error.status === 401)
    return <Navigate to="/login" replace />;
  if (account.error)
    return (
      <main className="workspace">
        <ErrorState
          error={account.error}
          retry={() => void account.refetch()}
        />
      </main>
    );

  async function signOut() {
    try {
      await api("/auth/logout", "POST");
      cache.clear();
      navigate("/login", { replace: true });
    } catch (error) {
      notify(error instanceof Error ? error.message : "Sign out failed", true);
    }
  }
  return (
    <div className="shell">
      <aside className="sidebar">
        <Link className="brand" to="/workflows">
          <img src="/logo.svg" alt="" />
          FlowForge
        </Link>
        <nav aria-label="Main navigation">
          <NavLink to="/workflows">
            <GitFork size={17} />
            Workflows
          </NavLink>
          <NavLink to="/executions">
            <Activity size={17} />
            Executions
          </NavLink>
          <NavLink to="/credentials">
            <KeyRound size={17} />
            Credentials
          </NavLink>
        </nav>
        <div className="sidebar-footer">
          <a href="/docs" target="_blank" rel="noreferrer">
            API reference <ArrowUpRight size={14} />
          </a>
          <div className="account" title={account.data?.email}>
            <span className="avatar">
              {account.data?.email.slice(0, 1).toUpperCase()}
            </span>
            <span className="account-email">{account.data?.email}</span>
            <button
              className="icon-button"
              aria-label="Sign out"
              onClick={() => void signOut()}
            >
              <LogOut size={15} />
            </button>
          </div>
        </div>
      </aside>
      <main className="workspace">
        <Suspense fallback={<Skeleton />}>
          <Outlet />
        </Suspense>
      </main>
    </div>
  );
}

function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route element={<Workspace />}>
            <Route index element={<Navigate to="/workflows" replace />} />
            <Route path="/workflows" element={<Workflows />} />
            <Route path="/workflows/:id" element={<EditorRoute />} />
            <Route path="/executions" element={<Executions />} />
            <Route path="/executions/:id" element={<ExecutionRoute />} />
            <Route path="/credentials" element={<Credentials />} />
          </Route>
          <Route path="*" element={<Navigate to="/workflows" replace />} />
        </Routes>
        <Toast />
      </BrowserRouter>
    </QueryClientProvider>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
