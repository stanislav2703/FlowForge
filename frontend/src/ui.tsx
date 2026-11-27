import * as Dialog from "@radix-ui/react-dialog";
import {
  AlertCircle,
  Check,
  Clock,
  LoaderCircle,
  Minus,
  X,
} from "lucide-react";
import { useEffect, type ReactNode } from "react";
import { create } from "zustand";

type Notice = { message: string; error?: boolean; serial: number };
const useNotice = create<{
  notice: Notice | null;
  set: (notice: Notice | null) => void;
}>((set) => ({ notice: null, set: (notice) => set({ notice }) }));

export function notify(message: string, error = false) {
  useNotice.getState().set({ message, error, serial: Date.now() });
}

export function Toast() {
  const { notice, set } = useNotice();
  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => set(null), 4500);
    return () => window.clearTimeout(timer);
  }, [notice, set]);
  if (!notice) return null;
  const Icon = notice.error ? AlertCircle : Check;
  return (
    <div
      className={`toast ${notice.error ? "danger" : ""}`}
      role={notice.error ? "alert" : "status"}
    >
      <Icon size={17} aria-hidden="true" />
      {notice.message}
      <button
        className="icon-button"
        aria-label="Dismiss message"
        onClick={() => set(null)}
      >
        <X size={16} />
      </button>
    </div>
  );
}

const labels: Record<string, string> = {
  succeeded: "Succeeded",
  failed: "Failed",
  running: "Running",
  skipped: "Skipped",
  pending: "Pending",
  queued: "Queued",
  retry_scheduled: "Retry scheduled",
};

export function Status({ status }: { status: string | null }) {
  if (!status) return <span className="muted">—</span>;
  const Icon =
    {
      succeeded: Check,
      failed: X,
      running: LoaderCircle,
      skipped: Minus,
    }[status] ?? Clock;
  return (
    <span className={`status status-${status}`}>
      <Icon size={13} aria-hidden="true" />
      {labels[status] ?? status}
    </span>
  );
}

export function Modal({
  title,
  description,
  onClose,
  children,
}: {
  title: string;
  description?: string;
  onClose: () => void;
  children: ReactNode;
}) {
  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="dialog-overlay" />
        <Dialog.Content
          className="dialog"
          {...(!description ? { "aria-describedby": undefined } : {})}
        >
          <div className="dialog-title">
            <Dialog.Title>{title}</Dialog.Title>
            <Dialog.Close className="icon-button" aria-label="Close">
              <X size={18} />
            </Dialog.Close>
          </div>
          {description && (
            <Dialog.Description className="muted">
              {description}
            </Dialog.Description>
          )}
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export function ErrorState({
  error,
  retry,
}: {
  error: unknown;
  retry?: () => void;
}) {
  return (
    <div className="error-state" role="alert">
      <AlertCircle size={17} aria-hidden="true" />
      <span>
        {error instanceof Error ? error.message : "Something went wrong"}
      </span>
      {retry && <button onClick={retry}>Try again</button>}
    </div>
  );
}

export function Skeleton() {
  return (
    <div className="skeletons" role="status" aria-label="Loading">
      <div />
      <div />
      <div />
    </div>
  );
}

export function Pagination({
  offset,
  count,
  change,
}: {
  offset: number;
  count: number;
  change: (offset: number) => void;
}) {
  return (
    <div className="pagination">
      <button
        disabled={offset === 0}
        onClick={() => change(Math.max(0, offset - 50))}
      >
        Previous
      </button>
      <button disabled={count < 50} onClick={() => change(offset + 50)}>
        Next
      </button>
    </div>
  );
}
