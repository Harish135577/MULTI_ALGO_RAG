import { useEffect, useRef, useState } from "react";
import { API_BASE } from "@/lib/api";
import type { PipelineConfig } from "@/components/pipeline/stages";
import { jsonHeaders } from "./llm";
import type { ChatRequest, ChatResponse, ModelSelection, SubmittedRequest, Turn } from "./types";

export function useChat(
  pipelineConfig: PipelineConfig,
  access: (request: ModelSelection) => { key: string; notice: string },
) {
  const [notice, setNotice] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [sending, setSending] = useState(false);
  const active = useRef<AbortController | null>(null);

  useEffect(() => () => active.current?.abort(), []);

  function stop() {
    active.current?.abort();
    active.current = null;
    setSending(false);
  }

  function reset() {
    stop();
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
    if (active.current || !request.query.trim()) return false;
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
        body: JSON.stringify(request),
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

  return { turns, sending, send, retry, reset, cancel, notice, dismissNotice: () => setNotice("") };
}
