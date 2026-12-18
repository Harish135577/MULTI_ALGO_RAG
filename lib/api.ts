const runtimeUrl = typeof document === "undefined"
  ? undefined
  : document.querySelector<HTMLMetaElement>('meta[name="workspace-api"]')?.content;

export const API_BASE = runtimeUrl || process.env.NEXT_PUBLIC_API_URL ||
  process.env.NEXT_PUBLIC_API_BASE || "http://127.0.0.1:8000";
