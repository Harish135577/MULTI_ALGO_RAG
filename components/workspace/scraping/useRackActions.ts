import { useRef, useState } from "react";
import { useToast } from "@/components/ui";
import type { Rack } from "../types";
import { crawlRack, failureMessage, toggleStatus } from "./api";

export type CrawlState =
  | { phase: "crawling" }
  | { phase: "failed" | "finished"; message: string };

export function useRackActions(refresh: () => void, replace: (rack: Rack) => void) {
  const toast = useToast();
  const [crawls, setCrawls] = useState<Record<string, CrawlState>>({});
  const [notice, setNotice] = useState("");
  const running = useRef(new Set<string>());
  const updating = useRef(new Set<string>());

  function record(id: string, state: CrawlState) {
    setCrawls((current) => ({ ...current, [id]: state }));
  }

  async function crawl(rack: Rack) {
    if (running.current.has(rack.id)) return;
    running.current.add(rack.id);
    record(rack.id, { phase: "crawling" });
    try {
      const result = await crawlRack(rack.id);
      const breakdown = result.web_dia_breakdown;
      let message = `${result.pages_indexed} pages indexed · ${result.used_mb} MB used`;
      if (breakdown) message += ` · W0: ${breakdown.W0}, W1: ${breakdown.W1}, W2: ${breakdown.W2}`;
      if (result.warning) message += ` · ${result.warning}`;
      record(rack.id, { phase: "finished", message });
      toast(`${rack.name}: ${message}`, result.warning ? "info" : "success");
      refresh();
    } catch (error) {
      const message = failureMessage(error);
      record(rack.id, { phase: "failed", message });
      toast(`Crawl failed for ${rack.name}. ${message}`, "error");
    } finally {
      running.current.delete(rack.id);
    }
  }

  async function changeStatus(rack: Rack) {
    if (updating.current.has(rack.id)) return;
    updating.current.add(rack.id);
    try {
      const updated = await toggleStatus(rack.id);
      replace(updated);
      setNotice(`${updated.name} · ${updated.status}`);
      toast(`${updated.name} · ${updated.status}`, "success");
    } catch (error) {
      const message = `Could not change rack status. ${failureMessage(error)}`;
      setNotice(message);
      toast(message, "error");
    } finally {
      updating.current.delete(rack.id);
    }
  }

  return { crawls, crawl, changeStatus, notice, setNotice };
}
