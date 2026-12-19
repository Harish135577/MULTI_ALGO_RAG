import { useCallback, useEffect, useState } from "react";
import { useRackActions } from "./scraping/useRackActions";
import { API_BASE } from "@/lib/api";
import type { ChatMounts, Mode, MountedSource, Rack } from "./types";

async function load<T>(path: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(`${API_BASE}/api/${path}`, { signal });
  if (!response.ok) throw new Error(`Failed to load ${path}`);
  return response.json();
}

export function useSources(initialShards: string[], scrapingOnly: boolean) {
  const [selectedShards, setShardIds] = useState(initialShards);
  const [titles, setTitles] = useState<Map<string, string> | null>(null);
  const [racks, setRacks] = useState<Rack[]>([]);
  const [selection, setSelection] = useState<string[] | null>(null);
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    load<{ shards: { id: string; title: string }[] }>("shards", signal)
      .then(({ shards }) => {
        if (!signal.aborted) setTitles(new Map(shards.map((shard) => [shard.id, shard.title])));
      })
      .catch(() => {
        // Shard IDs remain valid when the optional title lookup is unavailable.
      });
    return () => controller.abort();
  }, [revision]);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    load<Rack[]>("racks", signal).then((items) => {
      if (signal.aborted) return;
      setRacks(items);
      setSelection((current) => {
        if (current === null) return items.slice(0, 1).map((item) => item.id);
        return current.filter((id) => items.some((rack) => rack.id === id));
      });
    }).catch(() => {
      if (!signal.aborted) setError("Could not load web racks. Check your connection and retry.");
    }).finally(() => {
      if (!signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [revision]);

  function refresh() {
    setError("");
    setLoading(true);
    setRevision((value) => value + 1);
  }

  const actions = useRackActions(refresh, (updated) => {
    setRacks((items) => items.map((item) => item.id === updated.id ? updated : item));
  });

  function discardRack(id: string) {
    setRacks((items) => items.filter((item) => item.id !== id));
    setSelection((ids) => (ids ?? []).filter((key) => key !== id));
  }

  function addRack(rack: Rack) {
    setRacks((items) => [rack, ...items]);
  }

  function remove(source: MountedSource): ChatMounts {
    const mounts = {
      shard_ids: source.kind === "shard" ? shardIds.filter(id => id !== source.id) : shardIds,
      rack_ids: source.kind === "rack" ? rackIds.filter(id => id !== source.id) : rackIds,
    };
    setShardIds(mounts.shard_ids);
    setSelection(mounts.rack_ids);
    return mounts;
  }

  const restore = useCallback((mounts: ChatMounts) => {
    setShardIds(mounts.shard_ids);
    setSelection(mounts.rack_ids);
    setLoading(true);
    setError("");
    setRevision(value => value + 1);
  }, []);

  const shardIds = titles ? selectedShards.filter(id => titles.has(id)) : selectedShards;
  const rackIds = (selection ?? []).filter(id => racks.some(rack => rack.id === id));
  const sources: MountedSource[] = [];
  for (const id of shardIds) sources.push({ id, name: titles?.get(id) || id, kind: "shard" });
  for (const id of rackIds) {
    const rack = racks.find((item) => item.id === id);
    sources.push({ id, name: rack?.name || id, kind: "rack" });
  }

  let mode: Mode = "Global GAS²";
  if (scrapingOnly) mode = "Scraping only";
  else if (shardIds.length && rackIds.length) mode = "Mounted sources";
  else if (shardIds.length) mode = "Document shards";
  else if (rackIds.length) mode = "Web racks";

  return {
    shardIds, rackIds, sources, mode, remove, restore,
    library: {
      racks, rackIds, loading, error, refresh, actions, addRack, discardRack,
      apply: (ids: string[]) => setSelection(ids),
    },
  };
}
