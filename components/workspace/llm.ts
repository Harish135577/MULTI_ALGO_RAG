import { API_BASE } from "@/lib/api";
import type { ModelSelection, ProviderPreset } from "./types";

export interface OnlineSettings {
  provider: string;
  baseUrl: string;
  model: string;
  models: string[];
  key: string;
}

export interface ProbeResult {
  ok: boolean;
  latency_ms: number;
  error: string | null;
}

const errors: Record<string, string> = {
  missing_api_key: "Add an API key in Model settings.",
  invalid_base_url: "Check the provider base URL in Model settings.",
  invalid_provider: "Choose an available provider in Model settings.",
  provider_auth_error: "The provider rejected the API key. Check the key and its permissions.",
  provider_rate_limit: "The provider’s rate limit was reached. Try again later.",
  provider_timeout: "The provider took too long to respond.",
  provider_http_error: "The provider returned an error. Check the model ID and try again.",
  provider_unavailable: "The provider could not be reached.",
  empty_response: "The provider returned an empty response.",
  ollama_timeout: "Ollama took too long to respond.",
  ollama_http_error: "Ollama returned an error.",
  ollama_unavailable: "Ollama could not be reached. Check that it is running.",
  requested_model_unavailable: "The requested model was unavailable.",
};

export function providerError(reason?: string | null): string {
  return reason && Object.hasOwn(errors, reason) ? errors[reason] : "The model request failed. Try again.";
}

export function jsonHeaders(key = ""): Record<string, string> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (key.trim()) headers["X-LLM-API-Key"] = key.trim();
  return headers;
}

export function validCustomUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return !url.username && !url.password && !/[?#%\\\s]/.test(value) &&
      (url.protocol === "https:" || (url.protocol === "http:" &&
        ["localhost", "127.0.0.1", "[::1]", "host.docker.internal"].includes(url.hostname)));
  } catch {
    return false;
  }
}

export function accessFor(request: ModelSelection, settings: OnlineSettings, providers: ProviderPreset[]) {
  if (!request.online) return { key: "", notice: "" };
  const preset = providers.find((item) => item.id === request.llm_provider);
  if (!preset) return { key: "", notice: "Choose an online provider and model." };
  const matches = settings.provider === request.llm_provider &&
    settings.baseUrl === (request.llm_base_url ?? "");
  if (request.llm_provider === "custom" && (!matches || !validCustomUrl(settings.baseUrl))) {
    return { key: "", notice: "Configure the original custom endpoint before sending." };
  }
  const key = matches ? settings.key : "";
  if (preset.requires_api_key && !preset.env_key_configured && !key) {
    return { key: "", notice: `Add an API key for ${preset.display_name}.` };
  }
  if (!request.model) return { key: "", notice: "Choose or enter an online model ID." };
  return { key, notice: "" };
}

export async function fetchProviders(signal: AbortSignal): Promise<ProviderPreset[]> {
  const response = await fetch(`${API_BASE}/api/llm/providers`, { signal, cache: "no-store" });
  if (!response.ok) throw new Error("Provider list unavailable");
  const { providers }: { providers: ProviderPreset[] } = await response.json();
  return providers.filter((item) => item.id !== "ollama");
}

export class ProviderFailure extends Error {}

async function providerPost<T>(
  path: "models" | "test", provider: string, baseUrl: string, key: string, signal: AbortSignal, model?: string,
): Promise<T> {
  const response = await fetch(`${API_BASE}/api/llm/${path}`, {
    method: "POST",
    headers: jsonHeaders(key),
    body: JSON.stringify({ provider, base_url: baseUrl || undefined, model }),
    signal,
    redirect: "error",
  });
  if (!response.ok) {
    const data: { detail?: string } | null = await response.json().catch(() => null);
    throw new ProviderFailure(providerError(data?.detail));
  }
  return response.json();
}

export async function fetchModels(provider: string, baseUrl: string, key: string, signal: AbortSignal) {
  const { models } = await providerPost<{ models: string[] }>("models", provider, baseUrl, key, signal);
  return models.filter((model) => model && (!key || !model.includes(key)));
}

export function probeModel(settings: OnlineSettings, signal: AbortSignal) {
  return providerPost<ProbeResult>(
    "test", settings.provider, settings.baseUrl, settings.key, signal, settings.model,
  );
}
