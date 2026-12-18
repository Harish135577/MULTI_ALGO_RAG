import { Activity, TriangleAlert } from "lucide-react";
import { Badge } from "@/components/ui";
import { presets, stages } from "./pipeline/stages";
import { providerError } from "./workspace/llm";
import type { PaseMeta } from "./workspace/types";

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
  mode?: string;
  retrieval_mode?: PaseMeta["retrieval_mode"];
  routing_bypassed?: boolean;
  fusion_method?: string;
  dense_candidates?: number;
  lexical_candidates?: number;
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
  meta?: PaseMeta;
}

const providers: Record<string, string> = {
  ollama: "Ollama", gemini: "Gemini", groq: "Groq", openrouter: "OpenRouter",
  openai: "OpenAI", custom: "Custom",
};

const modes: Record<string, string> = {
  CORPUS_WIDE: "Active corpus",
  EMPTY_SCOPE: "No mounted sources",
  GAS2_THREE_STAGE: "Global auto-routing",
  MOUNTED_SHARDS: "Mounted shards",
  SCRAPING_RACKS: "Web racks",
  MOUNTED_SHARDS_AND_RACKS: "Shards and web racks",
};

function InferenceTrace({ meta }: { meta: PaseMeta }) {
  const variants = meta.query_variants_count ?? 0;
  const critique = meta.self_critique_skipped_reason;
  return (
    <>
      {meta.llm_calls_used != null && (
        <p>LLM calls · {meta.llm_calls_used}{meta.llm_budget_exhausted && " · Budget exhausted"}</p>
      )}
      {meta.hyde_generated && <p>HyDE · Generated a hypothetical passage</p>}
      {meta.hyde_skipped_reason && <p>HyDE skipped · {meta.hyde_skipped_reason.replaceAll("_", " ")}</p>}
      {variants > 0 && <p>Multi-query · {variants} alternative {variants === 1 ? "query" : "queries"}</p>}
      {meta.multi_query_skipped_reason && <p>Multi-query skipped · {meta.multi_query_skipped_reason.replaceAll("_", " ")}</p>}
      {meta.self_critique_applied && <p>Self-critique · {meta.self_critique_revised ? "Draft revised" : "Draft confirmed"}</p>}
      {critique && <p>Self-critique skipped · {critique.replaceAll("_", " ")}</p>}
    </>
  );
}

export default function Gas2TraceBadge({ trace, meta }: Gas2TraceBadgeProps) {
  if (!trace?.mode && !meta) return null;
  const citations = meta?.citation_grounding;
  const retrieval = meta?.retrieval_mode ?? trace?.retrieval_mode;
  const synthesis = meta?.trace.find((event) => event.stage_id === "synthesis");
  const providerId = synthesis?.provider ?? meta?.provider;
  const provider = providerId && (providers[providerId] ?? providerId);
  const model = synthesis?.model_used ?? meta?.model_used;
  const reason = synthesis?.fallback_reason ?? meta?.fallback_reason;
  return (
    <div className="text-sm text-secondary">
      {(synthesis?.fallback_used ?? meta?.fallback_used) && (
        <p role="status" className="my-2 flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
          <TriangleAlert size={15} className="shrink-0" />
          <span>
            {provider && <strong>{provider} · </strong>}{providerError(reason)}{" "}
            {model ? `Used the fallback model ${model}.` : "Showing retrieved passages only."}
          </span>
        </p>
      )}
      <details>
        <summary className="cursor-pointer py-1.5 text-xs font-medium hover:text-foreground">
          <Activity className="mx-1 inline" size={14} /> {meta ? "Pipeline trace" : "GAS² trace"}
          {meta?.config_hash && (
            <span className="ml-2 inline-flex items-center gap-2">
              <Badge variant="accent">{meta.preset ? presets[meta.preset].label : "Custom"}</Badge>
              <code title={meta.config_hash}>{meta.config_hash.slice(0, 8)}</code>
            </span>
          )}
        </summary>
        <div className="my-1 space-y-2 rounded-lg border border-border bg-surface-muted p-3 text-xs wrap-anywhere">
          {meta && (
            <ol className="space-y-1.5">
              {meta.trace.map((event) => (
                <li key={event.stage_id} className="flex justify-between gap-2">
                  <span>{stages.find((item) => item.id === event.stage_id)?.name ?? event.stage_id}</span>
                  <span className={event.outcome === "degraded" ? "text-amber-700" : "text-secondary"}>
                    {event.outcome === "bypassed" ? "Skipped" : event.reason === "no_results" ? "No results" :
                      event.outcome === "committed" ? "Executed" : event.outcome}
                  </span>
                </li>
              ))}
            </ol>
          )}
          {meta && <InferenceTrace meta={meta} />}
          {(provider || model) && <p>Synthesis · {[provider, model].filter(Boolean).join(" · ")}</p>}
          {(meta?.routing_bypassed || trace?.routing_bypassed) && <p>Routing bypassed</p>}
          {citations && (
            <p>Citations verified · {citations.citations_verified}/{citations.citations_found}
              {citations.unverified_citations.length > 0 &&
                <span className="text-amber-700"> · Unverified {citations.unverified_citations.join(", ")}</span>}
            </p>
          )}
          {retrieval && <p>Retrieval · {retrieval.replaceAll("_", " ")}
            {!trace?.fusion_method && ` · Dense ${meta?.dense_candidates ?? trace?.dense_candidates ?? 0} · Lexical ${meta?.lexical_candidates ?? trace?.lexical_candidates ?? 0}`}
          </p>}
          {trace?.fusion_method && (
            <p>Fusion · {trace.fusion_method.toUpperCase()}
              {trace.dense_candidates != null && ` · Dense ${trace.dense_candidates}`}
              {trace.lexical_candidates != null && ` · Lexical ${trace.lexical_candidates}`}
            </p>
          )}
          {trace?.mode && <p>{modes[trace.mode] ?? trace.mode}</p>}
          {trace?.mode === "GAS2_THREE_STAGE" && (
            <div className="flex flex-wrap gap-3 font-mono text-xs">
              {trace.shards_searched != null && trace.total_shards != null &&
                <span>{trace.shards_searched}/{trace.total_shards} shards searched</span>}
              {trace.search_space_reduction_pct != null &&
                <span>{trace.search_space_reduction_pct}% search space reduction</span>}
            </div>
          )}
          {trace?.mounted_shard_ids?.length ? <p>Shard IDs · <code>{trace.mounted_shard_ids.join(", ")}</code></p> : null}
          {trace?.mounted_rack_ids?.length ? <p>Rack IDs · <code>{trace.mounted_rack_ids.join(", ")}</code></p> : null}
          {trace?.stage1_routed_shards?.map((shard) => (
            <p key={shard.shard_id}>Routed to {shard.title} · similarity <code>{shard.similarity}</code></p>
          ))}
          {trace?.stage2_graph_neighbors?.map((neighbor) => (
            <p key={neighbor.shard_id}>Graph neighbor · {neighbor.title} · {neighbor.relation_type} · weight <code>{neighbor.weight}</code></p>
          ))}
        </div>
      </details>
    </div>
  );
}
