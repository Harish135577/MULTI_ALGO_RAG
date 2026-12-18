export const stages = [
  {
    id: "query", bit: 1, name: "Query Transformation",
    purpose: "Add a hypothetical passage for dense search or up to two alternative queries. Routing uses your original question.",
    algorithms: [
      { id: "hyde", label: "HyDE", status: "live" },
      { id: "multi_query", label: "Multi-Query Rewriting", status: "live" },
      { id: "step_back", label: "Step-Back Prompting", status: "planned" },
    ],
  },
  {
    id: "routing", bit: 2, name: "Intent & Metadata Routing",
    purpose: "Route by centroid with optional graph expansion, or require mounted sources with the metadata gate.",
    algorithms: [
      { id: "gas2_shard_router", label: "GAS² shard router", status: "live" },
      { id: "cskg_expansion", label: "CSKG one-hop expansion", status: "live" },
      { id: "metadata_router", label: "Metadata Hard-Gate", status: "live" },
      { id: "intent_classifier", label: "Intent classifier", status: "planned" },
    ],
  },
  {
    id: "retrieval", bit: 4, name: "Core Retrieval Engine",
    purpose: "Search for passages with dense and lexical retrieval, combined by reciprocal rank fusion.",
    algorithms: [
      { id: "gas2_retrieval", label: "GAS² hybrid retrieval", status: "live" },
      { id: "dense_vector", label: "Dense vector", status: "live" },
      { id: "lexical_fts", label: "Lexical full-text search", status: "live" },
      { id: "bm25", label: "BM25", status: "planned" },
    ],
  },
  {
    id: "reranking", bit: 8, name: "Post-Retrieval Optimization",
    purpose: "Remove duplicate passages or use MMR for diversity. MMR can lower recall on concise shards.",
    algorithms: [
      { id: "deduplication", label: "Deduplication", status: "live" },
      { id: "mmr", label: "Maximal marginal relevance", status: "live" },
      { id: "cross_encoder", label: "Cross-encoder", status: "planned" },
      { id: "cohere_rerank", label: "Cohere Rerank", status: "planned" },
    ],
  },
  {
    id: "synthesis", bit: 16, name: "Evaluation & Synthesis",
    purpose: "Generate an answer from retrieved evidence. Turn this stage off to return sources only.",
    algorithms: [
      { id: "offline_llm_synthesis", label: "Grounded answer · Selected model", status: "live" },
      { id: "citation_grounding", label: "Citation grounding", status: "live" },
      { id: "self_critique", label: "Self-critique", status: "live" },
      { id: "crag", label: "Corrective RAG", status: "planned" },
      { id: "self_rag", label: "Self-RAG loop", status: "planned" },
    ],
  },
] as const;

export type Stage = typeof stages[number];
export type StageId = Stage["id"];
type Algorithm = Stage["algorithms"][number];
export type LiveId = Extract<Algorithm, { status: "live" }>["id"];
type Selections = Partial<Record<StageId, readonly LiveId[]>>;

const routing = ["gas2_shard_router", "cskg_expansion"] as const;
const retrieval = ["gas2_retrieval"] as const;
const synthesis = ["offline_llm_synthesis"] as const;

const grounded = ["offline_llm_synthesis", "citation_grounding"] as const;
const reranking = ["deduplication"] as const;

export const presets = {
  naive: { label: "Naïve", stageMask: 20, selectedAlgorithms: { retrieval: ["dense_vector"], synthesis } },
  adaptive: { label: "Adaptive", stageMask: 30, selectedAlgorithms: { routing, retrieval, reranking, synthesis: grounded } },
  modular: { label: "Modular", stageMask: 31, selectedAlgorithms: { routing, retrieval, synthesis } },
  agentic: { label: "Agentic", stageMask: 30, selectedAlgorithms: { routing, retrieval, synthesis: grounded } },
} as const satisfies Record<string, { label: string; stageMask: number; selectedAlgorithms: Selections }>;

export type Preset = keyof typeof presets;
export const presetIds = Object.keys(presets) as Preset[];

export interface PipelineConfig {
  version: 1;
  preset: Preset | null;
  stage_mask: number;
  selected_algorithms: Selections;
}

export function presetConfig(preset: Preset): PipelineConfig {
  const { stageMask, selectedAlgorithms } = presets[preset];
  return { version: 1, preset, stage_mask: stageMask, selected_algorithms: selectedAlgorithms };
}

export function toggleAlgorithm(config: PipelineConfig, stage: StageId, id: LiveId): PipelineConfig {
  const ids = new Set(config.selected_algorithms[stage]);
  if (ids.has(id)) {
    ids.delete(id);
    if (id === "gas2_shard_router") ids.delete("cskg_expansion");
    if (id === "offline_llm_synthesis") ids.clear();
  } else {
    if (id === "metadata_router" || id === "gas2_retrieval") ids.clear();
    if (id === "dense_vector" || id === "lexical_fts") ids.delete("gas2_retrieval");
    if (id === "gas2_shard_router" || id === "cskg_expansion") {
      ids.delete("metadata_router");
      ids.add("gas2_shard_router");
    }
    if (id === "citation_grounding" || id === "self_critique") ids.add("offline_llm_synthesis");
    ids.add(id);
  }
  return { ...config, preset: null, selected_algorithms: { ...config.selected_algorithms, [stage]: [...ids] } };
}

export function selectionError(config: PipelineConfig): string | null {
  const selected = config.selected_algorithms;
  if (config.stage_mask & 2) {
    const ids = selected.routing ?? [];
    if (!ids.includes("gas2_shard_router") && !ids.includes("metadata_router")) {
      return "Choose a router or turn routing off.";
    }
    if (ids.includes("metadata_router") && ids.length > 1) return "Choose only one routing method.";
  }
  if ((config.stage_mask & 4) && !selected.retrieval?.length) return "Choose a retrieval method or turn retrieval off.";
  if ((config.stage_mask & 16) && !selected.synthesis?.includes("offline_llm_synthesis")) {
    return "Enable answer generation or turn synthesis off.";
  }
  return null;
}

export const defaults = presetConfig("modular");
export const storageKey = "workspace.pipeline.v1";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function loadPipelineConfig(): PipelineConfig {
  try {
    const saved: unknown = JSON.parse(sessionStorage.getItem(storageKey) ?? "null");
    if (!isRecord(saved) || saved.version !== 1) return defaults;
    const { preset, stage_mask: mask, selected_algorithms: selections } = saved;
    if (typeof mask !== "number" || !Number.isInteger(mask) || mask < 0 || mask > 31) return defaults;
    const id = presetIds.find((key) => key === preset);
    if (preset !== null && !id) return defaults;
    if (!isRecord(selections)) return defaults;
    if (id) return presetConfig(id);
    const selected: Selections = {};
    for (const [name, values] of Object.entries(selections)) {
      const stage = stages.find((item) => item.id === name);
      if (!stage || !Array.isArray(values)) return defaults;
      const ids: LiveId[] = [];
      for (const algorithm of stage.algorithms) {
        if (algorithm.status === "live" && values.includes(algorithm.id)) ids.push(algorithm.id);
      }
      if (ids.length !== values.length) return defaults;
      selected[stage.id] = ids;
    }
    const config: PipelineConfig = { version: 1, preset: null, stage_mask: mask, selected_algorithms: selected };
    return selectionError(config) ? defaults : config;
  } catch {
    return defaults;
  }
}
