import type { PipelineConfig, StageId } from "@/components/pipeline/stages";
import type { Gas2Trace } from "@/components/Gas2TraceBadge";

export interface Rack {
  id: string;
  name: string;
  url: string;
  maxDataMb: number;
  maxFileSizeMb: number;
  outputFormat: string;
  status: string;
  pagesIndexed?: number | null;
  dataUsedMb?: number | null;
  usedBytes?: number | null;
  lastCrawledAt?: string | null;
  createdAt?: string;
  updatedAt?: string;
}

export interface MountedSource {
  id: string;
  kind: "shard" | "rack";
  name: string;
}

export interface ProviderPreset {
  id: string;
  display_name: string;
  default_base_url: string | null;
  requires_api_key: boolean;
  env_key_configured: boolean;
}

export interface ModelSelection {
  online: boolean;
  model: string;
  llm_provider: string;
  llm_base_url?: string;
}

export interface ChatRequest extends ModelSelection {
  query: string;
  rack_ids: string[];
  shard_ids: string[];
  top_k: 5;
}

export interface SubmittedRequest extends ChatRequest {
  pipeline_config: PipelineConfig;
  include_pase_meta: true;
}

interface SynthesisDetails {
  provider?: string | null;
  fallback_used?: boolean;
  fallback_reason?: string | null;
  model_used?: string | null;
}

export interface PaseMeta extends Partial<PipelineConfig>, SynthesisDetails {
  request_id: string;
  state_version: number;
  schema_version: string;
  config_hash?: string;
  llm_calls_used?: number;
  llm_budget_exhausted?: boolean;
  query_variants_count?: number;
  hyde_generated?: boolean;
  hyde_skipped_reason?: string | null;
  multi_query_skipped_reason?: string | null;
  self_critique_applied?: boolean;
  self_critique_revised?: boolean;
  self_critique_skipped_reason?: string | null;
  routing_bypassed?: boolean;
  retrieval_mode?: "dense_vector" | "lexical_fts" | "gas2_retrieval";
  dense_candidates?: number;
  lexical_candidates?: number;
  citation_grounding?: {
    citations_found: number;
    citations_verified: number;
    unverified_citations: string[];
  };
  trace: (SynthesisDetails & {
    stage_id: StageId;
    outcome: "committed" | "bypassed" | "degraded" | "failed" | "pending";
    reason: string | null;
  })[];
}

export interface ChatResponse {
  chat_id?: string;
  chat_title?: string;
  answer: string;
  chunks_used: number;
  sources: { title_or_url: string; source_type: string; score: number }[];
  gas2_trace: Gas2Trace | null;
  pase_meta?: PaseMeta;
}

export interface Turn {
  request: SubmittedRequest;
  response?: ChatResponse;
  error?: string;
  cancelled?: boolean;
}

export type Mode = "Scraping only" | "Global GAS²" | "Mounted sources" | "Web racks" | "Document shards";

export interface ChatMounts {
  shard_ids: string[];
  rack_ids: string[];
}

export interface ChatSummary extends ChatMounts {
  id: string;
  title: string;
  message_count: number;
  created_at: string;
  updated_at: string;
  last_message_preview: string | null;
}

export interface SavedMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  sources: ChatResponse["sources"];
  pase_meta: PaseMeta | null;
  gas2_trace: ChatResponse["gas2_trace"];
  chunks_used: number;
  model: string;
  provider: string | null;
  online: boolean;
  created_at: string;
}

export interface SavedChat extends ChatMounts {
  id: string;
  title: string;
  messages: SavedMessage[];
}
