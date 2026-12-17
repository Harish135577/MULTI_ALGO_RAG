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

export interface ChatResponse {
  answer: string;
  chunks_used: number;
  sources: { title_or_url: string; source_type: string; score: number }[];
  gas2_trace: Gas2Trace | null;
}

export interface Turn {
  request: ChatRequest;
  response?: ChatResponse;
  error?: string;
  cancelled?: boolean;
}

export type Mode = "Scraping only" | "Global GAS²" | "Mounted sources" | "Web racks" | "Document shards";
