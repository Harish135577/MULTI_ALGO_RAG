import { API_BASE } from "@/lib/api";
import type { Rack } from "../types";

const base = `${API_BASE}/api/racks`;

export type RackInput = Pick<Rack, "name" | "url" | "maxDataMb" | "maxFileSizeMb" | "outputFormat">;

interface CrawlResult {
  rack_id: string;
  pages_indexed: number;
  pages_skipped: number;
  used_mb: number;
  web_dia_breakdown?: { W0: number; W1: number; W2: number };
  micro_centroids_stored: number;
  warning?: string;
}

async function request<T>(path: string, init: RequestInit): Promise<T> {
  const response = await fetch(base + path, init);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = typeof body?.detail === "string" ? body.detail : `Request failed (${response.status}).`;
    throw new Error(detail);
  }
  return response.json();
}

export function createRack(fields: RackInput) {
  return request<Rack>("", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(fields),
  });
}

export function removeRack(id: string) {
  return request<{ id: string; status: "deleted" }>(`/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function toggleStatus(id: string) {
  return request<Rack>(`/${encodeURIComponent(id)}/status`, { method: "PATCH" });
}

export function crawlRack(id: string) {
  return request<CrawlResult>(`/${encodeURIComponent(id)}/crawl?max_pages=10`, { method: "POST" });
}

export function exportRack(id: string, format: "jsonl" | "csv") {
  const link = document.createElement("a");
  link.href = `${base}/${encodeURIComponent(id)}/export?format=${format}`;
  link.download = "";
  link.click();
}

export function webUrl(value: string) {
  if (!/^https?:\/\/[^/\s]/i.test(value) || /\s/.test(value)) return null;
  try {
    return new URL(value);
  } catch {
    return null;
  }
}

export function failureMessage(error: unknown) {
  if (error instanceof TypeError) return "Check your connection and try again.";
  return error instanceof Error ? error.message : "Please try again.";
}
