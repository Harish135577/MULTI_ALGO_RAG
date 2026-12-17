import { useEffect, useState } from "react";
import { useToast } from "@/components/ui";

function errorMessage(error: unknown) {
  if (error instanceof TypeError) return "Could not reach the library. Check the backend and retry.";
  return error instanceof Error ? error.message : "Request failed. Please retry.";
}

export function useCollection<T>(load: (signal: AbortSignal) => Promise<T[]>) {
  const [items, setItems] = useState<T[]>([]);
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    load(signal).then((data) => {
      if (!signal.aborted) setItems(data);
    }).catch((error: unknown) => {
      if (!signal.aborted) setError(errorMessage(error));
    }).finally(() => {
      if (!signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [load, revision]);

  function refresh() {
    setLoading(true);
    setError("");
    setRevision((current) => current + 1);
  }

  return { items, loading, error, refresh };
}

export function useMutation() {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function run(action: () => Promise<string>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      toast(await action(), "success");
    } catch (cause) {
      const message = errorMessage(cause);
      setError(message);
      toast(message, "error");
    } finally {
      setBusy(false);
    }
  }

  return { run, busy, error };
}
