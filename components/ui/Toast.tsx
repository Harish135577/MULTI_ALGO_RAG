"use client";

import { CircleCheck, CircleAlert, Info, X } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";

const variants = {
  success: { icon: CircleCheck, color: "text-success" },
  error: { icon: CircleAlert, color: "text-danger" },
  info: { icon: Info, color: "text-accent" },
};

type Toast = { id: number; message: string; variant: keyof typeof variants };
type Notify = (message: string, variant?: Toast["variant"]) => void;

const ToastContext = createContext<Notify | null>(null);

export function useToast() {
  const notify = useContext(ToastContext);
  if (!notify) throw new Error("useToast requires ToastProvider");
  return notify;
}

function ToastItem({ toast, dismiss }: { toast: Toast; dismiss: (id: number) => void }) {
  const { icon: Icon, color } = variants[toast.variant];
  const [paused, setPaused] = useState(false);

  useEffect(() => {
    if (paused) return;
    const timer = window.setTimeout(() => dismiss(toast.id), 5000);
    return () => window.clearTimeout(timer);
  }, [dismiss, paused, toast.id]);

  return (
    <div
      className="pointer-events-auto flex items-center gap-3 rounded-lg border border-border bg-surface-elevated p-3 text-sm text-foreground shadow-lg"
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={() => setPaused(false)}
    >
      <Icon size={18} className={`shrink-0 ${color}`} aria-hidden="true" />
      <span className="sr-only">{toast.variant}</span>
      <span className="flex-1 wrap-anywhere">{toast.message}</span>
      <button
        type="button"
        aria-label="Dismiss notification"
        className="rounded p-1 text-secondary hover:bg-surface-muted"
        onClick={() => dismiss(toast.id)}
      >
        <X size={16} aria-hidden="true" />
      </button>
    </div>
  );
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const nextId = useRef(0);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const notify = useCallback<Notify>((message, variant = "info") => {
    const toast = { id: nextId.current++, message, variant };
    setToasts((current) => [...current, toast]);
  }, []);
  const dismiss = useCallback((id: number) => {
    setToasts((current) => current.filter((toast) => toast.id !== id));
  }, []);

  return (
    <ToastContext.Provider value={notify}>
      {children}
      <div
        aria-live="polite"
        aria-relevant="additions"
        className="pointer-events-none fixed inset-x-4 bottom-4 z-[100] ml-auto grid max-w-sm gap-2"
      >
        {toasts.map((toast) => <ToastItem key={toast.id} toast={toast} dismiss={dismiss} />)}
      </div>
    </ToastContext.Provider>
  );
}
