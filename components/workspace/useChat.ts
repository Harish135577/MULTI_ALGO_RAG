import { useEffect, useRef, useState } from "react";
import { API_BASE } from "@/lib/api";
import type { ChatRequest, ChatResponse, Turn } from "./types";

export function useChat() {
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
  }

  function cancel() {
    stop();
    setTurns((current) => current.map((turn) =>
      turn.error || turn.response || turn.cancelled ? turn : { ...turn, cancelled: true }
    ));
  }

  async function send(request: ChatRequest, retryIndex?: number) {
    if (active.current || !request.query.trim()) return;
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
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(request),
        signal: controller.signal,
      });
      if (!response.ok) {
        const data = await response.json().catch(() => null);
        finish({ error: typeof data?.detail === "string" ? data.detail : "The request failed." });
        return;
      }
      const data: ChatResponse = await response.json();
      if (typeof data.answer !== "string" || !data.answer.trim()) {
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

  return { turns, sending, send, reset, cancel };
}
