import { API_BASE } from "@/lib/api";
import type { PipelineConfig } from "@/components/pipeline/stages";
import type { ChatMounts, ChatSummary, SavedChat, Turn } from "./types";

async function request<T>(path: string, init: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}/api/chats${path}`, {
    ...init, cache: "no-store", redirect: "error",
  });
  if (!response.ok) {
    throw new Error(response.status === 404 ? "This chat no longer exists." : "Could not access chat history.");
  }
  return response.json();
}

export const historyApi = {
  list: (signal: AbortSignal) => request<ChatSummary[]>("", { signal }),
  read: (id: string, signal: AbortSignal) =>
    request<SavedChat>(`/${encodeURIComponent(id)}`, { signal }),
  update: (id: string, changes: ChatMounts | { title: string }, signal: AbortSignal) =>
    request<{ id: string; title: string }>(`/${encodeURIComponent(id)}`, {
      method: "PATCH", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(changes), signal,
    }),
  remove: (id: string, signal: AbortSignal) =>
    request<{ id: string }>(`/${encodeURIComponent(id)}`, { method: "DELETE", signal }),
};

export function syncChatUrl(id: string | null, keepMode = false) {
  const url = new URL(window.location.href);
  url.searchParams.delete("shards");
  if (!keepMode) url.searchParams.delete("mode");
  if (id) url.searchParams.set("chat", id);
  else url.searchParams.delete("chat");
  window.history.replaceState(null, "", url);
}

export function restoreTurns(chat: SavedChat, config: PipelineConfig): Turn[] {
  const turns: Turn[] = [];
  for (let i = 0; i < chat.messages.length; i += 2) {
    const user = chat.messages[i];
    const reply = chat.messages[i + 1];
    if (user.role !== "user" || reply?.role !== "assistant") throw new Error("Incomplete chat history.");
    turns.push({
      request: {
        query: user.content, model: reply.model, online: reply.online, llm_provider: reply.provider ?? "",
        shard_ids: chat.shard_ids, rack_ids: chat.rack_ids, top_k: 5, include_pase_meta: true,
        pipeline_config: { ...config, stage_mask: reply.pase_meta?.stage_mask ?? config.stage_mask },
      },
      response: {
        answer: reply.content, chunks_used: reply.chunks_used, sources: reply.sources,
        gas2_trace: reply.gas2_trace, pase_meta: reply.pase_meta ?? undefined,
      },
    });
  }
  return turns;
}
