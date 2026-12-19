import { useEffect, useRef, useState } from "react";
import { API_BASE } from "@/lib/api";
import type { PipelineConfig } from "@/components/pipeline/stages";
import { useToast } from "@/components/ui";
import { historyApi, restoreTurns, syncChatUrl } from "./chatHistory";
import { jsonHeaders } from "./llm";
import type { ChatMounts, ChatRequest, ChatResponse, ModelSelection, SubmittedRequest, Turn } from "./types";

export function useChat(
  pipelineConfig: PipelineConfig,
  access: (request: ModelSelection) => { key: string; notice: string },
  initialId: string | null,
  restore: (mounts: ChatMounts) => void,
) {
  const toast = useToast();
  const [chatId, setChatId] = useState(initialId);
  const [pending, setPending] = useState(initialId);
  const [revision, setRevision] = useState(0);
  const [notice, setNotice] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [sending, setSending] = useState(false);
  const active = useRef<AbortController | null>(null);
  const mountUpdate = useRef<AbortController | null>(null);

  useEffect(() => () => {
    active.current?.abort();
    mountUpdate.current?.abort();
  }, []);

  function saveMounts(mounts: ChatMounts) {
    if (!chatId || pending) return;
    mountUpdate.current?.abort();
    const controller = new AbortController();
    mountUpdate.current = controller;
    historyApi.update(chatId, mounts, controller.signal).then(() => {
      if (!controller.signal.aborted) setRevision(value => value + 1);
    }).catch(() => {
      if (!controller.signal.aborted) toast("Could not save the source selection.", "error");
    });
  }

  useEffect(() => {
    if (!pending) return;
    const controller = new AbortController();
    historyApi.read(pending, controller.signal).then(chat => {
      if (controller.signal.aborted) return;
      setTurns(restoreTurns(chat, pipelineConfig));
      restore(chat);
      setPending(null);
    }).catch(error => {
      if (controller.signal.aborted) return;
      toast(error instanceof Error ? error.message : "Could not open chat.", "error");
      restore({ shard_ids: [], rack_ids: [] });
      setChatId(null);
      setPending(null);
      syncChatUrl(null);
    });
    return () => controller.abort();
  }, [pending, pipelineConfig, restore, toast]);

  function stop() {
    active.current?.abort();
    active.current = null;
    setSending(false);
  }

  function select(id: string | null) {
    stop();
    setChatId(id);
    setPending(id);
    syncChatUrl(id);
    if (!id) restore({ shard_ids: [], rack_ids: [] });
    setTurns([]);
    setNotice("");
  }

  function cancel() {
    stop();
    setTurns((current) => current.map((turn) =>
      turn.error || turn.response || turn.cancelled ? turn : { ...turn, cancelled: true }
    ));
  }

  function send(request: ChatRequest) {
    return submit(structuredClone({ ...request, pipeline_config: pipelineConfig, include_pase_meta: true }));
  }

  function retry(index: number) {
    return submit(turns[index].request, index);
  }

  function submit(request: SubmittedRequest, retryIndex?: number): boolean {
    if (pending || active.current || !request.query.trim()) return false;
    const { key, notice } = access(request);
    setNotice(notice);
    if (notice) return false;
    void execute(request, key, retryIndex);
    return true;
  }

  async function execute(request: SubmittedRequest, key: string, retryIndex?: number) {
    const controller = new AbortController();
    active.current = controller;
    setSending(true);
    const turn: Turn = { request };
    setTurns((current) => retryIndex === undefined
      ? [...current, turn]
      : current.map((item, index) => index === retryIndex ? turn : item));

    function finish(result: Pick<Turn, "response" | "error">) {
      if (controller.signal.aborted) return;
      setTurns((current) => current.map((item) => item === turn ? { ...turn, ...result } : item));
    }

    try {
      const response = await fetch(`${API_BASE}/api/chat/query`, {
        method: "POST",
        headers: jsonHeaders(request.online ? key : ""),
        redirect: "error",
        body: JSON.stringify({ ...request, chat_id: chatId, persist: true }),
        signal: controller.signal,
      });
      if (!response.ok) {
        const data: unknown = await response.json().catch(() => null);
        const detail = data && typeof data === "object" && "detail" in data ? data.detail : null;
        finish({ error: typeof detail === "string" && !(key && detail.includes(key)) ? detail : "The request failed." });
        return;
      }
      const data: ChatResponse = await response.json();
      const synthesisOff = (request.pipeline_config.stage_mask & 16) === 0;
      const evidenceOnly = synthesisOff && (data.sources?.length > 0 || data.pase_meta?.trace.some(
        (event) => event.reason === "no_results" ||
          (event.stage_id === "synthesis" && event.outcome === "bypassed")
      ));
      if (typeof data.answer !== "string" || (!data.answer.trim() && !evidenceOnly)) {
        finish({ error: "The server returned an empty answer." });
        return;
      }
      if (controller.signal.aborted) return;
      if (data.chat_id) {
        setChatId(data.chat_id);
        syncChatUrl(data.chat_id, true);
        setRevision(value => value + 1);
      }
      finish({ response: data });
    } catch {
      finish({ error: "Could not get a response. Check your connection and try again." });
    } finally {
      if (active.current === controller) {
        active.current = null;
        setSending(false);
      }
    }
  }

  return {
    turns, sending, send, retry, select, cancel, notice, dismissNotice: () => setNotice(""),
    chatId, revision, saveMounts, loading: Boolean(pending),
  };
}
