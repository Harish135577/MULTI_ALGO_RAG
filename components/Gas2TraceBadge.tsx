import { Activity } from "lucide-react";

export interface Stage1Shard {
  shard_id: string;
  title: string;
  category?: string;
  similarity: number;
}

export interface Stage2Neighbor {
  shard_id: string;
  title: string;
  via_shard_id?: string;
  relation_type: string;
  weight: number;
  shared_entities?: string;
}

export interface Gas2Trace {
  mode: string;
  mounted_shard_ids?: string[];
  mounted_rack_ids?: string[];
  stage1_routed_shards?: Stage1Shard[];
  stage2_graph_neighbors?: Stage2Neighbor[];
  total_shards?: number;
  shards_searched?: number;
  search_space_reduction_pct?: number;
}

interface Gas2TraceBadgeProps {
  trace?: Gas2Trace | null;
}

const modes: Record<string, string> = {
  GAS2_THREE_STAGE: "Global auto-routing",
  MOUNTED_SHARDS: "Mounted shards",
  SCRAPING_RACKS: "Web racks",
  MOUNTED_SHARDS_AND_RACKS: "Shards and web racks",
};

export default function Gas2TraceBadge({ trace }: Gas2TraceBadgeProps) {
  if (!trace?.mode) return null;
  return (
    <details className="text-sm text-secondary">
      <summary className="cursor-pointer py-1.5 text-xs font-medium hover:text-foreground">
        <Activity className="mx-1 inline" size={14} /> GAS² trace
      </summary>
      <div className="my-1 space-y-2 rounded-lg border border-border bg-surface-muted p-3 wrap-anywhere">
        <p className="font-medium text-foreground">{modes[trace.mode] ?? trace.mode}</p>
        {trace.mode === "GAS2_THREE_STAGE" && (
          <div className="flex flex-wrap gap-3 font-mono text-xs">
            {trace.shards_searched != null && trace.total_shards != null &&
              <span>{trace.shards_searched}/{trace.total_shards} shards searched</span>}
            {trace.search_space_reduction_pct != null &&
              <span>{trace.search_space_reduction_pct}% search space reduction</span>}
          </div>
        )}
        {trace.mounted_shard_ids?.length ? <p>Shard IDs · <code>{trace.mounted_shard_ids.join(", ")}</code></p> : null}
        {trace.mounted_rack_ids?.length ? <p>Rack IDs · <code>{trace.mounted_rack_ids.join(", ")}</code></p> : null}
        {trace.stage1_routed_shards?.map((shard) => (
          <p key={shard.shard_id}>Routed to {shard.title} · similarity <code>{shard.similarity}</code></p>
        ))}
        {trace.stage2_graph_neighbors?.map((neighbor) => (
          <p key={neighbor.shard_id}>Graph neighbor · {neighbor.title} · {neighbor.relation_type} · weight <code>{neighbor.weight}</code></p>
        ))}
      </div>
    </details>
  );
}
