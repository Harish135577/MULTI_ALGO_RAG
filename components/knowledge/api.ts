import { API_BASE } from "@/lib/api";
import type { AutoRouteResult, ShardDocument, ShardItem } from "./types";

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}/api/${path}`, options);
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    const detail = typeof data?.detail === "string" ? data.detail : `Request failed (${response.status})`;
    throw new Error(detail);
  }
  return response.json();
}

function json(method: "POST" | "PATCH", body: object) {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

export async function getShards(signal: AbortSignal) {
  const data = await request<{ shards: ShardItem[] }>("shards", { signal });
  return data.shards;
}

export async function getDocuments(id: string, signal: AbortSignal) {
  const data = await request<{ documents: ShardDocument[] }>(
    `shards/${encodeURIComponent(id)}/documents`, { signal },
  );
  return data.documents;
}

export function createShard(fields: Pick<ShardItem, "title" | "category" | "isEncrypted">) {
  return request<ShardItem>("shards", json("POST", fields));
}

export function updateShard(id: string, fields: { title: string } | { isEncrypted: boolean }) {
  return request<ShardItem>(`shards/${encodeURIComponent(id)}`, json("PATCH", fields));
}

export function deleteShard(id: string) {
  return request<unknown>(`shards/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function deleteDocument(id: string) {
  return request<unknown>(`documents/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function copyDocument(id: string, destination: string) {
  return request<{ filename: string; chunks_copied: number }>(
    `documents/${encodeURIComponent(id)}/copy`, json("POST", { target_shard_id: destination }),
  );
}

export function uploadFile(id: string, file: File) {
  const body = new FormData();
  body.append("shard_id", id);
  body.append("file", file);
  return request<{ chunks_stored: number }>("ingest/upload", { method: "POST", body });
}

export function autoUpload(files: File[], create: boolean) {
  const body = new FormData();
  for (const file of files) body.append("files", file);
  body.append("auto_create_shards", String(create));
  return request<{ results: AutoRouteResult[] }>("ingest/auto-upload", { method: "POST", body });
}
