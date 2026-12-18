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

export interface ChatRequest {
  query: string;
  rack_ids: string[];
  shard_ids: string[];
  model: string;
  online: boolean;
  top_k: 5;
}

export interface SubmittedRequest extends ChatRequest {
  pipeline_config: PipelineConfig;
  include_pase_meta: true;
}

export interface PaseMeta extends Partial<PipelineConfig> {
  request_id: string;
  state_version: number;
  schema_version: string;
  config_hash?: string;
  routing_bypassed?: boolean;
  retrieval_mode?: "dense_vector" | "lexical_fts" | "gas2_retrieval";
  dense_candidates?: number;
  lexical_candidates?: number;
  citation_grounding?: {
    citations_found: number;
    citations_verified: number;
    unverified_citations: string[];
  };
  trace: {
    stage_id: StageId;
    outcome: "committed" | "bypassed" | "degraded" | "failed" | "pending";
    reason: string | null;
    fallback_used?: boolean;
    fallback_reason?: string | null;
    model_used?: string | null;
  }[];
}

export interface ChatResponse {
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
